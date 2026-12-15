# 一次性 OOS（D15-16）

> 前沿共识（McLean-Pontiff 2016；Bailey 等 PBO）：**被看过的数据不再是 holdout**。
> 这一页记录「当前数据还能不能当 OOS」，以及防手滑的机械锁。

## 现状（2026-12-15）

- 数据集：`data/history`，**325 个交易日**（2025-08-12 ~ 2026-12-15）、5585 只；
  指纹 **`d0133b3ad8628c05`**（`history_dataset.fingerprint()`，16 位 sha256）。
- **这份数据已经全部被看过** —— 包括原先计划的 DEV/OOS 切分（本轮真的算过了）：

| 切片 | n | 净 R |
|---|---|---|
| DEV ≤ 2026-06-30（全部） | 280 | −0.0491 |
| OOS > 2026-06-30（全部） | 225 | −0.1687 |
| DEV · TREND | 100 | +0.0093 |
| OOS · TREND | 115 | **−0.1040** |
| DEV · STRUCTURE | 180 | −0.0816 |
| OOS · STRUCTURE | 110 | −0.2363 |

**结论：当前 325 日数据 = in-sample（DEV）。它不再是任何假设的 OOS。**

- **H-006（只在 TREND 交易）已被 rejected**：DEV 刚过零 → OOS 立刻 −0.1040。
  详见 `kagent/strategy/hypotheses/__init__.py` 与策略库。不再调。
- 新 OOS 只能来自 **还没见过的数据**：
  1. **未来数据**：2026-12-16 起。按 505/256 ≈ 2 笔/交易日估算，
     要 220 笔（80% 功效检 0.15R）需 ~110 个交易日 ≈ **5–6 个月**；
  2. **新抓的历史**（例如 `python scripts/build_history_dataset.py --days 500 --with-boards`）：
     **抓之前**就把「这段窗口作 OOS、只看一次」写进下面 · 审计。

## 机械锁

```powershell
# 只看一次：第一次允许；同 (指纹, 假设) 第二次 -> 退出码 3
python scripts/run_holdout.py --hypothesis H-007 --report var/oos_h007.json ^
    --plan-source judgement --start 2026-12-16 --end 2027-06-30 ^
    --benchmark --cost-bps 15 --commission-bps 3 --stamp-bps 5
```

- `scripts/run_holdout.py`：其余参数原样透传 `scripts.run_backtest`；
- 记账文件 **`docs/holdout_used.json`**（进 git）：每次记录
  `hypothesis / fingerprint / at / report sha / n / expectancy_r_net / ci_net_r / t_net / window`；
- 同一 (指纹, 假设) 已用过 → **拒绝**（exit 3）。`--force` 可再跑，但账本写 `forced: true`
  —— 审视时一眼能看到“这是看过又看”；
- `--dry-run` 只检查锁，不跑。

## 预注册中（status=idea，尚未在数据上跑）

| id | 假设 | 主判据（先写死） |
|---|---|---|
| H-007 | `Setup.score` 有排序能力 | DEV 上 score 与 `r_multiple_net` 的 Spearman IC > 0 且置换 p<0.05；top 分位净 R 与其余之差 CI 不含 0 |
| H-008 | T+3 / T+5 持有优于 T+1 | DEV 上 `per_trade_raw_pct_net` 高于 T+1 基线，且日聚类 CI 下界 > 0 |
| H-009 | 入场方式/成本能省出正期望 | 同上：DEV 净 % 高于基线，CI 下界 > 0 |

> 注：DEV 通过 ≠ supported。只有 **新数据**（unseen）通过后才允许置 `supported`。
