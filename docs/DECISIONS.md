# 决策记录（DECISIONS）

本文档记录实施过程中对 plan.md 未明确项的「最小可行实现」决策。每阶段结束追加。

---

## Phase 2：复盘与预案 Agent

### DEC-2.1 `StructureHypothesis` 增加 `reasoning_chain` 字段
- **背景**：Phase 2 DoD 要求「每结论含 `reasoning_chain`」，原 `StructureHypothesis` 契约无此字段，LLM 生成的推理链会丢失。
- **决定**：在 `kagent/contracts/review.py` 的 `StructureHypothesis` 增加 `reasoning_chain: list[dict]`（默认空列表），用于保存 LLM 推理链摘要，供证据抽屉展示。
- **依据**：plan §16.9 程序记忆 + §7.1 信封要求。

### DEC-2.2 新增 `HumanDecision` 契约 + `human_review_gate` 闸门
- **背景**：plan §7.5「人工确认/驳回」与 §16.4.3「PlanAgent 人工审核」此前无落地契约。
- **决定**：新增 `kagent/contracts/human_decision.py`（`HumanDecision`：action=confirm/reject/amend + target + reason + approved_by）与 `kagent/agents/review_gate.py`（`gate(plan, decision) -> (published, plan)`）。confirm/amend → 发布；reject → 不发布。
- **硬边界**：预案仅建议性质，未经人工确认不得进入下一交易日。

### DEC-2.3 PlanAgent 降级模板格式与证伪条件
- **背景**：Phase 2 DoD「三档均为『如果…就…』」且「每档含 ≥2 证伪条件」。
- **决定**：`_fallback_scenarios` 每档 `condition` 以「如果…」开头、`action` 以「就…」开头；每档 `falsify` 保证 ≥2 条（优先取假设卡证伪条件）。

### DEC-2.4 默认 Prompt 自动注册
- **背景**：`kagent.prompts` 导入不注册默认 Prompt，Agent 侧需手动 `register_default_prompts()`，易遗漏。
- **决定**：在 `kagent/prompts/__init__.py` 导入时自动 `register_default_prompts()`（幂等，不覆盖更高版本）。

### DEC-2.5 Phase 2 测试走离线 LLM fallback
- **背景**：默认 `LLM_GATEWAY_URL=http://localhost:8000`，测试连接真实网关会超时（~120s/次）。
- **决定**：`tests/conftest.py` 顶层 `os.environ.setdefault("LLM_GATEWAY_URL", "")`，强制离线 fallback，测试全量 0.5s 内跑完。

---

## Phase 3：竞价 / 开盘验证 / 风控

### DEC-3.1 AuctionAgent 纯规则判定，不调用 LLM（plan §16.4.5）
- **背景**：plan §16.4.5 明确「AuctionAgent、RiskAgent 不调用 LLM」。
- **决定**：`kagent/agents/auction.py` 的 `AuctionAgent.run()` 只做对照打勾（龙头高开≥2%、竞价量≥昨同期 1.2 倍、板块高开家数≥50%），产出 `VerificationVerdict`（stage=auction）。判定规则 `confirmed≥2 且无 falsified → confirmed；否则 falsified；否则 pending`（plan §12.2）。数据缺失点记 pending。
- **依据**：plan §6.2 / §16.4.5。

### DEC-3.2 Open30Agent 判定纯规则，LLM 仅生成 `new_structure_hint` 说明
- **背景**：plan §16.4.5「Open30Agent 仅生成 `new_structure_hint` 说明文本，不决定是否证伪」。
- **决定**：`kagent/agents/open30.py` 的 `Open30Agent.run()` 产出 `(VerificationVerdict, new_structure_hint)`。板块涨停≥6、龙头封板不晚于昨日为确认点；炸板率>25% 为证伪条件。`new_structure_hint` 仅 `verdict.result != "confirmed"` 时生成，LLM 不可用/离线走规则模板降级（§16.12，`_FALLBACK_HINT`）。
- **硬边界**：LLM 不改规则结论；`suggested_action` 仅说明「仓位≤40%」，不输出具体数字指令。

### DEC-3.3 RiskAgent R1–R9 否决制；R9 仅对新结构适用
- **背景**：R9「新结构未达「≥3 只异动+人工确认」禁止入池开仓」若对延续性开仓也生效，会误拦正常交易。
- **决定**：`kagent/agents/risk.py` 的 `RiskAgent.check()` 实现 R1–R9，`RiskVerdict.passed=False` = 拦截（否决权）。新增 `is_new_structure` 门控：仅 `is_new_structure=True` 时 R9 才生效；延续性开仓（`is_new_structure=False`）不触发 R9。
- **硬边界**：BLOCK 不可被其他 Agent 覆盖（§0）。

### DEC-3.4 事件去重 30 分钟窗口（plan §12.2 单写者）
- **背景**：plan §16.7「SignalEvent 单写者；重复事件→去重」。
- **决定**：`kagent/agents/event_dedup.py` 的 `EventDedup` 以 `(agent_id, kind, code, sector, conclusion)` 为去重键，窗口 30 分钟（可注入 `now_ms` 用于测试）。窗口内重复被抑制并计数，窗口外放行。记忆层写入前须先 `should_emit()`。

### DEC-3.5 徽章状态机：徽章只由验证 Agent 写入（plan §7.5）
- **背景**：plan §7.5「徽章只能由验证 Agent 写入」；情景 C「旧卡 ✅→🔁」。
- **决定**：`kagent/agents/badge.py` 的 `BadgeMachine`：`from_verdict()` 将 `VerificationVerdict.result` 映射为徽章（confirmed→✅、falsified→❌、pending→⏳）；`recompute()` 仅当旧卡为 `confirmed` 时迁移到 `recompute`（✅→🔁），其余原样。

### DEC-3.6 P_OPEN30_01 模板输出 Schema 的 braces 转义
- **背景**：`P_OPEN30_01` 输出 Schema 含字面大括号 `{"new_structure_hint_text": ...}`，`.format()` 会将其误解析为占位符引发 `KeyError`。
- **决定**：`kagent/prompts/registry.py` 中该 Schema 的大括号双写转义 `{{...}}`。

---

## RSI Phase 0：递归自我改进 · 反馈数据基础

RSI 是覆盖在 Kagent 交易体系之上的「元学习」层（不参与盘中判定）：把每次市场分析 / 交易假设当作一次「可证伪的预测」，记录 → 事后回填结果 → 统计归因，反哺 Agent 的分析框架与规则。本阶段交付反馈闭环的数据基础。

### DEC-R0.1 RSI 独立于盘中异步流，采用同步存储接口
- **背景**：Kagent 盘中流走 LangGraph 异步（`MemoryStore` 为 async），但 RSI 的反馈回填 / 复盘归因是「盘后批处理」语义，且需被同步的定时任务与复盘 Agent 直接调用。
- **决定**：`kagent/rsi/store.py` 的 `FeedbackStore` 采用**同步**接口；`InMemoryFeedbackStore`（测试/本地）+ `JSONFileFeedbackStore`（落盘、可 Git 管理回滚）。P1 再接入异步记忆层 / PostgreSQL。
- **依据**：RSI 批处理语义 + 与盘中流解耦。

### DEC-R0.2 `targets` 落在 `AnalysisOutcome.targets`，非 `AnalysisRecord` 顶层字段
- **背景**：初版 writer 把 `targets=list(...)` 直接传给 `AnalysisRecord(...)`，但 `AnalysisRecord` 无 `targets` 字段（`targets` 属于嵌套的 `AnalysisOutcome`）。pydantic 默认忽略多余字段，导致 targets 被**静默丢弃**（反馈闭环空转）。
- **决定**：writer 以 `outcome=AnalysisOutcome(targets=list(targets or []))` 写入；契约层 `AnalysisOutcome.targets: list[TargetPrediction]`。
- **教训**：嵌套聚合体的数据必须经正确的子模型写入，避免静默丢数据。

### DEC-R0.3 `FeedbackStore` 只追加语义：状态不可回退、目标按 code upsert
- **背景**：plan §0 协议「只追加不修改」；反馈记录的事后回填不得覆盖历史。
- **决定**：`status` 仅 `pending → verified`（`finalize_record` 对已 verified 记录回退请求强制按 verified 处理）；`update_target` 按 `code` **原地 upsert**（保持原始顺序，便于人类读）；`create_record` 同 id 幂等。
- **硬边界**：`outcome` 只回填不整体覆盖，与原契约「徽章只由验证 Agent 写入」一致。

### DEC-R0.4 OutcomeTracker 按 `expected_horizon_days` 选取验证偏移，数据判定方向
- **背景**：默认偏移 (1,3,5) 交易日；不同假设的预期周期不同，需在「到达验证时点」一次性回填并验证。
- **决定**：`run_checks()` 为每条 pending 记录选「第一个 >= `expected_horizon_days` 的偏移」、缺省取末偏移，向 `QuoteProvider` 拉取区间收益，`_classify()` 用硬编码死区（±0.3%）判定方向对错（**纯数据，LLM 不介入**）；无目标记录仅生成逻辑解释（`direction_accuracy=None`）。幂等：已验证记录被 `verified` 过滤排除。
- **依据**：plan「事后回填」；方向判定须客观可复现。

### DEC-R0.5 `QuoteProvider` 抽象 + JSON 存储 `mode="json"` 序列化
- **背景**：行情源需可替换（生产封装 DataAdapter / opentdx；测试返回合成收益）；`model_dump()` 默认产出 datetime 对象，`json.dump` 报 `not JSON serializable`。
- **决定**：`outcome_tracker.py` 定义 `QuoteProvider` Protocol（`get_target_return(code, from_date, to_date) -> TargetReturn`）；`JSONFileFeedbackStore` 的 `create_record` / `update_target` 用 `model_dump(mode="json")`。
- **依据**：依赖倒置（测试注入 StaticQuoteProvider）+ JSON 可序列化。

### DEC-R0.6 反馈记录 id 与 LLM 调用 id 前缀区分
- **背景**：`next_feedback_id` 需唯一且具可读性；与既有 `EVT-` / `H-` 前缀区分以便检索。
- **决定**：`RSI-{YYYYMMDD}-{seq:03d}`；入参日期支持 `YYYY-MM-DD`（自动去连字符）；`_counters` 按 clean-date 自增，`reset_counters()` 供测试隔离。
- **依据**：plan §7 可追溯 id 规范。

---

## 验收状态

| 阶段 | DoD | 测试 | 状态 |
|---|---|---|---|
| Phase 2 | 全部通过 | `test_phase2.py` 10 项 + 全量 72 项 | ✅ 通过 |
| Phase 3 | 竞价/开盘/风控/去重/徽章 | `test_phase3.py` 28 项 + 全量 100 项 | ✅ 通过 |
| RSI Phase 0 | 反馈契约 + 只追加存储 + 结果回填幂等 + 全链路 | `tests/test_rsi_feedback.py` 17 项 | ✅ 通过 |
