# 反馈回路体检 + 可不断自我提升的方案（D15-24）

> 问题：「为什么从来没真正调过？能不能不断自我提升？」
> 一句话：**不是算法不行，是入口断了 5 处**——调权被 `18/20` 的样本闸门
> 正当挡住；而样本不够是 `theme` 恒 0、`cause` 空、结算只 1 天、账本被污染、
> 校准只有 5 条冒烟样本叠出来的。先修测量，再谈优化。

运行 `python -m scripts.feedback_health`（只读）可看到当前阻塞：

```
- 证伪档案：seal 26 条；疑似测试夹具 6；坏数据 claim 8；有效≈12；theme=0 20；cause 空 25
- 调权：samples 18/20 · can_apply=False · changed=False · 生效=False
  reason: 可靠归因样本不足（18/20），此时调权重等于拟合噪声
    persist_ratio: 对 10 / 错 1
    concentration: 对 11 / 错 0
    streak_max: 对 4 / 错 0
    dominance: 对 9 / 错 1
- 复盘结算：1 天已结算 / 11 个复盘日；可结算待跑 1 天；无实际数据 9 天
- 校准：n={'structure': 5} · saved_at=2026-12-14T22:04:47 · 值={(0.4, True)}
- 翻转教训：0 条
- 漏判账：无（只说过的卡被检验）
```

## 一、为什么「没真正调过」

### 1. 调权：被 18/20 的样本闸门挡住（这一步是**对的**）

`review_weights.analyze()` 的 `samples` = confirmed 全算 + **falsified 且
`cause == wrong_judgement`** 才算。当前 = **18 < MIN_SAMPLES=20** → `can_apply=false`，
reason「可靠归因样本不足（18/20），此时调权重等于拟合噪声」。

18 的构成：26 seal − 6 测试夹具 = 20 真实；其中 13 confirmed + 7 falsified，
但 **cause 空 25/26 → falsified 的 7 条只 1 条 `wrong_judgement` 计入**
→ 13 + 1 + 4 条测试夹具(confirmed) = 18。**真实有效只有 14。**

### 2. 归因：`theme` 恒 0 → 就算过闸也是 no-op（**bug，已修**）

`verdict_ledger.seal()` 写的是 `int(card.get("theme") or 0)`。
可是真判断卡的 `theme` 是中文标签（「大小盘风格」）或没有这个字段，主题序号在
`seq`。→ **20 条真实 seal 的 theme 全是 0** → `review_weights._failing_factor`
走「未知主题 → 平摊给 4 个因子」→ `per_factor` 四个因子一模一样（17 对 / 1 错）
→ `suggested == current` → 即使闸门过了，`changed=false`、`apply_suggestion`
返回「建议与当前权重一致，无需调整」——**调权链在入口就是空转**。

### 3. `cause` 空：归因修复（D12-14）晚于结案

26 条 seal 里 25 条 `cause=''`、只有 1 条 `wrong_judgement`。
`_seal_if_new` 里「结案时必须 `infer_cause`」是后面才接的 → 旧 20 条没有归因。
而 `review_weights` 只把 `wrong_judgement` 计入调整（deception / inside /
data 等不算），所以 7 条 falsified 只有 1 条有资格。

### 4. 复盘结算只 1 天：次日实际数据坏了 + 日历次日 bug

`review_source.settle_all()` 需要「复盘日摘要 + **次日实际快照**」。
11 个复盘日里只有 12-07→12-08 结算成功。原因：

- **archive 快照大面积坏数据**：12-03 / 12-09 / 12-11 是 `amount 0.0, up_ratio 0.0,
  limit_up 0`；12-10 `amount 0`；12-04 `amount 184.9`；**12-13/14/15 三天完全相同
  （1140.0 / 1.0 / 20）**。`_actual_for` 的质量闸（amount∈[3000,60000] 等）
  全拒绝 → 9 天 `无实际数据`。
- **`_next_calendar_day` 用日历次日**：12-04→12-05(周六)、12-11→12-12(周六)
  → 永远取不到下周一。**已修**（`_next_trading_day`）；修后 12-04→12-07 现在
  可结算（待跑 1 天）。
- 只有 12-08 的 archive 快照（9405.6 / .9193 / 91）过了质量闸 → 所以只有它结算。

### 5. 校准 n=5：写侧接得晚 + 5 条不是结案样本

`data/calibration.json` 的 5 条全是 `(0.4, true)`，`saved_at=2026-12-14T22:04`。
但 26 条 seal 的 `confidence` 是 0.3–0.9（没有一条 0.4），最后一次 seal 是
`2026-12-14T09:15`。→ 这 5 条**对不上任何一次结案**，像是写侧接上时手工冒烟
留下的（不是结案产生的）；写侧（`_seal_if_new` → `_record_calibration_sample`）
D12-14 才接，之前 20 条 seal 不会补样本，之后又没有新的 seal。

### 6. `judgement_flips` 0 条：还没发生过「证实后又证伪」

已接线（`verify.py` 里 CONFIRMED→FALSIFIED 时 `record_flip` + `lesson_for`）；
`verify_state.json` 当天 5 张卡 = 3 SUSPENDED / 2 CONFIRMED，没有这种翻转。
属于「还没有样本」，不是没接。

### 7. 「漏判」根本没有账

判断卡只检验「说过的话」；`stock_analysis` 的 `avoid/watch` 没有 T+1 结果；
`stock_journal` 的 `plan_miss` 只在有交易意向时才算 →「该介入没介入」无从发现。

## 二、这轮已经修的（D15-24）

| 修复 | 位置 | 效果 |
|---|---|---|
| `seal` 的 theme 改从 `seq` 取（兼容数字 `theme`） | `kagent/live/verdict_ledger.py` | 新结案不再恒 0 |
| 旧账读侧回填：theme=0 → `judgement_history` 的 card_id→seq | `memory_mirror.seq_by_card` + `review_weights.analyze` | 20/20 可查；per_factor 有区分（见上 10/1、11/0、4/0、9/1） |
| 结算用**下一交易日** | `review_settlement._next_trading_day` + `review_source.settle_all` + `backfill` | 12-04→12-07 可结算（待跑 1 天） |
| 回路体检 | `scripts/feedback_health.py` | 一条命令看阻塞 |
| 回归测试 +2 | `test_verdict_ledger` / `test_review_settlement` | — |

**还没动**：samples 仍 18/20 → **不调权是对的**；archive 的坏宽度还没重建
（9 天仍无 actual）。→ 下面是方案。

## 三、可不断自我提升的方案（先修测量，再谈优化）

### 原则（红线）

1. **不绕过 20 样本闸门、不自动改权重**（改权重必须人工确认 + 可回滚 + 留痕）。
2. 历史账本 **只追加**：坏记录用 `invalid` 标记，不改写。
3. `changed`（市场换挡）**不是** `wrong_judgement`，不拿来调权。
4. **任何「更准」都要过新数据 OOS**（`docs/HOLDOUT.md` / `run_holdout.py`）；
   不在 325 日这份数据上反复调参（`docs/TRIAL_LEDGER.md`：K 要记）。
5. 自动只能「记录 / 提建议」，生效永远留给人。

### 阶段 0 · 把测量做对（今天）

- 给账本打**有效性标签**：6 条测试夹具 + 8 条坏数据 claim 标 `invalid`
  （`feedback_health` 已经在按形态统计）；`hit_rate` 只用 valid 重算
  （当前 26 seal 的 `0.6538` 不可用）。
- `seal()` 记录 `data_quality` / amount 是否可信 → 坏数据日不许结案
  （今天的 8 条坏数据 confirmed/falsified 全是这么来的）。
- **验收**：`feedback_health` 的 blockers 里「账本污染」消失。

### 阶段 1 · 让「发现」每天发生

- 用 `data/history/kline`（5585 只 × 325 天，含 amount）重建缺失的 archive 实际值：
  已验证可算（12-08 up_ratio .938 / 12-10 .837 / 12-04 .082 等，与 archive 的
  坏值 .919 / .462 / .530 明显不同）。补高 12-03~12-14 的 `actual`。
- 每天 15:05 后 `settle_all`（已自动）；启动补算（已有）。
- **验收**：`settled / review_days ≥ 90%`；现在 1/11。

### 阶段 2 · 让「归因」有料

- theme：已修（新）+ 已回填（旧）。
- cause：新 seal 已自动归因（D12-14 接上）；旧 20 条标 `unknown` 或不参与；
  再人工补录一批 `wrong_judgement`。
- **验收**：valid seal ≥ 20 且 cause 非空 ≥ 80% → `can_apply` 才可能变 true。

### 阶段 3 · 校准与调权（样本够了才动）

- 校准：每张有结论的卡记 `(confidence, correct)`（已接）；n≥30 之后才拟合
  isotonic，显示 raw vs calibrated；**当前 5 条冒烟样本应清掉重建**。
  验收：ECE after < before、Brier 改善。
- 调权：`can_apply` 通过后先 **dry-run** 看 `suggested` 与 `explanation`；
  人工确认 → `apply_suggestion` → 写 audit → 每步进 trial ledger；
  bounded（`MAX_STEP`）/有界/可回滚。验收：调权后滚动 hit rate 不降、ECE 不升；
  否则回滚。
- **当前状态**：18/20 → 这是正确的不动，不是失败。

### 阶段 4 · 把「漏判」也记账（假阴性）

- 给 `stock_analysis` 的 `avoid/watch` 和判断卡记 **T+1 结果**（次日收盘涨跌、
  是否触达证伪/确认点）；每天出混淆矩阵：说买→实际涨/跌、没说→实际涨/跌。
- 先写死「适合介入」的 operator（例如 验证点 hit 且 `stock_risk` 放行），
  再统计 **假阳性率 / 假阴性率 / 精确率**。
- 教训归档：每类 miss → cause ∈ {wrong_judgement, deception, changed, data}。
- **验收**：每周能报漏判率；现在**无账**。

### 阶段 5 · 长期「更准」的验证（不着急）

- 新数据（12-16 起 >100 交易日）才做新假设；预注册 → DEV → OOS。
- 周报：样本 n、hit rate、ECE、覆盖率、漏判率，画趋势。
- 任何「变准」的说法必须同时给出：n、基线、CI、K。

## 四、验收指标

| 指标 | 现在 | 目标 |
|---|---|---|
| 已结算 / 复盘日 | 1 / 11 | ≥ 90% |
| 有效 seal | ≈12 | ≥ 50 且 valid |
| `cause` 非空 | 1 / 26 | ≥ 80% |
| `theme` 非零 | 0 / 20（旧）→ 新 seal 起正常 | ≥ 95% |
| `can_apply` | false（18/20） | 到 20 valid 后才 true |
| 校准 n | 5（冒烟残留）→ 应清掉重建 | ≥ 30 真样本 |
| 翻转教训 | 0 | 有翻转即记录 |
| 漏判账 | 无 | 每周有 |

> 结论：**它现在还不能「越用越准」——因为「用」产生不了可归结的样本；
> 把上面 0→1→2 修好，才轮得到 3 的调权与校准。** 在那之前，
> 它只能做到「把教训写进上下文、不再重犯已被证伪的错」。

---

## 五、D15-25 执行进度（本轮「开始修」）

### 已修（Stage 0 + Stage 1 + 校准重建）

| 项 | 结果 |
|---|---|
| **invalid 标记** | `verdict_ledger.mark_invalid/invalid_ids`（单独 `data/memory/verdict_invalid.jsonl`，append-only，不改旧账）；`stats()` / `review_weights` 排除 |
| **账本清洗** | `scripts/feedback_cleanup.py` 标 14/26：6 测试夹具 + 8 坏数据 claim → 有效 **12**（8 confirmed / 4 falsified，`hit_rate 0.6667`，原 0.6538 含 6 测试+8 坏） |
| **调权 samples** | 18 → **9/20**（有效样本少了；can_apply=false 不变——正确） |
| **archive 根因** | `archive.save` 原来「同日只写一次」→ 每日首份（盘前/盘中）快照永久当收盘。现已改：**盘中不覆盖；收盘后(≥15:00)覆盖为终值**（`first_saved_at`/`revision` 留痕），`is_eod_snapshot()` |
| **当日实证** | 重启后用 16:55 收盘快照覆盖 12-15 档案：`saved_at 19:34:49`（first 00:07:04, rev 2）；breadth = up 2145 / limit_up 42 / amount 13605.1 ✓ |
| **重建 actual** | 新 `kagent/live/actuals_rebuild.py`：从 `data/history/kline` 重算 11 天（up_ratio/amount/limit_up/limit_down/median/mean；涨停=板别涨停价、pre_close 先 round(2)、不看 ST 名字） |
| **结算口径** | `_actual_for` 拒绝非 eod 快照；`settle_all` 优先 rebuilt actual；`_review_digest_merged` 的 expected 数字也用 rebuilt（structure 仍只认 judgement_history 的 eod 唯一值，多值/缺→unknown） |
| **重算结算** | `scripts/rebuild_review_actuals.py --resettle` → 9 天 append 覆盖旧 2 条坏结算；重启 + eod archive 后又补 12-14→12-15 → **10/11 已结算**（仅 12-15→12-16 待明天） |
| **校准重建** | `scripts/rebuild_calibration.py`：清掉 5 条 (0.4,true) 冒烟（备份 `data/calibration.pre_d1525.json`），用 12 条有效 seal 重建：n=12，ECE .3934（n<30 → 仍未校准） |

### 重算后的最新复盘结算（rebuild actual）

| 复盘日 → 次日 | verdict | 说明 |
|---|---|---|
| 11-27 → 11-30 | miss | limit_up 434→230 −47% |
| 12-02 → 12-03 | hit | 3 维延续 |
| 12-03 → 12-04 | partly | lu −57% miss · up_ratio −55pct changed |
| 12-04 → 12-07 | miss | up_ratio 0.0825→0.279 +19.7pct |
| 12-07 → 12-08 | changed | lu 53→111、up .279→.938 换挡；amount hit |
| 12-08 → 12-09 | partly | lu −50% miss · up_ratio −75pct changed |
| 12-09 → 12-10 | changed | up_ratio .18→.84 换挡 |
| 12-10 → 12-11 | partly | **structure 高位杀跌→撤退 miss** · up_ratio −31pct changed |
| 12-11 → 12-14 | miss | up_ratio .524→.671 +14.7pct |
| 12-14 → 12-15 | changed | 1 维换挡（12-15 actual = 16:55 收盘快照） |

> ⚠️ 历史「复盘预期」里 limit_up/up_ratio/amount 用的是 **重建的当日收盘状态**
> （原来的 archive 是盘中快照）。structure 维度多数 unknown（旧日 eod 未记结构）。
> 所以这些结算是「复盘说的当日状态 vs 次日实际」，不是「当时盘中看到的数字」。

### 仍阻塞（下一步）

- 调权 samples 9/20 → 不动（正确）；cause 空 11/12，需人工补归因或继续积累新 seal。
- 校准 n=12 <30 → 仍未校准。
- flips 0（还没发生翻转）；漏判账未建（Stage 4）。
- 12-15→12-16 待明天实际。

