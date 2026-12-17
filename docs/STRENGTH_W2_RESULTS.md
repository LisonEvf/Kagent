# W0–W2 执行记录

> 日期：2026-12-17（收盘后）  
> 范围：仅批准过的 W0–W2；未开始 W3+。

## W0 · 基线与需求锁定

- 基线 commit：`5b4f82357286f77c22068d69f9b53d434db64bc3`。
- 本地 git tag：`pre-strength-v2`（在写入三份审计/基线文档后打，代码与基线 commit 相同）。
- 基线读数与数据哈希：见 `docs/STRENGTH_BASELINE.md`。
- 方法登记表：见 `docs/METHOD_STATUS.md`。
- 基线（改造前）live 读数：`CONFIRM_ONLY`，`max_total=0.087`；
  `streak_max=3`（实际应为4）、`dominance=0.0065`（候选池复算0.1999）、
  `persistence=0.125`。

## W1 · 先止损

代码：`kagent/strategy/method_switches.py`；接线在
`kagent/live/api.py::attach_strategy`、`kagent/live/api.py::_setups_for`、
`kagent/strategy/entry_setups.py::_with_iv_evidence`。

默认值（不设置环境变量）：

| 开关 | 默认 | 作用 |
|---|---:|---|
| `KAGENT_ALLOC_AUTOMATION` | 0 | 总闸；关=不出新仓 allocation、不写模拟买入 |
| `KAGENT_REGIME_TRUSTED` | 0 | 不把尚未同口径验证的 live regime 当分配依据 |
| `KAGENT_SETUP_ALLOC_ENABLED` | 0 | `entry_setups` 模板不进 plans/allocations |
| `KAGENT_IV_SCORE_ENABLED` | 0 | 区间证据不叠进 `Setup.score`（连读取都跳过） |
| `KAGENT_STRENGTH_SHADOW` | 1 | 只读影子开关；本轮仅登记，不改变用户动作 |

安全行为：

- `attach_strategy` 出来的 `playbook.action=NO_TRADE`、`action_label=研究观察 · 自动分配暂停`、
  `can_open_new=False`、`max_total=0`、`new_positions={count:0,...}`、`allocations=[]`；
  `summary.executable=0`，每只 plan 的 `playbook_action=NO_TRADE`。
- 原值保留在 `playbook.method_guard.suppressed`；每次 payload 顶层也有 `method_guard`（含开关快照）。
- `plans`、`alternatives`、档案、历史、持仓与止损/风险提醒不清空；`alternatives.watch_only=true`。
- 直接调用 `_setup_strategy_plans` / `evaluate_setup` 的纯函数测试不受影响；要复现旧的 L2 / IV
  行为必须在测试里显式设置环境变量。
- 新增 `tests/test_strength_guardrails.py` 及 `test_candidate_execution_l2.py` 中的默认 fail-closed
  集成用例，保证不是只改文案。

## W2 · 三项 regime 口径

| 因子 | 修改 | 证据 |
|---|---|---|
| `streak_max` | 全量扫描返回值从 `连板数−1` 改为 **1 基实际连板数**；`max_streak_detail` 给出 total/fetched/coverage；无涨停=0，取数全失败=None | `max_streak_detail` 错误时 `None`；`classify_regime` warnings 写覆盖不足；`tests/test_regime_parity.py` 与真实三日脚本 |
| `dominance` | 新增纯函数 `regime_measure.dominance_from_rows`；live/history 都使用「top3 成交额 ÷（涨停池 ∪ 涨幅前50）」，分母不再用全A | 同快照 2026-12-17：0.0065 → **0.1999**（69候选、432.08亿、top3 86.37亿）；真实三日逐位相等 |
| `concept_persistence` | 去掉 `reversed`；按日期只取 as_of 之前；回看 5 日；先取今日涨幅前40（live 快照新增 `_concepts_all` 保留完整样本，不再用 UI 的14条）；history `persist_ratio` 同步 top40 抽样、`[:i]` 不含当日 | 合成：10个概念一个每日+10%，`top_n=1` → 1.0（旧函数0.0）；真实三日同序列对照一致 |

附带可追溯字段：`Regime.method_version="regime-v2.0"`，`factors.input_digest`（原始因子值的
SHA1 前16位），`factors.streak_coverage`，缓存键加版本前缀避免旧进程复用 W1 的旧值。

### 当前快照的影子差异（只代入已修正项）

把 persistence 暂按改造前的 0.125、concentration 按 0.6 保持不变，仅把 W2 已能重算的
streak（3→4）和 dominance（0.0065→0.1999）代回 `classify_regime`：

- 综合分 `-0.08 → -0.00`；状态仍 `TREND`；confidence `0.585 → 0.525`；max_total 仍 `0.25`。
- dominance 原始值变了，但 0.1999 仍在 `DOMINANCE_WEAK=0.20` 的下方（紧贴阈值），
  dominance 因子仍为 −1.0；**这不是「因子变强」**。
- streak factor 0.6→1.0，权重0.20，贡献 +0.08；正好是连板单位修正的预期影响。
- persistence 的新值尚未重新抓官方板块 K（盘中/服务未跑），所以上面的分数**不是最终的新
  live regime 读数**；只用于验证「修三项会改哪些字段」。且即使对齐，也仍不自动进仓位。

### 真实数据对照（`python -X utf8 -m scripts.check_regime_parity`）

| 日期 | streak hist/live | dominance hist/live | persistence hist/live（同一 board_series） |
|---|---:|---:|---:|
| 2026-12-11 | 5 / 5 | 0.1556 / 0.1556 | 0.475 / 0.475 |
| 2026-12-14 | 6 / 6 | 0.2451 / 0.2451 | 0.225 / 0.225 |
| 2026-12-15 | 0 / 0 | None / None | 0.200 / 0.200 |

脚本 exit=0（以上这三项同数据算法均相等）。

**必须保留的限制**：真实三日验证中 persistence 的 live 输入是由历史 `board_series` 重建的
同一序列，不是官方板块指数日 K。当前历史数据没有官方板块指数日 K；历史 `board_series` 是
成分股等权且使用当前 `ds.boards`，live 用官方板块指数。故只能宣称「同序列下算法一致」，
不能宣称「实盘数值=回测数值」。因此 `REGIME_TRUSTED` 默认仍为 0、自动分配仍关闭；如果
要彻底关闭这条口径，需补官方板块指数历史（或明确剔除 persistence 因子），这是 W2 的
未闭环项，不能用「all_equal=true」掩盖。

## 测试

- 定向：`python -m pytest -q tests/test_strength_guardrails.py tests/test_regime_parity.py tests/test_candidate_execution_l2.py tests/test_streak_and_limit_price.py tests/test_history_dataset.py tests/test_strategy.py tests/test_iv_evidence.py tests/test_buyable_funnel_wiring.py` → **156 passed, 1 deselected**。
- 全量：单进程跑到 15% 后复现了项目已知的 Windows `access violation`（日志 `var/pytest_w1w2_final.log`），
  与本次改动无关；按文件分 4 个独立进程重跑，全部通过：
  - chunk1 588 passed（235.90s）
  - chunk2 588 passed, 2 deselected（109.30s）
  - chunk3 586 passed（10.34s）
  - chunk4 606 passed（29.28s）
  - 合计 **2368 passed, 2 deselected**（收集 2370，2 个既有 deselected）。
- `python -X utf8 -m scripts.check_regime_parity` → exit 0；以下为该脚本最终的逐日输出。

## 没有做什么

- 没有做 W3（`leaders` 语义、题材线/focus）、W4（structure/sentiment）、W5（量能同刻基线）、
  W6（LLM 研究视图）、W7（UI/文档全量）、W8（shadow/OOS）。
- 没有调任何阈值、没有把 `REGIME_TRUSTED`/`ALLOC_AUTOMATION` 默认打开。
- 没有提交/推送远端；本地只打了标签并提交了 W0 文档（见 git log）。
