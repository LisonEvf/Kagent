"""IV_SCAN 节点（迁移第 2 档第 1 步）的验收测试。

## 这组用例守什么

区间扫描一直是本项目最容易「静默失效」的一块——它要区分四种状态：

    no_vector（这段本就不该有向量） / backend_missing（计算层没装）
    / disabled / 正常命中

把它们压成一个命中数，用户就再也分不清「今天真的没信号」和「根本没跑」。
这正是 `DECISIONS.md`、`scan.py` 里反复强调的那条：**没跑 ≠ 没命中**。
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------- 假 scanner


class _FakeScanner:
    def __init__(self, meta: dict):
        self.meta = meta
        self.calls: list[tuple] = []

    def scan_boundary(self, *, hday: str, boundary: tuple, **_):
        self.calls.append((hday, boundary))
        return {**self.meta, "hday": hday}


def _stub(monkeypatch, meta: dict) -> _FakeScanner:
    """把默认 scanner 换成桩（节点内部走 `_default_scanner`）。"""
    from kagent.agents import iv_scan as mod

    fake = _FakeScanner(meta)
    monkeypatch.setattr(mod, "_default_scanner", lambda: fake)
    return fake


# ---------------------------------------------------------------- 四种状态


@pytest.mark.parametrize(
    "status,n_hits,expect_scanned",
    [
        ("ok", 42, True),
        ("backend_missing", 0, True),   # 计算层没装：仍算「扫过了」，但状态要说清
        ("disabled", 0, True),
        ("no_vector", 0, False),        # PRE/POST：本就不该有向量，不进分母
    ],
)
def test_status_is_preserved_not_collapsed(monkeypatch, status, n_hits, expect_scanned):
    """status 必须原样保留——不能被压成一个命中数。"""
    _stub(monkeypatch, {"iv_code": "O1", "status": status, "n_hits": n_hits,
                        "elapsed_ms": 1.0})
    from kagent.agents.iv_scan import run_iv_scan

    out = run_iv_scan(hday="2026-12-11", boundary=(9, 35, "O1"))
    assert out["iv"]["status"] == status
    assert out["iv"]["n_hits"] == n_hits
    assert bool(out["iv_scanned"]) is expect_scanned


def test_backend_missing_keeps_its_reason(monkeypatch):
    """计算层未就绪时必须带着原因，让 UI 能显示「尚未就绪」而不是「0 命中」。"""
    _stub(monkeypatch, {"iv_code": "M1", "status": "backend_missing",
                        "n_hits": 0, "note": "计算层尚未就绪"})
    from kagent.agents.iv_scan import run_iv_scan

    out = run_iv_scan(hday="2026-12-11", boundary=(10, 45, "M1"))
    assert out["iv"]["note"] == "计算层尚未就绪"


def test_scanner_exception_is_explicit_not_silent(monkeypatch):
    """扫描抛异常 → 记成 status=error，而不是中断整条闭环、也不是假装成功。"""
    from kagent.agents import iv_scan as mod

    class _Boom:
        def scan_boundary(self, **_):
            raise RuntimeError("计算层炸了")

    monkeypatch.setattr(mod, "_default_scanner", lambda: _Boom())
    out = mod.run_iv_scan(hday="2026-12-11", boundary=(9, 35, "O1"))
    assert out["iv"]["status"] == "error"
    assert "计算层炸了" in out["iv"]["note"]


# ---------------------------------------------------------------- 节点幂等


def test_node_returns_nothing_without_boundary(monkeypatch):
    """没有 iv_boundary 是常规情况（手动跑闭环），必须安静空转。"""
    _stub(monkeypatch, {"iv_code": "O1", "status": "ok", "n_hits": 1})
    from kagent.agents.iv_scan import node_iv_scan

    assert node_iv_scan({"trade_date": "2026-12-11"}) == {}


def test_node_dedupes_same_boundary(monkeypatch):
    """同一边界重复触发（补跑/重启）不能把已扫区间数刷虚高。"""
    _stub(monkeypatch, {"iv_code": "O1", "status": "ok", "n_hits": 10})
    from kagent.agents.iv_scan import node_iv_scan

    state = {"trade_date": "2026-12-11", "iv_boundary": (9, 35, "O1")}
    d1 = node_iv_scan(state)
    assert d1["iv_scanned"] == ["O1"]

    state2 = {**state, **{k: v for k, v in d1.items()}}
    d2 = node_iv_scan(state2)
    assert d2["iv_scanned"] == ["O1"], "重复边界不得重复计数"


def test_node_accumulates_across_boundaries(monkeypatch):
    """不同边界要累加；命中数也累加。"""
    from kagent.agents import iv_scan as mod

    boxes = {"O1": 10, "O2": 5}

    class _S:
        def scan_boundary(self, *, hday, boundary, **_):
            code = boundary[2]
            return {"iv_code": code, "status": "ok", "n_hits": boxes[code]}

    monkeypatch.setattr(mod, "_default_scanner", lambda: _S())

    state = {"trade_date": "2026-12-11"}
    for code in ("O1", "O2"):
        d = mod.node_iv_scan({**state, "iv_boundary": (9, 0, code)})
        state = {**state, **{k: v for k, v in d.items()}}

    assert state["iv_scanned"] == ["O1", "O2"]
    assert state["iv_hits_total"] == 15


# ---------------------------------------------------------------- 图接线


def test_iv_scan_node_only_when_enabled():
    """默认图不含 IV_SCAN；开启后才出现，且串在 AFTER_HOURS 之后。"""
    from kagent.agents.orchestrator import build_graph

    assert "IV_SCAN" not in set(build_graph().nodes)
    assert "IV_SCAN" in set(build_graph(with_iv_scan=True).nodes)


def test_iv_scan_edges_are_after_hours_to_plan_ready():
    """IV_SCAN 必须夹在 AFTER_HOURS 与 PLAN_READY 之间。"""
    from kagent.agents.orchestrator import build_graph

    g = build_graph(with_iv_scan=True)
    # `StateGraph.edges` 是 (source, target) 的普通元组集合，不是对象列表。
    edges = {tuple(e) for e in g.edges}
    assert ("AFTER_HOURS", "IV_SCAN") in edges
    assert ("IV_SCAN", "PLAN_READY") in edges
    assert ("AFTER_HOURS", "PLAN_READY") not in edges


def test_full_cycle_with_iv_scan_reaches_close(monkeypatch):
    """端到端：带 IV_SCAN 的闭环照常收口，且扫描结果留在状态里。"""
    _stub(monkeypatch, {"iv_code": "M1", "status": "ok", "n_hits": 7})
    from kagent.agents.orchestrator import invoke_orchestrator

    from tests.test_intraday_loop import _snap

    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": _snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
        "iv_boundary": (10, 45, "M1"),
    }
    out = invoke_orchestrator(state, with_iv_scan=True)
    assert out.get("journal_entry"), "闭环必须照常收口"
    assert out.get("iv_last", {}).get("iv_code") == "M1"
    assert out.get("iv_scanned") == ["M1"]
    assert out.get("iv_hits_total") == 7


def test_iv_scan_and_intraday_loop_compose(monkeypatch):
    """两个开关能同时开——第 2 档是叠加，不是替换。"""
    _stub(monkeypatch, {"iv_code": "M1", "status": "ok", "n_hits": 3})
    from kagent.agents.orchestrator import build_graph

    g = build_graph(with_iv_scan=True, with_intraday_loop=True, intraday_max_ticks=3)
    nodes = set(g.nodes)
    assert {"IV_SCAN", "INTRADAY_SEED", "INTRADAY_LOOP"} <= nodes


# ---------------------------------------------------------------- 调度侧切换


def test_job_handler_routes_through_graph_by_default(monkeypatch):
    """调度入口默认走图：会调用 node_iv_scan，而不是绕开它直调 scan_boundary。"""
    import asyncio

    from kagent.agents import iv_scan as mod

    called = {"node": 0, "raw": 0}

    def _fake_node(state):
        called["node"] += 1
        return {"iv_last": {"iv_code": state["iv_boundary"][2]}}

    class _RawScanner:
        def scan_boundary(self, **_):
            called["raw"] += 1
            return {}

    monkeypatch.delenv("KAGENT_IV_VIA_GRAPH", raising=False)
    monkeypatch.setattr(mod, "node_iv_scan", _fake_node)
    monkeypatch.setattr("kagent.ivchannel.scan.scanner", lambda: _RawScanner())
    mod._reset_done_today()

    handler = mod.make_graph_job_handler()
    asyncio.run(handler("2026-12-11", boundary=(9, 35, "O1")))
    assert called == {"node": 1, "raw": 0}


def test_job_handler_respects_escape_hatch(monkeypatch):
    """KAGENT_IV_VIA_GRAPH=0 → 回退旧直调，行为与切换前逐字等价。"""
    import asyncio

    from kagent.agents import iv_scan as mod

    called = {"node": 0, "raw": 0}

    def _fake_node(state):  # pragma: no cover - 不该被调用
        called["node"] += 1
        return {}

    class _RawScanner:
        def scan_boundary(self, *, hday, boundary):
            called["raw"] += 1
            return {"hday": hday}

    monkeypatch.setenv("KAGENT_IV_VIA_GRAPH", "0")
    monkeypatch.setattr(mod, "node_iv_scan", _fake_node)
    monkeypatch.setattr("kagent.ivchannel.scan.scanner", lambda: _RawScanner())

    handler = mod.make_graph_job_handler()
    asyncio.run(handler("2026-12-11", boundary=(9, 35, "O1")))
    assert called == {"node": 0, "raw": 1}


def test_job_handler_is_idempotent_per_boundary(monkeypatch):
    """同一边界重复触发只执行一次（补跑/重启安全）。"""
    import asyncio

    from kagent.agents import iv_scan as mod

    execs = {"n": 0}

    def _fake_node(state):
        execs["n"] += 1
        return {"iv_last": {"iv_code": state["iv_boundary"][2]}}

    monkeypatch.delenv("KAGENT_IV_VIA_GRAPH", raising=False)
    monkeypatch.setattr(mod, "node_iv_scan", _fake_node)
    mod._reset_done_today()

    handler = mod.make_graph_job_handler()
    for _ in range(3):
        asyncio.run(handler("2026-12-11", boundary=(9, 35, "O1")))
    assert execs["n"] == 1


def test_job_handler_without_boundary_is_noop(monkeypatch):
    """没有 boundary（cron 误触发）不产生任何副作用。"""
    import asyncio

    from kagent.agents import iv_scan as mod

    execs = {"n": 0}

    def _fake_node(state):  # pragma: no cover
        execs["n"] += 1
        return {}

    monkeypatch.setattr(mod, "node_iv_scan", _fake_node)
    asyncio.run(mod.make_graph_job_handler()("2026-12-11"))
    assert execs["n"] == 0


# ---------------------------------------------------------------- 真的经由图
#
# 背景：第一版的 `make_graph_job_handler` 号称「经由图」，实际只是
# `node_iv_scan(dict)`——**没有 compile、没有 invoke**，返回值还被丢掉。
# 那么 `iv_scanned` / `iv_hits_total` 从不落库，「同一天所有边界共享状态语义」
# 这个唯一卖点就不成立。下面这些用例钉住「真走图 + 状态真累计」。


def test_iv_only_graph_really_executes(monkeypatch):
    """图必须真的被 invoke：节点被执行、且返回的可声明键能被图接收。"""
    from kagent.agents import iv_scan as mod

    fake = _stub(monkeypatch, {"status": "ok", "n_hits": 3, "iv_code": "O1"})
    mod._reset_done_today()
    mod._IV_STATE.clear()

    out = mod.run_iv_in_graph("2026-12-11", (9, 35, "O1"))
    assert fake.calls == [("2026-12-11", (9, 35, "O1"))]
    assert out["iv_scanned"] == ["O1"]
    assert out["iv_hits_total"] == 3
    assert out["delta"]["status"] == "ok"


def test_iv_state_accumulates_across_boundaries(monkeypatch):
    """同一天的多个边界共享累计状态——这正是「并进图」声称的收益。"""
    from kagent.agents import iv_scan as mod

    _stub(monkeypatch, {"status": "ok", "n_hits": 2})
    mod._reset_done_today()
    mod._IV_STATE.clear()

    mod.run_iv_in_graph("2026-12-11", (9, 35, "O1"))
    out = mod.run_iv_in_graph("2026-12-11", (10, 0, "M1"))
    assert out["iv_scanned"] == ["O1", "M1"]
    assert out["iv_hits_total"] == 4          # 2 + 2，跨边界累加


def test_done_set_resets_across_days(monkeypatch):
    """跨日必须清空进程内去重集合，否则第二天的同一边界永远不扫。

    常驻进程（后端服务）不重启，`_DONE_TODAY` 若按日期累积，
    第二天所有边界都会命中昨天残留的 key → **一整天一条都不扫**，
    而且没有任何报错。这是最难发现的一类失效。
    """
    import asyncio

    from kagent.agents import iv_scan as mod

    _stub(monkeypatch, {"status": "ok", "n_hits": 1})
    monkeypatch.delenv("KAGENT_IV_VIA_GRAPH", raising=False)
    mod._reset_done_today()
    mod._IV_STATE.clear()

    handler = mod.make_graph_job_handler()
    asyncio.run(handler("2026-12-11", boundary=(9, 35, "O1")))
    assert "2026-12-11:O1" in mod._DONE_TODAY

    # 换一天、同一个 iv_code：必须重新执行
    asyncio.run(handler("2026-12-14", boundary=(9, 35, "O1")))
    assert mod._DONE_TODAY == {"2026-12-14:O1"}
    assert mod._DONE_DAY == "2026-12-14"


def test_fallback_path_returns_scan_result(monkeypatch):
    """回退路径必须 `return` 扫描结果——漏 return 会把异常吞掉、调度器看不到失败。"""
    import asyncio

    from kagent.agents import iv_scan as mod

    monkeypatch.setenv("KAGENT_IV_VIA_GRAPH", "0")
    sentinel = {"status": "ok", "n_symbols": 7}

    class _Sc:
        def scan_boundary(self, *, hday, boundary):
            return sentinel

    import kagent.ivchannel.scan as scan_mod

    monkeypatch.setattr(scan_mod, "scanner", lambda: _Sc())
    got = asyncio.run(mod.make_graph_job_handler()("2026-12-11", boundary=(10, 15, "M1")))
    assert got is sentinel
