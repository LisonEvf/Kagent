# 因果链：教训 → 可执行断言

> 由 `python -m scripts.causal_links --write` 生成，请勿手改。
> 上次校验：2026-12-15 09:50　断点 14 条，通过 14 条

## 为什么要有这份文件

这个项目的教训大多以**散文形式**躺在 DECISIONS 里，例如
「拆股后市值字段缺失导致中军模板全灭」。散文不能被执行，
于是同一个坑可以踩第二次、第三次。

每条教训在这里都被绑定到一条**可执行断言**。断言挂了 = 教训要重演了。

## 断点清单

| ID | 教训 | 断言 | 状态 |
|---|---|---|---|
| C-01 | 「没取到市值」被当成「市值是 0」，中军模板全灭 | `test_missing_mv_rejects_by_default` | ✅ 通过 |
| C-02 | 缺主力资金被渲染成「净流出 +0.00 亿」，用户以为资金在跑 | `test_no_fund_inflow_is_rejected` | ✅ 通过 |
| C-03 | 回测 import live 层 = 用未来信息（live 拿的是今天的盘面） | `test_plan_source_does_not_import_live` | ✅ 通过 |
| C-04 | 跨模板按 RR 排序：回踩（止损 3%）挤掉中军（止损 6%），胜率 46.9%→38.8% | `test_rank_orders_by_score_not_raw_rr` | ✅ 通过 |
| C-05 | 毛 R 在扣成本前就被改写，导致「扣费」是假的 | `test_gross_r_is_computed_before_cost_mutation` | ✅ 通过 |
| C-06 | 结案不带 cause，51 条结案里 25 条原因是空的 | `test_auto_seal_writes_a_cause` | ✅ 通过 |
| C-07 | 盘中每轮都结案一次：J-20261214-05 当天被结案 94 次、翻转 52 次 | `test_eod_still_idempotent` | ✅ 通过 |
| C-08 | 验证引擎状态不落盘，进程一重启就回基线，51 条结案 44 条是 SUSPENDED | `test_state_survives_restart` | ✅ 通过 |
| C-09 | 8 个阶段 job 是空操作而自检报 0 条——「没报警」被当成「没问题」 | `test_selfcheck_reports_remaining_noop` | ✅ 通过 |
| C-10 | 「契约零漂移」是假的：生成器只列 12 个模块，iv/stock_analysis 从没快照 | `test_contract_generator_covers_every_contract_module` | ✅ 通过 |
| C-11 | 缺一个字段就让整批判断卡出不来，行动台整个空白 | `test_card_builds_when_kc_chg_is_missing` | ✅ 通过 |
| C-12 | 区间规则的方向表凭语义写，6/10 条与实测相反 | `test_direction_table_is_backed_by_calibration` | ✅ 通过 |
| C-13 | 测试隔离对 data/cache 失效，跑一次全量写 7 个生产文件 | `test_cache_dir_redirect_actually_takes_effect` | ✅ 通过 |
| C-14 | 回踩模板 257 天 0 命中：enrich 只认实盘字段名 d/o/h/l/c/v | `test_enrich_accepts_history_dataset_field_names` | ✅ 通过 |

## 明细

### C-01 · 「没取到市值」被当成「市值是 0」，中军模板全灭

- **断言**：`tests/test_plan_source.py::test_missing_mv_rejects_by_default`
- **守住的位置**：`kagent/strategy/entry_setups.py`
- **为什么这条断言能复述这条教训**：缺数据必须淘汰并说明，不能默认通过
- **最近一次通过**：2026-12-15T09:49:49

### C-02 · 缺主力资金被渲染成「净流出 +0.00 亿」，用户以为资金在跑

- **断言**：`tests/test_entry_setups.py::test_no_fund_inflow_is_rejected`
- **守住的位置**：`kagent/strategy/entry_setups.py`
- **为什么这条断言能复述这条教训**：取不到时应「缺数据（不参与打分）」，不是 0.00
- **最近一次通过**：2026-12-15T09:49:52

### C-03 · 回测 import live 层 = 用未来信息（live 拿的是今天的盘面）

- **断言**：`tests/test_plan_source.py::test_plan_source_does_not_import_live`
- **守住的位置**：`kagent/strategy/plan_source.py`
- **为什么这条断言能复述这条教训**：未来函数是回测里最隐蔽的谎言
- **最近一次通过**：2026-12-15T09:49:56

### C-04 · 跨模板按 RR 排序：回踩（止损 3%）挤掉中军（止损 6%），胜率 46.9%→38.8%

- **断言**：`tests/test_entry_setups.py::test_rank_orders_by_score_not_raw_rr`
- **守住的位置**：`kagent/strategy/entry_setups.py`
- **为什么这条断言能复述这条教训**：RR 分母不同的东西不可比
- **最近一次通过**：2026-12-15T09:49:59

### C-05 · 毛 R 在扣成本前就被改写，导致「扣费」是假的

- **断言**：`tests/test_plan_source.py::test_gross_r_is_computed_before_cost_mutation`
- **守住的位置**：`kagent/strategy/backtest.py`
- **为什么这条断言能复述这条教训**：先算毛、再扣费，顺序错了数字就是错的
- **最近一次通过**：2026-12-15T09:50:02

### C-06 · 结案不带 cause，51 条结案里 25 条原因是空的

- **断言**：`tests/test_verdict_cause.py::test_auto_seal_writes_a_cause`
- **守住的位置**：`kagent/live/memory_mirror.py`
- **为什么这条断言能复述这条教训**：没有原因的结案等于没结案
- **最近一次通过**：2026-12-15T09:50:06

### C-07 · 盘中每轮都结案一次：J-20261214-05 当天被结案 94 次、翻转 52 次

- **断言**：`tests/test_verdict_cause.py::test_eod_still_idempotent`
- **守住的位置**：`kagent/live/memory_mirror.py`
- **为什么这条断言能复述这条教训**：日终判重只看 eod 行
- **最近一次通过**：2026-12-15T09:50:09

### C-08 · 验证引擎状态不落盘，进程一重启就回基线，51 条结案 44 条是 SUSPENDED

- **断言**：`tests/test_verify_state_persistence.py::test_state_survives_restart`
- **守住的位置**：`kagent/live/verify.py`
- **为什么这条断言能复述这条教训**：「是不是首次求值」必须跨重启成立
- **最近一次通过**：2026-12-15T09:50:13

### C-09 · 8 个阶段 job 是空操作而自检报 0 条——「没报警」被当成「没问题」

- **断言**：`tests/test_phase_jobs.py::test_selfcheck_reports_remaining_noop`
- **守住的位置**：`kagent/runtime/trigger_owners.py`
- **为什么这条断言能复述这条教训**：登记与实现脱离比明确说没做更难发现
- **最近一次通过**：2026-12-15T09:50:17

### C-10 · 「契约零漂移」是假的：生成器只列 12 个模块，iv/stock_analysis 从没快照

- **断言**：`tests/test_contract_types.py::test_contract_generator_covers_every_contract_module`
- **守住的位置**：`docs/generate_contract_schemas.py`
- **为什么这条断言能复述这条教训**：手抄清单漏掉的东西，永远不会被发现漂移
- **最近一次通过**：2026-12-15T09:50:20

### C-11 · 缺一个字段就让整批判断卡出不来，行动台整个空白

- **断言**：`tests/test_cards_null_safety.py::test_card_builds_when_kc_chg_is_missing`
- **守住的位置**：`kagent/live/judgements_parts/cards.py`
- **为什么这条断言能复述这条教训**：D4：取不到给 None 是**正常状态**，代码必须接住
- **最近一次通过**：2026-12-15T09:50:24

### C-12 · 区间规则的方向表凭语义写，6/10 条与实测相反

- **断言**：`tests/test_iv_evidence.py::test_direction_table_is_backed_by_calibration`
- **守住的位置**：`kagent/live/iv_evidence.py`
- **为什么这条断言能复述这条教训**：语义直觉不能代替数据定标
- **最近一次通过**：2026-12-15T09:50:27

### C-13 · 测试隔离对 data/cache 失效，跑一次全量写 7 个生产文件

- **断言**：`tests/test_isolation_effective.py::test_cache_dir_redirect_actually_takes_effect`
- **守住的位置**：`kagent/live/service.py`
- **为什么这条断言能复述这条教训**：dataclass 默认值在类定义时就固化了
- **最近一次通过**：2026-12-15T09:50:31

### C-14 · 回踩模板 257 天 0 命中：enrich 只认实盘字段名 d/o/h/l/c/v

- **断言**：`tests/test_plan_source.py::test_enrich_accepts_history_dataset_field_names`
- **守住的位置**：`kagent/strategy/entry_setups.py`
- **为什么这条断言能复述这条教训**：历史数据与实盘数据的字段名不是一套
- **最近一次通过**：2026-12-15T09:50:34
