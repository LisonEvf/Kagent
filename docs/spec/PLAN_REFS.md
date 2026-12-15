# plan §X 引用索引

> 由 `python -m scripts.plan_refs --write` 生成，请勿手改。
> 生成时间：2026-12-15 10:24

## 这是什么

`docs/plan.md` 已在 `f3fcd0f` 删除，但代码里仍有大量 `plan §X` 引用。
这些引用是**设计溯源注释**（「这个字段照哪份规格做的」），本身有价值，
不能简单删掉。这份索引把它们全部列出来，并标明**在存档里能不能查到**。

## 覆盖情况

- 引用的 § 编号：**101** 个，共 **521** 处
- 在 `docs/spec/plan_v1.md` 中可查到：**386** 处（74%）
- **查不到（lost）**：**135** 处，涉及 51 个编号

> ⚠️ 存档是从 git 历史恢复的**旧版** plan，**不代表当前规范**。
> 约一半引用指向的是更新版本，那份文档已经无法恢复。
> 所以本索引的目标不是「让每条引用都能解析」，而是**把亏损量化并锁定**，
> 防止继续增加新的悬空引用。

## 按编号列出

| § | 引用数 | 可查 | 主要引用位置 |
|---|---|---|---|
| §0 | 52 | ✅ | `docs/Kagent-教学评析.md`<br>`docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md` |
| §5.2 | 23 | ✅ | `docs/contracts/index.md`<br>`kagent/agents/flow.py`<br>`kagent/agents/journal.py` |
| §7.1 | 21 | ✅ | `docs/contracts/index.md`<br>`kagent/agents/badge.py`<br>`kagent/contracts/base.py` |
| §5.4 | 20 | ❌ lost | `kagent/jobs.py`<br>`kagent/runtime/__init__.py`<br>`kagent/runtime/driver.py` |
| §7.5 | 20 | ✅ | `kagent/agents/badge.py`<br>`kagent/agents/orchestrator.py`<br>`kagent/agents/review_gate.py` |
| §5.1 | 17 | ✅ | `kagent/agents/event_dedup.py`<br>`kagent/agents/orchestrator.py`<br>`kagent/agents/state.py` |
| §3.2 | 16 | ✅ | `kagent/contracts/market.py`<br>`kagent/data/adapter.py`<br>`kagent/data/normalize.py` |
| §9 | 16 | ✅ | `docs/RETROSPECTIVE.md`<br>`kagent/agents/journal.py`<br>`kagent/agents/orchestrator.py` |
| §16.12 | 13 | ❌ lost | `kagent/agents/journal.py`<br>`kagent/agents/open30.py`<br>`kagent/agents/plan.py` |
| §1.2 | 12 | ✅ | `docs/ANALYSIS_WIRING_STATUS.md`<br>`kagent/agents/flow.py`<br>`kagent/api/app.py` |
| §16.6 | 12 | ✅ | `docs/contracts/index.md`<br>`docs/generate_contract_schemas.py`<br>`kagent/__init__.py` |
| §6.2 | 12 | ✅ | `kagent/agents/auction.py`<br>`kagent/agents/open30.py`<br>`kagent/agents/sentinel.py` |
| §16.3 | 10 | ✅ | `kagent/agents/auction.py`<br>`kagent/agents/flow.py`<br>`kagent/agents/journal.py` |
| §5 | 10 | ✅ | `docs/MIGRATION_LANGGRAPH.md`<br>`docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md` |
| §13.10 | 9 | ❌ lost | `kagent/contracts/chart.py`<br>`kagent/contracts/market.py`<br>`kagent/contracts/t_trading.py` |
| §3 | 9 | ✅ | `docs/MIGRATION_LANGGRAPH.md`<br>`kagent/scanner_core/features/__init__.py`<br>`kagent/strategy/gating.py` |
| §6.1 | 9 | ✅ | `kagent/contracts/base.py`<br>`kagent/live/service.py`<br>`kagent/rules/engine.py` |
| §7 | 9 | ✅ | `docs/Kagent-教学评析.md`<br>`docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md` |
| §15.7 | 8 | ✅ | `kagent/agents/sentinel.py`<br>`kagent/contracts/intraday.py`<br>`tests/test_e2e_day.py` |
| §7.3 | 8 | ✅ | `kagent/agents/auction.py`<br>`kagent/agents/open30.py`<br>`kagent/agents/orchestrator.py` |
| §7.4 | 8 | ✅ | `docs/contracts/index.md`<br>`kagent/agents/event_dedup.py`<br>`kagent/agents/orchestrator.py` |
| §12.6 | 7 | ❌ lost | `kagent/agents/risk.py`<br>`kagent/rules/quality_gate.py`<br>`kagent/rules/thresholds.py` |
| §16.4.6 | 7 | ✅ | `kagent/agents/journal.py`<br>`kagent/agents/risk.py`<br>`tests/test_phase6.py` |
| §16.5 | 7 | ✅ | `kagent/agents/conflict.py`<br>`kagent/contracts/llm.py`<br>`kagent/live/narrator.py` |
| §3.3 | 7 | ✅ | `kagent/contracts/market.py`<br>`kagent/data/adapter.py`<br>`kagent/data/jobs/__init__.py` |
| §8.1 | 7 | ✅ | `docs/MIGRATION_LANGGRAPH.md`<br>`tests/probes/__init__.py`<br>`tests/probes/probe_llm.py` |
| §16.1 | 6 | ✅ | `kagent/agents/conflict.py`<br>`kagent/agents/review.py`<br>`kagent/llm/client.py` |
| §1 | 5 | ✅ | `docs/ARCH_MERMAID.md`<br>`kagent/ivchannel/__init__.py`<br>`kagent/scanner_core/features/__init__.py` |
| §12.2 | 5 | ❌ lost | `kagent/agents/auction.py`<br>`kagent/agents/event_dedup.py`<br>`kagent/contracts/verification.py` |
| §13.9 | 5 | ❌ lost | `kagent/contracts/intraday.py`<br>`kagent/memory/__init__.py`<br>`kagent/memory/store.py` |
| §16.7 | 5 | ✅ | `kagent/agents/event_dedup.py`<br>`kagent/config.py`<br>`kagent/contracts/llm.py` |
| §5.3 | 5 | ✅ | `kagent/contracts/market.py`<br>`kagent/data/adapter.py`<br>`kagent/runtime/driver.py` |
| §7.8 | 5 | ✅ | `kagent/agents/orchestrator.py`<br>`kagent/agents/premarket.py`<br>`kagent/contracts/journal.py` |
| §7.9 | 5 | ✅ | `kagent/agents/journal.py`<br>`kagent/agents/t_trading.py`<br>`kagent/contracts/divergence.py` |
| §16 | 4 | ❌ lost | `kagent/config.py`<br>`kagent/live/judgements.py`<br>`kagent/live/service.py` |
| §16.10 | 4 | ✅ | `kagent/agents/badge.py`<br>`kagent/live/narrator.py`<br>`kagent/llm/client.py` |
| §6.3 | 4 | ✅ | `kagent/agents/risk.py`<br>`kagent/contracts/market.py`<br>`tests/test_phase3.py` |
| §7.2 | 4 | ✅ | `kagent/contracts/market.py`<br>`kagent/contracts/review.py`<br>`kagent/rsi/contracts.py` |
| §7.7 | 4 | ✅ | `kagent/agents/risk.py`<br>`kagent/api/app.py`<br>`kagent/contracts/plan.py` |
| §8.1.2 | 4 | ❌ lost | `kagent/data/adapter.py`<br>`kagent/data/enums.py`<br>`kagent/data/health.py` |
| §10 | 3 | ✅ | `kagent/live/t1.py`<br>`kagent/scanner_core/rules.py`<br>`tests/conftest.py` |
| §16.2 | 3 | ✅ | `kagent/llm/client.py`<br>`kagent/llm/gateway.py` |
| §16.4.3 | 3 | ✅ | `kagent/agents/plan.py`<br>`kagent/agents/review_gate.py`<br>`kagent/contracts/human_decision.py` |
| §16.4.5 | 3 | ✅ | `kagent/agents/auction.py`<br>`kagent/agents/open30.py`<br>`tests/test_phase3.py` |
| §2 | 3 | ✅ | `kagent/contracts/iv.py`<br>`kagent/scanner_core/features/__init__.py` |
| §2.11 | 3 | ❌ lost | `docs/Kagent-教学评析.md` |
| §4.6 | 3 | ❌ lost | `docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md`<br>`scripts/test_gate.py` |
| §6 | 3 | ✅ | `docs/MIGRATION_LANGGRAPH.md`<br>`docs/REMEDIATION_PLAN.md`<br>`kagent/rules/__init__.py` |
| §7.10 | 3 | ✅ | `kagent/agents/flow.py`<br>`kagent/contracts/divergence.py`<br>`kagent/contracts/market.py` |
| §7.11 | 3 | ✅ | `kagent/contracts/intraday.py`<br>`kagent/contracts/journal.py`<br>`tests/test_contracts_plan_examples.py` |
| §1.2.3 | 2 | ❌ lost | `kagent/config.py`<br>`kagent/data/enums.py` |
| §1.3.2 | 2 | ❌ lost | `tests/test_shadow_live.py` |
| §1.3.3 | 2 | ❌ lost | `tests/test_shadow_live.py` |
| §10.3.1 | 2 | ❌ lost | `kagent/analysis/sentiment_cycle.py`<br>`tests/test_sentiment_cycle.py` |
| §10.3.2 | 2 | ❌ lost | `kagent/analysis/similar_days.py`<br>`tests/test_similar_days.py` |
| §10.3.3 | 2 | ❌ lost | `kagent/analysis/cross_market.py`<br>`tests/test_cross_market.py` |
| §10.3.4 | 2 | ❌ lost | `kagent/analysis/order_book.py`<br>`tests/test_order_book.py` |
| §13.4 | 2 | ❌ lost | `kagent/contracts/verification.py`<br>`kagent/runtime/driver.py` |
| §15.1 | 2 | ✅ | `kagent/prompts/registry.py` |
| §16.4 | 2 | ✅ | `kagent/prompts/__init__.py`<br>`kagent/prompts/registry.py` |
| §16.4.4 | 2 | ✅ | `kagent/agents/premarket.py`<br>`kagent/contracts/premarket.py` |
| §3.1 | 2 | ✅ | `kagent/data/adapter.py`<br>`kagent/scanner_core/features/__init__.py` |
| §4.3 | 2 | ❌ lost | `docs/RETROSPECTIVE.md`<br>`kagent/scanner_core/rules.py` |
| §4.4 | 2 | ❌ lost | `docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md` |
| §5.5 | 2 | ❌ lost | `kagent/api/event_bus.py` |
| §7.3.3 | 2 | ❌ lost | `kagent/contracts/action.py`<br>`kagent/metrics/action_builder.py` |
| §7.6 | 2 | ✅ | `kagent/contracts/review.py`<br>`kagent/contracts/signal.py` |
| §8 | 2 | ❌ lost | `docs/REMEDIATION_PLAN.md`<br>`docs/RETROSPECTIVE.md` |
| §8.3.1 | 2 | ❌ lost | `kagent/analysis/echelon.py`<br>`tests/test_echelon.py` |
| §8.3.2 | 2 | ❌ lost | `kagent/analysis/trailing_stop.py`<br>`tests/test_trailing_stop.py` |
| §8.3.3 | 2 | ❌ lost | `kagent/analysis/auction_trend.py`<br>`tests/test_auction_trend.py` |
| §8.3.4 | 2 | ❌ lost | `kagent/analysis/position_sizing.py`<br>`tests/test_position_sizing.py` |
| §9.3.1 | 2 | ❌ lost | `kagent/analysis/premium_grouped.py`<br>`tests/test_premium_grouped.py` |
| §9.3.2 | 2 | ❌ lost | `kagent/analysis/large_order.py`<br>`tests/test_large_order.py` |
| §9.3.3 | 2 | ❌ lost | `kagent/analysis/sector_rotation.py`<br>`tests/test_sector_rotation.py` |
| §9.3.4 | 2 | ❌ lost | `kagent/analysis/coupling.py`<br>`tests/test_coupling.py` |
| §1.6 | 1 | ❌ lost | `docs/Kagent-教学评析.md` |
| §11 | 1 | ✅ | `tests/test_iv_snapshot.py` |
| §13.1 | 1 | ❌ lost | `kagent/contracts/market.py` |
| §13.11 | 1 | ❌ lost | `kagent/memory/postgres_store.py` |
| §13.2 | 1 | ❌ lost | `kagent/contracts/review.py` |
| §13.3 | 1 | ❌ lost | `kagent/contracts/plan.py` |
| §13.5 | 1 | ❌ lost | `kagent/contracts/signal.py` |
| §13.6 | 1 | ❌ lost | `kagent/contracts/risk.py` |
| §13.7 | 1 | ❌ lost | `kagent/contracts/journal.py` |
| §13.8 | 1 | ❌ lost | `kagent/contracts/divergence.py` |
| §16.4.2 | 1 | ✅ | `kagent/agents/review.py` |
| §16.9 | 1 | ✅ | `kagent/prompts/registry.py` |
| §2.4 | 1 | ❌ lost | `kagent/scanner_core/features/__init__.py` |
| §2.6 | 1 | ❌ lost | `docs/Kagent-教学评析.md` |
| §3.3.2 | 1 | ❌ lost | `kagent/metrics/calibration.py` |
| §3.4 | 1 | ✅ | `docs/MIGRATION_LANGGRAPH.md` |
| §4 | 1 | ✅ | `docs/REMEDIATION_PLAN.md` |
| §4.1 | 1 | ❌ lost | `docs/REMEDIATION_PLAN.md` |
| §4.3.1 | 1 | ❌ lost | `kagent/live/deviation.py` |
| §4.5 | 1 | ❌ lost | `kagent/strategy/plan_source.py` |
| §7.12 | 1 | ❌ lost | `kagent/contracts/t_trading.py` |
| §7.3.1 | 1 | ❌ lost | `kagent/metrics/confidence_translate.py` |
| §7.3.2 | 1 | ❌ lost | `kagent/metrics/evidence_render.py` |
| §7.3.4 | 1 | ❌ lost | `kagent/contracts/plan.py` |
| §7.3.5 | 1 | ❌ lost | `kagent/live/monitor.py` |

## lost 清单（存档里查不到的编号）

这些编号指向的规格已在历史中丢失。若要消除，只能逐条把注释
改写成人话或指向 DECISIONS 条目 —— 那是逐文件的活。

- §1.2.3（2 处）
- §1.3.2（2 处）
- §1.3.3（2 处）
- §1.6（1 处）
- §10.3.1（2 处）
- §10.3.2（2 处）
- §10.3.3（2 处）
- §10.3.4（2 处）
- §12.2（5 处）
- §12.6（7 处）
- §13.1（1 处）
- §13.10（9 处）
- §13.11（1 处）
- §13.2（1 处）
- §13.3（1 处）
- §13.4（2 处）
- §13.5（1 处）
- §13.6（1 处）
- §13.7（1 处）
- §13.8（1 处）
- §13.9（5 处）
- §16（4 处）
- §16.12（13 处）
- §2.11（3 处）
- §2.4（1 处）
- §2.6（1 处）
- §3.3.2（1 处）
- §4.1（1 处）
- §4.3（2 处）
- §4.3.1（1 处）
- §4.4（2 处）
- §4.5（1 处）
- §4.6（3 处）
- §5.4（20 处）
- §5.5（2 处）
- §7.12（1 处）
- §7.3.1（1 处）
- §7.3.2（1 处）
- §7.3.3（2 处）
- §7.3.4（1 处）
- §7.3.5（1 处）
- §8（2 处）
- §8.1.2（4 处）
- §8.3.1（2 处）
- §8.3.2（2 处）
- §8.3.3（2 处）
- §8.3.4（2 处）
- §9.3.1（2 处）
- §9.3.2（2 处）
- §9.3.3（2 处）
- §9.3.4（2 处）