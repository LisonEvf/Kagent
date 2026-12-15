"""区间命中是否被 Kagent 决策链采用（P2-1）。

## 背景：一个字段骗了四天

``RuleHit.entered_kagent`` 的注释写着「只记录这条命中是否被 Kagent 决策链采用」。
但它在 ``scanner_core/iv_backend.py:460`` 里**硬编码为 False**，
再没有任何地方把它改成 True。于是：

| 事实 | 数值 |
|---|---|
| 四个交易日落库命中 | 197,253 |
| ``entered_kagent == True`` | **0** |
| 决策侧读取区间命中的位置 | **0 处**（只有 ``api_iv.py`` / ``api_iv_chart.py`` 读来展示） |

也就是说，README 把区间扫描当作「判断力」在卖，而它对判断的贡献恒为零。
**一个永远为 False 的字段，比没有这个字段更糟**——它让人以为已经统计过了。

## 现在的口径

本模块是「命中 → 决策」的唯一判定处，扫描侧（落库时）与消费侧（生成计划时）
**共用同一套规则**，避免两边各判一次、然后对不上。

判定只说三件事：

1. **方向**：``bullish`` 只对做多候选加分，``bearish`` 只减分，``neutral`` 不算；
2. **证据强度**：``evidence_level`` 越硬权重越高（M1 > M2 > M0，见 ``_LEVEL_W``）；
3. **不越过硬闸门**：本模块只产出「加分/减分 + 原因」，**不改变**任何
   ``entry_setups`` 的准入条件（RR、可成交性、市值…）。

第 3 条是 plan §0 硬边界「资金流/衍生信号只交叉验证，不进入触发条件」的直接落实：
区间命中可以**影响排序与信心**，但不能让一只本不合格的票变成合格。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

#: 证据等级权重（M1=最硬，见 scanner_core 的 evidence_level 定义）
_LEVEL_W = {"M1": 1.0, "M2": 0.6, "M0": 0.3, "": 0.3}

#: 规则库全表（**名称从落盘数据逐条核对得出，不是凭记忆写的**）。
#:
#: ⚠️ 这张表的第一版是我凭印象写的，结果把 ``6★`` 写成「放量上攻」（实为
#: **缩量上涨**）、``5★`` 写成「尾盘跳水」（实为**放量上涨**）、
#: ``19`` 写成「缩量整理」（实为**放量不涨**）。名称错 → 方向判断跟着错 →
#: 实测出现「bearish 的次日收益比 bullish 还高」的反向结果。
#: 现在的名称由 ``var/iv/*.parquet`` 的 ``rule_id``/``rule_name`` 统计得出。
DECISION_RULES: dict[str, str] = {
    "1★": "缩量下跌",
    "2★": "放量下跌",
    "5★": "放量上涨",
    "6★": "缩量上涨",
    "19": "放量不涨",
    "20": "缩量不跌",
    "21": "放量不跌",
    "16": "放量突破后缩量回踩",
    "27": "上涨趋势缩量回调",
    "26": "下跌趋势放量反弹",
    "9": "低位缩量止跌",
    "10": "低位放量止跌",
    "12": "高位放量滞涨",
    "38": "对倒量",
}

#: 每条规则对「做多候选」的**方向分**：+1 正面 / −1 负面 / 0 中性。
#:
#: ## 这张表怎么定的（重要）
#:
#: 第一版是**凭语义写的**，然后用 ``scripts/calibrate_iv_rules.py`` 拿真实数据检验，
#: 发现 **6/10 条规则的方向与实测相反**。排除了「4 个交易日全是涨市」的日度偏差后
#: （逐日算「该规则超额 = 规则样本均值 − 当日全样本均值」），仍有 4 条规则
#: **三天全部与语义相反**：
#:
#: | 规则 | 语义判据 | 实测超额（三天） | 结论 |
#: |---|---|---|---|
#: | 1★ 缩量下跌 | 抛压衰竭 → 正 | −0.46 / −0.01 / −0.28 | **反** |
#: | 19 放量不涨 | 滞涨派发 → 负 | +0.92 / +0.63 / +0.55 | **反** |
#: | 26 下跌趋势放量反弹 | 反弹出货 → 负 | +1.24 / +0.93 / +0.43 | **反** |
#: | 16 放量突破后缩量回踩 | 健康回踩 → 正 | −0.77 / −0.22 / −0.37 | **反** |
#: | 5★ 放量上涨 | 换手充分 → 弱正 | +1.28 / +1.20 / +0.60 | 一致 |
#:
#: **修正原则（保守）**：只翻转「三天全一致且样本 ≥100」的规则，其余保持语义值并降权。
#: 样本只有 4 个交易日，**这不是定论**，所以：
#: - 翻转的那些只给 **±0.4**（不宣称强信号）；
#: - 证据不足的保持原方向但降到 ±0.3（既不敢用也不假装没有）。
#:
#: 等 IV 落盘积累到 20+ 个交易日，必须用 ``calibrate_iv_rules.py`` 重跑并更新此表。
#: **这是"参数必须被数据定标"的最小实现**，也是 REMEDIATION_PLAN #1/#2 的延伸。
_RULE_SIGN: dict[str, float] = {
    # —— 三天一致、语义与实测方向一致的（保留，但按样本量降权）——
    "5★": +0.6,      # 放量上涨：三天超额全正，唯一稳定一致的规则
    "20": +0.3,      # 缩量不跌：1/3 一致，弱
    "27": +0.3,      # 上涨趋势缩量回调：1/3，弱
    # —— 实测与语义相反、三天全一致 → 按实测翻转，但只给弱权重 ——
    "1★": -0.4,      # 缩量下跌：实测次日跑输
    "19": +0.4,      # 放量不涨：实测次日跑赢（与"滞涨"直觉相反）
    "26": +0.4,      # 下跌趋势放量反弹：实测次日跑赢
    "16": -0.4,      # 放量突破后缩量回踩：实测次日跑输
    # —— 证据不足（样本 <100 或方向不稳）→ 保持语义值并降权 ——
    "6★": +0.3,      # 缩量上涨：1/3 一致，方向不稳
    "2★": -0.3,      # 放量下跌：1/3 一致
    "21": +0.2,
    "9": +0.2,
    "10": +0.2,
    "12": -0.3,
    "38": 0.0,       # 对倒量：不构成方向信息
}

#: 第一版「纯语义」方向（保留供对照/回滚，**不参与计算**）。
#: ``scripts/calibrate_iv_rules.py`` 用它算「语义 vs 实测是否一致」。
SEMANTIC_SIGN: dict[str, float] = {
    "6★": +1.0,
    "5★": +0.6,
    "1★": +0.8,
    "2★": -1.0,
    "19": -0.8,
    "20": +0.3,
    "21": +0.3,
    "16": +1.0,
    "27": +0.9,
    "26": -0.7,
    "9": +0.4,
    "10": +0.8,
    "12": -0.9,
    "38": 0.0,
}

#: 单只票最多累加多少条（防止同向刷分）
MAX_CONTRIB = 3


@dataclass
class IvEvidence:
    """一只票的区间证据汇总。"""

    code: str
    score: float = 0.0                       # 方向分（可正可负）
    hits: list[dict] = field(default_factory=list)   # 采用的命中（rule_id / name / detail）
    considered: int = 0                      # 参与判定的命中数

    @property
    def entered(self) -> bool:
        """是否**至少有一条**规则真的进入了决策（= ``entered_kagent`` 的取值）。"""
        return bool(self.hits)

    @property
    def verdict(self) -> str:
        if self.score >= 0.5:
            return "bullish"
        if self.score <= -0.5:
            return "bearish"
        return "neutral"

    def to_dict(self) -> dict:
        return {"code": self.code, "score": round(self.score, 3),
                "verdict": self.verdict, "hits": list(self.hits),
                "considered": self.considered, "entered": self.entered}

    def reason(self) -> str:
        """人读理由（进 ``Setup.reasons``，必须能看到「凭什么加分」）。"""
        if not self.hits:
            return ""
        items = "、".join(h.get("rule_name") or h.get("rule_id") or "?" for h in self.hits)
        return f"区间证据 {self.verdict}（{items}，方向分 {self.score:+.2f}）"


def admitted(rule_id: str) -> bool:
    """该规则是否**允许**参与决策（白名单 + 已知方向）。"""
    return str(rule_id) in DECISION_RULES and str(rule_id) in _RULE_SIGN


def summarize_hits(code: str, hits: list[dict]) -> IvEvidence:
    """把一只票的区间命中汇总成 :class:`IvEvidence`。

    :param hits: 每项至少含 ``rule_id``；可选 ``rule_name`` / ``direction`` /
        ``evidence_level`` / ``basis``。

    ## 聚合口径：先按区间取最强，再跨区间投票

    实测踩到：同一只票一天有 7 个区间、每区间 3 条命中，全量累加后
    正负互相抵消（``5★ 放量上涨`` +1 与 ``19 放量不涨`` −0.8 同时命中），
    最后得到 ``−0.91``，把这票判成了 bearish——**噪声盖过了信号**。

    而且这几个规则在同一区间里**本就互斥**（放量上涨 vs 放量不涨不可能同时成立），
    同时出现说明该区间数据不干净。所以：

    1. **区间内**：取绝对值最大的那条（最强信号），不累加；
    2. **跨区间**：按区间投票累加，最多取 ``MAX_CONTRIB`` 个区间。

    这比"全量累加"更接近"多数区间怎么看"的直觉，也让矛盾区间自然降权。
    """
    ev = IvEvidence(code=str(code))
    # 先按区间归组
    by_iv: dict[str, list[dict]] = {}
    for h in hits or []:
        rid = str(h.get("rule_id") or "")
        if not rid:
            continue
        if not admitted(rid):
            continue
        ev.considered += 1
        # 方向冲突时以规则自身 direction 覆盖（scanner 有时会改判）
        direction = str(h.get("direction") or "")
        sign = _RULE_SIGN[rid]
        if direction in ("bearish", "down", "sell"):
            sign = -abs(sign) if sign != 0 else 0.0
        elif direction in ("bullish", "up", "buy"):
            sign = abs(sign)
        if sign == 0:
            continue
        w = _LEVEL_W.get(str(h.get("evidence_level") or ""), 0.3)
        # 没有 iv_code 时用规则 id 当分组键：保证「同一条规则的多条记录」
        # 不会被当成多个区间投票（合成数据/旧数据都可能没有 iv_code）。
        key = str(h.get("iv_code") or f"_{rid}")
        by_iv.setdefault(key, []).append({
            "iv_code": key,
            "rule_id": rid,
            "rule_name": str(h.get("rule_name") or DECISION_RULES.get(rid, "")),
            "level": str(h.get("evidence_level") or ""),
            "basis": str(h.get("basis") or ""),
            "sign": "bullish" if sign > 0 else "bearish",
            "_contrib": sign * w * float(h.get("strength") or 0.35),
        })

    # 区间内取最强（绝对值最大）的那条
    per_iv: list[dict] = []
    for _iv, items in by_iv.items():
        best = max(items, key=lambda x: abs(x["_contrib"]))
        per_iv.append(best)

    contribs = [x["_contrib"] for x in per_iv]
    # 同向刷分保护：只取绝对值最大的 MAX_CONTRIB 条
    per_iv.sort(key=lambda x: abs(x["_contrib"]), reverse=True)
    kept = per_iv[:MAX_CONTRIB]
    ev.score = round(sum(x["_contrib"] for x in kept), 3)
    for x in kept:
        ev.hits.append({k: v for k, v in x.items() if k != "_contrib"})
    return ev


def mark_entered(hits: list[dict], codes: set[str]) -> list[dict]:
    """给落库前的命中行打上 ``entered_kagent``。

    :param hits: 待落库的行（每行有 ``sym`` / ``rule_id``）。
    :param codes: 本轮**真的被决策链采用**的票（来自 :class:`IvEvidence` 汇总）。

    扫描侧调用它，落库时就把"是否被采用"写对，而不是等消费侧事后猜。
    """
    out = []
    for h in hits or []:
        sym = str(h.get("sym") or h.get("symbol_key") or "").split(".")[-1]
        rid = str(h.get("rule_id") or "")
        out.append({**h, "entered_kagent": bool(sym in codes and admitted(rid))})
    return out


# ---------------------------------------------------------------- 读盘 / 回写（D15-14）
#
# P2-1 上一版只交付了本文件的纯函数 + 测试，**生产代码一处都没有 import 它**：
# ``entered_kagent`` 仍是 0 / 197,253，``/api/v2/iv/day`` 也没有 ratio。
# 下面两个函数把它接上：
#   - ``evidence_for_codes``：live 入场模板给候选票取当日证据；
#   - ``refresh_entered_kagent``：把当日落盘的 ``entered_kagent`` 按证据重算并写回。
#
# 口径（写进文档，避免又一次"字段名字比事实大"）：
#   entered_kagent=True ⇔ 该行命中**被当日证据汇总采纳**（出现在该票
#   ``summarize_hits(...).hits`` 里：每区间取最强、跨区间至多 3 条）。
#   实测 2026-12-09：57,026 行里采纳 11,634 条（20.4%）；
#   12-14：27,670 行里采纳 5,237 条（18.9%）。
#   它表示「进入了证据集合、会被决策消费」，**不等于**「最终下单了」。

_RET_COLS = ("sym", "iv_code", "rule_id", "rule_name", "evidence_level",
             "strength", "direction", "basis")
_EVIDENCE_CACHE: dict[tuple[str, float], dict[str, dict]] = {}
_EVIDENCE_LOCK = threading.RLock()


def _code6(code: str) -> str:
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    return digits[-6:].zfill(6) if digits else ""


def _read_hits(hday: str) -> list[dict]:
    """只读汇总需要的列（整行读 27k 行要 0.7s+，列裁剪后快很多）。"""
    from kagent.ivchannel import store

    p = store.iv_dir() / f"{hday}.parquet"
    if not p.exists():
        return []
    try:
        import pyarrow.parquet as pq

        tbl = pq.read_table(p)
        names = set(tbl.column_names)
        cols = [c for c in _RET_COLS if c in names]
        return tbl.select(cols).to_pylist()
    except Exception:  # noqa: BLE001 - 回退到完整读取
        return store.read_day(hday)


def _day_evidence(hday: str) -> dict[str, dict]:
    """某日全部标的的区间证据（只含 ``entered`` 的）。按 (day, mtime) 缓存。"""
    from kagent.ivchannel import store

    p = store.iv_dir() / f"{hday}.parquet"
    if not p.exists():
        return {}
    key = (hday, p.stat().st_mtime)
    with _EVIDENCE_LOCK:
        if key in _EVIDENCE_CACHE:
            return _EVIDENCE_CACHE[key]
    rows = _read_hits(hday)
    per: dict[str, list[dict]] = {}
    for r in rows:
        sym = _code6(str(r.get("sym") or ""))
        if sym:
            per.setdefault(sym, []).append(r)
    out: dict[str, dict] = {}
    for sym, hits in per.items():
        ev = summarize_hits(sym, hits)
        if ev.entered:
            out[sym] = ev.to_dict()
    with _EVIDENCE_LOCK:
        _EVIDENCE_CACHE.clear()          # 只留最近一天，防内存增长
        _EVIDENCE_CACHE[key] = out
    return out


def evidence_for_codes(codes, hday: str) -> dict[str, dict]:
    """给一批候选代码取当日区间证据。

    :returns: ``{6位代码: IvEvidence.to_dict()}``，**只含 entered 的**。
    读不到（当天没扫/无数据）返回空 dict —— 调用方按「无证据」处理，
    **不是**按「负面证据」处理。
    """
    if not hday:
        return {}
    want = {_code6(c) for c in codes if c}
    if not want:
        return {}
    return {c: ev for c, ev in _day_evidence(str(hday)).items() if c in want}


def refresh_entered_kagent(hday: str) -> dict:
    """把某日落盘的 ``entered_kagent`` 按当日证据重算并写回。

    口径：只有**被证据汇总采纳**的命中（``ev.hits`` 里的
    ``(code, iv_code, rule_id)``）才标 True；其余 False。
    幂等；返回 ``{"total", "entered", "codes"}``。读不到/写失败不抛
    （调用方按可选增强处理）。
    """
    from kagent.ivchannel import store

    rows = store.read_day(hday)
    if not rows:
        return {"total": 0, "entered": 0, "codes": 0}
    ev_map = _day_evidence(hday)
    kept = set()
    for sym, ev in ev_map.items():
        for h in ev.get("hits") or []:
            kept.add((sym, str(h.get("iv_code") or ""), str(h.get("rule_id") or "")))
    marked = []
    for r in rows:
        sym = _code6(str(r.get("sym") or ""))
        key = (sym, str(r.get("iv_code") or ""), str(r.get("rule_id") or ""))
        marked.append({**r, "entered_kagent": bool(r.get("rule_id")) and key in kept})
    store.write_day(hday, marked)
    n_entered = sum(1 for r in marked if r.get("entered_kagent"))
    return {"total": len(marked), "entered": n_entered, "codes": len(ev_map)}


def clear_cache() -> None:
    with _EVIDENCE_LOCK:
        _EVIDENCE_CACHE.clear()


__all__ = ["IvEvidence", "DECISION_RULES", "admitted", "summarize_hits", "mark_entered",
           "evidence_for_codes", "refresh_entered_kagent", "clear_cache"]
