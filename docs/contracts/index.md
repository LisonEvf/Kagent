# Kagent 数据契约（JSON Schema 参考）

> 由 `docs/generate_contract_schemas.py` 从 pydantic 模型自动导出，对应 plan §7 + §16.6。
> 所有模型为 pydantic v2 BaseModel；Agent 侧只读不写 `verdict` / `structure_type`（由规则引擎回填）。

---


### `InputRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `input_id` | string | 是 | 如 kline_20261125_1500 |
| `kind` | string | 是 | Kind |
| `ref` | string | 是 | 指向记忆层/快照的引用键 |
| `summary` | string | 是 | 摘要，供证据抽屉展示 |

### `ReasoningChainStep`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `step` | integer | 是 | Step |
| `input_field` | string | 是 | 输入白名单中的具体字段名 |
| `rule` | string | 是 | 命中规则如 R_STRUCT_02 |
| `conclusion` | string | 是 | Conclusion |

### `RuleHit`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `rule_id` | string | 是 | 如 R_STRUCT_02 |
| `result` | boolean | 是 | Result |
| `detail` | string | 是 | Detail |
| `evidence` | array | 否 | 证据字段名列表 |

### `UnifiedEnvelope`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `agent_id` | string | 是 | Agent Id |
| `input_refs` | array | 是 | 引用过的原始输入 |
| `reasoning_chain` | array | 否 | Reasoning Chain |
| `rules_hit` | array | 否 | Rules Hit |
| `verdict` | ? | 否 | Verdict |
| `structure_type` | ? | 否 | Structure Type |
| `conflict` | boolean | 否 | LLM 输出与规则引擎冲突时标 true |
| `parsed_output` | object | 否 | Parsed Output |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `InputRecord`
- `ReasoningChainStep`
- `RuleHit`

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

### `IntradayPoint`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time` | string | 是 | Time |
| `price` | number | 是 | Price |
| `avg` | number | 是 | Avg |
| `vol` | number | 是 | Vol |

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
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `SectorMember`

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

### `ReviewCard`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `structure_hypothesis` | #/$defs/StructureHypothesis | 是 |  |
| `holdings` | array | 否 | 持仓 {code, role, logic}，用于预案关联 |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `StructureHypothesis`

### `StructureHypothesis`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `guess` | string | 是 | 若{可观察条件}则{结构}延续，否则{备选结构} |
| `structure_type` | string | 是 | Structure Type |
| `fallback_structure` | string | 是 | Fallback Structure |
| `verify_points` | array | 是 | 三段验证点：竞价/开盘30/盘中 |
| `falsify_conditions` | array | 是 | Falsify Conditions |
| `timestamp` | string | 否 | Timestamp |

### `Scenario`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `condition` | string | 是 | 如果…（可观察条件） |
| `action` | string | 是 | 就…（非指令性动作描述） |
| `falsify` | array | 是 | 该档的证伪条件（至少一条） |

### `ScenarioPlan`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `scenarios` | #/$defs/ScenarioPlanThreeGears | 是 |  |
| `structure_hypothesis_ref` | string | 是 | 关联的 StructureHypothesis.input_id |
| `threshold_refs` | array | 否 | 引用的 threshold_config 字段名，不得写死数字 |
| `timestamp` | string | 否 | Timestamp |

**内部定义：**

- `Scenario`
- `ScenarioPlanThreeGears`

### `ScenarioPlanThreeGears`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `above` | #/$defs/Scenario | 是 |  |
| `inline` | #/$defs/Scenario | 是 |  |
| `below` | #/$defs/Scenario | 是 |  |

**内部定义：**

- `Scenario`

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

- `VerificationVerdict`

### `VerificationVerdict`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `stage` | string | 是 | auction | open30 | intraday |
| `structure_type` | string | 是 | 本轮规则引擎判定的结构 |
| `confirmed` | integer | 否 | Confirmed |
| `falsified` | integer | 否 | Falsified |
| `pending` | integer | 否 | Pending |
| `result` | string | 是 | Result |
| `matched_points` | array | 否 | Matched Points |
| `failed_points` | array | 否 | Failed Points |
| `evidence_refs` | array | 否 | Evidence Refs |
| `timestamp` | string | 否 | Timestamp |

### `SignalEvent`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `event_id` | string | 是 | 如 EVT-20261125-0930-001，事件流水号 |
| `agent_id` | string | 是 | Agent Id |
| `kind` | string | 是 | auction | open30 | intraday | risk | human | plan |
| `conclusion` | string | 是 | confirmed | falsified | pending | review | divergence |
| `structure_type` | ? | 否 | Structure Type |
| `verdict` | ? | 否 | Verdict |
| `code` | ? | 否 | Code |
| `sector` | ? | 否 | Sector |
| `evidence` | array | 否 | 引用字段名（可含资金流交叉验证） |
| `timestamp` | string | 否 | Timestamp |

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
| `code` | string | 是 | Code |
| `direction` | string | 是 | buy | sell |
| `reason` | string | 是 | Reason |
| `signal_ref` | string | 是 | 关联的 SignalEvent.event_id |
| `risk_approved` | boolean | 是 | 必须 risk.passed=True 才能为 True |
| `timestamp` | string | 否 | Timestamp |

### `DeviationRecord`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `plan_scenario` | string | 是 | 预案档：above | inline | below |
| `actual_scenario` | ? | 否 | Actual Scenario |
| `deviation` | string | 是 | 偏差叙述 |
| `cause` | ? | 否 | Cause |
| `expected_verify` | ? | 否 | Expected Verify |
| `actual_verify` | ? | 否 | Actual Verify |
| `approved_by` | ? | 否 | 确认人工号 |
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

### `DivergenceFlag`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target` | string | 是 | 目标：阈值名或规则 id，如 limit_up_threshold |
| `observed` | number | 是 | 实际观测值 |
| `configured` | number | 是 | 当前配置值 |
| `gap_pct` | number | 是 | 偏差百分比 |
| `direction` | string | 是 | higher | lower |
| `suggestion` | string | 是 | 建议，不含具体数字建议，仅描述趋势 |
| `confirmed` | boolean | 否 | Confirmed |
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
| `validation` | #/$defs/LLMValidation | 是 |  |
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
