"""INTRADAY 自循环节点（迁移第 1 档第 3 步 · 试水）。

## 为什么单独一个模块

这是「把在线判定接进 LangGraph」的最小可验证单元。它**不替换**现有的 pulse
后台线程，而是把同一次脉冲要做的事表达成**图的一个节点**，用来在动状态键、
动调度之前，先回答一个问题：

> 图能不能承接每 30 秒一次的重入，而不丢掉跨脉冲的连续性？

## 三个必须处理的点（也就是「接进图」真正难的地方）

**① 跨脉冲状态必须可序列化。**
``evaluate()`` 依赖 ``EntryTracker``（连续 N 次站稳才确认建仓）。它的
``_streak`` / ``_invalid`` 是**普通 dict**，随图状态进出都必须能被 checkpoint
序列化。这里用 ``EntryTracker.snapshot()`` / ``bump()`` 一组已有接口做
「进出图」的编解码，不新增格式——同一个对象两种驱动方式共用一套表示。

**② 节点必须幂等可重入。**
一次脉冲 = 一次节点执行。节点只读图状态里的快照，写回**新的**告警列表
（``Annotated[list, operator.add]`` 追加上去），不就地改任何东西。

**②' 追加之前必须去重。**
``intraday_alerts`` / ``discussion`` 都是 ``operator.add`` 累加键，**无界**。
而 ``monitor.evaluate`` 每轮都会把「仍然成立」的告警重新产出一遍。若不去重，
一条「指数破位」会在 480 轮里被追加 480 次——既把状态撑爆，也让「今天出过几条
告警」这个数彻底失真。这里复用 pulse 的 ``AlertHub`` 同一套 ``DEDUP_WINDOWS``
口径（:func:`kagent.live.monitor.AlertHub.push`），不在图里另立一套时间窗。

另外：图里的 ``market_snapshot`` 在整段循环期间是**常量**（LangGraph 不会自己
刷新），所以同一份快照重复评估必然产出同一批告警。节点按
``(as_of, ticks)`` 之外再记一个「快照指纹」，快照没变且有数据时不重复评估，
避免把「一轮什么都没发生」写成长串重复记录。

**③ 自循环要有硬上限。**
``INTRADAY → INTRADAY`` 在 30 秒脉冲下，LangGraph 的 ``recursion_limit=50``
只够撑 25 分钟。所以这里**不用图的递归上限**当熔断，而是自己数
``intraday_ticks``，到 ``max_ticks`` 就转去下一个阶段——上限可配、可观测。

## 与 pulse 的关系

两者调用的是**同一个** ``monitor.evaluate``，输入是同一份快照。区别只在于
「谁持有跨脉冲状态」：pulse 用一个进程级单例 ``_entry_tracker``，
图把它放进状态里。这正是迁移要验证的等价性。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from typing import Callable

# 一次交易日最多重入多少次。240 = 2 小时 × 120 次/小时（30s 脉冲），
# 覆盖 A 股一天 4 小时交易时间的一半还能再富余，主要作用是防「状态机打转」。
DEFAULT_MAX_TICKS = 480


def _snapshot_fingerprint(snap: dict) -> str:
    """快照指纹：用于判断「这一轮拿到的还是不是上一轮那份数据」。

    ## 不能只挑几个顶层键

    第一版只挑了 ``limit_up`` / ``limit_down`` / ``fail_limit`` 这些**顶层**键，
    而真实快照里它们全在 ``breadth`` 子字典里——于是无论是 52% 上涨还是
    20% 暴跌，指纹都一样，盘中永远不重新评估。这是「看起来加了保护、
    实际把整个循环短路成只算第一轮」的典型写法。

    现在对整份快照做规范化哈希，只剔除纯时间戳类字段（``collected_at`` /
    ``updated_at`` 等），避免它们让指纹无意义地每轮都变。
    """
    _VOLATILE = {"collected_at", "updated_at", "fetched_at", "ts", "generated_at"}

    def _strip(obj):
        if isinstance(obj, dict):
            return {k: _strip(v) for k, v in obj.items() if k not in _VOLATILE}
        if isinstance(obj, list):
            return [_strip(x) for x in obj]
        return obj

    raw = json.dumps(_strip(snap), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def dedup_alerts(alerts: list[dict], seen: dict[str, float] | None,
                 now: float | None = None) -> tuple[list[dict], dict[str, float]]:
    """按 pulse 的 ``DEDUP_WINDOWS`` 口径过滤重复告警。

    与 :meth:`kagent.live.monitor.AlertHub.push` **同一套规则**（同样的 key 口径、
    同样的按类型动态窗口），只是把「已见过的时间戳」放在图状态里而不是放进
    进程级单例——图要能在 checkpoint 之后接着跑。

    :param seen: 上一轮的 ``{dedup_key: 首次出现秒数}``
    :returns: ``(本轮真正新增的告警, 更新后的 seen)``
    """
    import time

    from kagent.live.monitor import DEDUP_DEFAULT_S, DEDUP_WINDOWS

    now = time.time() if now is None else now
    seen = dict(seen or {})
    fresh: list[dict] = []
    for a in alerts:
        key = str(a.get("dedup_key") or f"{a.get('kind')}:{a.get('code') or 'MKT'}")
        window = DEDUP_WINDOWS.get(str(a.get("kind") or ""), DEDUP_DEFAULT_S)
        if now - float(seen.get(key) or 0.0) < window:
            continue
        seen[key] = now
        fresh.append(a)
    return fresh, seen


def _tracker_from_state(state: dict) -> Any:
    """从图状态里还原 ``EntryTracker``（缺失时新建一个空的）。"""
    from kagent.live.entry_gate import EntryTracker

    tracker = EntryTracker()
    saved = state.get("entry_tracker")
    if isinstance(saved, dict) and saved:
        tracker.bump(saved)       # 复用生产用的整体写回接口
    return tracker


def run_intraday_tick(
    *,
    snap: dict,
    cards: list[dict] | None = None,
    holdings: list[dict] | None = None,
    plans: list[dict] | None = None,
    prev_limit_up_n: int | None = None,
    fills: list[dict] | None = None,
    as_of: str | None = None,
    entry_tracker_state: dict | None = None,
) -> dict:
    """执行一次盘中评估，返回可写回图状态的增量。

    纯函数式：入参 → 出参，不碰任何模块级单例。返回值只含**本轮的增量**
    （新告警、作废的标的、新的 tracker 快照），由调用方决定如何合并。

    :returns: ``{"alerts": [...], "entry_tracker": {...}, "invalidated": [...]}``
    """
    from kagent.live import monitor

    tracker = _tracker_from_state({"entry_tracker": entry_tracker_state})
    as_of = as_of or snap.get("as_of") or ""
    tracker.roll(as_of)

    alerts = monitor.evaluate(
        snap,
        cards or [],
        holdings or [],
        lambda code, chip_window=None: {},     # 本节点不取个股明细（与 pulse 同步）
        plans=plans or [],
        fills=fills or [],
        as_of=as_of,
        prev_limit_up_n=prev_limit_up_n,
        entry_tracker=tracker,
    )

    # 与 `_run_monitor` 同序同规则：发出「停止建仓 / 追高拦截」→ 当日作废。
    invalidated: list[str] = []
    for a in alerts:
        if a.get("kind") in ("PLAN_STOP", "PLAN_CHASE_OFF") and a.get("code"):
            tracker.invalidate(str(a["code"]), a.get("title") or a["kind"])
            invalidated.append(str(a["code"]))

    return {
        "alerts": alerts,
        "entry_tracker": tracker.snapshot(),
        "invalidated": invalidated,
    }


def node_intraday_tick(state: dict, *, max_ticks: int = DEFAULT_MAX_TICKS) -> dict:
    """LangGraph 节点包装：读状态里的快照 → 评估 → 写回增量。

    状态键约定（全部是可序列化值）：

    - 输入：``market_snapshot`` / ``holdings`` / ``intraday_cards`` /
      ``entry_tracker`` / ``intraday_ticks``
    - 输出：``intraday_alerts``（追加，已去重）/ ``intraday_seen``（覆盖）/
      ``intraday_snap_fp``（覆盖）/
      ``entry_tracker``（覆盖）/ ``intraday_ticks``（+1）/ ``phase``

    到达 ``max_ticks`` 时把 ``phase`` 推进到 ``T_WINDOW``，让状态机自然出圈——
    **不要靠 LangGraph 的 recursion_limit 兜底**，那会以异常形式中断整条闭环，
    而不是「平滑进入下一阶段」。
    """
    ticks = int(state.get("intraday_ticks") or 0)
    if ticks >= max_ticks:
        return {"phase": "T_WINDOW", "intraday_ticks": ticks}

    snap = state.get("market_snapshot") or {}
    if not snap:
        # 没有快照不是错误，是「本脉冲没数据」——如实返回，不编造告警。
        return {"phase": "INTRADAY", "intraday_ticks": ticks + 1}

    # 快照与上一轮完全相同 → 这份快照在循环期间是常量，重跑只会产出同一批告警。
    # 记一次「原地等下一脉冲」，不重复评估，也不重复记账。
    # ⚠️ 但 `entry_tracker` / 快照指纹必须**原样回写**：节点契约要求这三个键
    # 每轮都出现在增量里，否则 `operator.add` 之外的覆盖键会在缺省时被清空，
    # 「跨脉冲状态延续」就断了（由 test_intraday_loop_preserves_tracker_across_ticks 钉住）。
    fp = _snapshot_fingerprint(snap)
    if state.get("intraday_snap_fp") == fp:
        return {"phase": "INTRADAY", "intraday_ticks": ticks + 1,
                "intraday_snap_fp": fp,
                "entry_tracker": state.get("entry_tracker") or {}}

    out = run_intraday_tick(
        snap=snap,
        cards=state.get("intraday_cards") or [],
        holdings=state.get("holdings") or [],
        plans=state.get("plans") or [],
        prev_limit_up_n=state.get("prev_limit_up_n"),
        fills=state.get("fills") or [],
        as_of=snap.get("as_of") or state.get("trade_date"),
        entry_tracker_state=state.get("entry_tracker"),
    )
    fresh, seen = dedup_alerts(out["alerts"], state.get("intraday_seen"))
    return {
        "phase": "INTRADAY",
        "intraday_ticks": ticks + 1,
        "intraday_snap_fp": fp,
        "intraday_seen": seen,
        "entry_tracker": out["entry_tracker"],
        "intraday_alerts": fresh,
        # 与既有节点保持一致：告警也进 discussion 流（供 SSE 消费）
        "discussion": [
            {"agent_id": "IntradayNode", "kind": "alert",
             "conclusion": a.get("kind"), "code": a.get("code"),
             "title": a.get("title")}
            for a in fresh
        ],
    }
