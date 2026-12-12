"""多日推演：从「连续多日的规则变化 + 位置」推资金意图与博弈点。

## 这个模块在做什么、不做什么

它**不是**又一个预测器。区间级量价效应的实测 ρ 只有 0.01–0.09（见 scanner
docs/06_EVIDENCE），指望它直接给方向会失望。它做的是三件**可被反查**的事：

1. **序列**：把该标的近 N 个交易日的规则命中按交易日 × 区间排成一条带，
   让人一眼看出「这几天它被什么规则反复指向」；
2. **变化**：比较前后两段的规则构成，判出「换手 / 加速 / 衰竭 / 反复」等
   **规则层面的状态迁移**——这是量价数字本身看不出来的；
3. **推演**：结合**位置**（低位/中位/高位，来自日线 pos120/pos250）给出
   **资金意图候选**与**博弈点**（关键价位 + 多空分界线 + 失效价）。

## 三条硬纪律（继承 scanner 的立场）

- **不输出买卖**：只出「偏多候选 / 偏空候选 / 中性 / 待定」+ 确认/否证条件；
- **证据不足就待定**：命中天数 < 3、位置缺失、或规则自相矛盾，直接给
  ``unclear``，**不硬编一个故事**；
- **每个结论都带证据**：``evidence`` 里逐条列出支撑它的规则与日期，
  以及必须打脸它的条件 ``falsify``。看不到证据的结论不许出现。

## 来源标注

所有结论带 ``source``：

- ``rules``：完全由落库的规则命中 + 日线位置算出，**可复现**；
- ``derived``：在规则之上做了聚合与分组（如「抢筹候选」），
  是**人读的归纳**，不是统计结论。
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# 规则语义分组：把 18 条规则归类成「资金意图」维度，
# 这样多日序列才能看出「从缩量整理切到放量上涨」这类迁移。
RULE_GROUP: dict[str, str] = {
    "1★": "缩量整理", "2★": "放量下杀", "5★": "放量推进", "6★": "缩量上行",
    "7★": "回踩确认", "8★": "冲高回落", "9": "缩量止跌", "10": "放量承接",
    "12": "滞涨派发", "16": "回踩不破", "19": "放量滞涨", "20": "缩量抗跌",
    "21": "放量抗跌", "24": "顶背离", "25": "底背离", "26": "反抽",
    "27": "缩量回调", "38": "对倒嫌疑",
}

# 分组 → 资金意图倾向（``derived``，不是统计结论）
GROUP_INTENT: dict[str, str] = {
    "放量推进": "主动做多",
    "放量承接": "低位接货",
    "放量抗跌": "承接增强",
    "回踩确认": "洗盘后修复",
    "回踩不破": "支撑有效",
    "缩量上行": "锁仓惜售",
    "缩量抗跌": "控盘惜售",
    "缩量止跌": "抛压衰竭",
    "缩量整理": "观望/等待",
    "缩量回调": "正常回踩",
    "底背离": "量价底背离",
    "放量下杀": "主动出货",
    "冲高回落": "派发/诱多",
    "滞涨派发": "高位派发",
    "放量滞涨": "对倒/出货嫌疑",
    "顶背离": "顶部量价背离",
    "反抽": "弱势反抽",
    "对倒嫌疑": "对倒嫌疑",
}

# 意图倾向的极性（决定「多日迁移」的解读方向）
INTENT_POLARITY: dict[str, int] = {
    "主动做多": 1, "低位接货": 1, "承接增强": 1, "洗盘后修复": 1,
    "支撑有效": 1, "锁仓惜售": 1, "控盘惜售": 1, "抛压衰竭": 1,
    "正常回踩": 1, "量价底背离": 1,
    "主动出货": -1, "派发/诱多": -1, "高位派发": -1, "对倒/出货嫌疑": -1,
    "顶部量价背离": -1, "弱势反抽": -1, "对倒嫌疑": -1,
    "观望/等待": 0,
}

# 博弈点价位从哪些区间取（越靠后越有代表性：尾盘 > 盘中 > 开盘）
BATTLE_IV_PRIORITY = ["A3", "A2", "A1", "M2", "M1", "O3", "O2", "O1", "PRE"]


@dataclass
class DaySlice:
    """某一天的规则构成。"""

    hday: str
    groups: Counter = field(default_factory=Counter)
    directions: Counter = field(default_factory=Counter)
    rules: Counter = field(default_factory=Counter)
    max_z: float | None = None
    sum_z: float = 0.0
    n_z: int = 0
    close: float | None = None
    high: float | None = None
    low: float | None = None
    close_pos: float | None = None      # 该日收盘在全区间位置（0=低 1=高）
    n_hits: int = 0

    def to_dict(self) -> dict:
        return {
            "hday": self.hday,
            "groups": dict(self.groups.most_common()),
            "directions": dict(self.directions),
            "rules": dict(self.rules.most_common(6)),
            "max_z": self.max_z,
            "avg_z": round(self.sum_z / self.n_z, 2) if self.n_z else None,
            "close": self.close, "high": self.high, "low": self.low,
            "close_pos": self.close_pos,
            "n_hits": self.n_hits,
        }


# ───────────────────────── 序列 ─────────────────────────
def build_sequence(hits: list[dict], kline: list[dict] | None, days: int = 10) -> list[DaySlice]:
    """把跨日命中整理成按日聚合的序列（升序，最多 ``days`` 天）。"""
    by_day: dict[str, list[dict]] = defaultdict(list)
    for h in hits:
        rid = str(h.get("rule_id") or "")
        if not rid:
            continue                     # 向量快照行不算规则
        by_day[str(h.get("hday"))].append(h)

    kl = [k for k in (kline or []) if k.get("d") and k.get("c") is not None]
    kl.sort(key=lambda x: str(x["d"])[:10])
    kl_days = [str(k["d"])[:10] for k in kl]

    def _kline_asof(hday: str) -> dict | None:
        """取 ``<= hday`` 的最近一根日线。

        不要求日期精确相等：区间命中日与日线库之间可能有半天错位
        （盘中命中 vs 收盘落库），精确匹配会让博弈价位整片为空。
        """
        lo, hi, best = 0, len(kl_days) - 1, None
        while lo <= hi:
            mid = (lo + hi) // 2
            if kl_days[mid] <= hday:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return kl[best] if best is not None else None

    out: list[DaySlice] = []
    for hday in sorted(by_day)[-days:]:
        rows = by_day[hday]
        ds = DaySlice(hday=hday, n_hits=len(rows))
        zs: list[float] = []
        for r in rows:
            grp = RULE_GROUP.get(str(r.get("rule_id")), "其它")
            ds.groups[grp] += 1
            ds.rules[str(r.get("rule_id"))] += 1
            ds.directions[str(r.get("direction") or "neutral")] += 1
            z = _num(r.get("z_pts"))
            if z is not None:
                zs.append(z)
        if zs:
            ds.max_z = round(max(zs), 2)
            ds.sum_z = sum(zs)
            ds.n_z = len(zs)
        k = _kline_asof(hday)
        if k:
            ds.close = _num(k.get("c"))
            ds.high = _num(k.get("h"))
            ds.low = _num(k.get("l"))
            if ds.close is not None and ds.high is not None and ds.low is not None \
                    and ds.high > ds.low:
                ds.close_pos = round((ds.close - ds.low) / (ds.high - ds.low), 3)
        out.append(ds)
    return out


# ───────────────────────── 迁移 ─────────────────────────
# (前段主轴意图, 后段主轴意图) → (状态名, 解读, 方向倾向)
_TRANSITIONS: dict[tuple[int, int], tuple[str, str, str]] = {
    (1, 1): ("延续", "前后段都是多方意图，资金方向未变", "bullish"),
    (1, -1): ("转折向下", "前段多方意图，后段转为出货/派发", "bearish"),
    (1, 0): ("多方衰减", "前段多方意图，后段转为观望或缩量", "neutral"),
    (-1, 1): ("转折向上", "前段出货/派发，后段转为承接或推进", "bullish"),
    (-1, -1): ("延续", "前后段都是空方意图，资金持续流出", "bearish"),
    (-1, 0): ("空方衰竭", "前段空方意图，后段转为观望或缩量", "neutral"),
    (0, 1): ("转强", "前段观望，后段出现多方意图", "bullish"),
    (0, -1): ("转弱", "前段观望，后段出现空方意图", "bearish"),
    (0, 0): ("无明确方向", "前后段都以观望/缩量为主", "neutral"),
}


def analyse_transition(seq: list[DaySlice]) -> dict:
    """比较「前段」与「后段」的规则构成，判出状态迁移。

    前段 = 序列前半，后段 = 后半（各至少 1 天）。用**命中的主分组**定意图，
    并用命中的相对占比避免「命中多的那天自动获胜」。

    ⚠️ 极性相等（例如前后段主导分组都是「低」）时，**不能直接判成「延续」**：
    行情常常是「空 → 多 → 空」，只比首尾两端会漏掉转折。所以极性相同时
    再看「意图名是否真的没变」——变了就是震荡/反复，而不是延续。
    """
    n = len(seq)
    if n < 3:
        return {
            "status": "insufficient",
            "label": "样本不足",
            "note": f"只有 {n} 天规则记录，至少需要 3 天才谈得上「变化」",
            "direction": "neutral",
        }

    def _shares(part: list[DaySlice]) -> Counter:
        c: Counter = Counter()
        for d in part:
            tot = sum(d.groups.values()) or 1
            for g, k in d.groups.items():
                c[g] += k / tot          # 按天归一，避免某天命中爆炸主导结论
        return c

    def _dominant(part: list[DaySlice]) -> tuple[str, int]:
        c = _shares(part)
        if not c:
            return "其它", 0
        g = c.most_common(1)[0][0]
        name = GROUP_INTENT.get(g, "无明确方向")
        return name, INTENT_POLARITY.get(name, 0)

    # 切点搜索：固定中点会把「6 天 = 3+3」这类短序列的最后一天切成独立一段，
    # 导致「前一天出货、当天承接」被判成延续。改为在合理范围内找**极性变化最大**
    # 的那个切点；极性都没变时退回中点。
    lo_cut, hi_cut = 1, n - 1
    best_cut, best_score = n // 2, -1
    base = None
    for cut in range(lo_cut, hi_cut + 1):
        _, p1 = _dominant(seq[:cut])
        _, p2 = _dominant(seq[cut:])
        if base is None:
            base = (p1, p2)
        score = 2 if (p1 != p2 and 0 not in (p1, p2)) else (
            1 if p1 != p2 else 0
        )
        # 同分时偏向中点（切得更均衡）
        if score > best_score or (score == best_score and abs(cut - n // 2) < abs(best_cut - n // 2)):
            best_score, best_cut = score, cut
    cut = best_cut
    first, last = seq[:cut], seq[cut:]

    g1, p1 = _dominant(first)
    g2, p2 = _dominant(last)

    # 极性相同但主导意图不同：说明中间出现过拉扯，判为「反复」而非「延续」
    if p1 == p2 and g1 != g2:
        label, note, direction = (
            "反复拉锯",
            f"前后段极性同为{'多' if p1 > 0 else '空' if p1 < 0 else '中性'}，"
            f"但主导意图由「{g1}」变为「{g2}」，中间存在拉扯",
            "neutral",
        )
    else:
        label, note, direction = _TRANSITIONS.get(
            (p1, p2), ("不明", "意图极性无法归类", "neutral")
        )

    # 换手率：相邻两天规则集合的 Jaccard 距离，反映「是不是同一批资金在做」
    dists = []
    for a, b in zip(seq, seq[1:]):
        sa, sb = set(a.groups), set(b.groups)
        if sa or sb:
            dists.append(1 - len(sa & sb) / max(1, len(sa | sb)))
    churn = round(sum(dists) / len(dists), 3) if dists else None

    if churn is not None and churn >= 0.6:
        note += f"；规则构成日间换手率 {churn:.0%}，偏「反复」而非稳定趋势"

    return {
        "status": "ok",
        "label": label,
        "direction": direction,
        "from_intent": g1,
        "to_intent": g2,
        "churn": churn,
        "note": note,
        "window": [first[0].hday, first[-1].hday, last[0].hday, last[-1].hday],
        "source": "derived",
    }


# ───────────────────────── 位置 ─────────────────────────
def position_of(ctx: dict | None) -> dict:
    """位置判定（来自日线语境，非本模块自算）。

    ``ctx`` 由调用方从 scanner 的 ``compute_context`` 取（低位/中位/高位 +
    趋势 + 趋势阶段）。拿不到就明确返回 unknown，**不猜**。
    """
    if not ctx:
        return {"position": "unknown", "trend": "unknown", "phase": "unknown",
                "pos120": None, "label": "位置未知（日线语境缺失）"}
    pos = str(ctx.get("position") or "unknown")
    trend = str(ctx.get("trend") or "unknown")
    phase = str(ctx.get("phase") or "unknown")
    label = {
        "low": "低位", "mid": "中位", "high": "高位",
    }.get(pos, "位置未知")
    t = {"up": "上升趋势", "down": "下跌趋势", "range": "区间震荡"}.get(trend, "")
    p = {"early": "初段", "mid": "中段", "late": "末段"}.get(phase, "")
    if t:
        label += f" · {t}" + (f"（{p}）" if p else "")
    return {
        "position": pos, "trend": trend, "phase": phase,
        "pos120": _num(ctx.get("pos120")), "pos250": _num(ctx.get("pos250")),
        "label": label,
    }


# ───────────────────────── 博弈点 ─────────────────────────
def battle_levels(seq: list[DaySlice], today_hits: list[dict] | None = None) -> dict:
    """关键价位：多空分界线 / 支撑 / 压制 / 失效价。

    数据全部来自**日线与已落库区间**，不做任何拟合：

    - ``pivot``：最近 N 日（收盘×2+高+低）/4 的典型价（floor pivot 的简化）；
    - ``support``：近 N 日最低价；
    - ``resistance``：近 N 日最高价；
    - ``invalidate``：最近一日最低价（多方推演失效线）/
      最近一日最高价（空方推演失效线）。
    """
    kl = [d for d in seq if d.close is not None and d.high is not None and d.low is not None]
    if not kl:
        return {"available": False, "note": "缺少日线，无法给出博弈价位"}
    window = kl[-5:] if len(kl) >= 5 else kl
    highs = [d.high for d in window if d.high is not None]
    lows = [d.low for d in window if d.low is not None]
    last = kl[-1]
    pivot = (last.close * 2 + last.high + last.low) / 4 if last.close else None
    out = {
        "available": True,
        "pivot": round(pivot, 2) if pivot else None,
        "support": round(min(lows), 2) if lows else None,
        "resistance": round(max(highs), 2) if highs else None,
        "invalidate_long": round(last.low, 2) if last.low else None,
        "invalidate_short": round(last.high, 2) if last.high else None,
        "window_days": [d.hday for d in window],
        "basis": "近5日高低 + 最近日典型价（floor pivot）",
        "source": "rules",
    }
    pos = None
    if today_hits:
        for h in today_hits:
            z = _num(h.get("close_pos"))
            if z is not None and h.get("iv_code") == "A3":
                pos = z
                break
    out["intraday_close_pos"] = pos
    return out


# ───────────────────────── 主入口 ─────────────────────────
def infer(hits: list[dict], *, kline: list[dict] | None = None, ctx: dict | None = None,
          days: int = 10) -> dict:
    """多日推演主入口。

    参数：

    - ``hits``：``store.read_stock`` 的结果（跨日、含 ``rule_id`` 与 ``z_pts``）；
    - ``kline``：日线（``[{d,o,h,l,c,v}]``，升序），用于位置与博弈价位；
    - ``ctx``：日线语境（``position/trend/phase/pos120``），来自 scanner。

    返回结构见模块文档。**所有结论带 source 与 falsify**。
    """
    seq = build_sequence(hits, kline, days=days)
    if not seq:
        return {
            "status": "no_data",
            "note": "该标的在所选窗口内没有规则命中记录",
            "sequence": [], "transition": None, "position": position_of(ctx),
            "battle": {"available": False, "note": "无规则记录"},
            "intent": None, "falsify": [],
        }

    trans = analyse_transition(seq)
    pos = position_of(ctx)

    # 最后一天的命中（用于博弈价位与意图归纳）
    last_day = seq[-1].hday
    today_hits = [h for h in hits if str(h.get("hday")) == last_day and h.get("rule_id")]

    battle = battle_levels(seq, today_hits)

    # ── 意图归纳 ──
    intent = _synthesise_intent(seq, trans, pos, battle)
    return {
        "status": "ok",
        "window": [seq[0].hday, seq[-1].hday],
        "n_days": len(seq),
        "sequence": [d.to_dict() for d in seq],
        "transition": trans,
        "position": pos,
        "battle": battle,
        "intent": intent,
        "falsify": intent.get("falsify", []) if intent else [],
        "disclaimer": (
            "这是「规则序列 + 位置」的归纳，不是买卖信号。"
            "规则方向会随时间翻转（手册 8.7），区间级量价效应实测 ρ≈0.01–0.09。"
        ),
    }


def _default_direction(main_group: str, trans: dict) -> str:
    """表格里没有的「位置 × 形态」组合，方向怎么定。

    关键：**不能直接抄多日迁移的方向**。迁移说的是「前几天 → 最近几天」的变化，
    而最近的主导形态可能本身就不含方向（例如「缩量整理」= 观察/等待）。
    直接抄会把「什么都不说明」说成「偏多」——这正是本系统最要避免的过度解读。
    """
    polarity = INTENT_POLARITY.get(GROUP_INTENT.get(main_group, ""), 0)
    if polarity == 0:
        return "neutral"          # 形态本身无方向（观望/等待），迁移方向不能加持给它
    return {"bullish": "bullish", "bearish": "bearish"}.get(
        trans.get("direction") or "", "neutral"
    )


def _synthesise_intent(seq: list[DaySlice], trans: dict, pos: dict, battle: dict) -> dict:
    """把「规则迁移 + 位置」合成为资金意图候选。

    纪律：三件事只要缺一件就不给结论——
    1. 至少 3 天规则记录（``trans`` 可用）；
    2. 位置已知（不为 ``unknown``）；
    3. 最后一天有规则命中。
    """
    missing = []
    if trans.get("status") != "ok":
        missing.append("规则天数不足")
    if pos.get("position") == "unknown":
        missing.append("位置未知")
    if not seq or seq[-1].n_hits == 0:
        missing.append("最近一日无命中")
    if missing:
        return {
            "label": "待定",
            "direction": "unclear",
            "summary": "证据不足，不出意图判断：" + "、".join(missing),
            "evidence": [],
            "falsify": [],
            "source": "rules",
        }

    last = seq[-1]
    main_group = last.groups.most_common(1)[0][0] if last.groups else "其它"
    group_intent = GROUP_INTENT.get(main_group, "无明确方向")
    pos_name = pos["position"]

    # 位置 × 最近意图 → 归纳（derived）
    table = {
        ("low", "放量推进"): ("低位放量推进", "bullish", "低位放量上行，抢筹候选"),
        ("low", "放量承接"): ("低位承接增强", "bullish", "低位放量下跌但长下影收回，承接候选"),
        ("low", "缩量止跌"): ("低位抛压衰竭", "bullish", "低位缩量下跌但收在高位，抛压衰竭候选"),
        ("low", "放量下杀"): ("低位放量出逃", "bearish", "低位放量下跌，主动出货未停"),
        ("low", "放量滞涨"): ("低位对倒嫌疑", "bearish", "低位放量但价格不动，对倒/试盘"),
        ("high", "放量上涨"): ("高位派发嫌疑", "bearish", "高位放量但结构转弱"),
        ("high", "放量推进"): ("高位加速", "neutral", "高位放量上行，加速段风险与收益并存"),
        ("high", "滞涨派发"): ("高位派发", "bearish", "高位放量但价格几乎不动，派发嫌疑"),
        ("high", "冲高回落"): ("高位诱多", "bearish", "高位冲高回落，诱多派发候选"),
        ("high", "缩量上行"): ("高位无量空涨", "bearish", "高位缩量上行，警惕无量空涨"),
        ("mid", "放量推进"): ("中位推进", "bullish", "中位放量上行，需要回踩确认"),
        ("mid", "缩量整理"): ("中位整理", "neutral", "中位缩量整理，方向待选"),
    }
    name, direction, summary = table.get(
        (pos_name, main_group),
        (f"{pos.get('label', '')}·{main_group}", _default_direction(main_group, trans),
         f"位置{pos.get('label', '')}，最近区间主导形态为「{main_group}」"),
    )

    # ── 方向一致性检查 ──
    # 光看「位置 × 最近形态」不够，必须和**多日结构**对齐，否则会把一次反弹
    # 说成抢筹。这里比的是**段极性**而不是迁移之后的标签：
    #
    #   「转折向上」= 前段空、后段多；但单看最近一天，「低位放量推进」只说明
    #   承接在增强，并没有经历「空 → 多」的完整切换（前段本来就是多）。这种情况下
    #   迁移标签的方向不能直接加持到最近的形态上，否则结论会偏两次。
    trans_dir = trans.get("direction") or "neutral"
    cur_polarity = INTENT_POLARITY.get(group_intent, 0)
    if direction in ("bullish", "bearish") and cur_polarity:
        from_p = INTENT_POLARITY.get(trans.get("from_intent") or "", 0)
        to_p = INTENT_POLARITY.get(trans.get("to_intent") or "", 0)
        conflict = False
        if from_p and from_p != cur_polarity:
            # 前段与当前形态反着 → 当前形态是转折后的新方向，可以采纳
            conflict = False
        elif from_p == cur_polarity and to_p != cur_polarity:
            # 前后段都是当前方向，或前段同向后段异向 → 没有经过完整切换
            conflict = True
        elif to_p and to_p != cur_polarity:
            conflict = True
        if conflict:
            direction = "neutral"
            summary += (
                f"；多日结构由「{trans.get('from_intent')}」转为"
                f"「{trans.get('to_intent')}」（{trans.get('label')}），"
                f"当前形态（{group_intent}）并未经历完整的方向切换，暂不给单向"
            )

    evidence = []
    for d in seq[-3:]:
        top = d.groups.most_common(2)
        evidence.append(
            f"{d.hday} 命中 {d.n_hits} 条，主导「{top[0][0] if top else '无'}」"
            + (f"、次「{top[1][0]}」" if len(top) > 1 else "")
            + (f"，最大 z={d.max_z}" if d.max_z is not None else "")
        )

    falsify = []
    if battle.get("available"):
        if direction == "bullish" and battle.get("invalidate_long"):
            falsify.append(f"收盘跌破 {battle['invalidate_long']}（最近日最低）")
        if direction == "bearish" and battle.get("invalidate_short"):
            falsify.append(f"收盘站上 {battle['invalidate_short']}（最近日最高）")
        if battle.get("support") and direction == "bullish":
            falsify.append(f"放量跌破近5日支撑 {battle['support']}")
        if battle.get("resistance") and direction in ("bullish", "neutral"):
            falsify.append(f"放量突破近5日压制 {battle['resistance']} 后无法站稳")
    falsify.append(f"连续 2 日不再出现「{main_group}」类命中")

    return {
        "label": name,
        "direction": direction,       # bullish | bearish | neutral —— **没有 buy/sell**
        "summary": summary,
        "dominant_group": main_group,
        "group_intent": group_intent,
        "evidence": evidence,
        "falsify": falsify,
        "source": "derived",
    }


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


__all__ = [
    "build_sequence", "analyse_transition", "position_of", "battle_levels",
    "infer", "RULE_GROUP", "GROUP_INTENT",
]