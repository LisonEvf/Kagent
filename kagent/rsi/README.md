# RSI —— Recursive Self-Improvement（递归自我改进）

RSI 是覆盖在 Kagent 交易体系之上的**元学习层**。它不参与盘中判定，而是把
**每一次市场分析 / 交易假设当作一次「可证伪的预测」**，走一条闭环：

```
记录（假设） → 事后回填（结果） → 统计归因（洞见） → 注入规则（反哺）
   Writer        OutcomeTracker      ReviewAgent        SYSTEM_INSIGHTS
```

> 本包是 **Phase 0：反馈数据基础**——契约 + 存储 + 结果追踪 + 写入封装。
> 归因 / 规则注入（Phase 1+）见 `docs/plan.md` 的 RSI 规划。

---

## 1. 核心概念

| 概念 | 类 | 职责 |
|---|---|---|
| 反馈记录 | `AnalysisRecord` | 一条结构化反馈（假设段 + 结果段） |
| 目标预测 | `TargetPrediction` | 对单只标的的方向 / 收益预测 |
| 事后结果 | `AnalysisOutcome` | 实际收益、方向命中率、逻辑证伪 |
| 洞见规则 | `InsightRule` | 从历史反馈提炼、可注入 Prompt 的规律 |
| 反馈存储 | `FeedbackStore` | 只追加语义的持久化（InMemory / JSON 文件） |
| 结果追踪 | `OutcomeTracker` | 按 T+N 回填结果、判定方向、幂等 |
| 行情接口 | `QuoteProvider` | 抽象行情源（生产封装 DataAdapter；测试合成） |
| 写入封装 | `FeedbackWriter` | Agent 侧便捷入口：构造记录 → 写入 |

---

## 2. 快速开始

```python
from kagent.rsi import (
    FeedbackWriter, OutcomeTracker, InMemoryFeedbackStore, TargetPrediction,
)
from kagent.rsi.outcome_tracker import TargetReturn


class MyQuoteProvider:
    """生产环境封装 DataAdapter / opentdx；此处用合成数据演示。"""
    def get_target_return(self, code, from_date, to_date):
        return TargetReturn(return_pct=0.0)  # 真实行情返回区间收益率 %


# 1) 分析发出时：写一条反馈记录（只记假设，不判方向）
store = InMemoryFeedbackStore()
w = FeedbackWriter(store)
rec = w.record(
    analysis_type="structure_hypothesis",
    core_logic="若机器人板块竞价高开家数≥50% 则抱团延续，否则撤退",
    targets=[TargetPrediction(code="600588", name="用友", direction="up")],
    confidence=0.8,
    rsi_tags=["机器人", "抱团", "竞价"],
)

# 2) 盘后（每日收盘后定时调用）：按预期周期回填结果
tracker = OutcomeTracker(store, quote_provider=MyQuoteProvider())
processed = tracker.run_checks()   # 返回本次处理的记录数

# 3) 读取验证结果
verified = store.list_records(verified=True)
for r in verified:
    print(r.id, r.outcome.direction_accuracy, r.outcome.logic_validation)
```

### 定时回填（盘后）

```python
# 每日 15:30 由 APScheduler 触发（对接 kagent.jobs）
tracker.run_checks(analysis_type=None, verified=False)
```

---

## 3. 设计原则（沿用 plan §0 协议）

1. **只追加不修改**：一条 `AnalysisRecord` 写入后，`outcome` 只按目标 `code`
   增量回填（upsert），不删除、不整体覆盖；`status` 仅
   `pending → verified`，**不可回退**。
2. **数据决定方向，LLM 只解释**：`direction_correct` 由实际收益率与预测方向
   比较得出（硬编码死区 ±0.3%，客观可复现），LLM 不介入；`logic_validation`
   才交给 LLM（无网关走模板降级）。
3. **可追溯**：每条记录携带 `input_refs`，可定位到原始复盘卡 / 假设卡。
4. **幂等**：已回填的偏移（`checked_offsets`）不重复计算；`create_record`
   同 id 幂等；重跑安全。

---

## 4. 模块说明

| 文件 | 内容 |
|---|---|
| `contracts.py` | 反馈闭环数据结构：`TargetPrediction` / `AnalysisOutcome` / `AnalysisRecord` / `InsightRule` |
| `store.py` | `FeedbackStore` ABC + `InMemoryFeedbackStore` + `JSONFileFeedbackStore` |
| `outcome_tracker.py` | `OutcomeTracker`（结果回填引擎）+ `QuoteProvider` / `TargetReturn` |
| `writer.py` | `FeedbackWriter`（Agent 写入入口）+ `next_feedback_id` / `reset_counters` |
| `__init__.py` | 统一导出 |

---

## 5. 状态机

```
AnalysisRecord.outcome.status:
    pending ──run_checks──→ verified
                  └─────────→ expired   （可选：超期未验证）

update_target: 按 code 原地 upsert（保持顺序）
create_record: 同 id 幂等
finalize:      status 不可回退（verified → verified）
```

---

## 6. 测试

```bash
python -m pytest tests/test_rsi_feedback.py -v
```

17 项全量离线（`StaticQuoteProvider` 返回合成收益，LLM 走模板降级），覆盖：
- 契约必填 / 边界校验
- 存储只追加、增量回填、状态不可回退、idempotent
- `OutcomeTracker` 方向判定（数据）、幂等、无目标记录、周期尊重
- JSON 存储持久化与 reload
- 端到端：写入 → 回填 → 验证 → 统计口径

---

## 7. 演进路线（Phase 1+）

| 阶段 | 交付 |
|---|---|
| Phase 0（本包） | 反馈契约 + 存储 + 结果追踪 + 写入 |
| Phase 1 | 复盘 `ReviewAgent`：统计归因，提炼 `InsightRule` |
| Phase 2 | 动态 `SYSTEM_INSIGHTS.md` + 人工确认后注入 System Prompt |
| Phase 3 | 置信度校准曲线（预测 confidence vs 实际胜率） |
| Phase 4 | 信号命中率 / 盈亏比反哺规则引擎阈值（人工确认） |
