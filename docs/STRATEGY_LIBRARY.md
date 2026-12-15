# 策略假设库

> 由 `python -m scripts.strategy_library --write` 生成，请勿手改。

## 为什么负结果排在前面

这个项目失败过一次，原因是**没人记得已经证伪过什么**——同一类「追涨停」
思路被反复重提，每次都要花几天重新发现它是负期望。所以本库的排序是写死的：
**负结论永远在前**。

## 概览

5 条假设：4 条负期望（已证伪 4）、1 条正期望、1 条待验证

### H-003 · 回踩确认：缩量回踩 20 日高点附近

- **结论**：负期望（已证伪）
- **假设**：距 20 日高点回撤约 6%、当日缩量的票，次日有正期望
- **证伪条件**：净期望 R < 0；胜率 < 50%
- **窗口**：2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）　**样本**：437
- **指标**：win_rate=0.4371　expectancy_r=0.0307　expectancy_r_net=-0.1058　net_win_rate=0.3661
- **成本口径**：{'slippage_bps': 15, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark`
- **备注**：2026-12-15 重跑（D15-14，逐笔 R）：回踩确认 437 笔，毛 R +0.0307、净 −0.1058（净胜率 36.6%）。毛期望为正、扣 0.41% 来回成本后为负；整体 505 笔净 −0.1024R。见 DECISIONS D15-14。

### H-001 · T+1 开盘买入涨停股

- **结论**：负期望（已证伪）
- **假设**：昨日涨停的票，次日开盘买入、持有到 T+1 收盘，能有正期望
- **证伪条件**：净期望 R < 0；扣除成本后仍为正
- **窗口**：2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）　**样本**：421
- **指标**：win_rate=0.3444　expectancy_r=-0.2149　expectancy_r_net=-0.2687　net_win_rate=0.323　max_drawdown=0.3928
- **成本口径**：{'slippage_bps': 15, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source proxy --entry-style open --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark`
- **备注**：**本库最重要的条目。** 2026-12-15 重跑（D15-14）：计划 762 / 成交 421 / 未成交 157；逐笔 R 毛 −0.2149、净 −0.2687（加权净 −0.0155，回撤 39.28%）。追涨停方向的任何变体在拿到新证据前都应先读这一条。它用 proxy 口径（与 Kagent 判断无关）→ 证明的是「这个形态本身不赚钱」，与选股能力无关。

### H-002 · 中军蓄势：主线内大市值强势股次日买入

- **结论**：负期望（已证伪）
- **假设**：主线板块内市值 ≥30 亿、当日未涨停、放量承接待承接的票，次日有正期望
- **证伪条件**：净期望 R < 0；胜率 < 50%
- **窗口**：2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）　**样本**：68
- **指标**：win_rate=0.4265　expectancy_r=-0.0132　expectancy_r_net=-0.0806　net_win_rate=0.3971
- **成本口径**：{'slippage_bps': 15, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark`
- **备注**：2026-12-15 重跑（D15-14，逐笔 R 口径）：中军蓄势 68 笔，毛 R −0.0132、净 −0.0806。上一版写的 486 笔 / 毛 +0.0034 是「仅中军一档」的旧配置，与现在含回踩的混合配置不可比，已作废。见 DECISIONS D15-14。

### H-005 · 区间规则的方向语义可靠

- **结论**：负期望（已证伪）
- **假设**：按字面语义给区间规则定向（缩量下跌=正面、放量不涨=负面）即可用于打分
- **证伪条件**：多数规则的方向与实测超额相反
- **窗口**：2026-12-09 ~ 2026-12-11，逐日超额（已排除日度行情）　**样本**：10
- **指标**：rules_checked=10　rules_contradicted=6　rules_all_days_contradicted=4
- **复现**：`python -m scripts.calibrate_iv_rules --limit-days 4`
- **备注**：6/10 条规则方向与实测相反，其中 4 条三天全一致（1★ / 19 / 26 / 16）。**教训：语义直觉不能代替数据定标。** 见 DECISIONS D15-10。

### H-004 · 区间证据对次日收益有正向区分度

- **结论**：正期望（待验证）
- **假设**：区间扫描里方向分为正的票（bullish 组），次日开→收收益显著高于无证据组
- **证伪条件**：bullish − no_iv ≤ 0；任一日方向相反
- **窗口**：2026-12-09 ~ 2026-12-11（3 个交易日，IV 落盘全部覆盖）　**样本**：165
- **指标**：bullish_mean_pct=2.54　no_iv_mean_pct=0.65　bullish_win_rate=0.812　no_iv_win_rate=0.645　diff_trimmed_pct=1.82
- **复现**：`python -m scripts.iv_evidence_value --limit-days 4  （方向表由 scripts.calibrate_iv_rules 校准）`
- **备注**：**这条不能当结论用。** 表面数字很强（三天全正、胜率 81% vs 64%），但：①样本只有 165 只 / 3 天；②校准方向表与检验用的是同一批数据（过拟合风险）；③bearish 组校准后为空。D15-14：结论字段改为 positive（此前写 negative，与自己的指标自相矛盾），但状态**保持 provisional** —— 必须先做**样本外**检验才能升级为 supported。见 DECISIONS D15-10。
