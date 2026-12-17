# 强弱 v2 改造前基线（W0）

> 记录时间：2026-12-17 16:24（Asia/Shanghai，收盘后）
> 用途：W1–W2 修改前的可复现对照。不是绩效承诺。

## 代码与数据

| 项目 | 值 |
|---|---|
| git HEAD | `5b4f82357286f77c22068d69f9b53d434db64bc3`（main，改造前） |
| `data/cache/live/market_snapshot.json` SHA-256 | `bca2c7db9307a82a0e522e70b3abeceffe39190ee90b988640893cde5dbfd36c` |
| `data/memory/signal_ledger.jsonl` SHA-256 | `d0c35144f5d13f233d6f1752bd50ca9c3793d9e43e73bcdf9efbc82dfad85842` |
| 快照交易日 | 2026-12-17 |

## 关键读数（改造前）

| 字段 | 值 |
|---|---:|
| 涨停 / 跌停 / 炸板 | 50 / 25 / 30 |
| 上涨占比 | 48.84% |
| 炸板率 | 37.5% |
| 市场结构标签 | `撤退` |
| 情绪阶段 | `cooling`，40 分 |
| 量能 `liquidity.ratio` | 0.89x，`NEUTRAL` |
| 策略状态 | `TREND`（震荡 · 同步性居中），score −0.08，confidence 0.585 |
| 因子原始值 | `persistence=0.125`、`concentration=0.6`、`streak_max=3`、`dominance=0.0065` |
| 因子分 | `persistence_factor=-1.0`、`concentration_factor=1.0`、`streak_factor=0.6`、`dominance_factor=-1.0` |
| 判断门控/剧本 | `CONFIRM_ONLY`，`max_total=0.087`（0.25×0.35） |
| 计划/分配 | 1 个计划，0 个 allocation |

同一份快照还有两处后续 W3 才修的口径矛盾（这里只记录，不在 W1–W2 处理）：

- 快照 `streak_max=4`（实际 4 连板），live regime 因子为 3（W2 修）。
- 观察池 L2：`鸣志电器`为龙头（2 连板），`光库科技`为中军；判断卡 `leaders[0]` 的证据标签把 `光库科技`（0 连板）写成「龙头强度」。

## 当前 guard 开关（W1 引入后）

- `KAGENT_ALLOC_AUTOMATION=0`：默认暂停自动进入模拟买入/「可开新仓」；只显示研究计划，持仓风险提醒仍保留。
- `KAGENT_SETUP_ALLOC_ENABLED=0`：默认禁止 `entry_setups` 模板进入 plans/allocations。
- `KAGENT_IV_SCORE_ENABLED=0`：默认禁止区间证据叠加进 setup score。
- `KAGENT_REGIME_TRUSTED=0`：在 W2 parity 验证前，live regime 不作为自动分配依据。
- `KAGENT_STRENGTH_SHADOW=1`：用于后续影子观测。

所有开关默认只读环境变量，恢复时也必须显式开启；这是 W1 的止损边界，不是回滚到旧默认。

## 基线锚点

- 可读文档：`docs/STRENGTH_REVIEW.md`、`docs/STRENGTH_REMEDIATION_PLAN.md`
- W1/W2 的验收测试：`tests/test_strength_guardrails.py`、`tests/test_regime_parity.py`
- 改造前 git 基线 tag：`pre-strength-v2`
