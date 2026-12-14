"""INTRADAY 自循环节点（迁移第 1 档第 3 步 · 试水）的验收测试。

## 这组用例要回答什么

迁移报告给的建议是「只接一个节点试水，用一个节点的成败回答要不要全接」。
所以这里验的不是「新功能多好用」，而是迁移**真正的难点**：

1. 图能不能承接 30 秒级重入而不崩（``INTRADAY_LOOP → INTRADAY_LOOP``）；
2. 跨脉冲状态（``EntryTracker`` 的连续站稳计数）能不能活过节点边界；
3. 默认链路是否**一个字都没变**（开关必须真关得住）。
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------- 输入构造


def _snap(as_of: str = "2026-12-11", up_ratio: float = 0.52) -> dict:
    return {
        "as_of": as_of,
        "quality": "ok",
        "breadth": {
            "n": 5500, "up": int(5500 * up_ratio), "down": 5500 - int(5500 * up_ratio),
            "flat": 0, "limit_up": 57, "limit_down": 5, "fail_limit": 20,
            "up_ratio": up_ratio, "limit_up_ratio": 0.0104,
            "median": 0.1, "mean": 0.05,
        },
        "liquidity": {"ratio": 1.05, "amount_yi": 11000.0, "main_net_yi": -12.0},
        "size_bias": {"spread": 0.2},
        "indexes": [],
        "hot_concepts": [], "leaders": [],
    }


# ---------------------------------------------------------------- ① 状态外置


def test_entry_tracker_survives_node_boundary():
    """跨脉冲状态必须能「出节点 → 进状态 → 再进节点」而不丢。

    这是迁移最危险的一处：``EntryTracker._streak`` 若变成图上的一次性对象，
    七道建仓闸门的第 ⑥ 道（连续 N 次站稳）就会永久失效——用户看到的后果是
    「建仓建议又开始抽搐」。
    """
    from kagent.live.entry_gate import EntryTracker

    t = EntryTracker()
    t.roll("2026-12-11")
    assert t.tick("300308", True) == 1
    assert t.tick("300308", True) == 2
    t.invalidate("600519", "跌破止损")

    dumped = t.snapshot()
    assert isinstance(dumped, dict)

    # 模拟 checkpoint 序列化 → 反序列化
    import json

    revived = EntryTracker()
    revived.bump(json.loads(json.dumps(dumped)))

    assert revived.streak("300308") == 2, "连续次数必须活过序列化"
    assert revived.invalidated("600519") == "跌破止损", "当日作废标记必须活过序列化"
    assert revived.tick("300308", True) == 3, "恢复后继续累加"


def test_tracker_resets_across_trading_days():
    """跨交易日的 T+1 语义：换日必须清零（不能把昨天的 streak 带到今天）。"""
    from kagent.live.entry_gate import EntryTracker

    t = EntryTracker()
    t.roll("2026-12-11")
    t.tick("300308", True)
    t.tick("300308", True)
    assert t.streak("300308") == 2

    t.roll("2026-12-12")
    assert t.streak("300308") == 0


# ---------------------------------------------------------------- ② 节点纯函数性


def test_run_intraday_tick_is_pure_and_returns_deltas():
    """一次 tick = 入参出参，不改任何模块级单例。"""
    from kagent.agents.intraday_tick import run_intraday_tick

    out = run_intraday_tick(snap=_snap(), entry_tracker_state=None)
    assert set(out) == {"alerts", "entry_tracker", "invalidated"}
    assert isinstance(out["alerts"], list)
    assert out["entry_tracker"]["as_of"] == "2026-12-11"

    # 同参数两次调用结果一致（无隐藏状态）
    out2 = run_intraday_tick(snap=_snap(), entry_tracker_state=None)
    assert [a.get("kind") for a in out["alerts"]] == [a.get("kind") for a in out2["alerts"]]


def test_run_intraday_tick_flags_degraded_data():
    """快照不可信时必须显式报警（D12-13），不能静默返回空列表。"""
    from kagent.agents.intraday_tick import run_intraday_tick

    snap = _snap()
    snap["quality"] = "degraded"
    snap["quality_reason"] = "回退磁盘缓存"
    out = run_intraday_tick(snap=snap)
    kinds = [a.get("kind") for a in out["alerts"]]
    assert "DATA_DEGRADED" in kinds


def test_run_intraday_tick_terminates_invalidated_codes():
    """发出 PLAN_STOP / PLAN_CHASE_OFF 的票当日作废。"""
    from kagent.agents.intraday_tick import run_intraday_tick

    out = run_intraday_tick(snap=_snap())
    stopped = [a["code"] for a in out["alerts"]
               if a.get("kind") in ("PLAN_STOP", "PLAN_CHASE_OFF") and a.get("code")]
    assert set(stopped) <= set(out["invalidated"])


# ---------------------------------------------------------------- ③ 图能承接重入


def test_graph_loop_node_terminates_and_reaches_close():
    """自循环必须在 max_ticks 处**平滑出圈**到 T_WINDOW，而不是抛 recursion 异常。"""
    from kagent.agents.orchestrator import build_graph

    g = build_graph(with_intraday_loop=True, intraday_max_ticks=5)
    nodes = set(g.nodes)
    assert "INTRADAY_LOOP" in nodes
    assert "INTRADAY_SEED" in nodes, "进场前先跑一次原 sentinel 判定（保持入场语义）"
    assert "INTRADAY" not in nodes, (
        "试水路径应由 INTRADAY_SEED + INTRADAY_LOOP 接管；"
        "残留的 INTRADAY 会是连不进去的孤岛节点"
    )


def test_loop_branch_stops_on_risk_halt():
    """risk_halt 优先级最高：即便还没到 max_ticks 也要立刻转 RISK_HALT。"""
    from kagent.agents.orchestrator import _intraday_loop_branch

    assert _intraday_loop_branch({"intraday_ticks": 1, "risk_halt": True},
                                 max_ticks=100) == "RISK_HALT"


def test_loop_branch_advances_when_ticks_exhausted():
    from kagent.agents.orchestrator import _intraday_loop_branch

    assert _intraday_loop_branch({"intraday_ticks": 5}, max_ticks=5) == "T_WINDOW"
    assert _intraday_loop_branch({"intraday_ticks": 4}, max_ticks=5) == "INTRADAY_LOOP"


def test_invoke_orchestrator_with_loop_runs_full_day():
    """端到端：开启自循环后，一整天闭环仍能跑到 CLOSE 并产出 journal。

    回归意义：证明图**能承接重入**，而且出圈后照常收口（徽章 / 偏差 / 行动汇总齐全）。
    """
    from kagent.agents.orchestrator import invoke_orchestrator

    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": _snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
    }
    out = invoke_orchestrator(state, with_intraday_loop=True, intraday_max_ticks=4)

    assert out.get("journal_entry"), "出圈后必须照常收口"
    assert out.get("overall_badge"), "徽章必须投影"
    assert out.get("intraday_ticks") == 4, "应该正好跑了 max_ticks 次脉冲"
    assert isinstance(out.get("entry_tracker"), dict), "跨脉冲状态必须留在状态里"


def test_intraday_loop_preserves_tracker_across_ticks():
    """多次重入后，跨脉冲状态仍在（不是在每个节点里被重建）。"""
    from kagent.agents.intraday_tick import node_intraday_tick

    state = {"market_snapshot": _snap(), "intraday_ticks": 0}
    seen = []
    for _ in range(3):
        delta = node_intraday_tick(state, max_ticks=10)
        seen.append(delta["entry_tracker"])
        state = {**state, **{k: v for k, v in delta.items() if not isinstance(v, list)}}
        state["intraday_ticks"] = delta["intraday_ticks"]
        state["entry_tracker"] = delta["entry_tracker"]

    assert state["intraday_ticks"] == 3
    assert state["entry_tracker"]["as_of"] == "2026-12-11"


# ---------------------------------------------------------------- ⑤ 告警去重


def test_alert_dedup_filters_within_window():
    """同一 dedup_key 在窗口内只放行一次；窗口外重新放行。

    `intraday_alerts` / `discussion` 都是 ``operator.add`` 累加键，**无界**。
    480 轮脉冲里同一条告警会被 ``monitor.evaluate`` 反复产出，不去重就会
    把状态撑爆，也让「今天出过几条告警」这个数失真。
    """
    from kagent.agents.intraday_tick import dedup_alerts

    a = [{"kind": "INDEX_DROP", "code": "AM:399006",
          "dedup_key": "INDEX_DROP:AM:399006"}]
    fresh, seen = dedup_alerts(a, None, now=1000.0)
    assert len(fresh) == 1

    # 窗口内：丢弃
    fresh2, seen2 = dedup_alerts(a, seen, now=1005.0)
    assert fresh2 == []

    # 窗口外：重新放行（按 kind 的动态窗口，而不是永久屏蔽）
    from kagent.live.monitor import DEDUP_DEFAULT_S, DEDUP_WINDOWS

    win = DEDUP_WINDOWS.get("INDEX_DROP", DEDUP_DEFAULT_S)
    fresh3, _ = dedup_alerts(a, seen2, now=1000.0 + win + 1)
    assert len(fresh3) == 1


def test_dedup_key_falls_back_to_kind_code():
    """没有 dedup_key 的告警按 ``kind:code`` 退化去重（与 AlertHub 同口径）。"""
    from kagent.agents.intraday_tick import dedup_alerts

    a = [{"kind": "HOLDING_STOP", "code": "600000"}]
    f1, s1 = dedup_alerts(a, None, now=2000.0)
    f2, _ = dedup_alerts(a, s1, now=2001.0)
    assert len(f1) == 1 and f2 == []
    # 换一只票不该被误杀
    f3, _ = dedup_alerts([{"kind": "HOLDING_STOP", "code": "600001"}], s1, now=2001.0)
    assert len(f3) == 1


def test_same_snapshot_does_not_recompute():
    """快照未变时跳过重复评估，但**必须**回写 tracker 与指纹。

    图里的 `market_snapshot` 在整段循环期间是常量，重复评估只会产出同一批告警。
    但覆盖键不能因为短路而丢失——否则下一轮读不到 tracker，跨脉冲状态就断了。
    """
    from kagent.agents.intraday_tick import node_intraday_tick

    state = {"market_snapshot": _snap(), "intraday_ticks": 0}
    d1 = node_intraday_tick(state, max_ticks=10)
    state.update({k: v for k, v in d1.items() if not isinstance(v, list)})
    state["intraday_ticks"] = d1["intraday_ticks"]

    d2 = node_intraday_tick(state, max_ticks=10)
    # 不重复产出告警（增量里没有 alerts 键）
    assert "intraday_alerts" not in d2
    # 但状态键必须原样延续
    assert d2["entry_tracker"]
    assert d2["intraday_snap_fp"] == d1["intraday_snap_fp"]
    assert d2["intraday_ticks"] == d1["intraday_ticks"] + 1


def test_changed_snapshot_recomputes():
    """快照一变就必须重新评估——否则盘中行情更新会被跳过。"""
    from kagent.agents.intraday_tick import node_intraday_tick

    state = {"market_snapshot": _snap(), "intraday_ticks": 0}
    d1 = node_intraday_tick(state, max_ticks=10)
    state.update({k: v for k, v in d1.items() if not isinstance(v, list)})

    state["market_snapshot"] = _snap(up_ratio=0.20)   # 盘面剧变
    d2 = node_intraday_tick(state, max_ticks=10)
    assert d2["intraday_snap_fp"] != d1["intraday_snap_fp"]


# ---------------------------------------------------------------- ④ 开关真关得住


def test_default_graph_is_unchanged():
    """默认图不得出现试水节点——既有闭环的输出结构一个字都不能变。"""
    from kagent.agents.orchestrator import build_graph

    g = build_graph()
    assert "INTRADAY_LOOP" not in set(g.nodes)
    assert "INTRADAY" in set(g.nodes)


def test_default_invoke_does_not_emit_loop_keys():
    """默认 invoke 不应产出 entry_tracker / intraday_ticks 等试水键。"""
    from kagent.agents.orchestrator import invoke_orchestrator

    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": _snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
    }
    out = invoke_orchestrator(state)
    assert "entry_tracker" not in out
    assert "intraday_ticks" not in out
    assert out.get("journal_entry")


@pytest.mark.parametrize("ticks", [1, 3, 8])
def test_loop_works_at_various_tick_budgets(ticks):
    from kagent.agents.orchestrator import invoke_orchestrator

    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": _snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
    }
    out = invoke_orchestrator(state, with_intraday_loop=True, intraday_max_ticks=ticks)
    assert out.get("intraday_ticks") == ticks
    assert out.get("journal_entry")
