"""盘中实时验证：把判断卡的证伪/确认点变成**可计算表达式**，按脉冲求值（D7-27）。

背景（用户问题 1）：
原实现里每张卡的 ``falsify`` / ``confirm`` 只是**静态文本**（「待采集」「次日看三点」），
``build_verification`` 永远返回 ``next_trading_day``——判断只能等第二天开盘才知道对错，
一次验证闭环要等 ~18 小时。盘中明明有全部数据，却不用来验证。

本模块的设计：
1. **每个证伪/确认点都带一个 ``check`` 表达式**（JSON 可序列化的算子树），
   由 ``evaluate_check(expr, snap)`` 在当前快照上真实求值 —— 不是文本，不是 LLM；
2. **盘中按脉冲频率求值**（``VerificationEngine.run``），命中即写徽章；
3. 徽章只允许 FALSIFIED / CONFIRMED 两态（其余保持 SUSPENDED），
   状态变更是**规则判定**，LLM 不参与（plan §0 硬边界 4）；
4. 每次求值都留 ``timeline``（时间戳 + 实际值 + 判定），
   供 UI 展示「原结论 → 证伪依据 → 修正后结论」。

算子树格式（全部是纯数据，可存库、可回放、可单测）::

    {"op": "lt"|"lte"|"gt"|"gte"|"abs_gte"|"range", "path": "breadth.limit_up", "value": 40}
    {"op": "all"|"any", "items": [expr, ...]}
    {"op": "diff_gte", "a": "indexes.000852.chg", "b": "indexes.000016.chg", "value": 1.0}

``path`` 用点号取值，支持 ``a.b.c`` 与 ``a[0].b``；取不到值 → 判定为 ``unknown``
（不命中、不误判），这是「宁可不说，也不说错」的守则。
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# 徽章状态
SUSPENDED = "SUSPENDED"
CONFIRMED = "CONFIRMED"
FALSIFIED = "FALSIFIED"

#: D15-14：`_save` 此前用**固定** `.tmp` 名 + 无锁，Windows 下多个线程
#: （bootstrap 请求线程 / pulse 线程）同时回写 → `PermissionError [WinError 32]`。
#: 线上 /pulse 的 faults 在 10:00 / 10:37 / 10:43 各记了一次。
#: 用进程内锁串行化 + 唯一临时名（pid+线程+时间）。
_SAVE_LOCK = threading.RLock()

_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+|[\w\-]+)\]")

# ---------------------------------------------------------------- 到期时点（P0-2）
#
# 病灶：卡片上的证伪/确认条件大多写着「次日竞价」「10:30」「全天成交」，但求值
# 是**每个脉冲都跑**。于是「全天成交跌破 X」在 09:57 时因为只跑了一小段成交
# 而必然成立，卡片当场被采信/证伪——2026-12-10 09:57 就是这样给 11-27 的四张
# 卡结的案。这不是判断错，是**时间上根本不成立**。
#
# 现在给每条条件算一个「到期时点」，未到期一律 ``unknown``：
#   - ``09:45`` / ``10:30`` 这类具体时刻 → 该时刻之后才判；
#   - 「竞价」「开盘 30 分钟」→ 09:45（开盘动作的后果要到半小时后才看得清）；
#   - 「全天」「收盘」→ 15:05（收盘集合竞价已结束）；
#   - 没有时间词 → 不设门（原来怎么算还怎么算）。

_SLOT_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_DATE_RE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")

SLOT_AUCTION = "auction"   # 竞价端：当作 09:45
SLOT_EOD = "eod"           # 收盘端：15:05
_TIME_AUCTION = "09:45"
_TIME_EOD = "15:05"

_AUCTION_HINTS = ("竞价", "开盘 30 分钟", "开盘30分钟")
# 「全天」「收盘」优先于正文里的时刻：「全天成交跌破」说的是收盘后的总额，
# 正文里若还写着「10:30 同比」，那是另一条的写法，不能让它把到期时点提前。
_EOD_HINTS = ("全天", "收盘")


def _hypothesis_key(card: dict) -> str:
    """同一 card_id 下真正稳定的“判断分支”，用于隔离 and 继承验证状态。

    旧实现只按 card_id 存状态：09:25 的“主线转弱”被确认后，15:06 同一 ID
    变成“主线方向不明”仍带着 CONFIRMED。这里只允许同一分支、同一方向
    继承状态；概念名/阈值/行情数字变化不会把一张卡变成另一张卡。
    """
    seq = int(card.get("seq") or 0)
    title = str(card.get("title") or "")
    stance = str(card.get("stance") or "")
    if seq == 1:
        branch = "bull" if "抱团" in title else "bear" if "转弱" in title else "neutral"
    elif seq == 2:
        branch = ("overheat" if ("高潮" in title or "过热" in title)
                  else "ebb" if "退潮" in title else "neutral")
    elif seq == 3:
        branch = ("expand" if ("放量" in title or "扩张" in title)
                  else "contract" if ("收缩" in title or "缩量" in title) else "flat")
    elif seq == 4:
        branch = ("small" if "小盘/科技弹性" in title
                  else "large" if "权重抗跌" in title else "balance")
    elif seq == 5:
        branch = "rotation" if "轮动" in title else "differentiation"
    else:
        branch = stance or "unknown"
    return f"{seq}:{branch}"


def due_slot(text: str) -> str:
    """从条件文案里读出**到期时点**：``"10:30"`` / ``"09:45"`` / ``"15:05"`` / ``""``。

    ``""`` 表示「不设时间门」（纯结构性条件，如「炸板率 >25% 且跌停家数增加」）。
    只认**文案**，不认表达式——条件文案是给人看的合同，表达式是给机器算的实现，
    到期判断必须跟人读到的那句话一致。
    """
    s = str(text or "")
    if any(h in s for h in _EOD_HINTS):
        return _TIME_EOD
    m = _SLOT_RE.search(s)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        # 只在合法交易时段内采信：文案里的「1.0x」「±1pct」不是时刻，
        # 冒号前限 1~2 位的正则已经挡住大部分，这里再卡一次时段。
        if 9 <= hh <= 15 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    if any(h in s for h in _AUCTION_HINTS):
        return _TIME_AUCTION
    return ""


def condition_date(text: str) -> str:
    """条件里点名的日期（``YYYY-MM-DD``）；没写日期返回 ``""``。"""
    m = _DATE_RE.search(str(text or ""))
    if not m:
        return ""
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def is_due(text: str, now: datetime | None = None) -> tuple[bool, str]:
    """条件是否**已到期**（可以求值）。返回 ``(due, 说明)``。

    日期对不上（条件写的是别的交易日）也算未到期：那说明这条 check 不属于
    今天这批快照，用今天的盘面去验证只会得到错误的命中。
    """
    now = now or datetime.now()
    slot = due_slot(text)
    day = condition_date(text)
    if day and day != now.strftime("%Y-%m-%d"):
        return False, f"条件日期 {day} 与当前 {now.strftime('%Y-%m-%d')} 不符"
    if not slot:
        return True, ""
    cur = now.strftime("%H:%M")
    if cur < slot:
        return False, f"时点未到期（条件 {slot} 才成立，现在 {cur}）"
    return True, ""


def _is_index(tok: str) -> bool:
    """``[0]`` / ``[12]`` 视为下标；``[000688]`` / ``[300308]`` 视为代码。

    判别规则（两条都要满足"不是代码"才当下标）：
    - 纯数字；
    - **不以 0 开头的多位数字**，或就是单个 ``0``。
    关键：A 股代码大量以 0 开头（000001 / 000688 / 002281），
    ``"000688".isdigit()`` 是 True，若只看 isdigit 会被当成第 688 个元素；
    但下标 ``0`` 本身又是纯 0，必须单独放行，否则 ``strong[0]`` 取不到值。
    """
    if not tok.isdigit():
        return False
    if tok == "0":
        return True
    return not tok.startswith("0")


def get_path(snap: Any, path: str) -> Any:
    """按 ``a.b[0].c`` / ``indexes[000688].chg`` 取值；任一段缺失返回 ``None``。

    ``[x]`` 有两种语义（自动判别，无需调用方声明）：
    - ``[0]`` 数字 → 数组下标；
    - ``[000688]`` 非数字 → 在数组里按 ``code`` 字段查找（行情数据里指数/股票
      列表都是数组，用代码定位比用下标稳得多，不会因为顺序变化而取错）。
    """
    cur = snap
    for name, idx in _PATH_TOKEN.findall(path or ""):
        if idx:
            if not isinstance(cur, (list, tuple)):
                return None
            if _is_index(idx):
                i = int(idx)
                if i >= len(cur):
                    return None
                cur = cur[i]
            else:
                found = None
                for item in cur:
                    if isinstance(item, dict) and str(item.get("code")) == idx:
                        found = item
                        break
                if found is None:
                    return None
                cur = found
        else:
            if not isinstance(cur, dict) or name not in cur:
                return None
            cur = cur[name]
    return cur


def _num(v: Any) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def evaluate_check(expr: dict, snap: dict, *, now=None, text: str = "") -> dict:
    """在快照上求值一个 check 表达式。

    :param now: 求值时刻（``datetime`` 或 ISO 字符串）；给出 ``text`` 时会先判
        「条件是否到期」——未到期返回 ``unknown``，**不参与**采信/证伪判定。
    :param text: 条件的人类可读文案（到期时点从它里面读，见 :func:`due_slot`）。
    :return: ``{"result": "hit"|"miss"|"unknown", "actual": ..., "detail": str}``
    """
    if not isinstance(expr, dict):
        return {"result": "unknown", "actual": None, "detail": "表达式非法"}

    if text:
        when = now
        if isinstance(when, str):
            try:
                when = datetime.fromisoformat(when)
            except ValueError:
                when = None
        due, why = is_due(text, when)
        if not due:
            return {"result": "unknown", "actual": None, "detail": why}

    op = str(expr.get("op") or "")

    if op in ("all", "any"):
        # 历史生成器用 ``subs``，新表达式/测试用 ``items``；两种键都要认。
        # 之前只读 items，导致 J3 的 any/持平、J4 的价差等组合条件静默变成
        # 空集合（any→miss，all→hit），这是“规则看起来有、实际没执行”的典型。
        items = expr.get("items") or expr.get("subs") or []
        # 子条件的到期判断只由顶层文案负责：到期时点写在外层文本里，
        # 把 text 继续往下传会让每条子条件都按同一句话再判一次。
        subs = [evaluate_check(e, snap) for e in items]
        if op == "all":
            # 已知 false 足以判 false；否则只要有一个 unknown 就 unknown。
            if any(s["result"] == "miss" for s in subs):
                return {"result": "miss", "actual": None,
                        "detail": "；".join(s["detail"] for s in subs)}
            if any(s["result"] == "unknown" for s in subs):
                return {"result": "unknown", "actual": None,
                        "detail": "部分条件数据缺失：" + "；".join(
                            s["detail"] for s in subs if s["result"] == "unknown")}
            hit = all(s["result"] == "hit" for s in subs)
        else:
            # 已知 true 足以判 true；否则只要有一个 unknown 就 unknown。
            if any(s["result"] == "hit" for s in subs):
                hit = True
            elif any(s["result"] == "unknown" for s in subs):
                return {"result": "unknown", "actual": None,
                        "detail": "部分条件数据缺失：" + "；".join(
                            s["detail"] for s in subs if s["result"] == "unknown")}
            else:
                hit = False
        return {"result": "hit" if hit else "miss", "actual": None,
                "detail": "；".join(s["detail"] for s in subs)}

    # 双路径比较（如 中证1000 − 上证50 价差）
    if op in ("diff_gte", "abs_diff_lt"):
        a = _num(get_path(snap, str(expr.get("a") or "")))
        b = _num(get_path(snap, str(expr.get("b") or "")))
        thr = _num(expr.get("value"))
        if a is None or b is None or thr is None:
            return {"result": "unknown", "actual": None, "detail": "价差数据缺失"}
        d = round(a - b, 2)
        if op == "diff_gte":
            hit = d >= thr
            return {"result": "hit" if hit else "miss", "actual": d,
                    "detail": f"{expr.get('a')} − {expr.get('b')} = {d:+.2f}（阈值 ≥{thr:g}）"}
        # abs_diff_lt：|a − b| < thr（价差**收敛**判定）
        hit = abs(d) < thr
        return {"result": "hit" if hit else "miss", "actual": d,
                "detail": f"|{expr.get('a')} − {expr.get('b')}| = {abs(d):.2f}（阈值 <{thr:g}）"}

    path = str(expr.get("path") or "")
    raw = get_path(snap, path)
    v = _num(raw)
    if v is None:
        return {"result": "unknown", "actual": raw,
                "detail": f"{path} 无数据"}

    # range 用 min/max，不走通用的 value 字段
    if op == "range":
        lo_n, hi_n = _num(expr.get("min")), _num(expr.get("max"))
        if lo_n is None or hi_n is None:
            return {"result": "unknown", "actual": v, "detail": "区间阈值缺失"}
        hit = lo_n <= v <= hi_n
        return {"result": "hit" if hit else "miss", "actual": v,
                "detail": f"{path} = {v:g}，判定区间 [{lo_n:g}, {hi_n:g}]"}

    thr = _num(expr.get("value"))
    if thr is None:
        return {"result": "unknown", "actual": v, "detail": "阈值缺失"}

    if op == "lt":
        hit = v < thr
    elif op == "lte":
        hit = v <= thr
    elif op == "gt":
        hit = v > thr
    elif op == "gte":
        hit = v >= thr
    elif op == "abs_gte":
        hit = abs(v) >= thr
    else:
        return {"result": "unknown", "actual": v, "detail": f"未知算子 {op}"}

    return {"result": "hit" if hit else "miss", "actual": v,
            "detail": f"{path} = {v:g}，判定 {op} {thr:g}"}


def verdict_of(points: list[dict]) -> str:
    """由一组已求值的点推导徽章状态。

    规则（保守优先，避免"任意一条命中就翻案"）：
    - **证伪**：证伪点命中数 ≥ 该卡证伪点总数的 **多数**（过半），或只有 1 条
      证伪点时命中 1 条。单条边缘条件命中不足以推翻结论——实测曾出现
      「强势板块主力净流出」单点命中就判证伪，而该板块涨停仍有 20 家净差。
    - **确认**：全部确认点命中（且无 unknown）。
    - 其余 → SUSPENDED（继续挂起观察）。
    """
    fals = [p for p in points if p.get("kind") == "falsify"]
    fals_hit = [p for p in fals if p.get("result") == "hit"]
    if fals and (len(fals_hit) > len(fals) / 2):
        return FALSIFIED

    confirm = [p for p in points if p.get("kind") == "confirm"]
    if confirm and all(p.get("result") == "hit" for p in confirm):
        return CONFIRMED
    return SUSPENDED


class VerificationEngine:
    """盘中验证引擎：对判断卡逐条求值，维护徽章状态与时间线。

    进程级单例；**不写业务库、不调 LLM**，只做规则判定。
    状态变更通过回调交给上层（api）决定如何广播。

    ## 状态持久化（D15-09，2026-12-15 补）

    以前 ``_state`` 是**纯内存**的，这跟「基线规则」撞在一起产生了一个静默缺陷：

    - 基线规则要求「某张卡第一次求值只建基线（SUSPENDED），第二次起才判定」；
    - 进程一重启 ``_state`` 就空了 → 所有卡又都是"第一次求值" → 又写 SUSPENDED；
    - 日终快照恰好抓到这一态，``judgement_history`` 里就多一条 SUSPENDED。

    结果是 **51 条结案里 44 条是 SUSPENDED，真正有结论的只有 7 条**，
    校准样本因此永远到不了门槛 30。实测证据：2026-12-07 同一张卡在
    14:46:52 是 CONFIRMED、14:47:42 回到 SUSPENDED、14:48:13 又是 CONFIRMED
    —— 那不是判定在抖，是**状态没活过重启**。

    所以现在把 ``_state`` 落盘（默认 ``data/memory/verify_state.json``，
    可用 ``KAGENT_VERIFY_STATE`` 覆盖），构造时自动恢复。
    **"卡是不是首次求值"从此跨重启成立**，基线规则才真正生效。
    """

    #: 最多保留多少个卡的状态（防止无限增长；卡 id 带日期，旧卡自然会过期）
    MAX_STATES = 500

    def __init__(self, state_path: Path | str | None = None) -> None:
        # card_id -> {"status", "since", "timeline": [...], "points": [...]}
        self._state: dict[str, dict] = {}
        self._path: Path | None = None
        self._load_error: str = ""
        if state_path is not None:
            # 显式指定优先（测试用 tmp 路径）
            self._path = Path(state_path)
            self._explicit = True
        else:
            # 环境变量 → data_root()/memory/verify_state.json
            try:
                from kagent.paths import data_root

                # ⚠️ 这里**不固化**环境变量：``api.py`` 在模块导入时就构造了
                # 引擎（早于 tests/conftest.py 设 ``KAGENT_VERIFY_STATE``），
                # 若此时把路径定死，测试仍会写进生产 ``data/memory/``。
                # 实测踩到：门禁报 ``data\memory\verify_state.json`` 被测试改写。
                # 现在只在**写入时**解析；这里仅记录"没显式指定"。
                self._explicit = False
                env = os.environ.get("KAGENT_VERIFY_STATE")
                self._path = (Path(env) if env
                              else (data_root() / "memory" / "verify_state.json"))
            except Exception:  # noqa: BLE001 - 路径解析失败就不持久化，不影响判定
                self._path = None
        self._restore()

    def _resolve_path(self) -> Path | None:
        """每次读写前重新解析路径（让 env 覆盖能穿透"模块导入时构造"的实例）。"""
        if getattr(self, "_explicit", False):
            return self._path
        try:
            from kagent.paths import data_root

            env = os.environ.get("KAGENT_VERIFY_STATE")
            if env:
                return Path(env)
            return data_root() / "memory" / "verify_state.json"
        except Exception:  # noqa: BLE001
            return self._path

    # ---------------------------------------------------------- 持久化

    def _restore(self) -> None:
        """从磁盘恢复状态。读失败**不抛**：验证层失败绝不影响判断卡。"""
        path = self._resolve_path()
        if path is None or not path.exists():
            return
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._load_error = f"{type(exc).__name__}: {exc}"
            from kagent.runtime import faults

            faults.record("live.verify.restore", exc, kind="degraded")
            return
        states = doc.get("states") if isinstance(doc, dict) else None
        if not isinstance(states, dict):
            return
        for cid, st in states.items():
            if isinstance(st, dict) and "status" in st:
                self._state[str(cid)] = st

    def _save(self) -> None:
        """整份回写。失败只记账，不影响判定。

        D15-14：锁 + 唯一临时名 + 短重试。此前固定 `.tmp` 名、无锁，Windows 上
        两个线程同时回写会互相踩到 `PermissionError [WinError 32]`（线上实测 3 次）。
        """
        path = self._resolve_path()
        if path is None:
            return
        with _SAVE_LOCK:
            last_exc: OSError | None = None
            for attempt in range(3):
                tmp = path.with_name(
                    f"{path.name}.{os.getpid()}.{threading.get_ident()}.{attempt}.tmp")
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    # dict(...) 快照：避免另一线程在 run() 里改 _state 时
                    # json.dumps 遍历到一半抛 "dictionary changed size"
                    tmp.write_text(json.dumps({"states": dict(self._state)}, ensure_ascii=False),
                                   encoding="utf-8")
                    os.replace(tmp, path)    # 原子替换：避免半截文件
                    return
                except OSError as exc:
                    last_exc = exc
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    if attempt < 2:
                        time.sleep(0.05 * (attempt + 1))
            if last_exc is not None:
                from kagent.runtime import faults

                faults.record("live.verify.save", last_exc, kind="degraded")

    def _trim(self) -> None:
        """超过上限时按 ``since`` 丢最旧的（卡 id 带日期，等价于丢最老的一天）。"""
        if len(self._state) <= self.MAX_STATES:
            return
        ordered = sorted(self._state.items(), key=lambda kv: str(kv[1].get("since") or ""))
        for cid, _ in ordered[: len(self._state) - self.MAX_STATES]:
            self._state.pop(cid, None)

    def state_of(self, card_id: str) -> dict | None:
        return self._state.get(card_id)

    def all_states(self) -> dict[str, dict]:
        return dict(self._state)

    def reset(self) -> None:
        self._state.clear()
        self._save()

    def run(self, snap: dict, cards: list[dict], now: datetime | str | None = None) -> dict:
        """对全部卡求值一次；返回 ``{card_id: 状态变化详情}``（只含**有变化**的）。

        幂等：同一份快照重复求值不会重复产生变更事件。

        **基线规则（重要）**：某张卡第一次被求值时只建立基线，状态一律保持
        SUSPENDED，不立即下判定。因为卡片可能是盘中 09:31 生成的，而第一次
        求值可能晚到 10:52——此时数据早已满足条件，若当场判死，就等于
        「刚提出就被推翻」，看不到"变化"的过程，也失去了验证的意义。
        从第二次求值起，才根据**前后变化**给结论。

        **到期规则（P0-2）**：每条条件按它自己文案里的时点判定是否到期
        （见 :func:`is_due`），未到期一律 ``unknown``——「全天成交」在 09:57
        不参与采信/证伪，否则卡片会在早上就被一句话结案。
        """
        changed: dict[str, dict] = {}
        when = now
        if isinstance(when, str):
            try:
                when = datetime.fromisoformat(when)
            except ValueError:
                when = None
        when = when or datetime.now()
        now = when.isoformat(timespec="seconds")
        for card in cards:
            cid = card.get("id")
            checks = card.get("checks") or []
            if not cid or not checks:
                continue

            prev = self._state.get(cid)
            key = _hypothesis_key(card)
            same_hypothesis = bool(prev and prev.get("hypothesis_key") == key)
            # 同一分支沿用**当时冻结的表达式**：阈值不能随后续行情重写。
            eval_checks = (prev.get("checks") if same_hypothesis and prev.get("checks")
                           else checks)
            if not isinstance(eval_checks, list):
                eval_checks = checks
            points: list[dict] = []
            for chk in eval_checks:
                res = evaluate_check(chk.get("expr") or {}, snap,
                                     now=when, text=str(chk.get("text") or ""))
                points.append({
                    "key": chk.get("key"),
                    "kind": chk.get("kind"),          # falsify | confirm
                    "text": chk.get("text"),
                    "result": res["result"],
                    "actual": res["actual"],
                    "detail": res["detail"],
                    "at": now,
                })

            if not same_hypothesis:
                # 第一次求值，或同一 card_id 的分支/方向变了：重新建基线。
                # 之前的状态绝不能借给新结论——这是“同 ID 复用”最危险的污染。
                old = prev or {}
                self._state[cid] = {
                    "status": SUSPENDED,
                    "since": now,
                    "points": points,
                    "timeline": [{"at": now, "status": SUSPENDED,
                                  "sig": repr([(p["key"], p["result"]) for p in points]),
                                  "hits": [p for p in points if p["result"] == "hit"],
                                  "note": ("分支/方向变化，重建基线（不判定）"
                                           if prev is not None else
                                           "基线（首次求值，不判定）")}],
                    "baseline_at": now,
                    "hypothesis_key": key,
                    "checks": copy.deepcopy(eval_checks),
                    "basis_title": str(card.get("title") or ""),
                    "basis_claim": str(card.get("claim") or ""),
                    "basis_stance": str(card.get("stance") or ""),
                    "basis_confidence": float(card.get("confidence") or 0.0),
                    "revision": int(old.get("revision") or 0) + 1,
                }
                continue

            new_status = verdict_of(points)
            prev_status = prev["status"]

            timeline = list(prev["timeline"])
            # 只在「结果发生变化」时追加时间线，避免刷屏
            last_sig = timeline[-1]["sig"] if timeline else None
            sig = repr([(p["key"], p["result"]) for p in points])
            if sig != last_sig:
                timeline.append({"at": now, "status": new_status,
                                 "sig": sig,
                                 "hits": [p for p in points if p["result"] == "hit"]})
                timeline = timeline[-40:]

            self._state[cid] = {
                "status": new_status,
                "since": (prev["since"] if prev_status == new_status else now),
                "points": points,
                "timeline": timeline,
                "baseline_at": prev.get("baseline_at"),
                "hypothesis_key": key,
                "checks": copy.deepcopy(eval_checks),
                "basis_title": prev.get("basis_title") or str(card.get("title") or ""),
                "basis_claim": prev.get("basis_claim") or str(card.get("claim") or ""),
                "basis_stance": prev.get("basis_stance") or str(card.get("stance") or ""),
                "basis_confidence": float(prev.get("basis_confidence") or
                                          card.get("confidence") or 0.0),
                "revision": int(prev.get("revision") or 1),
            }

            if new_status != prev_status:
                changed[cid] = {
                    "card_id": cid,
                    "from": prev_status,
                    "to": new_status,
                    "at": now,
                    "hits": [p for p in points if p["result"] == "hit"],
                }
                # **证实后又证伪**：曾经 CONFIRMED、现在 FALSIFIED。
                # 这是最有价值的一类样本，必须当场记录并判定成因
                # （市场变了 vs 盘中诱骗），而不是等事后再想。
                if prev_status == CONFIRMED and new_status == FALSIFIED:
                    try:
                        from kagent.live import judgement_flips as flips

                        flips.record_flip(
                            cid, as_of=now[:10],
                            title=str(card.get("title") or ""),
                            confirmed_at=str(prev.get("since") or ""),
                            confirmed_by=[p.get("label", p.get("key", ""))
                                          for p in (prev.get("points") or [])
                                          if p.get("result") == "hit"],
                            falsified_at=now,
                            falsified_by=[p.get("label", p.get("key", ""))
                                          for p in points if p.get("result") == "hit"],
                            env_change=card.get("_env_change"),
                        )
                    except Exception as _exc:  # noqa: BLE001 - 记录失败不影响验证
                        from kagent.runtime import faults

                        faults.record("live.verify.flip", _exc, kind="degraded")
        # 落盘：把「这张卡已经求过值」这件事带过重启（D15-09）
        self._trim()
        self._save()
        return changed

    def apply(self, cards: list[dict]) -> list[dict]:
        """把验证结果写回卡片（徽章 + 逐条结果 + 时间线）。"""
        out = []
        for card in cards:
            st = self._state.get(card.get("id"))
            if not st:
                out.append(card)
                continue
            card = dict(card)
            card["status"] = st["status"]
            card["status_since"] = st["since"]
            card["verify_points"] = st["points"]
            card["verify_timeline"] = st["timeline"]
            # 让 UI 明确“这次验证针对的是哪一句原始判断”，而不是当前文案。
            card["verification_basis"] = {
                "hypothesis_key": st.get("hypothesis_key", ""),
                "title": st.get("basis_title", ""),
                "claim": st.get("basis_claim", ""),
                "stance": st.get("basis_stance", ""),
                "confidence": st.get("basis_confidence"),
            }
            if st["status"] in (FALSIFIED, CONFIRMED):
                card["status_label"] = ("❌ 已证伪" if st["status"] == FALSIFIED
                                        else "✅ 已采信")
            out.append(card)
        return out


def build_correction(original: dict, points: list[dict], revised: dict | None,
                     at: str) -> dict:
    """问题1 续：证伪后生成「原 → 因 → 新」三段对比（D7-28）。

    :param original: 被证伪的原卡
    :param points: 已求值的验证点（用于提取证伪依据）
    :param revised: 用**当前数据**重算出的新卡（可为 None，此时只给方向）
    :param at: 证伪发生时刻
    """
    hits = [p for p in points if p.get("kind") == "falsify" and p.get("result") == "hit"]
    return {
        "card_id": original.get("id"),
        "at": at,
        # 原结论
        "before": {
            "title": original.get("title"),
            "claim": original.get("claim"),
            "stance": original.get("stance"),
            "confidence": original.get("confidence"),
        },
        # 证伪依据（每条都带实际值）
        "why_falsified": [
            {"text": h.get("text"), "actual": h.get("actual"), "detail": h.get("detail")}
            for h in hits
        ],
        # 重算后的新结论
        "after": ({
            "title": revised.get("title"),
            "claim": revised.get("claim"),
            "stance": revised.get("stance"),
            "confidence": revised.get("confidence"),
            "delta": round(float(revised.get("confidence") or 0)
                           - float(original.get("confidence") or 0), 3),
        } if revised else None),
        "summary": (
            f"「{original.get('title')}」被盘中证伪（{len(hits)} 条依据），"
            + (f"按最新数据修正为「{revised.get('title')}」"
               if revised else "等待下一次重算")
        ),
    }
