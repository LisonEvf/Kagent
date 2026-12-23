# 超跌反弹参考标准（v1，reference_only）

> 定位：把「超跌之后有没有收阳收回」作为**观察与对照标准**，不是选股模板，也不是交易信号。
> 不进入 `entry_setups` / `playbook` / `allocations` / 纸面执行链，也不改变 `market_read` 的四维状态。
> 当前阈值是未校准的透明启发式，只用于把样本摊开，不是预注册 OOS 结论。

## 标准口径

默认阈值全部经 `threshold_config` 读取，可在 `kagent/rules/thresholds.py` 的
`market_read.oversold_rebound.*` 调整；调整后只影响这个参考读数。

| 项目 | 默认值 | 含义 |
|---|---|---|
| `chg_20d_max` | `-20.0` | 20 日涨跌幅 ≤ -20% 记作「超跌」 |
| `close_pos_min` | `0.60` | `(close-low)/(high-low) >= 0.6` 记作收盘位置在上 40% |
| `min_universe` | `100` | 可评估样本不足时不判，`state=unknown` |
| `top_n` | `20` | 参考池展示的收阳收回样本上限 |

样本口径：

- 取快照 `_rows`；排除 ST、北交所、新股，`chg_20d` 缺失不补 0。
- **超跌**：`chg_20d <= -20%`。
- **收阳收回（参考反弹样本）**：当日 `chg > 0`、`close > open`，且收盘位置 ≥ 0.6。
- **reference-only 状态**：`none`（无超跌）、`oversold`（有超跌未见转正）、
  `stabilizing`（部分转正但未收阳收回）、`rebound`（出现收阳收回样本）、
  `unknown`（数据不足）。这些只是描述，不是预测。

缺 `_rows` 或缺 `chg_20d` 时返回 `available=false` 与 `missing`，不把缺数据读成
“0 只超跌”。`chg_20d` 是供应商的 20 日累计涨跌幅，**不是**距 20 日最高点的回撤。

## 接入位置

### 1. 市场读数：只读参考块

`kagent/analysis/oversold_rebound.py` 计算，`market_read.reference_only.oversold_rebound`
返回：

- `version` / `state` / `label`；
- `thresholds` / `definition`；
- `counts`（全量可评估、超跌、转正、收阳收回）、`rates`、`medians`；
- `items`（收阳收回样本的 code/name/当日涨跌/5日/20日/收盘位置）；
- `missing` / `note` / `caveats`；
- `reference_only=true`、`is_decision=false`、`influences_score=false`。

复盘报告的今日快照下（[ReviewReport](../frontend/src/board/ReviewReport.tsx)）和时段报告
的「关键读数」（[PhaseReport](../frontend/src/board/PhaseReport.tsx)）各显示一行
「超跌反弹参考」，明确写「仅参考，不进评分/仓位」。四维 `dimensions` 与 `complete`
不受影响；旧快照没有此块时页面不伪造。旧版 [MarketPulse](../frontend/src/components/MarketPulse.tsx)
也接同一显示，但它当前未挂在看板主路径上。

### 2. 回测：单列参考基准

`scripts/run_backtest.py --benchmark` 新增 `oversold_rebound_equal` 对照：
当日命中参考标准的票等权、次日收盘计。它与 `plan_equal` / `pool_equal` /
`market_equal` 使用同一 T+1 窗口，但**从不进入策略计划或成交**。
历史侧由 `kagent/analysis/oversold_rebound.is_oversold_rebound_bar` 用同口径重算
（20 个交易日前收盘到今日，收阳且收盘位置 ≥ 0.6）。

## 验收要点

- 这个块只读：`reference_only=true`、`is_decision=false`、`influences_score=false`；
- 缺数据 `unknown`，没有超跌是 `none`，两者不能混；
- 参考池不是 `entry_setups`，不产生 trace / allocation / alert / paper；
- 指标阈值都来自 `threshold_config`，不在前端重算方向；
- 未做预注册 OOS 之前，不把 `rebound` 状态叫作“确认”“胜率”“信号”。
