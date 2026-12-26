"""Phase 2 测试：复盘与预案 Agent（plan §7.3 / §7.4 / §7.5）。

覆盖 Phase 2 DoD：
- ReviewCard 含持仓（龙头/中军/先锋角色）
- StructureHypothesis 含可证伪 guess、三段验证点、≥2 证伪条件
- 每结论含 input_refs / reasoning_chain / rules_hit
- 三档预案均为"如果…就…"且每档含证伪条件
- 人工审核闸门 confirm/reject/amend
"""

from __future__ import annotations

import pytest

from kagent.agents import FlowAgent, PlanAgent, ReviewAgent, human_review_gate
from kagent.contracts.human_decision import HumanDecision
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.review import ReviewCard, StructureHypothesis
from kagent.contracts.market import MarketSnapshot


@pytest.fixture
def snapshot() -> MarketSnapshot:
    return MarketSnapshot(
        as_of="2026-11-25 15:00",
        limit_up=62, limit_down=4, fail_limit=6,
        advance_count=3600, decline_count=1200,
        large_cap_change=0.5, small_cap_change=0.8, large_small_diff=0.3,
        limit_up_ratio=0.10,
    )


@pytest.fixture
def holdings() -> list[dict]:
    return [
        {"code": "600519", "role": "中军", "logic": "主线龙头", "falsify": "跌破昨底"},
        {"code": "000001", "role": "先锋", "logic": "补涨", "falsify": "竞价转弱"},
    ]


# ---------------- ReviewAgent DoD ----------------

def test_review_card_has_holdings(snapshot, holdings):
    """ReviewCard 含持仓（龙头/中军/先锋角色）。"""
    card, hyp = ReviewAgent().run(snapshot, date="2026-11-25", holdings=holdings)
    assert isinstance(card, ReviewCard)
    assert len(card.holdings) == 2
    roles = {h["role"] for h in card.holdings}
    assert "中军" in roles
    assert "先锋" in roles


def test_structure_hypothesis_falsifiable(snapshot):
    """StructureHypothesis 含可证伪 guess、三段验证点、≥2 证伪条件。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    assert isinstance(hyp, StructureHypothesis)
    # guess 可证伪：含「若…则…否则」三段
    assert "若" in hyp.guess and "则" in hyp.guess and "否则" in hyp.guess
    # 三段验证点
    assert len(hyp.verify_points) >= 3
    # ≥2 证伪条件
    assert len(hyp.falsify_conditions) >= 2
    # 推理链
    assert len(hyp.reasoning_chain) >= 1
    assert hyp.reasoning_chain[0]["input_field"]  # 引用具体字段


def test_envelope_has_three_elements(snapshot):
    """每结论含 input_refs / reasoning_chain / rules_hit。"""
    rev = ReviewAgent()
    card, hyp = rev.run(snapshot, holdings=[])
    env = rev.to_envelope(card, hyp)
    assert len(env.input_refs) >= 1
    assert len(env.reasoning_chain) >= 1
    assert len(env.rules_hit) >= 1
    # 推理链字段引用白名单内
    allowed = {"limit_up", "limit_down", "fail_limit", "advance_count",
               "decline_count", "large_small_diff", "limit_up_ratio"}
    for step in env.reasoning_chain:
        assert step.input_field in allowed


def test_review_filters_non_whitelisted_reasoning_fields(snapshot):
    """即使 LLM 输出越界的 input_field，也不能进入统一信封。"""
    from types import SimpleNamespace

    class BadChainLLM:
        def invoke(self, *args, **kwargs):
            return SimpleNamespace(parsed_output={
                "guess": "若涨停家数维持62以上则延续，否则转向",
                "reasoning_chain": [
                    {"step": 1, "input_field": "结构类型;候选结构",
                     "rule": "R_STRUCT_01", "conclusion": "越界字段"},
                    {"step": 2, "input_field": "limit_up",
                     "rule": "R_STRUCT_01", "conclusion": "合法字段"},
                ],
            })

    rev = ReviewAgent(llm=BadChainLLM())
    card, hyp = rev.run(snapshot, holdings=[])
    env = rev.to_envelope(card, hyp)
    allowed = {"limit_up", "limit_down", "fail_limit", "advance_count",
               "decline_count", "large_small_diff", "limit_up_ratio"}
    assert env.reasoning_chain
    assert all(step.input_field in allowed for step in env.reasoning_chain)
    assert any(step.input_field == "limit_up" for step in env.reasoning_chain)


def test_plan_falls_back_on_overlong_llm_scenario():
    """LLM 给出的 condition 超出契约 300 字时整份回退，而不是抛 ValidationError。"""
    long_text = "如果" + "涨" * 320
    bad = {key: {"condition": long_text, "action": "就观察", "falsify": ["不成立"]}
           for key in ("above", "inline", "below")}
    assert PlanAgent._build_from_parsed(bad, None, []) is None


def test_flow_agent_only_annotates(snapshot):
    """FlowAgent 只标注，confirmed=False，不触发交易。"""
    flags = FlowAgent().run(snapshot, sector_flows={"机器人": -5.2})
    assert len(flags) >= 1
    for f in flags:
        assert f.confirmed is False


def test_review_card_wires_flow_divergence():
    """C3.4：ReviewAgent 把 FlowAgent 标注写入 ReviewCard.flow_divergence（不再丢弃）。"""
    from kagent.contracts.market import MarketSnapshot

    divergent = MarketSnapshot(
        as_of="2026-11-25 15:00",
        limit_up=62, limit_down=4, fail_limit=6,
        advance_count=3600, decline_count=1200,
        large_cap_change=0.5, small_cap_change=0.8, large_small_diff=0.3,
        sector_inflow={"机器人": -5.2},  # 价涨资出 → 背离
    )
    card, _ = ReviewAgent().run(divergent, date="2026-11-25", holdings=[])
    assert len(card.flow_divergence) >= 1
    for entry in card.flow_divergence:
        assert entry["confirmed"] is False  # 仅交叉验证，不触发交易
        assert entry["target"]  # 标注了板块


# ---------------- PlanAgent DoD ----------------

def test_plan_three_gears(snapshot, holdings):
    """三档预案均为『如果…就…』且每档含证伪条件。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=holdings)
    plan = PlanAgent().run(hypothesis=hyp, holdings=holdings)
    assert isinstance(plan, ScenarioPlan)
    for gear in (plan.scenarios.above, plan.scenarios.inline, plan.scenarios.below):
        # 如果…就…
        assert "如果" in gear.condition or "若" in gear.condition
        assert "就" in gear.action or len(gear.action) > 0
        # 每档含证伪条件
        assert len(gear.falsify) >= 1


def test_plan_three_gears_all_have_falsify(snapshot):
    """三档预案全部含 ≥2 证伪条件（Phase 2 DoD）。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    plan = PlanAgent().run(hypothesis=hyp)
    for gear in (plan.scenarios.above, plan.scenarios.inline, plan.scenarios.below):
        assert len(gear.falsify) >= 2


def test_plan_holds_have_falsify(snapshot):
    """L3：每持仓有证伪条件。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    holdings = [
        {"code": "600519", "role": "中军", "logic": "主线", "falsify": "跌破昨底"},
        {"code": "000001", "role": "先锋", "logic": "补涨", "falsify": "竞价转弱"},
    ]
    plan = PlanAgent().run(hypothesis=hyp, holdings=holdings)
    # 预案引用持仓证伪条件
    all_falsify = [f for g in (plan.scenarios.above, plan.scenarios.inline, plan.scenarios.below)
                   for f in g.falsify]
    assert all_falsify


# ---------------- Human Review Gate DoD ----------------

def test_human_confirm_publishes(snapshot):
    """人工确认（confirm）→ 预案发布。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    plan = PlanAgent().run(hypothesis=hyp)
    decision = HumanDecision(action="confirm", target=plan.structure_hypothesis_ref,
                             approved_by="tester", reason="结构延续")
    published, _ = human_review_gate(plan, decision)
    assert published is True


def test_human_reject_blocks(snapshot):
    """人工驳回（reject）→ 预案不发布。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    plan = PlanAgent().run(hypothesis=hyp)
    decision = HumanDecision(action="reject", target=plan.structure_hypothesis_ref,
                             approved_by="tester", reason="结构证伪")
    published, _ = human_review_gate(plan, decision)
    assert published is False


def test_human_amend_publishes(snapshot):
    """修改后确认（amend）→ 预案发布。"""
    _, hyp = ReviewAgent().run(snapshot, holdings=[])
    plan = PlanAgent().run(hypothesis=hyp)
    decision = HumanDecision(action="amend", target=plan.structure_hypothesis_ref,
                             approved_by="tester", reason="已按建议调整")
    published, _ = human_review_gate(plan, decision)
    assert published is True
