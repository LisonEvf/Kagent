# 试验记账（trial ledger，D15-16）

> Harvey-Liu-Zhu (2016)、Harvey-Sancetta-Zhao (NBER 2026)：金融里的「发现」必须按
> **试了多少次** 折算；建议 t ≥ 3.0。这里记 K，并据此定门槛。

## 起点与规则

- **历史 K 不可精确追溯** → 保守起点 **K0 = 10**（H-001..H-005、proxy 两口径、模板排序、
  阈值尝试……都是在这份数据上试过的）。
- **从 2026-12-15 起**：每在数据上检验一个候选假设就 **+1**（包括只"看一眼"的诊断）。
- `K_total = K0 + 本轮登记数`。
- **发现的门槛**：单检验 **t ≥ 3.0** 且日聚类 95% CI 下界 > 0；或 `deflated_sharpe_ratio`
  在 `n_trials = K_total` 下 DSR > 0.95。**不满足即不得称 supported。**
- 「不显著」不构成 edge（我们只用它做**否定**：没有足够证据为真 → 不交易）。
- 每次登记：id / 日期 / 假设 / 数据 / n / 主指标 / 判词 / 产物路径。

## 账本

| # | 日期 | 假设/内容 | 数据 | 结果 | 判词 |
|---|---|---|---|---|---|
| K0=10 | ≤ 2026-12-15 | 历史试过（H-001..005、proxy 两口径、模板排序、阈值） | 325 日已看过 | — | 保守计数 |
| **H-006** | 2026-12-15 | 只在 TREND 开仓 | DEV n=100 / OOS n=115 | DEV +0.0093R → OOS **−0.1040R** | **rejected** |
| **H-007** | 2026-12-15 | Setup.score 的排序能力 | DEV 90 天 / 280 笔 | **IC −0.2322 (t −3.08)**；top1−其余 −0.1835R CI [−0.3728, 0.0123] | **rejected** |
| **H-008** | 2026-12-15 | 持有期 T+3（--hold-days 3） | DEV 143 日 / 280 笔 | 净% −0.0161 vs 基线 −0.132；CI [−0.6297, 0.6212] 跨 0；净 R −0.0486 | **rejected** |
| **H-009** | 2026-12-15 | open 入场（T+1 开盘买） | DEV 143 日 / 284 笔 | 净% −0.0632 vs 基线 −0.132；CI [−0.4789, 0.3735] 跨 0；净 R −0.0346 | **rejected** |

当前：**K_so_far = 10 + 4 = 14**（H-006..H-009 全部计入）。**Round 1 全灭 → 停火 / Stop & Re-scope（见 docs/STOP_RESCOPE.md）。**

## 怎么算

```python
from kagent.strategy import backtest_stats as bs
bs.deflated_sharpe_ratio(每日组合贡献序列, n_trials=11)
bs.cluster_bootstrap_ci({date: [逐笔净R, ...]})
```

工具：`kagent/strategy/backtest_stats.py`（D15-16）——
`cluster_bootstrap_ci` / `mean_and_t` / `required_n` / `deflated_sharpe_ratio` / `pbo_cscv`。

## 先验样本量（power）

sd≈0.794（逐笔净 R）时，80% 功效、双侧 α=0.05：

| 要验出的效应 | 需要笔数 |
|---|---|
| 0.15R | ~220 |
| 0.10R | ~495 |
| 0.05R | ~1980 |

样本不够的假设不该进 OOS：**先算 `required_n`，再决定值不值得测**。
