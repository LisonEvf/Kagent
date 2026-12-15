# 策略假设库

> 由 `python -m scripts.strategy_library --write` 生成，请勿手改。

## 为什么负结果排在前面

这个项目失败过一次，原因是**没人记得已经证伪过什么**——同一类「追涨停」
思路被反复重提，每次都要花几天重新发现它是负期望。所以本库的排序是写死的：
**负结论永远在前**。

## 概览

5 条假设：5 条负期望（已证伪 4）、0 条正期望、1 条待验证

### H-003 · 回踩确认：缩量回踩 20 日高点附近

- **结论**：负期望（已证伪）
- **假设**：距 20 日高点回撤约 6%、当日缩量的票，次日有正期望
- **证伪条件**：净期望 R < 0；胜率 < 50%
- **窗口**：2025-09-30 ~ 2026-12-15（决策口径）　**样本**：513
- **指标**：win_rate=0.439　expectancy_r=0.0009　expectancy_r_net=-0.0067
- **成本口径**：{'slippage_bps': 0, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5`
- **备注**：曾经因为**跨模板按 RR 排序**让回踩挤掉中军（回踩止损 3%、中军 6%，RR 分母不同不可比），修好后毛均从 −0.0699% 转为 +0.1004%，但净期望仍为负。见 DECISIONS D15-08 / ca2419d。

### H-002 · 中军蓄势：主线内大市值强势股次日买入

- **结论**：负期望（已证伪）
- **假设**：主线板块内市值 ≥30 亿、当日未涨停、放量承接待承接的票，次日有正期望
- **证伪条件**：净期望 R < 0；胜率 < 50%
- **窗口**：2025-09-30 ~ 2026-12-15（决策口径，真实流通市值）　**样本**：486
- **指标**：win_rate=0.469　expectancy_r=0.0034　expectancy_r_net=-0.0006
- **成本口径**：{'slippage_bps': 0, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5`
- **备注**：毛期望微正（+0.0034R）但扣成本后转负。这是所有配置里**最接近零**的一档，说明方向可能对、但幅度不足以覆盖成本。见 DECISIONS D15-08。

### H-001 · T+1 开盘买入涨停股

- **结论**：负期望（已证伪）
- **假设**：昨日涨停的票，次日开盘买入、持有到 T+1 收盘，能有正期望
- **证伪条件**：净期望 R < 0；扣除成本后仍为正
- **窗口**：2025-09-30 ~ 2026-12-15　**样本**：421
- **指标**：win_rate=0.3444　expectancy_r=-0.0124　expectancy_r_net=-0.0155　max_drawdown=0.3928
- **成本口径**：{'slippage_bps': 0, 'commission_bps': 3, 'stamp_bps': 5}
- **复现**：`python -m scripts.run_backtest --plan-source proxy --entry-style open --cost-bps 15 --commission-bps 3 --stamp-bps 5`
- **备注**：**本库最重要的条目。** 追涨停方向的任何变体在拿到新证据前，都应先读这一条。注意它用的是 proxy 口径（与 Kagent 判断无关），正因为如此它证明的是「这个形态本身不赚钱」，与选股能力无关。

### H-005 · 区间规则的方向语义可靠

- **结论**：负期望（已证伪）
- **假设**：按字面语义给区间规则定向（缩量下跌=正面、放量不涨=负面）即可用于打分
- **证伪条件**：多数规则的方向与实测超额相反
- **窗口**：2026-12-09 ~ 2026-12-11，逐日超额（已排除日度行情）　**样本**：10
- **指标**：rules_checked=10　rules_contradicted=6　rules_all_days_contradicted=4
- **复现**：`python -m scripts.calibrate_iv_rules --limit-days 4`
- **备注**：6/10 条规则方向与实测相反，其中 4 条三天全一致（1★ / 19 / 26 / 16）。**教训：语义直觉不能代替数据定标。** 见 DECISIONS D15-10。

### H-004 · 区间证据对次日收益有正向区分度

- **结论**：负期望（待验证）
- **假设**：区间扫描里方向分为正的票（bullish 组），次日开→收收益显著高于无证据组
- **证伪条件**：bullish − no_iv ≤ 0；任一日方向相反
- **窗口**：2026-12-09 ~ 2026-12-11（3 个交易日，IV 落盘全部覆盖）　**样本**：165
- **指标**：bullish_mean_pct=2.54　no_iv_mean_pct=0.65　bullish_win_rate=0.812　no_iv_win_rate=0.645　diff_trimmed_pct=1.82
- **复现**：`python -m scripts.iv_evidence_value --limit-days 4  （方向表由 scripts.calibrate_iv_rules 校准）`
- **备注**：**这条不能当结论用。** 表面数字很强（三天全正、胜率 81% vs 64%），但：①样本只有 165 只 / 3 天；②校准方向表与检验用的是同一批数据（过拟合风险）；③bearish 组校准后为空。必须先做**样本外**检验才能升级为 supported。见 DECISIONS D15-10。
