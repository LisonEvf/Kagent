# Kagent 系统性治理实施方案 v1.0

> **文档性质**：对 `docs/plan.md` 与 `docs/DECISIONS.md` 的补充治理规格。
> 目标：把本项目从"能跑通的顺序编排流水线"升级为"可度量、可迭代、可治理"的交易 Agent 系统。
> **读者对象**：后端工程师、实施 Agent、测试人员。
> **版本**：v1.0。所有新增契约/阈值/表结构版本化；变更需人工确认。
>
> **前置结论（必须认同）**：
> 1. 本项目**不是**框架所描述的多 Agent 协作系统，而是**编排式顺序流水线**——10 个 Agent 是 LangGraph 状态机节点，靠共享 `AgentState` 顺序传递数据，不存在自由对话。"讨论流"是节点输出日志，不是协作通道。
> 2. 因此框架的三支柱/三重闭环/通信压缩/分级裁决，在本项目里**多数是"未被验证的假设"而非"已落地的能力"**。
> 3. 当前最大短板是**系统验证**：影子运行用合成剧本、置信度未校准、治理闭环断开、执行偏差无法核对。
>
> 本方案按"先让现有路径可信 → 再上真实数据 → 再做度量 → 最后闭环治理"的依赖顺序排布。

---

## 0. 治理全景与依赖关系

```
         ┌──────────────────────────────────────────────────────────┐
         │                  治理看板 governance_report               │
         │   (效率/质量/角色适配/阈值健康/执行偏差 + 交易员价值指标)   │
         └──────▲──────────▲──────────▲──────────▲─────────────────┘
                │          │          │          │
         ┌──────┴──┐ ┌────┴────┐ ┌───┴────┐ ┌───┴──────┐
         │Area 7   │ │Area 8   │ │Area 9  │ │Area 10   │  ← 交易员价值层(P4-P7)
         │信号可操作│ │进攻工具 │ │数据补全│ │高阶辅助  │
         └──────▲──┘ └────▲────┘ └───▲────┘ └───▲──────┘
                │         │          │           │
         ┌──────┴─────────┴──────────┴───────────┴─────────────┐
         │         Area 3 置信度校准 ✅ + Area 4 执行偏差        │  ← 度量层(P2)
         └──────────────────────▲───────────────────────────────┘
                                │
         ┌──────────────────────┴───────────────────────────────┐
         │              Area 1 真实数据影子运行 ✅                │  ← 数据地基(P1)
         └──────────────────────▲───────────────────────────────┘
                                │
         ┌──────────────────────┴───────────────────────────────┐
         │         Area 6 LLM加固 ✅ + Area 5 契约收口 ✅        │  ← 基础设施(P0)
         └──────────────────────────────────────────────────────┘

  排布顺序：Area 6/5 → Area 1 → Area 3/4 → Area 2 → Area 7 → Area 8 → Area 9 → Area 10
```

| 阶段 | 内容 | 依赖 | 角色 | 粗估 | 状态 |
|---|---|---|---|---|---|
| P0 | Area 6 LLM 层加固 + Area 5 契约/裁决定位 | 无 | 后端 | 3–4 天 | ✅ |
| P1 | Area 1 真实数据影子运行 | 无 | 后端+测试 | 5–6 天 | ✅ |
| P2 | Area 3 置信度校准 + Area 4 执行偏差核对 | Area 1 | 后端 | 4–5 天 | ✅/进行中 |
| P3 | Area 2 治理闭环（聚合+审批+生效） | Area 3/4 | 后端+前端 | 4–5 天 | 待开始 |
| P4 | Area 7 信号可操作化 | Area 3/5 | 后端 | 4–5 天 | 待开始 |
| P5 | Area 8 进攻型交易工具 | Area 3/7 | 后端 | 6–8 天 | 待开始 |
| P6 | Area 9 数据维度补全 | Area 1/8 | 后端 | 5–6 天 | 待开始 |
| P7 | Area 10 高阶决策辅助 | Area 1/9 | 后端 | 5–7 天 | 待开始 |
| 收尾 | 治理看板 v2 + 交易员实测 + 总验收 | 全部 | 全员 | 3–5 天 | 待开始 |

---

## 1. Area 1：真实数据影子运行（数据地基，P1）

### 1.1 现状与差距
`shadow_run/scenarios.py` 用 `_intraday_points()` **手工构造**恰好触发每条规则的量价形态，5 个交易日是 5 条预编排剧本。后果：
- DoD"5 日无未捕获异常"天然通过（场景被设计成不报错）。
- 规则引擎/Sentinel/RiskAgent **从未在真实盘面验证**，误报/漏报率未知。
- "运行→度量→优化"闭环无数据回流。

### 1.2 目标
用**真实/历史行情**驱动 `invoke_orchestrator`，并在**事后**（不穿越）对每个判定打 ground-truth 标签，统计每条规则的命中率/误报率/漏报率。

### 1.3 具体方案

**1.3.1 数据源**
- 首选 `DataAdapter` 直连实时/历史行情（opentdx）；次选 `data/fixtures/market/limit_up_*.json`（已有 2026-11-20…24 真数据日期）+ `data/fixtures/stocks/` 个股。
- 新增 `shadow_run/live_runner.py`：按交易日日期列表，逐日用真数据构造 `AgentState` 初始输入（`market_snapshot` / `auction_*` / `sector_limit_up` / `intraday` 等），跑 `invoke_orchestrator`，收集各节点输出。

**1.3.2 事后打标签（防穿越，核心）**
新增 `shadow_run/labeler.py`：标签**只能用决策点之后的数据**。

| 判定 | Ground-truth 标签（事后） | 数据来源 |
|---|---|---|
| 结构判定（复盘） | 次日结构是否匹配（用次日 snapshot 重跑 RuleEngine 判定的实际结构） | 次日行情 |
| 开盘验证证伪 | 证伪后 30min 内板块涨停是否持续走弱 / 炸板率是否升 | 当日 open30 后分时 |
| 诱多/诱空 | 突破关键位后 N 根内是否真反转（价回到关键位另一侧） | 当日分时 |
| 做 T 建议 | 建议方向与当日实际分时背离是否回归一致 | 当日分时 |

标签函数签名统一：`label(decision_point_ts, result, subsequent_bars) -> str`。

**1.3.3 指标计算**
扩展 `ShadowReport`（`shadow_run/runner.py`），新增聚合属性：

```python
@property
def structure_accuracy(self):      # 结构判定准确率
@property
def falsify_hit_rate(self):         # 证伪判定命中率（真证伪/真证伪+误报）
@property
def false_positive_rate(self):      # 误报率（判证伪但未证伪 / 诱多未诱）
@property
def false_negative_rate(self):      # 漏报率
@property
def t_trade_win_rate(self):         # 做 T 建议胜率
@property
def per_rule_stats(self):           # 每条 R_STRUCT_*/规则 的 TP/FP/FN
```

### 1.4 验收标准（DoD）
- [ ] 至少 5 个真实交易日跑通，每交易日有 ground-truth 标签（非剧本）。
- [ ] 无穿越：标签函数断言只消费 `≥ decision_point_ts` 的 bar。
- [ ] 输出 per-rule 的 TP/FP/FN 与四类命中率；无未捕获异常。
- [ ] 新增 `tests/test_shadow_live.py`（≥15 项）：边界日（无数据/单维度/双维度）不崩、标签不穿越、指标非空。

### 1.5 工作量 / 风险
- 风险：fixture 覆盖不足 → 先用 opentdx 实盘补 5 日真数据；实盘受限则用历史回放。
- 粗估 5–6 天（含 labeler + 指标 + 测试）。

---

## 2. Area 2：治理闭环（度量→迭代，P3）

### 2.1 现状与差距
- `thresholds.py` 阈值为**硬编码 `_DEFAULTS`**；"语义记忆版本化+人工确认"仅生产路径存在，离线/测试/影子运行**全走默认值**。
- `JournalAgent._generate_threshold_proposal`（O-06）**已能生成** `ThresholdProposal`（如炸板率连续偏离→提议上调），但**无人聚合、无人审批、无人追踪**——提案石沉大海。
- 无"失败案例全量归档、定期提炼共性问题"机制。

### 2.2 目标
把"偏差聚合 → 阈值提案 → 人工审批 → 生效留痕 → 效果回测"做成**真正的批处理闭环**，而非 JournalAgent 写完即止。

### 2.3 具体方案

**2.3.1 新增 `kagent/governance/` 包**

- `aggregator.py`：`DeviationAggregator`，按窗口（默认 5/20 日）聚合：
  - JournalAgent 的 `DeviationRecord`；
  - Area 1 的 per-rule 命中率；
  - Area 4 的执行偏差率。
  - 检测系统性问题：某阈值对应信号**持续越界**（漏报）或**永不到界**（误报/过保守）→ 生成 `ThresholdProposal`。
- `proposals.py`：`ThresholdProposalStore`，CRUD `ThresholdProposal`（`date/metric/current/proposed/direction/evidence_json/status/created_by/decided_by/decided_at`）。
- 状态机：`pending → approved / rejected`；`approved` 后写入 `threshold_config` 缓存 + 语义记忆版本表 + `threshold_proposals` 表留痕。

**2.3.2 表结构（PostgreSQL）**
```sql
CREATE TABLE threshold_proposals (
  id            BIGSERIAL PRIMARY KEY,
  date          DATE NOT NULL,
  metric        TEXT NOT NULL,          -- 如 fail_rate / grouping_sector
  current_value REAL,
  proposed_value REAL,
  direction     TEXT NOT NULL,          -- raise/lower
  sample_count  INT NOT NULL,
  evidence_json JSONB,                  -- 支撑证据（序列/命中率）
  status        TEXT NOT NULL DEFAULT 'pending',  -- pending/approved/rejected
  created_by    TEXT,
  decided_by    TEXT,                   -- 人工 id
  decided_at    TIMESTAMPTZ,
  created_at    TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE threshold_versions (          -- 语义记忆版本化（沿用 plan 设计）
  key TEXT PRIMARY KEY, value REAL, version INT,
  approved_by TEXT, effective_from DATE, changed_at TIMESTAMPTZ DEFAULT now()
);
```

**2.3.3 触发与调度**
- 新增 CLI `kagent-governance review`：收盘后跑一个 `GovernanceJob`，聚合近 N 日 → 产出提案 → 落 `pending` → 推 SSE 事件到治理看板。
- 复用现有 `runtime/scheduler.py` 的 JobSpec 机制，加一个 `governance` job（15:00 后）。

**2.3.4 与 Area 3/4 耦合**
- `DeviationAggregator` 接收 Area 3 的校准 ECE、Area 4 的执行偏差率作为输入，形成统一数据源。

### 2.4 验收标准（DoD）
- [ ] 5 日影子运行至少产出 **1 条** `ThresholdProposal`（含 sample_count + direction + evidence）。
- [ ] 审批流：`approved` 后 `threshold_config` 生效、`threshold_versions` 留版本、`status=approved`。
- [ ] 提案在治理看板可追踪（pending/approved/rejected 全态）。
- [ ] `tests/test_governance.py`（≥10 项）：越界检测、审批流转、不穿越、LLM 不决定阈值。

### 2.5 工作量 / 风险
- 风险：聚合规则过严/过松 → 先用 Area 1 真实数据调参；保持**纯规则**（遵循"LLM 不决定阈值"铁律）。
- 粗估 4–5 天（含表、聚合器、审批、前端、测试）。

---

## 3. Area 3：置信度校准（P2）

### 3.1 现状与差距
- Sentinel 对诱多/诱空**硬编码 confidence=0.7**；`_style_shift_confidence` 自写公式；RuleEngine 用 `_hi/_lo` 归一。
- **全部未校准**：数值差异（0.88 vs 0.72）无法证明与真实准确率相关。
- 输出"采信/证伪徽章"却带**虚假精度**，UI 给人不该有的可信感。

### 3.2 目标
对核心判定做**可靠性校准**：按置信度分箱，比较"箱平均置信度"与"箱实际准确率"，量化并修正偏差。

### 3.3 具体方案

**3.3.1 新增 `kagent/metrics/calibration.py`**
```python
def bin_confidences(conf: list[float], acc: list[bool], bins=10) -> list[BinStat]
def compute_ece(conf, acc, bins=10) -> float          # Expected Calibration Error
def fit_calibrator(samples: list[(raw_conf, acc)]) -> Calibrator   # 简单分位/Platt
def calibrate(c: Calibrator, raw: float) -> float
```
- `BinStat{bin_lo, bin_hi, avg_conf, accuracy, count}`。

**3.3.2 接入判定路径**
- 结构判定：`structure_confidence` 经校准器 → 输出校准后值；label 用 Area 1 的"次日结构是否匹配"。
- 诱多/诱空：`confidence` 经校准；label 用"突破后 N 根是否真反转"。
- 校准参数存语义记忆（版本化）；样本量 `< MIN_SAMPLES`（默认 30）时**不校准**，标记"校准不足"。

**3.3.3 UI**
- 徽章旁加"校准状态"角标：`校准中 n=xx` / `校准不足(需≥30样本)`；
- 治理看板出可靠性曲线（置信度 vs 准确率散点 + ECE 趋势）。

### 3.4 验收标准（DoD）
- [ ] 结构判定、诱多/诱空两类 ECE 有量化输出（before/after）。
- [ ] 样本不足时 UI 标"校准不足"而非显示高精度。
- [ ] `tests/test_calibration.py`：人工构造样本验证 ECE 计算、分箱、校准单调性。

### 3.5 工作量 / 风险
- 风险：历史样本少 → 先用 Area 1 积累；校准器保守降级（样本少就用原始置信度）。
- 粗估 4–5 天。

---

## 4. Area 4：执行偏差核对（P2）

### 4.1 现状与差距
`live/action.py` 自承认：
> "需要成交回单才能算真实执行偏差（当前无券商接口）"
> "没有账户资金与成交回单：仓位按风险百分比估算，执行偏差无法自动核对"

JournalAgent 的"计划 vs 实际"基于**意图**（TradeIntent），非真实成交。

### 4.2 目标
**接券商前**用可用信号（人工决策台 `HumanDecision`）做**近似执行偏差核对**，并明确标注估算来源；**接券商后**切换真实回单。

### 4.3 具体方案

**4.3.1 近似核对（MVP，无券商）**
扩展 `live/deviation.py`，新增无券商路径：
```python
@dataclass
class ExecutionDeviation:
    date: str
    suggested_action: str          # TTradingAgent 建议
    human_decision: str            # 人工决策台 confirm/reject/amend（human_decision 表）
    suggested_size: float
    confirmed_size: float
    deviation_pct: float           # (确认-建议)/建议
    off_plan: bool                 # 是否预案外（应恒 False，经 R1/R6 校验）
    source: str                    # "human_decision_proxy" | "broker_fill"
    note: str
```
- `off_plan` 校验：人工确认动作若不在观察池 → `off_plan=True`（即便 R1 已拦，做双保险统计）。
- 数据：`human_decision.py` 已有 `action=confirm/reject/amend + reason + approved_by`，直接取用。

**4.3.2 真实核对（券商接入后）**
- `source="broker_fill"` 时，用成交回单 vs TradeIntent 算真实偏差；老路径保留并标记 `deprecated`。

**4.3.3 聚合**
- 执行偏差率喂给 `DeviationAggregator`（Area 2），纳入治理看板"质量维度"。

### 4.4 验收标准（DoD）
- [ ] 每交易日生成 ≥1 `ExecutionDeviation`（建议 vs 人工决策），`source="human_decision_proxy"`。
- [ ] `off_plan` 统计与 R1/R6 一致；偏差率可聚合。
- [ ] 明确 `note` 标注"估算，无券商回单"。
- [ ] `tests/test_deviation.py`：proxy 路径 + 未来 broker 路径（fixture 回单）各≥5 项。

### 4.5 工作量 / 风险
- 风险：proxy 与真实偏差口径不一致 → 文档明确区分，券商接入时统一。
- 粗估 3–4 天。

---

## 5. Area 5：节点间契约与裁决定位（P0）

### 5.1 现状与差距
- **通信规范支柱**：Agent 间无协议化消息体，仅共享 `state` 键；无共享记忆池；无通信轮次熔断（因为是顺序机，本无拉扯问题——但说明非协作）。
- **冲突裁决支柱**：仅 RiskAgent BLOCK 一票否决（做得好，fail-closed）；**事实类冲突**（Open30 证伪 vs Sentinel 诱多打架）**无数据核验通道**；**方案类冲突**（路径选择）**无目标对齐校验**。

### 5.2 目标定位
**明确本项目是"编排流水线"而非"协作系统"**——这是正确的设计取舍，应**在文档和指标上对齐**，而非硬套协作支柱。但补两个真实缺口：

**(a) 节点间契约化**（通信规范的合理内核）
- 每个 Agent 输入/输出用 `AgentState` 键 + 契约类严格约束，沿用 `_validate_initial` 思路**横向扩展**到节点间接口。
- 新增 `tests/test_node_contracts.py`：断言每个节点的**输出字段**满足下游节点的**输入白名单**（如 `node_open_verify` 输出 `open30_verdict` 字段满足 RiskAgent R8 所需）。

**(b) 事实类裁决通道**
- 当跨 Agent 结论冲突时（如开盘证伪 vs 盘中诱多），**强制回查原始 `snapshot`/涨停池**做数据核验，而非靠状态机路由带过。
- 裁决分级（对齐框架第 4 问）：
  | 冲突类型 | 裁决路径 | 本项目落地 |
  |---|---|---|
  | 事实类（数据/案例分歧） | 调权威数据源交叉验证 | 回查 snapshot/涨停池，标 `cross_checked` |
  | 方案类（路径选择） | 回归原始目标量化贡献 | 用 `verify_point_hit_rate` 选贴合目标的档位 |
  | 风险类（原则性分歧） | 人工兜底 | RiskAgent BLOCK（现有，保持） |

### 5.3 验收标准（DoD）
- [ ] `test_node_contracts.py` 覆盖全部 10 个节点的输出→下游白名单。
- [ ] 冲突场景有 `cross_checked` 标记与回查日志；测试≥5 项。
- [ ] `plan.md`/本文档明确"编排流水线"定位，指标采用"接口契约完备率"而非"协作效率"。

### 5.4 工作量
- 粗估 2–3 天（主要是测试与文档，代码改动小）。

---

## 6. Area 6：LLM 层加固（P0）

### 6.1 现状与差距
LLM 层是项目亮点（六层校验、字段引用白名单、降级模板、白盒 `llm_calls`），但：
- `_check_schema` 只判 `isinstance(parsed, dict)`，**严格 schema 校验被"下推给调用方"**，调用方不一定都做 → 会漏。
- **离线 provider 恒返回占位文本** → 影子运行里每次"LLM 调用"都是假的，LLM 路径**从未真实验证**。
- **一致性接线待确认**：ReviewAgent 的 LLM `guess` 是否真被拿去与 RuleEngine 判定的 `structure_type` 比对（`consistency` 校验依赖把结论传进去）。

### 6.2 具体方案

**6.2.1 schema 校验收口**
- `LLMClient._check_schema` 改为**从 prompt registry 取该 prompt 的 schema 做严格校验**（不再只判 dict）；失败即重试/降级，不再下推。
- `tests`：每个 prompt 用 fixture 输入断言严格 schema 命中/失败。

**6.2.2 一致性接线确认与测试**
- 新增 `tests/test_llm_consistency.py`：注入"LLM 输出结构类型 ≠ 规则判定"的输入 → 断言系统以规则为准、`conflict=true` 并告警。
- 若接线缺失，在 `node_after_hours` 把 `structure_type`（规则传入）显式传给 `invoke(..., consistency=True)`。

**6.2.3 真实 LLM 回归**
- 影子运行**至少用一批真实历史复盘**过 LLM 路径（不全是离线占位）；CI 中保留离线默认，新增"实盘 LLM 回归"可选开关。

### 6.3 验收标准（DoD）
- [ ] 严格 schema 校验收口到 client；无下推。
- [ ] 一致性冲突测试断言通过。
- [ ] LLM 路径有真实回归覆盖。

### 6.4 工作量
- 粗估 3–4 天。

---

## 7. Area 7：信号可操作化（P4，交易员体验层）

### 7.1 现状与差距
Area 3 完成了置信度校准的工程闭环，但输出对交易员**不可操作**：
- `confidence=0.73` 是工程审计指标，交易员无法据此决策。
- `evidence=["price=12.5>ref=12.30", "upper_shadow=1.5%"]` 是技术字段名列表，需心算翻译。
- `ScenarioPlan.action="加大仓位关注龙头"` 是自由文本，不可执行。
- 信息分散在 ReviewCard / IntradayAlerts / SignalEvent / TradeIntent 四个契约中，无统一行动面板。
- 告警去重 30min 固定窗口，盘中状态可能已完全改变。

### 7.2 目标
把 Agent 输出从「工程审计报告」翻译为「交易员可直接使用的决策辅助」。

### 7.3 具体方案

**7.3.1 置信度三档翻译器**
新增 `kagent/metrics/confidence_translate.py`：

```python
def translate_confidence(raw: float, calibrated: float | None, n_samples: int) -> ConfidenceLabel:
    """
    返回三档标签 + 历史命中率角标：
    - HIGH  (≥0.7 且 n≥30): "高确信·近{n}次命中{hit}"
    - MEDIUM(0.4-0.7 或 n<30): "中等·需额外确认"
    - LOW   (<0.4): "低·仅观察"
    """
```

- 所有对外暴露的 `confidence` 字段旁新增 `confidence_label: str` 和 `confidence_detail: str`。
- `IntradayAlert`、`SignalEvent`、`StructureHypothesis` 三个契约均加此字段。
- 校准不足时自动降级为 MEDIUM/LOW，不显示 HIGH。

**7.3.2 证据自然语言渲染器**
新增 `kagent/metrics/evidence_render.py`：

```python
def render_evidence(evidence: list[str], kind: str) -> str:
    """
    将技术字段名列表翻译为自然语言：
    ["price=12.5>ref=12.30", "upper_shadow=1.5%", "vol_ratio=0.72"]
    → "突破12.30关键位后冲高至12.50，上影线1.5%，量能萎缩(量比0.72)"
    """
```

- 模板驱动，按 `kind`（bull_trap/bear_trap/style_shift/...）选择句式。
- `IntradayAlert.evidence_readable: str` 新字段，保留原始 `evidence` 供审计。

**7.3.3 行动汇总面板（ActionSummary）**
新增 `kagent/contracts/action.py`：

```python
class ActionItem(BaseModel):
    priority: Literal["DO", "DON'T", "WATCH"]
    category: str          # 开仓/止损/做T/仓位/观察
    target: str            # 标的代码或"全市场"
    instruction: str       # 自然语言指令
    condition: str         # 触发条件
    confidence_label: str  # HIGH/MEDIUM/LOW
    source: str            # 来源 agent

class ActionSummary(BaseModel):
    date: str
    phase: str             # AUCTION/OPEN/INTRADAY/T_WINDOW/CLOSE
    items: list[ActionItem]
    risk_status: str       # NORMAL/HALT/CAUTION
    generated_at: datetime
```

- 由 Orchestrator 在每个 Phase 结束时聚合各 Agent 输出，生成当前阶段的 ActionSummary。
- SSE 推送新增 `action_summary` 事件类型。
- UI 以卡片列表展示，DO=绿色、DON'T=红色、WATCH=黄色。

**7.3.4 预案结构化**
`ScenarioPlan.scenarios` 的 action 字段从自由文本改为结构化：

```python
class ScenarioAction(BaseModel):
    description: str           # 原自由文本（保留兼容）
    action_type: Literal["ADD", "REDUCE", "HOLD", "CLOSE", "WAIT"]
    target_codes: list[str]    # 标的列表
    size_ratio: float | None   # 目标仓位比例
    stop_loss: float | None    # 止损价
    take_profit: float | None  # 止盈价
    falsify: str               # 证伪条件
```

- 向后兼容：旧字符串格式自动包装为 `ScenarioAction(description=old_str)`。
- LLM 生成预案时 schema 约束输出结构化字段。

**7.3.5 告警去重动态窗口**
`monitor.py` AlertHub 去重窗口按类型调整：

| 告警类型 | 去重窗口 | 理由 |
|---|---|---|
| bull_trap / bear_trap | 5 min | 诱多/诱空窗口短，30min 内状态可能反转 |
| style_shift | 30 min | 风格切换是宏观判断，变化慢 |
| HOLDING_STOP / T1_TRAP | 1 min | 持仓止损需即时响应 |
| structure_alert / flow_alert | 15 min | 中等频率 |
| accelerate / retreat | 10 min | 趋势判断中等时效 |

### 7.4 验收标准（DoD）
- [ ] 所有对外 confidence 旁有 `confidence_label`（HIGH/MEDIUM/LOW）+ `confidence_detail`。
- [ ] `IntradayAlert.evidence_readable` 非空且人工可读。
- [ ] 每个 Phase 输出 `ActionSummary`，SSE 可推送。
- [ ] `ScenarioPlan` 支持结构化 action，旧格式兼容。
- [ ] 告警去重窗口按类型动态配置。
- [ ] `tests/test_action_summary.py` ≥10 项：三档翻译边界、证据渲染、ActionSummary 聚合、去重窗口。

### 7.5 工作量 / 风险
- 粗估 4–5 天。
- 风险：LLM 生成结构化预案可能不稳定 → 用 schema 约束 + 规则降级兜底。
- 依赖：Area 3（校准数据）、Area 5（契约收口）。

---

## 8. Area 8：进攻型交易工具（P5，核心盈亏能力）

### 8.1 现状与差距
Agent 防守能力强（风控/证伪/纪律），但缺少直接帮助交易员**赚钱**的工具：
- 无板块内梯队排序，龙头封板后无法精准选接力标的。
- 只有静态止损，浮盈坐过山车。
- 竞价只看快照不看趋势演变。
- 仓位建议是文本描述，非量化指令。

### 8.2 目标
补齐 P0 级进攻型工具，使 Agent 从「防亏损」升级为「助盈利」。

### 8.3 具体方案

**8.3.1 板块梯队排序引擎**
新增 `kagent/analysis/echelon.py`：

```python
class EchelonRank(BaseModel):
    code: str
    name: str
    echelon: Literal["leader", "vanguard", "second_tier", "follower"]
    board_count: int        # 连板数
    first_limit_time: str   # 首封时间
    seal_strength: float    # 封单强度（封单量/流通盘）
    sector: str

def rank_sector_echelon(sector: str, members: list[dict]) -> list[EchelonRank]:
    """
    排序逻辑（纯规则，非LLM）：
    - leader: 最高连板 + 最早封板 + 封单最强
    - vanguard: 连板≥leader-1 或 同日首封前3
    - second_tier: 有涨停但连板<leader-1
    - follower: 涨幅>5%但未涨停
    """
```

- 数据来源：`board_members` 已有排序 + `limit_up_store` 封板时间。
- 集成到 `LiveMarketService.snapshot()` 的 `hot_concepts` 输出中。
- SSE 推送新增 `sector_echelon` 事件。

**8.3.2 动态移动止损 / 盈利保护**
新增 `kagent/live/trailing_stop.py`：

```python
class TrailingStopConfig(BaseModel):
    activate_pct: float = 0.05    # 浮盈≥5%激活
    trail_pct: float = 0.02       # 回撤2%触发
    min_profit_pct: float = 0.03  # 最低保利润3%

class TrailingStopMonitor:
    def check(self, code: str, entry_price: float, current_price: float,
              high_since_entry: float, config: TrailingStopConfig) -> TrailingStopAlert | None:
        """
        浮盈≥activate_pct → 记录最高价 → 从最高价回撤≥trail_pct → 触发告警
        保证卖出价 ≥ entry_price × (1 + min_profit_pct)
        """
```

- 集成到 `monitor.py` AlertHub，新增 `TRAILING_STOP` 告警类型。
- 每只持仓股独立跟踪，状态存内存（盘中重启丢失可接受）。
- 触发时推送 `ActionItem(priority="DO", category="止损", ...)`。

**8.3.3 竞价趋势分析器**
新增 `kagent/analysis/auction_trend.py`：

```python
class AuctionTrend(BaseModel):
    code: str
    price_slope: float       # 9:20→9:25 价格斜率（正=走高，负=走低）
    volume_trend: float      # 匹配量变化率
    cancel_ratio: float      # 撤单比（9:15-9:20撤单量/总委托量）
    effective_high_open: bool  # 9:20后价格稳定走高 → 有效高开
    summary: str             # 自然语言摘要

def analyze_auction_trend(auction_items: list[dict]) -> AuctionTrend:
    """
    关键逻辑：
    - 9:15-9:20 可撤单阶段的数据仅作噪声参考
    - 9:20-9:25 不可撤单阶段的价格走势才是真信号
    - 匹配量持续放大 + 价格稳定 → 有效高开
    - 匹配量萎缩 + 价格下滑 → 虚假高开
    """
```

- 需要采集 9:15-9:25 多个时间点的竞价快照（当前 `auction()` 只返回最新）。
- 新增 `LiveMarketService.auction_history()` 缓存多快照。
- 集成到 `node_auction` 验证逻辑中，作为 `VerificationVerdict` 的补充输入。

**8.3.4 量化仓位计算器**
新增 `kagent/analysis/position_sizing.py`：

```python
class PositionSizingInput(BaseModel):
    win_rate: float           # 近期胜率（来自 calibration/shadow_run）
    avg_win_loss_ratio: float # 平均盈亏比
    volatility: float         # 标的波动率（20日ATR/价格）
    max_position: float       # 账户最大仓位上限
    current_position: float   # 当前仓位
    scenario: str             # above/inline/below

def calculate_position_size(inp: PositionSizingInput) -> float:
    """
    凯利公式变体 + 波动率调整：
    kelly_fraction = win_rate - (1-win_rate)/avg_win_loss_ratio
    vol_adjust = target_vol / volatility
    size = min(kelly_fraction * vol_adjust, max_position - current_position)
    保底：below情景 ≤ 0.3，inline ≤ 0.6，above ≤ max_position
    """
```

- 替代 `ScenarioPlan.action` 的自由文本仓位描述。
- 输入来自 Area 3 校准数据（胜率）+ 行情数据（波动率）。
- 输出写入 `TradeIntent.size_ratio`，替代硬编码。

### 8.4 验收标准（DoD）
- [ ] 板块梯队排序输出 leader/vanguard/second_tier/follower 四层，SSE 可推送。
- [ ] 动态止损在浮盈≥5%后回撤≥2%时触发告警，保证最低保利润。
- [ ] 竞价趋势分析区分有效/虚假高开，集成到开盘验证。
- [ ] 仓位计算器基于凯利+波动率输出量化 size_ratio，替代文本描述。
- [ ] `tests/test_echelon.py` ≥8 项、`tests/test_trailing_stop.py` ≥6 项、`tests/test_auction_trend.py` ≥6 项、`tests/test_position_sizing.py` ≥6 项。

### 8.5 工作量 / 风险
- 粗估 6–8 天。
- 风险：竞价多快照采集依赖 opentdx 轮询频率，可能被限流 → 降级为 3 个关键点（9:20/9:23/9:25）。
- 风险：凯利公式对胜率敏感，样本不足时降级为固定比例 → 复用 Area 3 校准状态。
- 依赖：Area 3（胜率数据）、Area 7（ActionSummary 集成）。

---

## 9. Area 9：数据维度补全（P6，信息完整性）

### 9.1 现状与差距
Agent 的信息颗粒度在日线级别足够，但缺少以下 P1 级数据维度：
- 昨日涨停股今日溢价只有粗粒度数字，缺分组统计。
- 资金流只有日级汇总，缺逐笔大单/小单拆分。
- 每日独立判定结构，缺跨日板块轮动追踪。
- 个股-板块联动强度未实时计算。

### 9.2 目标
补齐数据维度，使 Agent 的信息覆盖面接近熟练交易员的观察范围。

### 9.3 具体方案

**9.3.1 涨停溢价分组统计**
扩展 `kagent/store/pool_store.py`：

```python
def premium_grouped(self, date: str) -> dict:
    """
    返回：
    {
      "first_board": {"count": N, "avg_premium": X%, "positive_rate": Y%},
      "second_board": {...},
      "high_board_3plus": {...},
      "overall": {...}
    }
    分组依据：昨日涨停时的连板高度（从 limit_up_store 取）
    """
```

- 集成到 `LiveMarketService.snapshot()` 输出。
- 用于情绪周期判断（首板溢价下降 → 打板策略期望值降低）。

**9.3.2 逐笔大单检测**
新增 `kagent/analysis/large_order.py`：

```python
class LargeOrderSignal(BaseModel):
    code: str
    net_large_buy: float      # 大单净买入额
    large_buy_ratio: float    # 大单买入占比
    retail_sell_ratio: float  # 散户卖出占比
    divergence: bool          # 大单买+散户卖 → 主力吸筹信号

def detect_large_orders(transactions: list[dict], threshold: float = 500000) -> LargeOrderSignal:
    """
    逐笔成交按金额阈值拆分大单/小单。
    大单净买入 > 0 且散户净卖出 > 0 → 主力吸筹。
    注意：只做交叉验证，不作为触发条件（铁律）。
    """
```

- 数据来源：`transaction()` 逐笔成交。
- 集成到 `sentinel.py` 的 `flow_crosscheck` 字段（仅疑问，不触发）。
- 不做独立告警，只在诱多/诱空告警的 `flow_crosscheck` 中附加。

**9.3.3 板块轮动追踪器**
新增 `kagent/analysis/sector_rotation.py`：

```python
class RotationSignal(BaseModel):
    today_leaders: list[str]     # 今日领涨板块
    yesterday_leaders: list[str] # 昨日领涨板块
    new_entries: list[str]       # 新进入领涨的板块
    exits: list[str]             # 退出领涨的板块
    continuity: float            # 领涨连续性（0-1）
    rotation_direction: str      # "扩散"/"收敛"/"切换"

def track_sector_rotation(today_stats: list, yesterday_stats: list) -> RotationSignal:
    """
    比较今日 vs 昨日板块排名变化。
    连续性高 → 主线确认；连续性低 → 轮动加速，不宜追高。
    """
```

- 数据来源：每日 `sector_stats` 快照持久化到 `data/cache/sector_history.json`。
- 集成到 `ReviewAgent` 的 `sector_flow` 字段。
- 用于预案生成：轮动加速时降低仓位上限。

**9.3.4 个股-板块联动强度**
新增 `kagent/analysis/coupling.py`：

```python
class CouplingScore(BaseModel):
    code: str
    sector: str
    correlation_5d: float    # 5日收益相关系数
    lead_lag: int            # 领先/滞后天数（正=领先板块）
    strength: Literal["strong", "moderate", "weak", "decoupled"]

def compute_coupling(code: str, sector: str, window: int = 5) -> CouplingScore:
    """
    用 hist_concept_query 获取共动邻居，计算与板块指数的相关性。
    strong: corr≥0.7 → 真跟涨
    decoupled: corr<0.3 → 假跟涨，独立逻辑
    """
```

- 集成到诱多检测：突破但 coupling=decoupled → 加强诱多嫌疑。
- 集成到选股：coupling=strong 的标的优先入观察池。

### 9.4 验收标准（DoD）
- [ ] 涨停溢价分组统计输出首板/二板/高位板三组，含 count/avg_premium/positive_rate。
- [ ] 大单检测输出 net_large_buy/large_buy_ratio，集成到 flow_crosscheck。
- [ ] 板块轮动追踪输出连续性分数和方向，集成到复盘卡。
- [ ] 联动强度评分集成到诱多检测和选股逻辑。
- [ ] `tests/test_premium_grouped.py` ≥5 项、`tests/test_large_order.py` ≥5 项、`tests/test_sector_rotation.py` ≥5 项、`tests/test_coupling.py` ≥5 项。

### 9.5 工作量 / 风险
- 粗估 5–6 天。
- 风险：逐笔成交数据量大 → 采样或滑动窗口限制。
- 风险：板块历史快照需新增持久化 → 用 JSON 文件，不进数据库。
- 依赖：Area 1（真实数据源）、Area 8（梯队排序共用板块数据）。

---

## 10. Area 10：高阶决策辅助（P7，长期演进）

### 10.1 现状与差距
以下为 P2 级改进，完善体系但不直接影响短期盈亏：
- 情绪周期只有 7 种结构类型的粗粒度分类。
- 无历史相似日回溯对比。
- 无跨市场联动（A/H 溢价、期指基差）。
- 无盘口语言（挂单/撤单/对倒）。

### 10.2 目标
建立高阶分析能力，使 Agent 从「日内战术辅助」进化为「战略决策伙伴」。

### 10.3 具体方案

**10.3.1 情绪周期精细指标**
新增 `kagent/analysis/sentiment_cycle.py`：

```python
class SentimentMetrics(BaseModel):
    promotion_rate: float      # 晋级率：昨日涨停→今日继续涨停
    loss_effect: float         # 亏钱效应：昨日涨停今日平均跌幅
    limit_down_seal: float     # 跌停封单强度
    consecutive_limit_up: int  # 最高连板高度
    breadth_ratio: float       # 上涨家数占比
    cycle_phase: Literal["ice", "warmup", "hot", "overheat", "cooling"]

def compute_sentiment_cycle(metrics: SentimentMetrics) -> str:
    """
    五阶段情绪周期（纯规则）：
    ice: 晋级率<20% + 亏钱效应>3%
    warmup: 晋级率20-40% + 最高连板≤3
    hot: 晋级率>50% + 最高连板≥5
    overheat: 晋级率>70% + 跌停封单增加
    cooling: 晋级率下降 + 亏钱效应上升
    """
```

- 替代当前 7 种结构类型的粗粒度情绪判断。
- 集成到 `ReviewAgent` 和 `ScenarioPlan` 生成逻辑。

**10.3.2 历史相似日回溯**
新增 `kagent/analysis/similar_days.py`：

```python
class SimilarDayResult(BaseModel):
    date: str
    similarity: float          # 相似度分数
    structure_type: str
    next_day_return: float     # 次日大盘涨跌
    key_difference: str        # 与今日的关键差异

def find_similar_days(current_features: dict, history: list[dict], top_k: int = 5) -> list[SimilarDayResult]:
    """
    特征向量：涨停数/炸板率/涨跌家数比/板块集中度/量能/结构类型
    余弦相似度排序，返回 top_k 相似日及次日表现。
    仅供辅助参考，不作为决策依据。
    """
```

- 数据来源：shadow_run 历史结果 + 行情快照持久化。
- 集成到盘后复盘卡，作为「历史参考」展示。
- **明确标注「仅供参考，不构成建议」**。

**10.3.3 跨市场联动监控**
新增 `kagent/analysis/cross_market.py`：

```python
class CrossMarketSignal(BaseModel):
    ah_premium: float          # A/H 溢价指数
    futures_basis: float       # 期指基差（IF/IC/IM）
    us_cn_correlation: float   # 隔夜美股与A股相关性
    signal: str                # "A股折价修复机会"/"期指贴水预警"/...

def monitor_cross_market() -> CrossMarketSignal:
    """
    数据来源：goods_quotes 扩展市场接口（港股/期货/美股）。
    仅做宏观背景参考，不触发交易信号。
    """
```

- 集成到 `PreMarketBrief` 和盘后复盘。
- 不做盘中实时推送（跨市场信号时效性低）。

**10.3.4 盘口语言分析（Level2）**
> ⚠️ **前置条件**：需要 Level2 数据源接入。当前 opentdx 仅提供 Level1。
> 本项为**预留设计**，待数据源就绪后实施。

```python
# 预留接口设计
class OrderBookAnalysis(BaseModel):
    bid_depth: float           # 买盘深度
    ask_depth: float           # 卖盘深度
    imbalance: float           # 买卖不平衡度
    cancel_speed: float        # 撤单速度
    spoofing_detected: bool    # 虚假挂单检测
```

- 当前阶段：在契约中预留字段，实现返回 `None`。
- 数据源就绪后：接入 Level2 API，实现盘口分析。

### 10.4 验收标准（DoD）
- [ ] 情绪周期输出五阶段标签，集成到复盘和预案。
- [ ] 历史相似日返回 top5 及次日表现，标注「仅供参考」。
- [ ] 跨市场信号集成到盘前简报和盘后复盘。
- [ ] 盘口分析接口预留，Level2 未接入时优雅降级。
- [ ] `tests/test_sentiment_cycle.py` ≥6 项、`tests/test_similar_days.py` ≥5 项、`tests/test_cross_market.py` ≥4 项。

### 10.5 工作量 / 风险
- 粗估 5–7 天（不含 Level2 接入）。
- 风险：历史相似日的特征选择和相似度阈值需反复调优 → 先用 shadow_run 回测验证。
- 风险：Level2 数据源不确定 → 本项为预留设计，不阻塞其他 Area。
- 依赖：Area 1（历史数据）、Area 9（板块轮动/溢价数据）。

---

## 11. 更新后的全景图与排期

### 11.1 依赖关系

```
         ┌──────────────────────────────────────────────────────────┐
         │                  治理看板 governance_report               │
         └──────▲──────────▲──────────▲──────────▲─────────────────┘
                │          │          │          │
         ┌──────┴──┐ ┌────┴────┐ ┌───┴────┐ ┌───┴──────┐
         │Area 7   │ │Area 8   │ │Area 9  │ │Area 10   │  ← 交易员价值层
         │信号可操作│ │进攻工具 │ │数据补全│ │高阶辅助  │
         └──────▲──┘ └────▲────┘ └───▲────┘ └───▲──────┘
                │         │          │           │
         ┌──────┴─────────┴──────────┴───────────┴─────────────┐
         │              Area 3 置信度校准 ✅                      │
         └──────────────────────▲───────────────────────────────┘
                                │
         ┌──────────────────────┴───────────────────────────────┐
         │              Area 1 真实数据影子运行 ✅                │
         └──────────────────────▲───────────────────────────────┘
                                │
         ┌──────────────────────┴───────────────────────────────┐
         │         Area 6 LLM加固 ✅ + Area 5 契约收口 ✅        │
         └──────────────────────────────────────────────────────┘
```

### 11.2 排期建议（单人后端，续 Area 1-6 之后）

| 周 | 里程碑 | 内容 |
|---|---|---|
| W5 | P4 Area 7 | 信号可操作化（置信度翻译+行动面板+证据渲染+预案结构化+去重窗口） |
| W6-W7 | P5 Area 8 | 进攻型工具（梯队排序+动态止损+竞价趋势+仓位计算） |
| W8 | P6 Area 9 | 数据维度补全（溢价分组+大单检测+板块轮动+联动强度） |
| W9-W10 | P7 Area 10 | 高阶辅助（情绪周期+相似日+跨市场+盘口预留） |
| W11 | 总验收 | 全 Area 联调 + 治理看板升级 + 交易员实测反馈 |

### 11.3 优先级说明

| 优先级 | Area | 理由 |
|---|---|---|
| **最高** | Area 7 | 改动最小、体验提升最大；现有信号不可操作是交易员弃用的首要原因 |
| **高** | Area 8 | 直接影响盈亏；梯队排序和动态止损是短线交易员的刚需 |
| **中** | Area 9 | 提升信息完整性；部分功能（大单检测）受限于数据源 |
| **低** | Area 10 | 长期演进；Level2 盘口分析依赖外部数据源，不确定性高 |

---

## 12. 总验收清单（含 Area 7-10）

### 基础设施层（已完成 ✅）
- [x] **Area 6**：schema 校验收口；一致性测试通过；LLM 真实回归覆盖。
- [x] **Area 5**：`test_node_contracts` 全节点通过；冲突有 `cross_checked` 回查。
- [x] **Area 1**：≥5 真实交易日影子运行，无穿越，per-rule TP/FP/FN 输出。
- [x] **Area 3**：结构/诱多两类 ECE 量化；样本不足标"校准不足"。

### 治理层
- [ ] **Area 2**：≥1 条 `ThresholdProposal` 经 pending→approved→生效留痕闭环。
- [ ] **Area 4**：每交易日 ≥1 `ExecutionDeviation`（proxy 源，标注估算）。

### 交易员价值层（新增）
- [ ] **Area 7**：所有 confidence 有三档标签；evidence_readable 非空；ActionSummary 每 Phase 输出；预案结构化；去重窗口动态配置。
- [ ] **Area 8**：板块梯队四层排序 SSE 可推送；动态止损触发告警；竞价趋势区分有效/虚假高开；仓位计算器输出量化 size_ratio。
- [ ] **Area 9**：涨停溢价三组统计；大单检测集成 flow_crosscheck；板块轮动连续性分数；联动强度集成诱多检测。
- [ ] **Area 10**：情绪周期五阶段标签；历史相似日 top5 + 次日表现；跨市场信号集成盘前/盘后；盘口分析接口预留。

### 全局
- [ ] **看板**：十维指标汇总（原五维 + 梯队/止损/竞价/仓位/溢价/大单/轮动/联动/情绪/相似日），样本不足不显高精度。
- [ ] **文档**：`plan.md` 明确"编排流水线"定位，指标体系对齐。
- [ ] **交易员实测**：≥3 名交易员试用 Area 7-8 功能，收集反馈并迭代。

---

## 13. 完整排期（单人后端，约 40–50 天）

| 周 | 里程碑 | 内容 |
|---|---|---|
| W1 | P0 Area 6 + Area 5 | LLM 加固 + 契约/裁决定位 ✅ |
| W2 | P1 Area 1 | 真实影子运行 + labeler + 指标 ✅ |
| W3 | P2 Area 3 + Area 4 | 置信度校准 ✅ + 执行偏差 |
| W4 | P3 Area 2 | 治理闭环 + 治理看板 v1 |
| W5 | P4 Area 7 | 信号可操作化（置信度翻译+行动面板+证据渲染+预案结构化+去重窗口） |
| W6-W7 | P5 Area 8 | 进攻型工具（梯队排序+动态止损+竞价趋势+仓位计算） |
| W8 | P6 Area 9 | 数据维度补全（溢价分组+大单检测+板块轮动+联动强度） |
| W9-W10 | P7 Area 10 | 高阶辅助（情绪周期+相似日+跨市场+盘口预留） |
| W11 | 总验收 | 全 Area 联调 + 治理看板 v2 + 交易员实测反馈 |

> 铁律贯穿全程：**LLM 不决定结构类型/阈值/风控裁决**；所有治理指标由规则统计生成；阈值变更人工确认生效。

---

*文档结束。实施 Agent 按第 0 节依赖顺序与第 13 节排期执行；验收以第 12 节总清单为准。*
