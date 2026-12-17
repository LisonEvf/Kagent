# 强弱 v2 · W4 验收记录（统一市场读数与不确定性语义）

日期：2026-12-17 · 范围：W4；**未做 W5+，未调原阈值以改善结果，自动分配仍关闭**。

## 1. 一个市场读数，不再几个「强」互相打架

新增 `kagent/live/market_read.py`（`market-read-v1`），只做**并列事实读数**：

| 维度 | 内容 | 未知时的行为 |
|---|---|---|
| `breadth` 宽度 | n / 涨跌家数 / 涨跌停 / 炸板率 / 最高连板；`broad` / `mixed` / `narrow` | 空横截面 → `unknown`，不判弱 |
| `sentiment` 情绪阶段 | `phase` / `stage_level` / 每个条件的 `matched|not_matched|unavailable` | 缺关键输入 → `available=false`；无阶段命中 → `unknown` |
| `liquidity` 量能/流动性 | amount_yi / ratio / state；标注收盘全天口径 | 缺 ratio → `unknown` |
| `mainline_style` 主线 + 风格 | theme_lines 的主线线索（含 low_confidence 标记）+ 大小盘 spread/state | 无线索/风格未知 → `unknown` |

- 顶层有 `decision_entry="playbook"`、`is_decision=false`、`no_composite_score=true`，**没有综合总分或建议仓位**。
- `complete` 要四维全 available 才为 true；`missing` 列出具体缺的路径。
- `reference_only` 里才放 RuleEngine 结构标签参考 / 旧宽度标签，明确都不是决策入口。
- 已接入 snapshot、两处 bootstrap/`/market` 的 `market.market_read`，并写入每日 archive；
  `review_source.snapshot_digest` 与 `review_digest.compare` 把四维状态并排进历史对比
  （`market_read.breadth` 等，unknown/缺字段标 incomparable，不当作「变了」）。
  Frontend 的 `MarketPulse` 显示四维（主线/风格分列），没有把它们加权。

## 2. 结构标签：RuleEngine 是唯一来源，旧标签降级

- `service.classify_structure` **改名为** `legacy_breadth_label`；`classify_structure` 只留兼容别名。
- snapshot `structure.type` 现在来自 `RuleEngine.evaluate_all`（英文 code → 中文映射：reversal→撤退、
  range_bound→震荡、euphoria→情绪高潮、grouping→抱团、speculation→妖股炒作、chaos→混沌）；
  `decided_by="RuleEngine.evaluate_all"`、带 code/matched/basis/evidence_strength/missing_inputs，
  并标 `reference_only=true`。
- 旧宽度结果独立为 `snap.legacy_breadth_label`，`source="legacy_breadth_label"`、
  `reference_only=true`，不再决定 `structure.type`，更不影响动作。
- 修复：给 RuleEngine 的 `max_boards` 原恒传 0，改为 `max(boards_by_code.values())`（12-17 snapshot=4）；
  并传真实的 size_bias（small/large/spread）而不是 breadth 里不存在的 `large_chg`（原恒 0）。
- RuleEngine 的阈值全接 `threshold_config`：`rule.structure.*`（含绝对与 ratio 两套）；
  旧宽度标签阈值也集中到 `legacy_structure.*`，仍是 reference_only。实盘 `basis=ratio`
  （total_count=5581；RuleEngine 的占比分支优先）。
- 默认不再「其它=混沌」：旧宽度标签全不命中 → **震荡**；`混沌` 只在明确规则
  （`limit_up < 40` 且 `0.20 <= fail_rate < 0.25`）才命中；无 fail_rate 时不会走炸板率分支。
  RuleEngine 空横截面返回 `available=false`（结构类型用兜底 range_bound，不判撤退）。
- archive 新增保存 `market_read` / `sentiment` / `legacy_breadth_label`，判断卡也带
  `evidence_strength`，历史对比不只有旧结构名一个字段（旧卡仍保留兼容别名）。

## 3. 情绪周期：缺数据、未知、未命中都如实说

`kagent/analysis/sentiment_cycle.py`：

- `SentimentMetrics` 全部字段 `float | None = None`；`limit_down_seal` 不再由 wiring 填 0，
  wiring 传 None，并存在于 `degraded`。
- 条件三态：`matched` / `not_matched` / `unavailable`（`SentimentResult.conditions` + `missing_conditions`）。
  缺 seal 且 promotion>70 时 overheat 第一支路是 unavailable，不会被悄悄当 False；
  高优先级条件若无法判定，整体 phase 返回 `unknown` 而不是下一个档。
- 全部条件均 False → `unknown`；**没有默认 cooling 兜底**，cooling 必须显式命中
  （promotion<40 且 fail_rate>25）。
- `score` 删除，改 `stage_level: int | None`（0 ice / 1 warmup / 2 hot / 3 overheat / 4 cooling；仅阶段序码，不是概率）；
  description 不再写「建议降低仓位」等操作建议。
- 关键指标缺（promotion/loss/fail/up_ratio/streak）→ `available=false`；仅有 seal 缺失时
  `available=true + degraded=["limit_down_seal"] + partial=true`，并让条件列表显式 unavailable。
- `self_context` / `slot_conclusion` / `SelfContextPanel` 改读 `stage_level`；前端新增 phase `unknown`
  （未判定）。`SentimentLine` 用「层级」显示阶段序码，而不是 0-100 分。

## 4. evidence_strength 与风险偏好门控

- 判断卡新增 `evidence_strength`（=原 `confidence` 的值）与 `evidence_strength_prev/delta`；
  `confidence` 留兼容但标 `confidence_deprecated=true`。Regime 的 `to_dict` 同步加
  `evidence_strength`，`playbook` 文案改「证据分，不是概率」。
- UI 中 24 个文件的「置信/置信度」统一改为「证据分」；`types.gen.ts` 已由生成器重建。
- `gating` 优先读 `evidence_strength`（无则回退旧 confidence）；阈值/规则不变。
  Gate.to_dict 增 `rule_nature="risk_preference_rule"`、`statistical_probability=false`、
  note 说明：否决/观望是多张相关卡的风险偏好规则，不是独立统计投票/胜率。stance 仍由规则决定。
- 反向卡不再有 `confidence`：只留 `display_only=true` 的 `display_complement = 1−主卡evidence_strength`，
  文本明确「仅供展示，不是另一面胜率，不参与门控」。`api._revise_from_falsification` 同步加
  `evidence_strength` 显示互补（保留旧字段兼容）。

## 5. 2026-12-17 快照实测（重建 + concept refresh 后）

- 触发重建：`LiveMarketService().market_snapshot(force=True)`；刷新概念线
  `theme_lines_source.refresh_concept_lines(...)` 后再次 force；最终 quality=ok、主题线 18 条。
- **前（W3 snapshot）**：`structure.type=撤退`，`decided_by=classify_structure`，
  `sentiment.phase=cooling`，`score=40.0`，`metrics.limit_down_seal=0.0`（尽管 degraded 里写着缺）。
- **后**：`market_read` 四维 `breadth=mixed 宽度分化` / `sentiment=cooling 退潮` /
  `liquidity=neutral 量能中性`（amount 13604.2 亿、ratio 0.89）/ `mainline_style=observed 有主线线索`
  （18 条 theme lines：15 条低置信、3 条非低置信，其中 2 条命中主线条件）；
  `complete=true, missing=[]`，`decision_entry=playbook`、`no_composite_score=true`。
- `structure.type=撤退, code=reversal, matched=[reversal,grouping], basis=ratio,
  evidence_strength=0.85, missing_inputs=[sector_concentration], reference_only=true`；
  `legacy_breadth_label` 独立存在且 reference_only，两者这次恰好同为撤退但不再共用一个入口。
- `sentiment.available=true, phase=cooling, stage_level=4, degraded=[limit_down_seal]`，
  metrics 里 `limit_down_seal=null`；conditions 为 overheat/hot/ice/warmup=not_matched、
  cooling=matched，missing_conditions=[]。它这次 cooling 是条件命中，不是兜底。
- 自动分配开关保持 W1 默认：`allocation_automation=false, regime_trusted=false, setup_alloc=false,
  iv_score=false, shadow=true`；未动 `MethodGuard`、未恢复自动分配、未改原阈值。

## 6. 验证

- 新增 `tests/test_market_read_w4.py`（四维、无综合分、空数据 unknown、旧标签回落震荡/明确混沌、
  threshold_config 可覆盖、RuleEngine 空数据/阈值、证据分门控、counterpart 无 confidence、
  archive 保存 market_read）。
- `tests/test_sentiment_cycle.py`、`test_sentiment_wiring.py` 改写/新增三态、unknown、
  stage_level、缺 seal 的 overheat unavailable；`test_structure_attribution.py` 更新为 RuleEngine
  来源与 legacy alias；`test_live_v2`/`test_slot_conclusion`/`test_self_context`/`test_paper`
  更新 confidence/score/old default 文案断言的兼容变化。
- 全量（最新工作树，含 D15-46 角色修订，6 个全新进程分块）：`400 + 400 + 400 + 400 + 400 + 400 = 2400 passed, 2 deselected`。
  中途两处失败（types 生成、旧默认混沌断言）已修并重跑对应块均过（0 failed）。
- 前端：`npm run typecheck` 通过、`npm test` 27 passed、`npm run build` 通过。

## 7. 未做 / 保留

- W5+（盘中同时点量能、scanner_z uncalibrated、LLM 结果闭环、UI 大改等）未做；W1 四闸开关默认全关。
- 旧 `confidence` 字段、旧 `structure` 字段仍在兼容读取层保留（deprecated）；
  旧档案/历史不会被改写。`legacy_breadth_label` 仍是绝对家数阈值+配置的 reference_only。
