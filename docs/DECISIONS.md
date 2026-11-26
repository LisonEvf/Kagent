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

## 验收状态

| 阶段 | DoD | 测试 | 状态 |
|---|---|---|---|
| Phase 2 | 全部通过 | `test_phase2.py` 10 项 + 全量 72 项 | ✅ 通过 |
| Phase 3 | 竞价/开盘/风控/去重/徽章 | `test_phase3.py` 28 项 + 全量 100 项 | ✅ 通过 |
