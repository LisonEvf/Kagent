"""C13 端到端：完整交易日闭环（plan §5.1 / §9 / 主链打通）。

驱动 orchestrator 状态机
``IDLE → AFTER_HOURS → PLAN_READY → PREMARKET → AUCTION → OPEN_VERIFY
      → INTRADAY → T_WINDOW → CLOSE``，验证「数据可信 → 规则判定 → 三段验证
→ 徽章回写 → 记忆落库」整条主链，以及 C13 三条条件边（A-05 / A-06 / A-07）
与 R8、B5（资金流不进触发）。

三段验证裁决确定性与结构类型无关（Open30Agent 按 ``threshold_config``
`open30.sector_limit_up.{structure}` 取阈值，grouping=6 / trend_continuation=4 /
speculation=不适用；炸板率默认 0.25），故：
- sector_limit_up=9 对任意结构均 confirmed；
- sector_limit_up=0 且 fail_limit_rate=0.30 对任意结构均 falsified。
"""

from __future__ import annotations

from kagent.agents.orchestrator import invoke_orchestrator
from kagent.contracts.market import FlowDivergence, SectorAnomaly


# ─────────────── 辅助 ───────────────

def _base(trade_date: str = "2026-11-25", *, human_confirm: bool = True,
          holdings: list | None = None) -> dict:
    """完整交易日初始状态（A-07：默认已人工确认预案）。"""
    return {
        "phase": "IDLE",
        "trade_date": trade_date,
        "human_confirm": human_confirm,
        "market_snapshot": {},                       # 空快照 → AFTER_HOURS 降级生成假设卡
        "holdings": holdings or [],
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
    }


def _confirmed_verdict_inputs() -> dict:
    """开盘 confirmed（对任意结构类型）：涨停 9≥阈值、封板不晚、炸板率低、非主线强。"""
    return {
        "sector_limit_up": 9,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.10,
        "advance_non_main": 150.0,
    }


def _falsified_verdict_inputs() -> dict:
    """开盘 falsified（对任意结构类型）：涨停 0<阈值、炸板率 30%>25%。"""
    return {
        "sector_limit_up": 0,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.30,
        "advance_non_main": 150.0,
    }


# ─────────────── 情景 A：竞价 pending → 开盘 confirmed → 盘中不触发 → 收盘 ✅ ───────────────

def test_scenario_a_confirmed():
    """情景 A：抱团延续。竞价数据缺失记 pending；开盘 confirmed；无盘中事件。

    徽章 100% 来自 verification_records（C11）：open30 最新且 confirmed → ✅。
    """
    state = _base("2026-11-25")
    # 竞价：2 点缺失 → pending（不阻断，也不影响徽章——开盘为最新）
    state.update({
        "auction_leader_open_pct": None,
        "auction_volume_ratio": None,
        "yesterday_limit_premium": {"avg_premium": 2.0},
        "sector_high_open_ratio": 0.6,
    })
    # 开盘：confirmed
    state.update(_confirmed_verdict_inputs())

    out = invoke_orchestrator(state)

    assert out["phase"] == "CLOSE"                 # 完整闭环终止于收盘
    assert out.get("risk_halt") is False           # 无 R8 / 无 STYLE_SHIFT
    assert out.get("overall_badge") == "confirmed"  # ✅ 三段验证收口
    assert "journal_entry" in out                  # 记忆落库（日志必记）
    assert "deviation_records" in out


# ─────────────── 情景 B：竞价 falsified → 开盘 falsified → R8 拦截 → 收盘 ❌ ───────────────

def test_scenario_b_r8_falsify():
    """情景 B：竞价高开无量 falsified → 开盘板块 9→3、炸板 falsified。

    持仓 + 开盘证伪 → C13/R8 风险冻结（RISK_HALT，仅减仓建议）；徽章 ❌。
    """
    holdings = [{"code": "600588", "name": "用友网络",
                 "avg_price": 40.0, "position_pct": 0.3}]
    state = _base("2026-11-26", holdings=holdings)
    # 竞价：高开但无量 → falsified
    state.update({
        "auction_leader_open_pct": 4.0,
        "auction_volume_ratio": 0.8,
        "yesterday_limit_premium": {"avg_premium": 2.0},
        "sector_high_open_ratio": 0.7,
    })
    # 开盘：falsified
    state.update(_falsified_verdict_inputs())

    out = invoke_orchestrator(state)

    assert out["phase"] == "CLOSE"
    assert out.get("risk_halt") is True          # R8：开盘证伪且持仓 → 冻结
    assert out.get("overall_badge") == "falsified"  # ❌ 最新（open30）证伪
    # 伪造成像：原假设卡保留（不删除），此处仅当日卡 ❌


# ─────────────── 情景 C：双维度 STYLE_SHIFT（资金仅交叉验证）→ RISK_HALT ───────────────

def test_scenario_c_style_shift():
    """情景 C：竞价+开盘 confirmed；盘中结构 ≥3 异动 + 大小盘背离 ≥30min → 双维度 STYLE_SHIFT。

    触发后经 A-06 进 RISK_HALT；资金背离只进 flow_crosscheck，**不参与触发**（B5）。
    """
    state = _base("2026-11-27")
    state.update({
        "auction_leader_open_pct": 3.0,
        "auction_volume_ratio": 1.4,
        "yesterday_limit_premium": {"avg_premium": 2.0},
        "sector_high_open_ratio": 0.6,
    })
    state.update(_confirmed_verdict_inputs())
    # 盘中：结构维度（4≥3）+ 资金维度（35≥30，纯行情）
    state["sector_anomalies"] = [
        SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4),
    ]
    state["size_bias_minutes"] = 35
    state["divergences"] = [
        FlowDivergence(code="半导体", name="半导体",
                       type="price_up_flow_out", confirmed=True),
    ]

    out = invoke_orchestrator(state)

    assert out["phase"] == "CLOSE"
    assert out.get("risk_halt") is True          # 双维度 STYLE_SHIFT → RISK_HALT（A-06）
    # 资金背离不进触发：仅尺寸背离触发，divergence 仅交叉验证
    assert out.get("overall_badge") == "confirmed"  # 三段验证仍 confirmed（intraday 不写徽章）


# ─────────────── A-05：成本超限强制 CLOSE ───────────────

def test_a05_cost_budget_forces_close():
    """A-05：cost_used > budget_tokens → PLAN_READY 后强制 CLOSE（不进入盘前）。"""
    state = _base("2026-11-28")
    state["cost_used"] = 100.0
    state["budget_tokens"] = 50
    # 即便盘前/竞价数据齐全，成本超限仍强制收口
    state.update(_confirmed_verdict_inputs())

    out = invoke_orchestrator(state)

    assert out["phase"] == "CLOSE"
    assert out.get("risk_halt") is False


# ─────────────── A-07：预案未人工确认 → 阻塞于 PLAN_READY ───────────────

def test_a07_human_confirm_blocks():
    """A-07：human_confirm=False → 停留 PLAN_READY（不进入 PREMARKET）。"""
    state = _base("2026-11-29", human_confirm=False)
    state.update(_confirmed_verdict_inputs())

    out = invoke_orchestrator(state)

    assert out["phase"] == "PLAN_READY"          # 阻塞，未到达 CLOSE
    assert "auction_verdict" not in out          # 未进入 AUCTION


# ─────────────── B5：仅资金背离不触发 STYLE_SHIFT ───────────────

def test_b5_divergence_only_no_risk_halt():
    """B5：仅给资金背离（无尺寸背离、无板块异动）→ 不触发 STYLE_SHIFT / risk_halt。

    资金流只进 flow_crosscheck，绝不进入触发条件（§15.7 铁律）。
    """
    state = _base("2026-11-30")
    state.update(_confirmed_verdict_inputs())
    state["divergences"] = [
        FlowDivergence(code="半导体", name="半导体",
                       type="price_up_flow_out", confirmed=True),
    ]
    # 无 sector_anomalies、无 size_bias_minutes

    out = invoke_orchestrator(state)

    assert out["phase"] == "CLOSE"
    assert out.get("risk_halt") is False         # 纯资金背离不触发


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
