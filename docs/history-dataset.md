# 历史行情数据集（D11-24 ~ D11-27）

> 本目录**不入库**（约 140 MB），由脚本重建。重建约 4 分钟（5583 只 × 250 根日 K）。

## 它解决什么问题

`kagent/strategy/backtest.py` 的回测引擎早就写好了，但一直没有数据可喂——它能证明
"回测机制是通的"，不能证明"参数是好的"。这套数据集补上后半段。

## 三步走

```bash
# ① 抓数据：全 A 日 K（≈3.5 分钟）+ 板块归属
python -m scripts.build_history_dataset --days 250 --with-boards

# ② 补名字：ST 判定要用（1.5 秒；抓 K 线时不会顺带存）
python -m scripts.backfill_dataset_names

# ③ 跑回测
python -m scripts.run_backtest --report data/backtest_report.json
```

配套分析：

```bash
python -m scripts.calibrate_regime          # 用回测结果校准 REGIME_MAX_TOTAL（只出建议）
python -m scripts.diagnose_regime_stability # 标签稳定性诊断（翻转率 / 边界带占比）
```

## 文件

| 文件 | 内容 |
|---|---|
| `kline/<code>.jsonl` | 每行一根：`{"d","o","h","l","c","v","amount"}`（前复权） |
| `names.json` | `{code: name}` —— **必需**：ST 涨停幅 5%，没名字就判不成涨停 |
| `boards.json` | `{code: [{board_symbol, board_name}]}` —— regime 的 concentration / persist 因子 |
| `meta.json` | 生成时间、股票数、交易日区间 |

## 实测结果（2026-12-04）

数据集：**5583 只 × 257 个有效交易日（2025-11 ~ 2026-12）**

```
回测（proxy_plans 标的，48→408 笔成交）
  胜率        51.96%
  逐笔期望    +0.0116 R
  regime  交易日  成交   胜率
    STRUCTURE 135   245   53.9%
    TREND      79   163   49.1%
    DEFENSE    43     0      —

regime 标签稳定性
  相邻翻转率 50.4%    平均连续段长 1.98 天    边界带占比 37.7%
```

## 三个必须记住的口径

1. **标的是代理口径**：`history_dataset.proxy_plans()` 用「当日涨停池、排除一字板」
   做选股代理，**不是**原系统的人工复盘选股。结论只能用于**规则层**（regime 判得准不准、
   门控合不合理），不能当作策略收益预测。
2. **成交假设偏乐观**：其中约 1/3 是 `fill_quality=optimistic`（只靠盘中插针触发），
   真实盘中可能排不到，胜率需打折。
3. **`total_return_pct` 隐含天天满仓**：按「每天 3 只 × 仓位权重」连续复利得到
   +41.9%，而逐笔口径只有 +0.0866%——**以逐笔口径为准**。

## 已知问题（数据集暴露出来的，见 DECISIONS D11-27）

- **regime 标签每天翻转**：翻转率 50.4%，分数直方图密集区在 +0.3~+0.4，而阈值在 +0.25
  ——阈值切在了分布密集处。修法（阈值外移 / 加滞回）需要人工确认，本轮未改。
- **ROTATION 一次没出现**：修掉「四因子缺两项」之后出现的是 TREND，ROTATION 仍未触发
  ——说明当前宏观环境（2025-11 ~ 2026-12）确实没有「题材天天换」的时段，样本内无法验证该档。