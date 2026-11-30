"""Area 7 §7.3.3：ActionSummary 构建器。

供 Orchestrator 各 Phase 节点调用，从当前 state 聚合生成 ActionSummary。
纯规则，不调用 LLM。
"""

from __future__ import annotations

from kagent.contracts.action import ActionItem, ActionSummary
from kagent.metrics.confidence_translate import translate_confidence


def build_action_summary(
    phase: str,
    date: str,
    *,
    risk_halt: bool = False,
    structure_hypothesis: dict | None = None,
    auction_verdict: dict | None = None,
    open30_verdict: dict | None = None,
    signal_events: list | None = None,
    trade_intent: dict | None = None,
    scenario_plan: dict | None = None,
    holdings: list | None = None,
) -> ActionSummary:
    """根据当前 Phase 和 state 数据构建 ActionSummary。

    每个 Phase 关注不同的信号源：
    - AFTER_HOURS: 结构假设卡 → 明日操作方向
    - AUCTION: 竞价验证裁决 → 是否可开仓
    - OPEN_VERIFY: open30 验证 → 确认/证伪 → 继续/冻结
    - INTRADAY: sentinel 告警 → 诱多/诱空/风格切换
    - T_WINDOW: 做T建议 + 风控裁决
    - CLOSE: 日志总结
    """
    items: list[ActionItem] = []
    risk_status = "HALT" if risk_halt else "NORMAL"

    if phase == "AFTER_HOURS":
        items.extend(_build_after_hours_items(structure_hypothesis))
    elif phase == "AUCTION":
        items.extend(_build_auction_items(auction_verdict))
    elif phase == "OPEN_VERIFY":
        items.extend(_build_open_verify_items(open30_verdict, holdings))
    elif phase == "INTRADAY":
        items.extend(_build_intraday_items(signal_events))
    elif phase == "T_WINDOW":
        items.extend(_build_t_window_items(trade_intent, risk_halt))
    elif phase == "CLOSE":
        pass  # 收盘无行动项
    elif phase == "RISK_HALT":
        risk_status = "HALT"
        items.append(ActionItem(
            priority="DON'T", category="风控", target="全市场",
            instruction="风控冻结：禁止一切开仓，仅允许减仓",
            source="RiskAgent",
        ))

    # 风控暂停时强制添加 DON'T 项
    if risk_halt and not any(i.priority == "DON'T" and i.category == "风控" for i in items):
        items.insert(0, ActionItem(
            priority="DON'T", category="风控", target="全市场",
            instruction="风控冻结中，暂停所有新开仓操作",
            source="Orchestrator",
        ))
        risk_status = "HALT"

    return ActionSummary(
        date=date,
        phase=phase,
        items=items,
        risk_status=risk_status,
    )


def _build_after_hours_items(hyp: dict | None) -> list[ActionItem]:
    """盘后：从结构假设卡提取明日操作方向。"""
    if not hyp:
        return []
    items = []
    conf_label = hyp.get("confidence_label", "MEDIUM")
    st = hyp.get("structure_type", "")
    guess = hyp.get("guess", "")

    if st and guess:
        items.append(ActionItem(
            priority="WATCH", category="观察", target="全市场",
            instruction=f"明日结构预判：{st}。{guess}",
            confidence_label=conf_label,
            source="ReviewAgent",
        ))
    return items


def _build_auction_items(verdict: dict | None) -> list[ActionItem]:
    """竞价：从验证裁决提取开仓许可。"""
    if not verdict:
        return []
    items = []
    result = verdict.get("result", "")
    stage = verdict.get("stage", "auction")

    if result == "confirmed":
        items.append(ActionItem(
            priority="DO", category="开仓", target="观察池标的",
            instruction="竞价验证通过，可按预案执行开仓",
            confidence_label="HIGH",
            source="AuctionAgent",
        ))
    elif result == "falsified":
        items.append(ActionItem(
            priority="DON'T", category="开仓", target="全市场",
            instruction="竞价验证未通过，暂停开仓等待盘中确认",
            source="AuctionAgent",
        ))
    else:  # pending
        items.append(ActionItem(
            priority="WATCH", category="观察", target="全市场",
            instruction="竞价验证待定，等待开盘30分钟确认",
            source="AuctionAgent",
        ))
    return items


def _build_open_verify_items(verdict: dict | None, holdings: list | None) -> list[ActionItem]:
    """开盘验证：确认/证伪结构。"""
    if not verdict:
        return []
    items = []
    result = verdict.get("result", "")

    if result == "confirmed":
        items.append(ActionItem(
            priority="DO", category="开仓", target="观察池标的",
            instruction="开盘30分钟验证通过，结构确认，可执行预案",
            confidence_label="HIGH",
            source="Open30Agent",
        ))
    elif result == "falsified":
        items.append(ActionItem(
            priority="DON'T", category="开仓", target="全市场",
            instruction="开盘30分钟证伪结构，禁止新开仓",
            source="Open30Agent",
        ))
        if holdings:
            items.append(ActionItem(
                priority="WATCH", category="止损", target="持仓标的",
                instruction="结构被证伪，检查持仓是否需要减仓",
                source="Open30Agent",
            ))
    return items


def _build_intraday_items(events: list | None) -> list[ActionItem]:
    """盘中：从 sentinel 告警提取行动项。"""
    if not events:
        return []
    items = []
    for evt in events:
        if isinstance(evt, dict):
            conclusion = evt.get("conclusion", "")
            code = evt.get("code", "全市场")
            evidence = evt.get("evidence", [])
        else:
            conclusion = getattr(evt, "conclusion", "")
            code = getattr(evt, "code", "全市场") or "全市场"
            evidence = getattr(evt, "evidence", [])

        if conclusion in ("bull_trap",):
            items.append(ActionItem(
                priority="DON'T", category="开仓", target=code or "全市场",
                instruction="诱多嫌疑：暂停跟仓，等待量价确认",
                source="IntradaySentinel",
            ))
        elif conclusion in ("bear_trap",):
            items.append(ActionItem(
                priority="DON'T", category="止损", target=code or "全市场",
                instruction="诱空嫌疑：暂不追跌，等待收回确认",
                source="IntradaySentinel",
            ))
        elif conclusion == "style_shift":
            items.append(ActionItem(
                priority="DON'T", category="风控", target="全市场",
                instruction="风格切换告警：暂停观察池开仓，转人工复核新结构",
                source="IntradaySentinel",
            ))
        elif conclusion == "accelerate":
            items.append(ActionItem(
                priority="DO", category="做T", target="持仓标的",
                instruction="加速行情：禁止反T（卖出做T），可做正T",
                source="IntradaySentinel",
            ))
        elif conclusion == "retreat":
            items.append(ActionItem(
                priority="DON'T", category="做T", target="持仓标的",
                instruction="退潮行情：禁止正T（买入做T），可做反T减仓",
                source="IntradaySentinel",
            ))
    return items


def _build_t_window_items(intent: dict | None, risk_halt: bool) -> list[ActionItem]:
    """做T窗口：从 TradeIntent 提取操作建议。"""
    if not intent:
        return []
    if risk_halt:
        return []  # 风控冻结时不出做T建议

    items = []
    direction = intent.get("direction") or intent.get("type", "")
    code = (intent.get("target") or {}).get("code", "") if isinstance(intent.get("target"), dict) else intent.get("code", "")
    size = intent.get("size_ratio", 0)
    approved = intent.get("risk_approved", False)

    if approved and direction:
        action_word = "买入" if "buy" in direction.lower() else "卖出"
        items.append(ActionItem(
            priority="DO", category="做T", target=code or "持仓标的",
            instruction=f"做T建议：{action_word}，仓位比例{size:.0%}，已通过风控",
            confidence_label="HIGH",
            source="TTradingAgent",
        ))
    elif not approved:
        items.append(ActionItem(
            priority="DON'T", category="做T", target=code or "持仓标的",
            instruction="做T建议被风控否决，不执行",
            source="RiskAgent",
        ))
    return items
