"""Orchestrator 状态机骨架（plan §5.1）。

状态流转：
``IDLE → AFTER_HOURS → PLAN_READY → PREMARKET → AUCTION → OPEN_VERIFY
      → INTRADAY → T_WINDOW → CLOSE → IDLE``
异常进入 ``RISK_HALT``（仅允许减仓建议）。

Phase 1 只搭骨架：每个节点是占位函数，后续各 Agent 阶段填充实现。
状态机编译时设置 ``recursion_limit=50``（防死循环）。
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from kagent.agents.state import AgentState, _validate_initial

# 阶段常量（plan §5.1）
PHASES = {
    "IDLE": "空闲",
    "AFTER_HOURS": "盘后复盘",
    "PLAN_READY": "预案待审",
    "PREMARKET": "盘前",
    "AUCTION": "竞价",
    "OPEN_VERIFY": "开盘验证",
    "INTRADAY": "盘中监控",
    "T_WINDOW": "做 T 窗口",
    "CLOSE": "收盘",
    "RISK_HALT": "风控冻结",
}

RECURSION_LIMIT = 50


def _human_in_the_loop_enabled() -> bool:
    """plan D4：是否启用人工中断（由 invoke config 的 ``configurable.human_in_the_loop`` 控制）。

    默认关闭：``run_day`` 全自动闭环不挂起。开启后，``PLAN_READY`` / ``AUCTION``
    节点会 ``interrupt()`` 挂起状态机，等待人工通过 ``Command(resume=...)`` 恢复。
    通过 config 而非全局开关控制，避免全自动路径与人工路径互相干扰。
    """
    from langgraph.config import get_config

    return bool(get_config().get("configurable", {}).get("human_in_the_loop"))


def node_idle(state: AgentState) -> dict:
    return {"phase": "IDLE"}


def node_after_hours(state: AgentState) -> dict:
    """Phase 2：ReviewAgent 四维复盘 + 规则引擎结构判定（plan §7.3 / C13）。

    由 data_quality 决定降级：快照缺失/``data_quality != "ok"`` 时以空快照降级
    生成（结构判定为 chaos），保证状态机不空转；产出写 declared 键供后续节点引用。
    """
    from kagent.agents.review import ReviewAgent
    from kagent.contracts.market import MarketSnapshot

    out: dict = {"phase": "AFTER_HOURS"}
    snapshot_dict = state.get("market_snapshot") or {}
    as_of = snapshot_dict.get("as_of") or state.get("trade_date", "")
    snapshot = MarketSnapshot(**{**snapshot_dict, "as_of": as_of})

    review_agent = ReviewAgent()
    card, hyp = review_agent.run(
        snapshot,
        date=state.get("trade_date", ""),
        holdings=state.get("holdings"),
    )
    out["review_card"] = card.model_dump()
    out["structure_hypothesis"] = hyp.model_dump()
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "AFTER_HOURS", state.get("trade_date", ""),
        structure_hypothesis=out.get("structure_hypothesis"),
    ).model_dump()
    return out


def node_plan_ready(state: AgentState) -> dict:
    """Phase 2：PlanAgent 三档预案（plan §7.4 / C13）。

    由 AFTER_HOURS 产出的 structure_hypothesis 生成 ScenarioPlan（三档
    「如果…就…」预案），写 declared 键供 PREMARKET/交易节点引用。
    假设卡缺失时（盘后降级）跳过，不阻断状态机。
    """
    from kagent.agents.plan import PlanAgent
    from kagent.contracts.review import StructureHypothesis

    out: dict = {"phase": "PLAN_READY"}
    hyp_raw = state.get("structure_hypothesis")
    if not hyp_raw:
        return out  # AFTER_HOURS 未产出假设卡（data_quality 降级）
    hyp = StructureHypothesis(**hyp_raw)
    plan = PlanAgent().run(hypothesis=hyp, holdings=state.get("holdings"))
    out["scenario_plan"] = plan.model_dump()
    # plan D4：预案待人工确认，挂起状态机（configurable.human_in_the_loop）。
    # resume value = {"confirmed": bool}；确认后写 human_confirm 供 _plan_ready_branch 放行。
    if _human_in_the_loop_enabled():
        decision = interrupt(
            {"phase": "PLAN_READY", "scenario_plan": out["scenario_plan"]}
        )
        out["human_confirm"] = bool(isinstance(decision, dict) and decision.get("confirmed"))
    return out


def node_premarket(state: AgentState) -> dict:
    """Phase 2：PreMarketAgent 盘前逻辑变更判断（plan §7.8 / C13）。

    由 announcements 判断主线逻辑是否变化，输出 PreMarketBrief，写 declared 键
    premarket_briefs（list）。LLM 不可用时降级为 logic_changed=false + 需人工确认。
    """
    from kagent.agents.premarket import PreMarketAgent

    out: dict = {"phase": "PREMARKET"}
    brief = PreMarketAgent().run(
        date=state.get("trade_date", ""),
        announcements=state.get("announcements"),
        main_sector_logic=state.get("main_sector_logic", ""),
        sector_map=state.get("sector_map"),
    )
    out["premarket_briefs"] = [brief.model_dump()]
    return out


def node_auction(state: AgentState) -> dict:
    """Phase 3：AuctionAgent 竞价验证（plan §7.5 / C13）。

    对照竞价验证点打勾，输出 VerificationVerdict（stage=auction），
    写 declared 键 auction_verdict + verification_records。数据缺失（None）
    记 pending，不阻断状态机。RiskAgent（仓位上限锁定）延后实现。
    """
    from kagent.agents.auction import AuctionAgent
    from kagent.contracts.review import StructureHypothesis
    from kagent.rules.quality_gate import force_pending_on_degraded

    out: dict = {"phase": "AUCTION"}
    hyp_raw = state.get("structure_hypothesis")
    hyp = StructureHypothesis(**hyp_raw) if hyp_raw else None

    verdict = AuctionAgent().run(
        hypothesis=hyp,
        auction={
            "leader_open_pct": state.get("auction_leader_open_pct"),
            "auction_volume_ratio": state.get("auction_volume_ratio"),
        },
        premium=state.get("yesterday_limit_premium"),
        sector_high_open_ratio=state.get("sector_high_open_ratio"),
    )
    # A6 数据质量闸门：不可信数据强制降级 pending + 记录 degraded_alert
    verdict = force_pending_on_degraded(verdict, state.get("data_quality", "ok"))
    out["auction_verdict"] = verdict.model_dump()
    out["verification_records"] = [verdict.model_dump()]
    if state.get("data_quality") != "ok":
        out["degraded_alerts"] = [{
            "kind": "degraded_alert",
            "detail": f"数据质量 {state.get('data_quality')}：竞价验证降级 pending",
        }]
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "AUCTION", state.get("trade_date", ""),
        auction_verdict=out.get("auction_verdict"),
    ).model_dump()
    # plan D4：竞价结果人工复核挂起（configurable.human_in_the_loop）。
    # resume value 任意；此处仅记录，恢复后继续到 OPEN_VERIFY。
    if _human_in_the_loop_enabled():
        interrupt({"phase": "AUCTION", "auction_verdict": out["auction_verdict"]})
    return out


def node_open_verify(state: AgentState) -> dict:
    """Phase 3：Open30Agent 开盘30分钟验证（plan §7.5 / C13）。

    对照开盘验证点打勾，输出 VerificationVerdict（stage=open30），
    写 declared 键 open30_verdict + verification_records + open30_hint。
    数据缺失记 pending，不阻断状态机。RiskAgent（R8）延后实现。
    """
    from kagent.agents.open30 import Open30Agent
    from kagent.contracts.review import StructureHypothesis
    from kagent.rules.quality_gate import force_pending_on_degraded

    out: dict = {"phase": "OPEN_VERIFY"}
    hyp_raw = state.get("structure_hypothesis")
    hyp = StructureHypothesis(**hyp_raw) if hyp_raw else None
    structure_type = hyp.structure_type if hyp else state.get("structure_type", "")
    hypothesis_id = hyp.input_id if hyp else f"H-{state.get('trade_date', 'day')}"

    verdict = Open30Agent().run(
        sector_limit_up=state.get("sector_limit_up", 0),
        leader_board_time_ok=state.get("leader_board_time_ok", False),
        fail_limit_rate=state.get("fail_limit_rate", 0.0),
        advance_non_main=state.get("advance_non_main"),
        structure_type=structure_type,
        hypothesis_id=hypothesis_id,
        event_time=state.get("open30_event_time", ""),
    )
    # A6 数据质量闸门：不可信数据强制降级 pending + 记录 degraded_alert
    verdict = force_pending_on_degraded(verdict, state.get("data_quality", "ok"))
    out["open30_verdict"] = verdict.model_dump()
    out["open30_hint"] = verdict.hint_text
    out["verification_records"] = [verdict.model_dump()]

    # Area 5：存在持仓时，回查原始输入重算开盘验证裁决，交叉核验 verdict.result 自洽。
    # 冲突写入 conflict_records（谁与权威数据源一致 / 是否升级风险），不改变 verdict 本身。
    if state.get("holdings"):
        try:
            from kagent.agents.conflict import recheck_open30_result

            authoritative = recheck_open30_result(
                sector_limit_up=state.get("sector_limit_up"),
                leader_board_time_ok=state.get("leader_board_time_ok", False),
                fail_limit_rate=state.get("fail_limit_rate", 0.0),
                advance_non_main=state.get("advance_non_main"),
                structure_type=structure_type,
            )
            from kagent.agents.conflict import resolve_fact_conflict

            conflict = resolve_fact_conflict(
                field="open30_result",
                side_a=verdict.result,
                side_b=verdict.result,  # 同节点双源：开盘重算 vs 缓存结论
                authoritative_value=authoritative,
            )
            out.setdefault("conflict_records", []).append(conflict.to_dict())
        except ValueError:
            # 权威源不足：记 unresolved，不阻断
            out.setdefault("conflict_records", []).append({
                "field": "open30_result",
                "outcome": "unresolved",
                "cross_checked": False,
                "note": "open30 权威源不足：全部判定参数缺失",
            })
    # C13/R8：开盘30分钟证伪且持仓 → 风险冻结（RISK_HALT，仅减仓建议）
    if verdict.result == "falsified" and state.get("holdings"):
        out["risk_halt"] = True
    if state.get("data_quality") != "ok":
        out["degraded_alerts"] = [{
            "kind": "degraded_alert",
            "detail": f"数据质量 {state.get('data_quality')}：开盘验证降级 pending",
        }]
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "OPEN_VERIFY", state.get("trade_date", ""),
        risk_halt=out.get("risk_halt", False),
        open30_verdict=out.get("open30_verdict"),
        holdings=state.get("holdings"),
    ).model_dump()
    return out


def node_intraday(state: AgentState) -> dict:
    """Phase 6：IntradaySentinel 双维度风格变换 / 诱多诱空 / 加速退潮。

    仅当 state 含盘中数据时运行；纯规则判定，产出 SignalEvent（kind=intraday），
    经 EventDedup 去重后写入讨论流。
    """
    from kagent.agents.event_dedup import get_dedup
    from kagent.agents.sentinel import IntradaySentinel
    from kagent.contracts.signal import SignalEvent

    out: dict = {"phase": "INTRADAY"}
    anomalies = state.get("sector_anomalies")
    divergences = state.get("divergences")
    if not anomalies and not divergences:
        return out  # 无盘中数据，跳过

    sentinel = IntradaySentinel()
    # TTradingAgent 以 {code: [points]} 入参；Sentinel 以扁平 list（每点带 code）入参，
    # 此处归一化为扁平列表（plan §5.2 分时数据统一表示）。
    intraday = state.get("intraday")
    if intraday and isinstance(intraday, dict):
        flat: list[dict] = []
        for code, pts in intraday.items():
            for p in pts:
                flat.append({**p, "code": code})
        intraday = flat
    # 观察池 L2 代码（诱多诱空探测范围 = 观察池 ∪ 持仓，C8 / O-27）
    watchlist_raw = state.get("watchlist") or {}
    watchlist_codes = list(watchlist_raw.get("L2_sector_core", [])) if isinstance(watchlist_raw, dict) else []
    alerts = sentinel.run(
        date=state.get("trade_date", ""),
        sector_anomalies=anomalies or None,
        size_bias_minutes=state.get("size_bias_minutes", 0),
        divergences=divergences or None,
        intraday=intraday,
        breakout_ref=state.get("breakout_ref"),
        key_levels=state.get("key_levels") or None,
        watchlist=watchlist_codes or None,
        holdings=state.get("holdings"),
        market_trend=state.get("market_trend", "normal"),
    )
    if not alerts.alerts:
        return out

    # 双触发 STYLE_SHIFT → 进 RISK_HALT（人工复核）；否则 INTRADAY 常态
    if alerts.style_shift:
        out["risk_halt"] = True
        event = SignalEvent(
            event_id=f"EVT-{state.get('trade_date', 'day')}-intraday-shift",
            agent_id="IntradaySentinel", kind="intraday",
            conclusion="style_shift", structure_type=state.get("structure_type"),
            evidence=[f"style_shift:{a.conclusion}" for a in alerts.alerts],
        )
    else:
        top = alerts.alerts[0]
        event = SignalEvent(
            event_id=f"EVT-{state.get('trade_date', 'day')}-intraday-{top.conclusion}",
            agent_id="IntradaySentinel", kind="intraday",
            conclusion=top.conclusion, code=top.code, sector=top.sector,
            evidence=top.evidence,
        )
    # D5：共享长生命周期去重实例（跨调用/跨进程），修 N-02（旧实现每次重建→失效）
    dedup = get_dedup()
    if dedup.should_emit(event):
        out["signal_events"] = [event]
        out["discussion"] = [alerts.to_envelope()]
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    events_for_summary = out.get("signal_events") or []
    out["action_summary"] = build_action_summary(
        "INTRADAY", state.get("trade_date", ""),
        risk_halt=out.get("risk_halt", False),
        signal_events=[e.model_dump() if hasattr(e, "model_dump") else e for e in events_for_summary],
    ).model_dump()
    return out


def node_t_window(state: AgentState) -> dict:
    """Phase 6：TTradingAgent 仅持仓做 T 建议 → RiskAgent（R4）裁决。

    做 T 100% 经风控（§9 DoD）。无持仓或无分时数据时跳过。
    """
    from kagent.agents.risk import RiskAgent
    from kagent.agents.t_trading import TTradingAgent

    out: dict = {"phase": "T_WINDOW"}
    holdings = state.get("holdings")
    intraday = state.get("intraday")
    if not holdings or not intraday:
        return out

    agent = TTradingAgent()
    suggestion, _reason = agent.run(
        holdings=holdings, intraday=intraday,
        market_trend=state.get("market_trend", "normal"),
        is_leader_boarded=state.get("is_leader_boarded", True),
        key_levels=state.get("key_levels") or None,
        date=state.get("trade_date", ""),
    )
    if suggestion is None:
        return out

    intent = TTradingAgent.to_trade_intent(
        suggestion, f"EVT-{state.get('trade_date', 'day')}-ttrade")
    # C7：RiskAgent 从上下文取参（plan/market/data_quality，杜绝 fail-open）
    from kagent.contracts.market import MarketState
    from kagent.contracts.plan import ScenarioPlan
    plan_raw = state.get("scenario_plan")
    plan = ScenarioPlan(**plan_raw) if plan_raw else ScenarioPlan(scenarios={}, watchlist={})
    market = MarketState(
        current_position=state.get("current_position", 0.0),
        scenario=state.get("plan_scenario", "inline"),
        trend=state.get("market_trend", "normal"),
    )
    verdict = RiskAgent().check(
        intent, plan=plan, market=market,
        data_quality=state.get("data_quality", "ok"),
        is_t_trade=True,
        open30_result=state.get("open30_result", "pending"),
    )
    if not verdict.passed:
        out["risk_halt"] = True
        out["risk_verdict"] = verdict.model_dump()
        out["discussion"] = [{
            "agent_id": "RiskAgent", "kind": "risk",
            "conclusion": "t_trade_blocked",
            "reasons": verdict.reasons,
        }]
    else:
        intent.risk_approved = True
        out["trade_intent"] = intent.model_dump()
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "T_WINDOW", state.get("trade_date", ""),
        risk_halt=out.get("risk_halt", False),
        trade_intent=out.get("trade_intent"),
    ).model_dump()
    return out


def node_close(state: AgentState) -> dict:
    """Phase 6：JournalAgent 偏差记录 + 假设准确率 + 讨论摘要。"""
    from kagent.agents.journal import JournalAgent

    out: dict = {"phase": "CLOSE"}
    # 日志每日必记（§9 DoD：偏差记录完整率 100%）；无事件时以空列表降级生成。
    events = state.get("signal_events") or state.get("events") or []
    agent = JournalAgent()
    entry, records = agent.run(
        events=[e.model_dump() if hasattr(e, "model_dump") else e for e in events],
        plan_scenario=state.get("plan_scenario", "inline"),
        actual_scenario=state.get("actual_scenario"),
        execution_note=state.get("execution_note", ""),
        verify_hit_num=state.get("verify_hit_num", 0),
        verify_total=state.get("verify_total", 0),
        date=state.get("trade_date", ""),
        structure_actual=state.get("structure_actual"),
        fail_rate_history=state.get("fail_rate_history"),
    )
    out["journal_entry"] = entry.model_dump()
    out["deviation_records"] = [r.model_dump() for r in records]
    out["discussion"] = [{
        "agent_id": "JournalAgent", "kind": "plan",
        "conclusion": "journal", "summary": entry.summary,
        "deviation_narrative": entry.deviation_narrative,
        "cited_event_ids": entry.cited_event_ids,
    }]
    # C13：徽章收口 —— 从三段验证记录投影最终结论卡徽章（O-05 / B4 / plan §7.5）。
    # 徽章 100% 来自 verification_records；旧卡被新结构证伪 → recompute（🔁）。
    from kagent.agents.badge import BadgeMachine, BadgeProjection
    hyp_raw = state.get("structure_hypothesis")
    hyp_id = (hyp_raw or {}).get("input_id") or f"H-{state.get('trade_date', 'day')}"
    verification_records = state.get("verification_records") or []
    overall_badge = BadgeProjection.of(hyp_id, verification_records)
    out["overall_badge"] = overall_badge
    out["discussion"].append({
        "agent_id": "BadgeProjection", "kind": "badge",
        "conclusion": "badge_closed", "hypothesis_id": hyp_id,
        "overall_badge": overall_badge, "icon": BadgeMachine.icon(overall_badge),
    })
    # Area 4：执行偏差核对 —— 每交易日从 trade_intent 生成 ≥1 ExecutionDeviation（proxy 源）。
    intent_raw = state.get("trade_intent")
    if intent_raw:
        from kagent.contracts.human_decision import HumanDecision
        from kagent.contracts.risk import TradeIntent
        from kagent.live.deviation import check_execution_deviation, summarize_deviations
        intent = TradeIntent(**intent_raw)
        # 无券商回单：人工决策台 confirm（proxy 近似核对），off_plan 双保险
        in_pool = bool(state.get("watchlist")) or bool(intent.target.get("code"))
        decision = HumanDecision(action="confirm", target=f"H-{state.get('trade_date', 'day')}",
                                 approved_by="proxy", reason="无券商回单，proxy 近似")
        dev = check_execution_deviation(date=state.get("trade_date", ""), intent=intent,
                                        decision=decision, in_pool=in_pool,
                                        source="human_decision_proxy")
        out["execution_deviations"] = [dev.to_dict()]
        out["discussion"].append({
            "agent_id": "ExecutionDeviation", "kind": "deviation",
            "conclusion": "deviation_checked",
            "deviation": dev.to_dict(),
            "summary": summarize_deviations([dev]),
        })
    else:
        out["execution_deviations"] = []
    # Area 7：生成行动汇总面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "CLOSE", state.get("trade_date", ""),
    ).model_dump()
    return out


def node_risk_halt(state: AgentState) -> dict:
    # 仅允许减仓建议
    out = {"phase": "RISK_HALT", "risk_halt": True}
    # Area 7：风控冻结行动面板
    from kagent.metrics.action_builder import build_action_summary
    out["action_summary"] = build_action_summary(
        "RISK_HALT", "", risk_halt=True,
    ).model_dump()
    return out


def _open_verify_branch(state: AgentState) -> str:
    """OPEN_VERIFY 后转：证伪且持仓触发 → RISK_HALT；否则 → INTRADAY。"""
    if state.get("risk_halt"):
        return "RISK_HALT"
    return "INTRADAY"


def _intraday_branch(state: AgentState) -> str:
    """A-06：INTRADAY 后转——重大风险（sentinel 双维度 STYLE_SHIFT 置 risk_halt）→ RISK_HALT；否则 → T_WINDOW。"""
    if state.get("risk_halt"):
        return "RISK_HALT"
    return "T_WINDOW"


def _plan_ready_branch(state: AgentState) -> str:
    """A-07 + A-05：PLAN_READY 后转。

    - A-07：未人工确认（human_confirm=False）→ 阻塞于 PLAN_READY（停留待审，不进入 PREMARKET）。
    - A-05：成本超限（cost_used > budget_tokens）→ 强制 CLOSE。
    """
    if not state.get("human_confirm"):
        return "PLAN_READY_BLOCKED"  # 停留待审（见 node_plan_ready_blocked）
    budget = state.get("budget_tokens") or float("inf")
    if state.get("cost_used", 0.0) > budget:
        return "CLOSE"
    return "PREMARKET"


def node_plan_ready_blocked(state: AgentState) -> dict:
    """A-07：预案待人工确认，阻塞于 PLAN_READY（不进入盘前）。"""
    return {"phase": "PLAN_READY", "risk_halt": False}


def build_graph() -> StateGraph:
    """构建状态机图。"""
    graph = StateGraph(AgentState)

    # 注册节点
    graph.add_node("IDLE", node_idle)
    graph.add_node("AFTER_HOURS", node_after_hours)
    graph.add_node("PLAN_READY", node_plan_ready)
    graph.add_node("PREMARKET", node_premarket)
    graph.add_node("AUCTION", node_auction)
    graph.add_node("OPEN_VERIFY", node_open_verify)
    graph.add_node("INTRADAY", node_intraday)
    graph.add_node("T_WINDOW", node_t_window)
    graph.add_node("CLOSE", node_close)
    graph.add_node("RISK_HALT", node_risk_halt)
    graph.add_node("PLAN_READY_BLOCKED", node_plan_ready_blocked)  # A-07：待审阻塞点

    # 主流转
    graph.add_edge("IDLE", "AFTER_HOURS")
    graph.add_edge("AFTER_HOURS", "PLAN_READY")
    # A-07：PLAN_READY → PREMARKET 需人工确认；A-05：成本超限强制 CLOSE
    graph.add_conditional_edges(
        "PLAN_READY",
        _plan_ready_branch,
        {"PREMARKET": "PREMARKET", "CLOSE": "CLOSE", "PLAN_READY_BLOCKED": "PLAN_READY_BLOCKED"},
    )
    graph.add_edge("PREMARKET", "AUCTION")
    graph.add_edge("AUCTION", "OPEN_VERIFY")

    # OPEN_VERIFY → INTRADAY 或 RISK_HALT（分支）
    graph.add_conditional_edges(
        "OPEN_VERIFY",
        _open_verify_branch,
        {"INTRADAY": "INTRADAY", "RISK_HALT": "RISK_HALT"},
    )
    # A-06：INTRADAY → RISK_HALT（重大风险）或 T_WINDOW
    graph.add_conditional_edges(
        "INTRADAY",
        _intraday_branch,
        {"T_WINDOW": "T_WINDOW", "RISK_HALT": "RISK_HALT"},
    )
    graph.add_edge("T_WINDOW", "CLOSE")
    graph.add_edge("RISK_HALT", "CLOSE")
    graph.add_edge("CLOSE", END)  # 一个交易日闭环结束；下一日新启一次 invoke

    graph.add_edge(START, "IDLE")
    return graph


def compile_orchestrator(
    checkpointer: object | None = None,
) -> CompiledStateGraph:
    """编译状态机。

    ``recursion_limit`` 在 invoke 时通过 config 传入（langgraph>=1.0 编译期
    已不支持该参数），此处仅完成编译。

    ``checkpointer``：plan D4 人工中断的 checkpoint 持久化（生产用
    PostgresSaver；测试用 MemorySaver）。缺省不配 → 全自动闭环不挂起。
    人工路径额外在 invoke config 里传 ``configurable.human_in_the_loop=True``
    与 ``thread_id``（按交易日隔离 checkpoint）。
    """
    graph = build_graph()
    return graph.compile(checkpointer=checkpointer)


def invoke_orchestrator(initial: dict | None = None) -> dict:
    """带 recursion_limit 运行状态机（防死循环）。

    入口校验未知状态键（B1/C1）：LangGraph 会静默丢弃未声明键，混入未知键
    会让整条状态机"空转"，故在此显式报错。
    """
    config = {"recursion_limit": RECURSION_LIMIT}
    return orchestrator.invoke(_validate_initial(initial or {"phase": "IDLE"}), config=config)


# 单例：供其它模块直接引用
orchestrator = compile_orchestrator()
