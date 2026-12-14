"""IV_SCAN 节点（迁移第 2 档第 1 步：把区间扫描并入图）。

## 背景

`iv_scan` 原来是**独立注册**的一个 ``JobSpec``：``clock.py`` 用 ``DateTrigger``
一次性展开 240 天 × 9 个区间边界，由 APScheduler 直接调
``IvScanner.scan_boundary``。它和图的闭环是两条互不相干的线。

并入图的意义：**「到点算什么」和「算完怎么用」回到同一个编排器里**——
区间扫描的产出（``status`` / ``n_hits``）成为图状态，后续节点可以消费，
而不是散落在 parquet 和一份 meta 里。

## 三条必须守住的契约

**① 「没跑」与「没命中」必须区分开。**
``scan_boundary`` 会返回四种状态：``no_vector`` / ``backend_missing`` /
``disabled`` / 正常命中。把它们压成一个「命中数」，UI 上就再也分不清
「今天真的没有信号」和「计算层根本没装」——这正是本项目反复强调的失效模式。
所以节点把 ``status`` 原样保留进状态，并额外维护一个 ``scanned`` 集合。

**② 边界必须幂等。**
同一天同一个边界重复触发（misfire 补跑、进程重启补算）不能重复记入
``scanned``，否则「今天扫了几个区间」这个数会虚高。

**③ 计算层缺失不是错误。**
``backend_missing`` 是**明确的可观测状态**，不是异常。节点要如实返回，
而不是抛出去中断整条闭环。
"""

from __future__ import annotations

from typing import Any

#: 不产生区间向量的段（见 clock.py 的说明）：PRE 不在分钟网格里、POST 无 Bar。
NO_VECTOR_STATUS = "no_vector"


def run_iv_scan(
    *,
    hday: str,
    boundary: tuple[int, int, str],
    scanner: Any | None = None,
) -> dict:
    """执行一个边界扫描，返回可写回图状态的增量。

    :param scanner: 可注入（测试用）；缺省取进程级 ``scanner()``。
    :returns: ``{"iv": {...}, "iv_scanned": [iv_code], "iv_hits": int}``
    """
    code = boundary[2] if len(boundary) > 2 else ""
    try:
        sc = scanner or _default_scanner()
        meta = sc.scan_boundary(hday=hday, boundary=boundary) or {}
    except Exception as exc:  # noqa: BLE001 - 扫描失败要显式化，不能中断闭环
        meta = {
            "hday": hday,
            "iv_code": code,
            "status": "error",
            "note": f"{type(exc).__name__}: {exc}",
            "n_hits": 0,
        }

    status = str(meta.get("status") or "ok")
    n_hits = int(meta.get("n_hits") or 0)
    record = {
        "iv_code": str(meta.get("iv_code") or code),
        "status": status,
        "n_hits": n_hits,
        "elapsed_ms": meta.get("elapsed_ms"),
        "note": str(meta.get("note") or ""),
    }
    # 只有「真的产生了向量」的边界才算扫过。no_vector 表示这一段本就不该有向量，
    # 算进去会让「今天扫了几个区间 / 应有几个」的分母错位。
    scanned = [] if status == NO_VECTOR_STATUS else [record["iv_code"]]
    return {"iv": record, "iv_scanned": scanned, "iv_hits": n_hits}


def _default_scanner() -> Any:
    from kagent.ivchannel.scan import scanner as _scanner

    return _scanner()


def node_iv_scan(state: dict) -> dict:
    """LangGraph 节点：读边界 → 扫描 → 写回状态。

    状态键（全部可序列化）：

    - 输入：``trade_date`` / ``iv_boundary``（``(hh, mm, code)``）
    - 输出：``iv_last``（本轮结果）/ ``iv_scanned``（累计，去重）/ ``iv_hits_total``

    ``iv_boundary`` 为空时直接返回——这是「被调度器误触发」或
    「手动跑闭环」的正常情况，不是错误。
    """
    boundary = state.get("iv_boundary")
    if not boundary:
        return {}
    hday = str(state.get("trade_date") or "")
    if not hday:
        return {}

    out = run_iv_scan(hday=hday, boundary=tuple(boundary))
    code = out["iv"]["iv_code"]

    prev = list(state.get("iv_scanned") or [])
    if code and code not in prev:
        prev.append(code)

    return {
        "iv_last": out["iv"],
        "iv_scanned": prev,
        "iv_hits_total": int(state.get("iv_hits_total") or 0) + out["iv_hits"],
    }


#: 当日已扫边界（``f"{date}:{iv_code}"``）。只在**同一进程内**防重复触发；
#: 跨进程去重仍由 ``scan_boundary`` 自己落库的 meta 与幂等键负责。
_DONE_TODAY: set[str] = set()
#: ``_DONE_TODAY`` 当前覆盖的交易日。进程常驻跨日后必须整体作废，
#: 否则第二天的同一 ``iv_code`` 会永远命中昨日残留的 key、当天一条都不扫。
_DONE_DAY: str = ""


def _reset_done_today() -> None:
    """清空进程内去重集合（跨日 / 测试用）。"""
    global _DONE_DAY
    _DONE_TODAY.clear()
    _DONE_DAY = ""


def _claim_today(day: str, key: str) -> bool:
    """占位：本次是否**首次**扫这个边界。跨日自动清空当日集合。

    先查后加在同一个 ``to_thread`` 工作线程里完成；调度器对同一 job 串行，
    故不需要额外加锁。
    """
    global _DONE_DAY
    if day != _DONE_DAY:
        _DONE_TODAY.clear()
        _DONE_DAY = day
    if key in _DONE_TODAY:
        return False
    _DONE_TODAY.add(key)
    return True


def run_iv_in_graph(date_str: str, boundary: tuple[int, int, str]) -> dict:
    """**真的经由图**跑一次区间扫描，把图状态并回进程内的当日累计。

    ## 为什么不直接调 ``node_iv_scan``

    直接调节点函数等于「绕开图的旁路直调」——只是把旧旁路换了个名字，
    ``iv_scanned`` / ``iv_hits_total`` 不过是一次性局部变量，第二天清零，
    作者当初主张的「同一天所有边界共享同一份状态语义」并不成立。

    这里编译一张**只含 IV_SCAN** 的图（见 :func:`build_iv_only_graph`）并
    ``invoke``，入参带**上一轮累积状态**，出参写回 ``_IV_STATE``。这样：
    - 跨边界累计是真的（``iv_hits_total`` 逐边界累加）；
    - 节点写入的键若是未声明的，LangGraph 会当场报错而不是静默丢弃。

    ⚠️ 刻意**不**复用整张闭环图：那会为了扫一个区间顺手跑完复盘、盘前、
    竞价……既慢又会把当日闭环真实写一遍。区间扫描要的是「图执行 + 状态语义」，
    不是「把整天的环节重跑一遍」。

    :returns: ``{"iv_scanned": [...], "iv_hits_total": int, "delta": {...}}``
    """
    prev = _IV_STATE.get(date_str) or {"iv_scanned": [], "iv_hits_total": 0}
    payload = {
        "phase": "IDLE",
        "trade_date": date_str,
        "iv_boundary": tuple(boundary),
        "iv_scanned": list(prev.get("iv_scanned") or []),
        "iv_hits_total": int(prev.get("iv_hits_total") or 0),
    }
    state = build_iv_only_graph().invoke(payload, config={"recursion_limit": 10})

    scanned = list(state.get("iv_scanned") or [])
    total = int(state.get("iv_hits_total") or 0)
    _IV_STATE[date_str] = {"iv_scanned": scanned, "iv_hits_total": total}
    # 只在内存里保留当天，避免常驻进程按日累积
    for old in [d for d in _IV_STATE if d != date_str]:
        _IV_STATE.pop(old, None)
    return {"iv_scanned": scanned, "iv_hits_total": total,
            "delta": dict(state.get("iv_last") or {})}


#: 当日累积的图状态（``trade_date -> {iv_scanned, iv_hits_total}``）
_IV_STATE: dict[str, dict] = {}


def build_iv_only_graph():
    """编译一张只含 ``IV_SCAN`` 的极简图：``START → IV_SCAN → END``。

    复用 :class:`AgentState`（同一套声明键），因此节点写入未声明键时仍会被
    LangGraph 拒绝——这正是「经由图」相对「直调节点函数」的实际收益。
    """
    from langgraph.graph import END, START, StateGraph

    from kagent.agents.state import AgentState

    graph = StateGraph(AgentState)
    graph.add_node("IV_SCAN", node_iv_scan)
    graph.add_edge(START, "IV_SCAN")
    graph.add_edge("IV_SCAN", END)
    return graph.compile()


def make_graph_job_handler():
    """给 ``TradeScheduler`` 的 ``iv_scan`` job 用：**经由图**执行扫描。

    与旧的 ``ivchannel.scan.make_job_handler()`` 的区别：扫描成了图的一次执行，
    而不是绕开图的旁路直调。同一天所有边界共享同一份状态语义
    （``iv_scanned`` 去重、``iv_hits_total`` 累计，见 :func:`run_iv_in_graph`）。

    签名与既有 handler 一致：``async def handler(date, *, boundary=None)``。
    没有 ``boundary``（cron 误触发）时直接返回，不产生任何副作用。

    可用 ``KAGENT_IV_VIA_GRAPH=0`` 回退到旧直调路径——切换期留一个逃生门。
    """
    import os

    async def _handler(date_str: str, *, boundary: tuple[int, int, str] | None = None) -> None:
        if boundary is None:
            return
        import asyncio

        if os.getenv("KAGENT_IV_VIA_GRAPH", "1") == "0":
            # 回退：与旧行为逐字等价（直调 scan_boundary）。
            # ⚠️ 这里必须 `return`：早先漏了 return，扫描异常会被 to_thread 吞掉，
            # 与旧 handler「抛出」的语义不一致，调度器也就看不到失败。
            from kagent.ivchannel.scan import scanner as _scanner

            return await asyncio.to_thread(
                _scanner().scan_boundary, hday=date_str, boundary=boundary
            )

        def _run() -> dict:
            key = f"{date_str}:{boundary[2]}"
            if not _claim_today(date_str, key):
                return {}
            return run_iv_in_graph(date_str, boundary)

        await asyncio.to_thread(_run)

    return _handler
