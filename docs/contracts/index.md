# Kagent 数据契约（JSON Schema 参考）

> 由 `docs/generate_contract_schemas.py` 从 pydantic 模型自动导出，对应 plan §7 + §16.6。
> 所有模型为 pydantic v2 BaseModel；Agent 侧只读不写 `verdict` / `structure_type`（由规则引擎回填）。

---


### `ActionItem`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `priority` | string | 是 | DO=执行 / DON'T=禁止 / WATCH=观察等待 |
| `category` | string | 是 | 开仓/止损/做T/仓位/观察/风控 |
| `target` | string | 否 | 标的代码或'全市场' |
| `instruction` | string | 是 | 自然语言指令 |
| `condition` | string | 否 | 触发条件 |
| `confidence_label` | string | 否 | HIGH/MEDIUM/LOW（来自 confidence_translate） |
| `source` | string | 否 | 来源 agent（ReviewAgent/Sentinel/RiskAgent/...） |

### `ActionSummary`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | 交易日 YYYY-MM-DD |
| `phase` | string | 是 | AUCTION/OPEN_VERIFY/INTRADAY/T_WINDOW/CLOSE |
| `items` | array | 否 | Items |
| `risk_status` | string | 否 | 当前风控状态 |
| `generated_at` | string | 否 | Generated At |

**内部定义：**

- `ActionItem`

### `AnalysisTrace`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | 与 StockAnalysis.id 一一对应 |
| `code` | string | 是 | Code |
| `at` | string | 否 | At |
| `system_prompt` | string | 否 | System Prompt |
| `user_prompt` | string | 否 | User Prompt |
| `facts_text` | string | 否 | Facts Text |
| `prompt_chars` | integer | 否 | Prompt Chars |
| `prompt_truncated` | boolean | 否 | Prompt Truncated |
| `raw_response` | string | 否 | Raw Response |
| `response_chars` | integer | 否 | Response Chars |
| `response_truncated` | boolean | 否 | Response Truncated |
| `parsed_ok` | boolean | 否 | Parsed Ok |
| `finish_reason` | string | 否 | Finish Reason |
| `prompt_tokens` | integer | 否 | Prompt Tokens |
| `completion_tokens` | integer | 否 | Completion Tokens |
| `reasoning_chars` | integer | 否 | Reasoning Chars |
| `tool_calls` | array | 否 | Tool Calls |
| `attempts` | array | 否 | 每次尝试的结果（一次失败重试过一次就有两条） |
| `final_source` | string | 否 | Final Source |
| `failure_kind` | string | 否 | 失败分类：numeric/forbidden/json/... |
| `model` | string | 否 | Model |
| `latency_ms` | integer | 否 | Latency Ms |

**内部定义：**

- `ToolCallRecord`

### `ToolCallRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 工具/数据源名，如 opentdx.stock / openkph.dadan_trend |
| `args` | object | 否 | Args |
| `ok` | boolean | 否 | Ok |
| `latency_ms` | integer | 否 | Latency Ms |
| `bytes` | integer | 否 | Bytes |
| `note` | string | 否 | Note |

### `BadgeUpdate`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target` | string | 是 | 被回写的假设卡/目标 id |
| `from` | string | 是 | 原徽章 emoji |
| `to` | string | 是 | 新徽章 emoji |

### `ChartMark`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time` | string | 是 | 时间 HH:MM |
| `type` | string | 是 | 标记类型，如 falsify / confirmed |
| `stage` | ? | 否 | 验证阶段（auction/open30/intraday） |
| `result` | ? | 否 | 裁决结果（confirmed/falsified/pending） |
| `event_id` | string | 否 | 关联验证事件 id（供核验面板回溯） |

### `Conclusion`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `judgement` | string | 是 | confirmed / falsified / pending |
| `confidence` | number | 否 | Confidence |
| `new_structure_hint` | string | 否 | 证伪后的备选结构（中文标签，如 撤退） |

### `InputItem`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `field` | string | 是 | 字段名，如 sector_limit_up |
| `value` | ? | 否 | 字段值 |
| `source` | string | 否 | 数据来源，如 opentdx |
| `collected_at` | string | 否 | 采集时间 HH:MM:SS |
| `quality` | string | 否 | 质量标记，如 ok |
| `derived` | boolean | 否 | 是否派生字段 |

### `InputRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `input_id` | string | 是 | 如 kline_20261125_1500 |
| `kind` | string | 是 | Kind |
| `ref` | string | 是 | 指向记忆层/快照的引用键 |
| `summary` | string | 否 | 摘要，供证据抽屉展示 |

### `ReasoningChainStep`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `step` | integer | 是 | Step |
| `input` | string | 否 | 输入源，如 sector_limit_up=4（plan §7.1） |
| `input_field` | string | 否 | 旧字段：输入白名单中的具体字段名（兼容生产方） |
| `rule` | string | 是 | 命中规则如 R_STRUCT_02 |
| `conclusion` | string | 否 | Conclusion |

### `RuleHit`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `rule_id` | string | 是 | 如 R_STRUCT_02 |
| `result` | ? | 是 | 判定：bool（内部）或 'fail'/'pass'（plan §7.1） |
| `detail` | string | 否 | Detail |
| `evidence` | array | 否 | 证据字段名列表 |

### `UILinks`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `chart_marks` | array | 否 | Chart Marks |
| `evidence_ref` | ? | 否 | Evidence Ref |

**内部定义：**

- `ChartMark`

### `UnifiedEnvelope`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `agent_id` | string | 是 | Agent Id |
| `event_id` | string | 否 | 唯一事件 id（EVT-YYYYMMDD-HHMMSS-NNN） |
| `timestamp` | string | 否 | Timestamp |
| `rule_version` | string | 否 | 规则版本号 |
| `input_refs` | array | 否 | 引用过的原始输入（plan §7.1 为字符串数组；内部仍可用 InputRecord） |
| `inputs` | array | 否 | 本次引用的原始输入明细 |
| `reasoning_chain` | array | 否 | Reasoning Chain |
| `llm_raw` | object | 否 | LLM 原始输出（脱敏） |
| `rules_hit` | array | 否 | Rules Hit |
| `conclusion` | ? | 否 |  |
| `verification_of` | string | 否 | 被验证的假设卡 id（H-YYYYMMDD） |
| `badge_update` | ? | 否 |  |
| `ui_links` | ? | 否 |  |
| `verdict` | ? | 否 | Verdict |
| `structure_type` | ? | 否 | Structure Type |
| `conflict` | boolean | 否 | LLM 输出与规则引擎冲突时标 true |
| `parsed_output` | object | 否 | Parsed Output |

**内部定义：**

- `BadgeUpdate`
- `ChartMark`
- `Conclusion`
- `InputItem`
- `InputRecord`
- `ReasoningChainStep`
- `RuleHit`
- `UILinks`

### `Candlestick`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `t` | string | 是 | 时间 HH:MM（或 YYYY-MM-DD HH:MM） |
| `o` | number | 是 | 开盘价 |
| `h` | number | 是 | 最高价 |
| `l` | number | 是 | 最低价 |
| `c` | number | 是 | 收盘价 |
| `v` | integer | 否 | 成交量 |
| `amt` | number | 否 | 成交额 |

### `ChartData`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target` | #/$defs/ChartTarget | 是 | 图表目标标的 |
| `period` | string | 是 | 周期，如 intraday / daily / weekly |
| `bars` | array | 否 | K 线序列（升序） |
| `key_levels` | array | 否 | 关键价位 |
| `verification_marks` | array | 否 | 三段验证标记（含证伪点） |
| `sector_role` | #/$defs/SectorRole | 是 | 标的在板块中的角色 |
| `related_conclusions` | array | 否 | 关联的假设卡 id（H-YYYYMMDD） |

**内部定义：**

- `Candlestick`
- `ChartTarget`
- `KeyLevel`
- `SectorRole`
- `VerificationMark`

### `ChartTarget`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | 股票代码 |
| `name` | string | 否 | 股票名称 |

### `KeyLevel`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `type` | string | 是 | prev_high / open / prev_low / vwap 等 |
| `value` | number | 是 | 价位 |
| `source` | string | 否 | 来源，如 ReviewCard / 今日开盘 |

### `SectorRole`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `sector` | string | 是 | 所属板块，如 机器人 |
| `role` | string | 是 | 龙头 / 先锋 / 中军 / 跟风 |
| `boards` | integer | 否 | 连板高度 |

### `VerificationMark`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time` | string | 是 | 时间 HH:MM |
| `stage` | string | 是 | auction | open30 | intraday |
| `result` | string | 是 | pending | confirmed | falsified |
| `event_id` | string | 否 | 关联 SignalEvent.event_id |
| `evidence` | string | 否 | 证伪证据，如 板块涨停9→4 |
| `link` | string | 否 | 关联假设卡，如 H-01 |

### `DivergenceFlag`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target` | string | 是 | 目标：阈值名或规则 id，如 limit_up_threshold |
| `level` | string | 否 | 层级：sector / stock |
| `type` | string | 否 | 背离类型，如 price_up_flow_out |
| `evidence` | string | 否 | 观测证据叙述 |
| `note` | string | 否 | 备注 |
| `derived` | boolean | 否 | 是否派生标注 |
| `observed` | ? | 否 | Observed |
| `configured` | ? | 否 | Configured |
| `gap_pct` | ? | 否 | Gap Pct |
| `direction` | ? | 否 | Direction |
| `suggestion` | ? | 否 | Suggestion |
| `confirmed` | boolean | 否 | Confirmed |
| `timestamp` | string | 否 | Timestamp |

### `HumanDecision`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `action` | string | 是 | confirm | reject | amend |
| `target` | string | 是 | 被决策的预案 id / hypothesis_ref |
| `reason` | string | 否 | 决策理由（留痕） |
| `approved_by` | string | 否 | 操作人工号/昵称 |
| `timestamp` | string | 否 | Timestamp |

### `IntradayAlert`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | ? | 否 | Code |
| `sector` | ? | 否 | Sector |
| `kind` | string | 是 | style_shift/structure_alert/… |
| `conclusion` | string | 是 | style_shift | structure_alert | flow_alert | bull_trap | bear_trap | accelerate | retreat |
| `confidence` | number | 否 | Confidence |
| `confidence_label` | string | 否 | HIGH/MEDIUM/LOW |
| `confidence_detail` | string | 否 | 自然语言置信度详情 |
| `evidence` | array | 否 | 引用字段名（每条一个） |
| `evidence_readable` | string | 否 | 证据自然语言版本 |
| `flow_crosscheck` | array | 否 | 资金流交叉验证，标『仅疑问』，不进入触发条件 |
| `suggested_action` | string | 否 | 动作建议（≤仓位数字，仅说明） |
| `timestamp` | string | 否 | Timestamp |

### `IntradayAlerts`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | Date |
| `alerts` | array | 否 | Alerts |
| `style_shift` | boolean | 否 | Style Shift |
| `market_trend` | string | 否 | Market Trend |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `IntradayAlert`

### `BackfillStatus`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `running` | boolean | 否 | Running |
| `started_at` | ? | 否 | Started At |
| `finished_at` | ? | 否 | Finished At |
| `target_hdays` | array | 否 | Target Hdays |
| `done_hdays` | array | 否 | Done Hdays |
| `current` | ? | 否 | Current |
| `done_symbols` | integer | 否 | Done Symbols |
| `total_symbols` | integer | 否 | Total Symbols |
| `failed_symbols` | integer | 否 | Failed Symbols |
| `last_error` | ? | 否 | Last Error |

### `CoverageReport`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `hdays_required` | integer | 是 | Hdays Required |
| `hdays_available` | integer | 是 | Hdays Available |
| `coverage_ratio` | number | 是 | Coverage Ratio |
| `recent_hdays` | array | 否 | Recent Hdays |
| `missing_hdays` | array | 否 | Missing Hdays |
| `status` | string | 是 | Status |

### `IntervalFeature`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `iv` | #/$defs/IntervalRef | 是 |  |
| `z_pts` | ? | 否 | Z Pts |
| `pctl120` | ? | 否 | Pctl120 |
| `n_valid` | integer | 否 | N Valid |
| `iv_ret` | ? | 否 | Iv Ret |
| `close_pos` | ? | 否 | Close Pos |
| `upper_shadow` | ? | 否 | Upper Shadow |
| `lower_shadow` | ? | 否 | Lower Shadow |
| `body_ratio` | ? | 否 | Body Ratio |
| `suppressed_extreme` | boolean | 否 | Suppressed Extreme |
| `pending_missing` | boolean | 否 | Pending Missing |
| `illiquid` | boolean | 否 | Illiquid |
| `hits` | array | 否 | Hits |

**内部定义：**

- `IntervalRef`
- `RuleHit`

### `IntervalRef`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `iv_idx` | integer | 是 | Iv Idx |
| `iv_code` | string | 是 | Iv Code |
| `start` | string | 是 | Start |
| `end` | string | 是 | End |

### `IvBatch`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `hday` | string | 是 | Hday |
| `iv` | #/$defs/IntervalRef | 是 |  |
| `triggered_at` | string | 是 | Triggered At |
| `quality` | string | 否 | Quality |
| `n_symbols` | integer | 否 | N Symbols |
| `n_hits` | integer | 否 | N Hits |
| `features` | array | 否 | Features |

**内部定义：**

- `IntervalFeature`
- `IntervalRef`
- `RuleHit`

### `RuleHit`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `rule_id` | string | 是 | Rule Id |
| `rule_name` | string | 是 | Rule Name |
| `direction` | string | 是 | Direction |
| `strength` | number | 是 | Strength |
| `evidence_level` | string | 是 | Evidence Level |
| `entered_kagent` | boolean | 否 | Entered Kagent |
| `basis` | string | 否 | Basis |
| `confirm` | array | 否 | Confirm |
| `falsify` | array | 否 | Falsify |

### `DeviationRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 否 | 复盘日期 YYYY-MM-DD |
| `expected_scenario` | string | 否 | 预案档：above | inline | below |
| `plan_vs_execution` | string | 否 | 计划 vs 实际执行对比 |
| `hypothesis_accuracy` | object | 否 | 结构/证伪命中评估 |
| `threshold_suggestion` | string | 否 | 阈值调整建议（待人工确认） |
| `plan_scenario` | ? | 否 | Plan Scenario |
| `actual_scenario` | ? | 否 | Actual Scenario |
| `deviation` | string | 否 | 偏差叙述 |
| `cause` | ? | 否 | Cause |
| `expected_verify` | ? | 否 | Expected Verify |
| `actual_verify` | ? | 否 | Actual Verify |
| `approved_by` | ? | 否 | 确认人工号 |
| `degraded` | boolean | 否 | 数据缺失/降级（N-16：实际档未知时标 True） |
| `timestamp` | string | 否 | Timestamp |

### `JournalEntry`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `session_id` | string | 是 | Session Id |
| `summary` | string | 是 | Summary |
| `deviation_narrative` | string | 是 | Deviation Narrative |
| `cited_event_ids` | array | 否 | 引用 event_id |
| `verify_hit_rate` | ? | 否 | Verify Hit Rate |
| `timestamp` | string | 否 | Timestamp |

### `ThresholdProposal`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | 复盘日期 YYYY-MM-DD |
| `metric` | string | 是 | 阈值指标，如 fail_rate |
| `current_value` | number | 是 | 当前统计值 |
| `threshold` | number | 是 | 当前生效阈值 |
| `direction` | string | 是 | raise | lower |
| `reason` | string | 是 | 规则统计生成的原因 |
| `approved_by` | ? | 否 | 采纳人工号（None=待确认） |
| `timestamp` | string | 否 | Timestamp |

### `LLMCallRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `call_id` | string | 是 | 如 LLM-20261125-1602-001 |
| `agent_id` | string | 是 | Agent Id |
| `prompt_id` | string | 是 | 如 P_REVIEW_01 |
| `prompt_version` | string | 是 | 如 v1.2 |
| `model` | string | 是 | 如 deepseek-chat |
| `temperature` | number | 是 | Temperature |
| `input_refs` | array | 否 | Input Refs |
| `input_tokens` | integer | 否 | Input Tokens |
| `output_tokens` | integer | 否 | Output Tokens |
| `latency_ms` | integer | 否 | Latency Ms |
| `raw_response` | string | 是 | Raw Response |
| `parsed_output` | object | 是 | Parsed Output |
| `validation` | ? | 是 | Validation |
| `fallback_used` | boolean | 否 | Fallback Used |
| `cached` | boolean | 否 | Cached |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `LLMValidation`

### `LLMValidation`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `schema_valid` | boolean | 是 | Schema Valid |
| `field_refs` | boolean | 是 | Field Refs |
| `forbidden_words` | boolean | 是 | Forbidden Words |
| `format_ok` | boolean | 是 | Format Ok |
| `consistency` | boolean | 是 | Consistency |
| `length_ok` | boolean | 是 | Length Ok |
| `errors` | array | 否 | Errors |
| `degraded` | boolean | 否 | Degraded |
| `failed_checks` | array | 否 | Failed Checks |

### `AuctionPoint`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time` | string | 是 | Time |
| `price` | number | 是 | Price |
| `matched` | number | 是 | Matched |
| `unmatched` | number | 是 | Unmatched |

### `BelongBoard`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `board_symbol` | string | 是 | Board Symbol |
| `board_name` | string | 是 | Board Name |
| `change_pct` | ? | 否 | Change Pct |

### `CapitalFlow`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `main_net` | ? | 否 | Main Net |
| `super_large_net` | ? | 否 | Super Large Net |
| `large_net` | ? | 否 | Large Net |
| `medium_net` | ? | 否 | Medium Net |
| `small_net` | ? | 否 | Small Net |
| `main_net_ratio` | ? | 否 | Main Net Ratio |

### `FlowDivergence`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `name` | string | 是 | Name |
| `type` | string | 是 | Type |
| `note` | string | 否 | Note |
| `confirmed` | boolean | 否 | Confirmed |

### `IntradayPoint`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time` | string | 是 | Time |
| `price` | number | 是 | Price |
| `avg` | number | 是 | Avg |
| `vol` | number | 是 | Vol |

### `KeyLevels`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `prev_high` | ? | 否 | Prev High |
| `open` | ? | 否 | Open |
| `intraday_ma` | ? | 否 | Intraday Ma |
| `tests_count` | integer | 否 | Tests Count |
| `last_test_price` | ? | 否 | Last Test Price |

### `KlinePoint`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `datetime` | string | 是 | Datetime |
| `open` | number | 是 | Open |
| `high` | number | 是 | High |
| `low` | number | 是 | Low |
| `close` | number | 是 | Close |
| `vol` | number | 是 | Vol |
| `amount` | number | 是 | Amount |
| `turnover` | ? | 否 | Turnover |

### `LimitUpStock`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `name` | string | 是 | Name |
| `date` | string | 是 | Date |
| `boards` | integer | 否 | Boards |
| `is_st` | boolean | 否 | Is St |
| `amount` | number | 否 | Amount |

### `MarketSnapshot`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `as_of` | string | 是 | 快照时点 YYYY-MM-DD HH:MM:SS |
| `limit_up` | integer | 否 | Limit Up |
| `limit_down` | integer | 否 | Limit Down |
| `fail_limit` | integer | 否 | Fail Limit |
| `limit_up_ratio` | number | 否 | Limit Up Ratio |
| `advance_decline` | number | 否 | Advance Decline |
| `advance_count` | integer | 否 | Advance Count |
| `decline_count` | integer | 否 | Decline Count |
| `large_cap_change` | number | 否 | Large Cap Change |
| `small_cap_change` | number | 否 | Small Cap Change |
| `large_small_diff` | number | 否 | Large Small Diff |
| `top_sectors` | array | 否 | Top Sectors |
| `sector_inflow` | object | 否 | Sector Inflow |
| `sector_stats` | array | 否 | Sector Stats |
| `limit_up_st` | integer | 否 | Limit Up St |
| `limit_up_ex_st` | integer | 否 | Limit Up Ex St |
| `golden_sample` | boolean | 否 | Golden Sample |
| `total_count` | integer | 否 | Total Count |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `Provenance`
- `SectorMember`
- `SectorStats`

### `MarketState`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `current_position` | number | 否 | 当前已用仓位 |
| `scenario` | string | 否 | 预案档 above / inline / below |
| `trend` | string | 否 | 市场趋势 accelerate / normal / retreat |

### `SectorAnomaly`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `board_symbol` | string | 是 | Board Symbol |
| `board_name` | string | 是 | Board Name |
| `anomaly_count` | integer | 否 | Anomaly Count |
| `codes` | array | 否 | Codes |
| `window_min` | number | 否 | 异动统计窗口（分钟），默认 5 |

### `SectorLimitStats`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `board_symbol` | string | 是 | Board Symbol |
| `board_name` | string | 是 | Board Name |
| `limit_up_count` | integer | 否 | Limit Up Count |
| `member_count` | integer | 否 | Member Count |
| `leaders` | array | 否 | Leaders |

### `SectorMember`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `name` | string | 是 | Name |
| `change_pct` | number | 是 | Change Pct |
| `amount` | number | 是 | Amount |
| `main_net` | ? | 否 | Main Net |
| `is_limit_up` | boolean | 否 | Is Limit Up |
| `is_limit_down` | boolean | 否 | Is Limit Down |

### `SectorStats`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `board_symbol` | string | 是 | Board Symbol |
| `board_name` | string | 是 | Board Name |
| `member_count` | integer | 否 | Member Count |
| `limit_up_count` | integer | 否 | Limit Up Count |
| `limit_up_st_count` | integer | 否 | Limit Up St Count |
| `max_boards` | integer | 否 | Max Boards |
| `change_pct` | number | 否 | Change Pct |
| `inflow` | ? | 否 | Inflow |
| `leader_code` | ? | 否 | Leader Code |
| `vanguard_code` | ? | 否 | Vanguard Code |
| `mid_cap_code` | ? | 否 | Mid Cap Code |
| `provenance` | ? | 否 |  |

**内部定义：**

- `Provenance`

### `SizeBiasTimer`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `timestamp` | string | 是 | Timestamp |
| `large_cap_change` | number | 是 | Large Cap Change |
| `small_cap_change` | number | 是 | Small Cap Change |
| `diff` | number | 是 | Diff |
| `minutes_consecutive` | integer | 否 | Minutes Consecutive |
| `direction` | string | 否 | Direction |

### `YesterdayLimitPremium`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | Date |
| `avg_premium` | number | 否 | Avg Premium |
| `count` | integer | 否 | Count |

### `Scenario`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `condition` | string | 是 | 如果…（可观察条件） |
| `action` | string | 是 | 就…（非指令性动作描述） |
| `structured_action` | ? | 否 | 结构化动作指令 |
| `falsify` | array | 是 | 该档的证伪条件（至少一条） |

**内部定义：**

- `ScenarioAction`

### `ScenarioAction`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `description` | string | 否 | 原自由文本（保留兼容） |
| `action_type` | string | 否 | ADD/REDUCE/HOLD/CLOSE/WAIT |
| `target_codes` | array | 否 | 标的列表 |
| `size_ratio` | ? | 否 | 目标仓位比例 |
| `stop_loss` | ? | 否 | 止损价 |
| `take_profit` | ? | 否 | 止盈价 |
| `falsify` | string | 否 | 证伪条件 |

### `ScenarioPlan`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `scenarios` | ? | 是 | Scenarios |
| `date` | string | 否 | 预案日期 YYYY-MM-DD |
| `base_position_cap` | number | 否 | 基准仓位上限 |
| `watchlist` | object | 否 | 观察池分层清单 L1/L2/L3 |
| `structure_hypothesis_ref` | ? | 否 | Structure Hypothesis Ref |
| `threshold_refs` | array | 否 | 引用的 threshold_config 字段名，不得写死数字 |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `Scenario`
- `ScenarioAction`
- `ScenarioPlanThreeGears`

### `ScenarioPlanThreeGears`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `above` | #/$defs/Scenario | 是 |  |
| `inline` | #/$defs/Scenario | 是 |  |
| `below` | #/$defs/Scenario | 是 |  |

**内部定义：**

- `Scenario`
- `ScenarioAction`

### `PreMarketBrief`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | 交易日 YYYY-MM-DD |
| `logic_changed` | boolean | 是 | 主线逻辑是否发生变化 |
| `affected_sectors` | array | 否 | 受影响的板块名列表 |
| `note` | string | 否 | 简报说明 |
| `requires_human_confirm` | boolean | 否 | 是否需要人工确认（政策/外盘扰动时标 true） |

### `Provenance`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `source` | string | 否 | Source |
| `quality` | string | 否 | Quality |
| `collected_at` | string | 否 | Collected At |
| `data_time` | ? | 否 | Data Time |
| `derived` | boolean | 否 | Derived |
| `method` | string | 否 | Method |
| `formula` | ? | 否 | Formula |

### `ReviewCard`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 否 | 复盘日期 YYYY-MM-DD |
| `market` | object | 否 | 大盘快照（指数/量能/涨跌家数/炸板率） |
| `main_sectors` | array | 否 | 主线板块（含 leader/vanguard/中军） |
| `flow_divergence` | array | 否 | 资金背离标注（仅交叉验证） |
| `self_review` | object | 否 | 自我复核（预案执行/冲动单/盈亏流程） |
| `structure_hypothesis` | ? | 否 |  |
| `holdings` | array | 否 | 持仓 {code, role, logic}，用于预案关联 |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `StructureHypothesis`
- `VerifyPoint`

### `StructureHypothesis`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `guess` | string | 是 | 若{可观察条件}则{结构}延续，否则{备选结构} |
| `date` | string | 否 | 判断日期 YYYY-MM-DD |
| `structure_confidence` | number | 否 | 结构置信度（经 Area 3 校准器，样本不足时=原始值） |
| `raw_structure_confidence` | number | 否 | 结构置信度原始值（校准前） |
| `confidence_label` | string | 否 | HIGH/MEDIUM/LOW |
| `confidence_detail` | string | 否 | 自然语言置信度详情 |
| `evidence` | object | 否 | 证据：涨停/炸板/涨跌家数/集中度 |
| `size_bias` | object | 否 | 大小盘偏向 |
| `sector_flow` | object | 否 | 板块资金流向（outflow/inflow/switch） |
| `structure_type` | ? | 是 | Structure Type |
| `fallback_structure` | ? | 是 | Fallback Structure |
| `verify_points` | object | 否 | 三段验证点：竞价/开盘30/盘中 |
| `falsify_conditions` | array | 是 | 可证伪条件（≥2条） |
| `input_id` | string | 否 | 假设卡唯一标识，供 ScenarioPlan 引用 |
| `reasoning_chain` | array | 否 | LLM 推理链摘要（每步引用输入字段名），供证据抽屉展示 |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `VerifyPoint`

### `RiskCheckResult`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `rule_id` | string | 是 | 如 RISK_01 仓位上限 / RISK_02 标的状态 |
| `passed` | boolean | 是 | Passed |
| `detail` | string | 是 | Detail |

### `RiskVerdict`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `passed` | boolean | 是 | Passed |
| `blocks` | array | 否 | Blocks |
| `reasons` | array | 否 | Reasons |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `RiskCheckResult`

### `TradeIntent`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `event_id` | string | 否 | 关联事件 id，如 EVT-20261126-1420-001 |
| `type` | string | 否 | 意图类型，如 T_SELL / T_BUY |
| `target` | object | 否 | 目标标的 {code, name} |
| `size_ratio` | number | 否 | 本次调整仓位比例 |
| `must_close_today` | boolean | 否 | 是否当日必须了结 |
| `falsify` | string | 否 | T 的证伪条件 |
| `reason` | string | 否 | Reason |
| `risk_precheck` | string | 否 | 风控预检结果，如 PASS |
| `code` | ? | 否 | Code |
| `direction` | ? | 否 | buy | sell |
| `signal_ref` | ? | 否 | Signal Ref |
| `risk_approved` | boolean | 否 | Risk Approved |
| `timestamp` | string | 否 | Timestamp |

### `SignalEvent`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `event_id` | string | 是 | 如 EVT-20261125-0930-001，事件流水号 |
| `type` | string | 否 | 信号类型，如 BULL_TRAP |
| `target` | string | 否 | 目标标的/板块名 |
| `scenario_judgement` | string | 否 | 情景判定，如 诱多嫌疑 |
| `confidence` | number | 否 | Confidence |
| `confidence_label` | string | 否 | HIGH/MEDIUM/LOW |
| `confidence_detail` | string | 否 | 自然语言置信度详情 |
| `suggested_action` | string | 否 | 动作建议 |
| `falsify_condition` | string | 否 | 证伪条件 |
| `need_human_confirm` | boolean | 否 | 是否需要人工确认 |
| `agent_id` | ? | 否 | Agent Id |
| `kind` | ? | 否 | auction | open30 | intraday | risk | human | plan |
| `conclusion` | ? | 否 | Conclusion |
| `structure_type` | ? | 否 | Structure Type |
| `verdict` | ? | 否 | Verdict |
| `code` | ? | 否 | Code |
| `sector` | ? | 否 | Sector |
| `evidence` | ? | 否 | 引用字段名（可含资金流交叉验证）；plan §7.4 为字典 |
| `timestamp` | string | 否 | Timestamp |

### `AnalysisPlan`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `entry` | string | 否 | 入场条件（什么信号/价位出现才算） |
| `target_price` | number | 否 | Target Price |
| `stop_loss` | number | 否 | Stop Loss |
| `rrr` | number | 否 | 盈亏比 = 预期盈利 / 预期亏损 |
| `kelly_pct` | number | 否 | 半凯利建议仓位（0~1） |
| `size_reason` | string | 否 | Size Reason |

### `FactRef`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `field` | string | 是 | 事实表中的键名，如 close / main_net_yi / ma20_dev |
| `value` | string | 是 | 给人看的取值文本，如 12.34 / +3.62% / 1.21 亿 |
| `source` | string | 否 | 数据出处，如 opentdx:stock / opentdx:market_snapshot |
| `collected_at` | string | 否 | 采集时刻 ISO 字符串 |
| `quality` | string | 否 | ok | degraded |
| `derived` | boolean | 否 | 是否派生值（MA/筹码/偏离等） |

### `StockAnalysis`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | SA-YYYYMMDD-HHMMSS-<code> |
| `code` | string | 是 | Code |
| `name` | string | 否 | Name |
| `market` | string | 否 | Market |
| `as_of` | string | 否 | 交易日 YYYY-MM-DD |
| `at` | string | 否 | 生成时刻 ISO 字符串 |
| `trigger` | string | 否 | Trigger |
| `action` | string | 否 | Action |
| `confidence` | number | 否 | Confidence |
| `p_bull` | number | 否 | 主观多头概率 |
| `verdict` | string | 否 | 结论先行：一句判断 + 动作 |
| `structure` | string | 否 | 大级别结构（缠论走势/中枢/均线/突破） |
| `divergence` | string | 否 | 背驰分析 |
| `buy_sell_point` | string | 否 | 买卖点定位（第几类/无明确买卖点） |
| `sentiment` | string | 否 | 市场情绪（事实表给定，LLM 只转述） |
| `money` | string | 否 | 资金意图 |
| `pattern` | string | 否 | 识别到的形态及其强弱 |
| `bull_factors` | array | 否 | 多头因素（含权重） |
| `bear_factors` | array | 否 | 空头因素（含权重） |
| `judgement` | string | 否 | 多空权衡（核心主观输出） |
| `plan` | #/$defs/AnalysisPlan | 否 |  |
| `dont_do` | array | 否 | 明确不该做的事 |
| `reason` | string | 否 | 一句话总结 |
| `falsify` | array | 否 | 证伪条件，必填 ≥1 |
| `history_used` | array | 否 | 本次分析引用的历史判定（date/text），供 UI 展示对照 |
| `holding` | object | 否 | 持仓上下文（成本/浮盈/规则止损/距止损/T+1/建议档 stance）；空=未持仓 |
| `position_view` | array | 否 | 调仓落地说明：把 action 翻译成「对你这个仓位意味着什么」（如「T+1 锁定：今日只能等，不补仓不做 T」） |
| `facts` | array | 否 | Facts |
| `facts_text` | array | 否 | 事实表人话行（喂 LLM 的原文，留档可回放） |
| `source` | string | 否 | Source |
| `fallback_used` | boolean | 否 | Fallback Used |
| `failed_checks` | array | 否 | Failed Checks |
| `plan_notes` | array | 否 | 程序对模型计划做的**校正**（如盈亏比按价位反算）。不影响结论，仅供核对 |
| `model` | string | 否 | Model |
| `latency_ms` | integer | 否 | Latency Ms |
| `prompt_id` | string | 否 | Prompt Id |
| `prompt_version` | string | 否 | Prompt Version |
| `trace_id` | string | 否 | 对应 AnalysisTrace.id，供 UI 打开「分析轨迹」；空=无轨迹 |
| `failure_kind` | string | 否 | 降级原因分类：truncated/refusal/tool_loop/format/numeric/forbidden/action/falsify/confidence/provider/empty/unsupported/other。不同类别修法完全不同，UI 据此给不同提示 |
| `failure_hint` | object | 否 | {'kind','label','hint'}：给人看的一句话原因 + 该怎么修 |

**内部定义：**

- `AnalysisPlan`
- `FactRef`

### `WatchItem`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `name` | string | 否 | Name |
| `added_at` | string | 否 | Added At |
| `note` | string | 否 | Note |
| `last_analysis_id` | string | 否 | Last Analysis Id |
| `last_action` | string | 否 | Last Action |
| `last_confidence` | number | 否 | Last Confidence |
| `last_at` | string | 否 | Last At |
| `next_due_ms` | integer | 否 | Next Due Ms |

### `TTradeRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `suggestion` | #/$defs/TTradeSuggestion | 是 |  |
| `risk_passed` | boolean | 是 | Risk Passed |
| `risk_blocks` | array | 否 | 拦截的 rule_id |
| `approved_by` | ? | 否 | Approved By |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `TTradeSuggestion`

### `TTradeSuggestion`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | Code |
| `name` | string | 是 | Name |
| `direction` | string | 是 | buy(正T) | sell(反T) |
| `t_type` | string | 是 | positive | reverse |
| `reason` | string | 是 | Reason |
| `falsify` | string | 是 | 必设证伪条件 |
| `position` | number | 是 | 做 T 仓位占比 ≤1/3 |
| `settled_today` | boolean | 否 | Settled Today |
| `confidence` | number | 否 | 建议置信度：偏离中值接近度 × 量能衰减度（plan §5.2，N-12） |
| `timestamp` | string | 否 | Timestamp |

### `VerificationResult`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `structure_type` | string | 是 | Structure Type |
| `auction` | ? | 否 |  |
| `open30` | ? | 否 |  |
| `intraday` | ? | 否 |  |
| `overall` | string | 否 | Overall |
| `falsified_writes_back` | array | 否 | 被证伪的假设卡，回写验证记录（仅验证 Agent 可写） |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `ChartMark`
- `VerificationVerdict`

### `VerificationVerdict`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `stage` | string | 是 | auction | open30 | intraday |
| `hypothesis_id` | string | 是 | 被验证的假设卡 id（H-YYYYMMDD） |
| `written_by` | ? | 否 | 写者 Agent（AuctionAgent/Open30Agent/IntradaySentinel 白名单） |
| `superseded_by` | ? | 否 | 取代本卡的新的假设卡 id；非空且徽章为 confirmed 时迁移 recompute |
| `structure_type` | ? | 否 | Structure Type |
| `confirmed` | integer | 否 | Confirmed |
| `falsified` | integer | 否 | Falsified |
| `pending` | integer | 否 | Pending |
| `result` | string | 是 | Result |
| `matched_points` | array | 否 | Matched Points |
| `failed_points` | array | 否 | Failed Points |
| `new_structure_hint` | ? | 否 | 证伪后的备选结构枚举（规则写；confirmed 时为 None） |
| `hint_text` | string | 否 | LLM/降级说明文本（仅 Open30Agent 填） |
| `suggested_action` | string | 否 | 动作建议（≤仓位数字，仅说明） |
| `evidence_refs` | array | 否 | Evidence Refs |
| `event_id` | string | 否 | 本段验证事件 id（ids.next_event_id 生成，供图表核验） |
| `chart_marks` | array | 否 | Chart Marks |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `ChartMark`

### `VerifyPoint`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `stage` | string | 是 | Stage |
| `text` | string | 是 | 展示文案（如“龙头高开≥2%且有量”） |
| `metric` | string | 是 | 白名单指标名（见 VERIFICATION_METRICS） |
| `comparator` | string | 否 | Comparator |
| `threshold_ref` | ? | 否 | threshold_config 键名；None=纯 bool/文本 |
| `optional` | boolean | 否 | 可选点：缺失不记 pending（仅影响降级口径） |
