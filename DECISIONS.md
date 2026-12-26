# 决策记录

> 2026-12-25 清理说明：原先的过程性计划、审计与验收文档（如 `UI_*_PLAN.md`、`STRENGTH_*`、`MINUTE_REVIEW.md`、`STREAMTDX_REVIEW.md` 等）已移出工作树。下方正文中的这些文件名仅作历史索引，不代表当前仍可打开；当前文档入口见 [`docs/INDEX.md`](docs/INDEX.md)。

---

# Phase 11：盘中剧变跟不上的根因与修复

> 用户反馈（2026-12-07 14:12，盘中）：*「今天 14:09 盘面发生剧烈变化，但是 agent 却没有跟上，分析原因」*

## D12-01 先证明「不是没跑」

诊断第一步是排除「进程挂了 / 数据断了」：

- 脉冲 `seq=62`、`14:12:46` 刚跑完，耗时 4.7s，`faults.total=0`；
- 快照 TTL 30s、脉冲间隔 30s，`collected_at` 与当前时间同步；
- 14:09–14:11 **确实发出了** `INDEX_DROP` 与 3 条 `PLAN_BLOCKED`。

所以数据层与调度层是通的，问题在**下游的判定与告警**。

## D12-02 四个真根因（全部可复现）

### ① 结构门槛把真实暴跌判成「混沌」（最致命）

当日实测：上涨 1552 / 下跌 3901（27.8%）、涨停 58 / 跌停 63、创业板 −1.98%。

旧规则 `classify_structure` 判出 **混沌**，原因是两道门槛：

| 门槛 | 旧条件 | 为什么挡不住 |
|---|---|---|
| 撤退 | `up_ratio<0.35` **且 `limit_up<40`** | 涨停 58 家，被涨停家数反向否决 |
| 高潮退潮 | `prev_limit_up ≥ 150` | 昨日只有 45 家，小基数市场永远进不去 |

修法：**把「赚钱效应崩塌」与「涨停家数」解耦**——
撤退改成 `up_ratio<0.35` 且（`跌停≥40` 或 `跌停≥涨停` 或 `涨停<40`）；
高潮退潮的昨日门槛改为「≥60 且今日腰斩」或「≥150 且跌停抬头」。
修复后同一份数据判为 **撤退**（「上涨占比 28% <35%（上涨 1552/下跌 3901）；跌停 63 家」）。

> 注：规则内部当时 `matched=['reversal','grouping']` 但 `basis='ratio'` 胜出，
> 说明两套口径在打架，最终由宽度口径说了算——这也是为什么不进撤退档。

### ② 判断卡在盘中永远不会触发

五张卡的 `falsify/confirm` 文案全是「**2026-12-08 竞价**」——明天的事。
卡上虽然挂了可计算的 `checks`（D7-27 已实现），但**确认点的阈值挂得太高**：

```
J2 旧确认点：跌停家数 ≥ 当前+3（50→67）   ← 盘面已经崩了还要更崩才确认
J1 旧确认点：涨停家数再收缩 30%          ← 同理，要求「比刚才更糟」
```

修法：确认点**锚定结论本身**而不是 delta——
J1 增加「上涨占比 <35%」、J2 增加「跌停 ≥40 家」。
实测现在 J1 两条确认点全部命中（科创50 −2.06%、上涨占比 28%）。

### ③ 告警与结论不联动

14:11 已发出 `INDEX_DROP 创业板 −2.07%`，但右侧「自环」仍是 `仓位 40% / 锁定 OK`。

修法：`regime._defense_check` 增加**指数破位**判据（主要指数 ≤−2% 即防御），
由 `api._worst_index_chg` 提供输入。实测状态从「无主线轮动、总仓 20%」
变为 **防御、总仓 0%、不可开新仓**。

### ④ 历史记忆一天只记一次

`judgement_history` 当天只有 **10:41 一个时间戳**，14:09 的剧变在历史上完全不存在。
根因：幂等键 `(as_of, card_id)` 让同一天的卡只写第一条。

修法：`memory_mirror.record(force=True)` 增加**盘中轨迹**模式——
姿态/置信度变化 ≥0.05 才写一行（防刷屏），并在行里标 `mode=trail`。
脉冲在交易时段自动调用；历史页新增「盘中轨迹」区块。

> 修这条时踩到两个坑：`_read_all()` 默认只返回最近 400 行，
> 写路径拿它当「上一行」基线，一旦当天的行被挤出窗口就会漏写；
> 另外基线不能取 `eod` 行（10:41 那条），否则 force 模式永远判「没变化」。

## D12-03 修复后的实测对照

| | 修复前 | 修复后 |
|---|---|---|
| 结构判定 | 混沌 | **撤退** |
| 市场状态 | 无主线轮动（总仓 20%） | **防御 · 赚钱效应消失（总仓 0%）** |
| 剧本动作 | CONFIRM_ONLY | **NO_TRADE** |
| 可开新仓 | 是 | **否** |
| J1 确认点 | 0/2 命中（要求再收缩 30%） | **2/2 命中** |
| J2 确认点 | 1/3 命中 | 2/3 命中（跌停 65 ≥40） |
| 盘中轨迹 | 无（只有 10:41 一条） | 4 张卡有轨迹，J3 置信度摆动 **0.354** |

## D12-04 验证与边界

- 新增 10 例回归（`tests/test_paper.py` 第 6 节）：撤退不再被涨停家数否决、
  健康日不被误判、退潮小基数可判、指数破位联动防御、确认点锚定结论、
  盘中轨迹写入与摆动计算；**全量 1239 passed**；前端构建全绿。
- **边界**：结构判定仍是**收盘口径的日线规则，用于盘中只能算「早预警」**，
  不能替代分时级别的异动识别；盘中轨迹的 0.05 门槛是防刷屏的工程折中，
  真正的「剧变检测」还缺一条从分时斜率触发的独立通道（记为 D12-05 待办）。

- **日期**：2026-12-07

---

# Phase 13：龙头识别审计与「可建仓标的」地基（第 1 步）

> 用户诉求：*「先总结当前项目是怎么找出龙头的，分析是否正确合理」*
> 然后：*「龙头并不是总能买进的，接下来要攻克：主动发现值得建仓、加仓的标的，先给我方法论」*

## D13-01 审计结论：三套并行的「龙头」定义

| # | 位置 | 定义 | 状态 |
|---|---|---|---|
| A | `live/service.py` `leaders` | 涨停/涨幅≥9% 中**成交额最大** | **主力在用** |
| B | `live/theme_lines.py` `assign_roles` | 线内**连板最高** | 设计正确 |
| C | `analysis/echelon.py` | 连板→首封→封单 | **死代码，零调用** |

主链路 A 的排序 = 成交额降序，与「是第几板 / 第几个封板」无关；
观察池 L2 又按下标发角色（`["龙头","先锋","中军","跟风"][i]`），
所以**盘中成交额排名一变，龙头就跳**。

更根本的问题：**A 的候选集 = 涨停股**，而涨停股天然成交额大，
于是找出来的必然是「最买不到的那批」——「龙头买不到」是设计出来的，不是运气。

## D13-02 P0 修复：炸板率从未被赋值

`_snapshot_for_rules` 读 `breadth["fail_limit"]`，但 `breadth` 从没算过这个键
（`or 0` → 恒 0）。后果：`R_STRUCT_01 撤退`（需 >25%）永不命中、
`R_STRUCT_02 情绪高潮`的「炸板率<20%」恒真（该维被删掉）、`R_STRUCT_06 混沌`永不命中。

实测 2026-12-11 收盘：涨停 61 / 触板 82 / 炸板 21 → **真实炸板率 25.61%**，
已越过 25% 撤退线，而系统内部读到的是 **0**。

修法：新增 `kagent/live/seal_stats.py`（纯函数），口径写死为
`failed / (sealed + failed)`，**分母只含触板样本**。无触板样本时返回 `None`
而不是 0——「0% 炸板」是极强证据，不能被「没样本」冒充。
`rules/engine.py` 同步改为「无样本不满足上限条件」，否则一个板都没摸到的
冷清日会被判成情绪高潮。

## D13-03 P0 修复：涨停价不能自己算

修复炸板率时暴露出两类**已有的涨停误判**，根因都是「自算涨停价」：

1. **浮点截断**：数据源 `pre_close` 是 float32 转来的，21.55 存成 `21.549999237`。
   自算 `round(21.549999*1.10,2)=23.70`，交易所给 **23.71** → 涨停股漏判 1 分钱。
2. **ST 幅度已过时**：项目假设「主板 ST = 5%」，但实测全 A **180 只 ST 股**，
   `buy_price_limit/pre_close-1` 清一色 10%/20%/30%，**无一只 5%** → ST 涨停全漏判。

两项合计漏判 8 只涨停、炸板率被高估。修法：**优先用交易所直接给的
`buy/sell_price_limit`**（覆盖 5581/5586 只），缺失时才退回自算。

> 踩坑记录：第一版把 `no_limit` 写成
> `bool(re.match(...)) or exch_lu<=0 and exch_ld<=0`，运算符优先级导致
> 「N 字新股 + 交易所无限价」两条件同时成立才触发——修好后又要防止
> 「字段缺失」被误判成「本来就没有涨跌幅」。最终 `no_limit` **只看名称**：
> **限价字段缺失 ≠ 无涨跌幅限制**。

## D13-04 封板时间：「先锋」判定从死代码变成真依据

`assign_roles` 一直有 `seal_by_code` 参数，但**从未被传入**；写好的 `_seal_times()`
是零调用死函数，且实现对每只票都拉一次全市场异动流水（8000+ 条），O(n) 次全表请求。

改用分时：`stock_tick_chart` 找**首次触及涨停价**的分钟。实测 57 只涨停股
**0.7s、命中率 100%**，结果（如 `每日互动 13:14`）与原始分时逐分钟核对一致。
封板时间同时兼作 `池内涨停股` 的增量缓存（600s TTL）。

## D13-05 实测对照

| | 修复前 | 修复后 |
|---|---|---|
| 炸板家数 | 0（键不存在） | **21** |
| 炸板率 | 0%（恒） | **25.61%** |
| 结构判定 | 混沌 | **撤退** |
| 涨停家数（含 ST） | 57 | **61** |
| 题材线封板时间 | 无 | 57 条命中 |

## D13-06 验证与边界

- 新增 `tests/test_seal_stats.py`（15 例）+ `tests/test_fail_limit_breadth.py`
  追加「交易所限价优先 / ST 幅度 / 缺字段退回自算」3 例；
  相关 46 例、规则引擎 155 例全绿。
- **已知既有失败（非本次引入，已用 git stash 在基线上逐一复现）**：
  `test_api_bootstrap_shape` / `test_api_stock_and_decision` /
  `test_api_action_has_playbook_and_zero_size_for_sealed` /
  `test_degraded_snapshot_marks_itself`。根因是缓存结构版本不匹配
  （`key_x 结构版本不符（None != 2）`）与 timeline 期望 8 实得 7。
- **发现但未改的既有问题**：`theme_lines` 在 `min_corr=0.60` 下，
  半导体簇（26 只）会与蓝筹风格簇**链式合并成 74 只巨类**（cohesion 0.414），
  随后被 `max_size=40` 整块丢弃 → 当天只剩 1 条线。实测 0.70 能切出
  `[37, 26, 9]`（蓝筹 / 半导体设备 / 光模块）。这是阈值策略问题，
  需要回测定标后再改，不当场调参。

- **日期**：2026-12-13

## D13-07 下一步（不含在本阶段）

按方法论的四步推进：
② 龙头/持仓双轨拆分，停止按下标发角色；
③ 落地「中军蓄势 / 回踩确认」两类可买模板；
④ 用 `strategy/history_dataset.py` 回测定阈值，再上其余三类。

---

## D13-08 第 2 步：观察池角色改为按规则判定

### 问题

`build_watchlist` 的 L2 一直是：

```python
"role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)]   # ← 按列表下标
```

第 1 名永远是「龙头」，而 `snap["leaders"]` 是按**成交额**降序的，
于是**盘中成交额排名一变，角色就跳**——用户反馈的「龙头反复跳」。
`theme_lines.py` 的模块文档早就点名批评过这种写法，但只修了题材线，
观察池还是老写法。

### 修法

新增 `kagent/live/roles.py`（纯函数），规则与题材线**同一口径**：

| 角色 | 判定 |
|---|---|
| 龙头 | 涨停且**连板最高**（同高取成交额最大） |
| 先锋 | 其余涨停股中**最早封板**的 |
| 中军 | 未涨停中成交额最大（承接大资金） |
| 跟风 / 观察 | 其余 |

每个角色都带 `role_reason`，把判定依据写给用户看。

配套改动：

1. **`leaders` 补事实字段**：`is_limit_up` / `boards` / `first_seal`。
   角色判定需要的是**事实**，不是另一个角色标签。
2. **连板数上提为共享计算** `_boards_for_limit_ups()`：原先长在
   `_theme_lines_block` 里面，观察池拿不到 → 只能退回按成交额排龙头。
   现在快照算一次、题材线复用，不会各算一套。
3. **封板时间接入观察池**：只对 leaders 里的涨停股取分时（≤6 次请求）。
4. `build_alerts` / `build_verification` 的「龙头」也改用 `_leader_of()`，
   不在「`leaders[0]` 就是龙头」这个假设上继续叠加。
5. `SNAPSHOT_SCHEMA` 2 → 3（`breadth` 加 `fail_limit/fail_rate/touched_limit`，
   `leaders` 加三个字段）。**不 +1 会让旧缓存被继续复用**，实测正是踩到这个：
   磁盘上 22:47 的旧快照被读回来，`is_limit_up` 全是 `None`。

### 实测对照（2026-12-11 收盘）

| | 旧逻辑（成交额序） | 新逻辑（规则） |
|---|---|---|
| 龙头 | 每日互动（首板，18.4 亿） | **浙大网新（2 连板）** |
| 先锋 | 九安医疗（下标第 2） | **九安医疗（最早封板 09:30）** |
| 每日互动 | 龙头 | 跟风 |

**关键**：成交额最大的「每日互动」只是首板，新规则把它降为跟风——
这正是「成交额 ≠ 龙头」的证据。

### 踩坑记录

1. **封板时间整列为空**：`_seal_times` 要用涨停价判「哪一分钟摸到板」，
   而涨停价来自 `register_seal_prices`。第一版先取数后登记 →
   `_SEAL_LU_PRICE` 为空 → 每只票 `lu <= 0` 被跳过 → 首封列全是 `-`，
   而角色判定**默默退化**成「封板时间不可得」，看起来没错。顺序已修正。
2. **`is_limit_up` 缺失 → 角色全错**：旧快照/精简 fixture 没有这个字段，
   全部票被判成非涨停 → 角色全变「中军/观察」。已加
   `_infer_limit_up()` 按分板涨停幅从涨幅兜底（仅缺字段时用）。
3. **`true_limit_pct` 返回小数（0.2）不是百分数（20）**，换算错会让
   所有票都判成涨停。

### 验证

新增 `tests/test_watchlist_roles.py`（14 例）：连板优先于成交额、
成交额排名互换不改变龙头、同高度回落成交额、先锋按最早封板、
缺连板/缺封板/缺 `is_limit_up` 三种退化路径都**如实降级**而非编造。
`tests/test_live_v2.py` 的旧断言 `["龙头","先锋"]` 已改为校验规则输出。

**全量 1796 passed**；4 个失败均为既有（已用 git stash 在基线上逐一复现）：
`test_degraded_snapshot_marks_itself`（缓存 schema 硬编码）、
`test_api_bootstrap_shape`、`test_api_stock_and_decision`、
`test_api_action_has_playbook_and_zero_size_for_sealed`。

- **日期**：2026-12-13

---

## D13-09 第 3 步：入场模板（中军蓄势 / 回踩确认）

### 为什么要和「找龙头」分开

`leaders` 原本同时承担两件事：①说明主线强不强；②告诉我该买哪只。
而它的选法是「涨停/涨幅≥9% 里成交额最大的」——**涨停股**天然成交额大，
于是选出来的必然是**最买不到的那批**，随后 `actionability` 很正确地判
`SEALED` → 仓位归零。「天天说龙头、天天买不到」的根因在这里。

新增 `kagent/strategy/entry_setups.py`，把两者拆开：龙头是**观测变量**，
本模块只回答「此刻能买、且赔率够的是哪只」。

### 两类模板

| 模板 | 判据 | 止损 | 目标 |
|---|---|---|---|
| 中军蓄势 | 市值≥30亿、涨幅 2%~涨停幅×55%、量比 1.2~3.0、主力净流入 | 6% 或当日最低（取远） | 前高 / 涨停价（取近） |
| 回踩确认 | 距 20 日高点回撤 3%~12%、量比≤0.8、当日>-6% | **3%** 或当日最低（取远） | 20 日高点 |

**赔率是硬闸门** `RR≥2`——原 `selection.py` 完全没有赔率维度，
会选出「买得到但没空间」的票。

### 设计过程中撞到的三个真问题

1. **两类模板共用 6% 止损 → 回踩变成空集。**
   6% 止损下 2R 要求目标比现价高 12%，而回撤上限也是 12%，
   于是只有 `dd≈11%~12%` 那一丁点能过。改用 3% 止损后可行区间
   是 `dd∈[5.7%, 12%]`。加了 `test_pullback_has_a_feasible_window` 锁死。

2. **止损取「近」会造出虚高赔率。**
   第一版用 `max(close×0.94, low)`（更近）→ 日内振幅小的票风险只有零点几个点
   → RR 虚高到 5~10，而真实交易里这种止损必被噪音打掉。
   改为取**更远**者，保证风险至少覆盖 STOP_PCT%。

3. **`dd_20d` 为负：日 K 末根就是当日。**
   一律 `bars[:-1]` 会把「今天」当历史。改为按 `datetime` 精确排除 today
   （`enrich_with_kline(..., today=...)`）。
   ⚠️ 注意：**创新高的票 dd<0 是正确结果**（石头科技收盘 171.2 > 前高 166.6），
   它本来就不该出现在「回踩」候选里——不是 bug。

另外修了 `_setups_for` 的**重复行**：一只票常同属多个热概念，
不去重会重复拉日 K 且重复打分（实测石头科技/海尔智家各出现两次）。

### 请求量控制

`high_20d/dd_20d` 需要日 K，而板块成分有几百只。先用**不依赖日 K** 的
条件预筛 → 按成交额取前 `SETUP_KLINE_MAX=24` 只再拉日 K，不做全量请求。

### 实测（2026-12-11）

- 两个热概念 400 行 → 去重预筛 24 只 → 拉日 K → 通过 **0** 只；
- 扩大到成交额前 60 只 → **中军蓄势 1 只**、涨停/开板淘汰 2 只、其余 57 只不匹配。

通过率低是**预期**的：`RR≥2 + 能买` 本来就是稀缺组合，
而不是「今天没有机会」被误报成有。淘汰理由逐条可读（如
「主力净流出 -7.35 亿」「距 20 日高点仅回撤 -2.8%（还没回踩）」）。

### 验证

新增 `tests/test_entry_setups.py`（22 例）：涨停/开板/ST/北交所硬拦截、
中军与回踩各自的判据、缺 `dd_20d` 如实淘汰、赔率闸门、
两类模板量比互斥、止损覆盖度、按日期排除今日。
**全量 1818 passed**；4 个失败均为既有（已多次在基线上复现）。

- **日期**：2026-12-13

## D13-10 下一步

④ 用 `strategy/history_dataset.py` 回测这两类模板，把拍脑袋的阈值
（30 亿 / 2% / 1.2~3.0 / 3~12% / 0.8 / RR2）换成「样本≥50 且期望>0 的分位数」；
之后再上 ②二线补涨 / ④首板次日半路 / ⑤分歧转一致 三类。

---

# Phase 15：复盘之后的第一次改造 —— 回测走真实决策链

> 上游：`docs/RETROSPECTIVE.md`（复盘，已归档）
> 与 `docs/REMEDIATION_PLAN.md`（P0-1，已归档）。
> 起点提交：`cd3a1d7`，全量 `2045 passed, 2 deselected, 83.90s`。
>
> ⚠️ 自 Phase 15 起，`docs/plan.md` 已被删除（`f3fcd0f`），但代码里仍有约 350 处
> `plan §X` 注释。恢复规格书属于 P1-5，本 Phase 不处理。

## D15-01 为什么"回测跑通"不能推出"系统有效"

现状（2026-12-14 实测）：

| 事实 | 数值 | 位置 |
|---|---|---|
| 回测交易数 | 408 笔，胜率 51.96%，期望 0.0116R | `data/backtest_report.json` |
| **标的从哪来** | `proxy_plans()`——涨停池连板≥N 且封死，次日买入 | `history_dataset.py:565` |
| 系统自己的判断结案 | **26 条 / 9 个交易日**（CONFIRMED 仅 1 条） | `data/memory/judgement_history.jsonl` |
| 因子权重可用样本 | 18 / 门槛 20 → **从未调整过** | `factor_weights.py:61` |
| 校准样本 | **5 条，且 5 条完全相同** | `data/calibration.json` |

**结论：回测的 408 笔和系统的 26 条判断，是两套不相交的东西。**
所以「回测跑通」与「系统有效」之间没有通路，前者不能作为后者的证据。

这不是某个 bug，而是**口径设计缺陷**：`build_days()` 直接调 `proxy_plans()`，
数据里没有任何一处记录「这笔是不是 Kagent 的判断」，于是两类数字只能混在一起。

## D15-02 修法：加一条"决策来源"轴，两套口径并存，绝不混用

**不做的事**：不把 proxy 回测删掉或替换。它证明了
「任何 T+1 开盘买涨停股次日行情的策略都只拿得到左尾」（封死买不进 +4.735%，
能买到 −1.445%），**这是本项目最有价值的负结果之一**，必须保留。

**做的事**：`kagent/strategy/plan_source.py` 引入 `PlanSource` 协议：

| 实现 | `kind` | 说明 |
|---|---|---|
| `ProxySource` | `proxy` | 涨停池代理口径，`label` 里**明写**"与 Kagent 判断无关" |
| `JudgementSource` | `judgement` | Kagent 自查（regime → playbook → entry_setups → 风控闸门） |

三条硬约束（每条都有对应断言）：

1. **`JudgementSource` 不得 import `kagent.live.*`** —— live 层拿的是"今天实时盘面"，
   在回测里就是未来函数。用 AST 静态断言钉死（`test_plan_source_does_not_import_live`）。
2. **决策侧只喂 `<= date` 的 bar** —— 复用已修好的 `backtest._bars_upto()`（`backtest.py:81`），
   不发明第三套截断逻辑。
3. **报告首页必须打口径标签**；`kind == "proxy"` 时加 `⚠️ PROXY 口径` 警告块，
   且 `cost_model == "unmodeled"` 时再加一条"百分比为毛收益，不可外推"。

## D15-03 成本模型：不加成本的百分比没有意义

`run_backtest(..., cost_bps=0)` 默认 0 = **保持旧口径不变**（不破坏既有数字），
但报告里会显式标 `cost_model: "unmodeled"`。
显式传 `--cost-bps N` 后：

- 买入价：`开盘价 × (1 + N/2 / 10000)`；卖出价：`收盘价 × (1 − N/2 / 10000)`
- 佣金双边 `--commission-bps 3`；卖出印花税 `--stamp-bps 5`

**为什么默认不开**：开了就与历史报告不可比。口径切换必须是一次**显式的、有记录的**动作，
而不是悄悄改掉——这正是复盘里"把假数字换成真负数"那次修复留下的纪律。

## D15-04 完成的定义

不是"代码合并"，而是**产出 `n_judged`**：

- `data/backtest_judgement.json` 里必须出现 `n_judged`（Kagent 自己给出的计划笔数）
  与扣费后的期望 R；
- **`n_judged` 很小是允许的结论**——它精确说明"系统今天还不具备被评价的样本量"，
  比继续拿 408 笔 proxy 数字说话更诚实。

## D15-05 实测：决策口径 257 天 0 笔——这不是 bug，是结论

`python -m scripts.run_backtest --plan-source judgement`（257 个交易日，295.7s）：

```
标的来源  [judgement] 决策口径：Kagent 自查，逐日重算，只读 <= date 的日线
成本口径  slippage 0bps/side + commission 3bps/side + stamp 5bps = 0.1100%/round-trip
成交笔数  0
```

**这个 0 必须被解释，不能当成「策略很谨慎」。** 24 天窗口的诊断（1440 个候选，逐个记淘汰理由）：

| 淘汰原因 | 只数 | 占比 | 性质 |
|---|---|---|---|
| 已涨停（买不到） | 796 | 55.3% | 规则正确 |
| 当日涨幅 ≥ 延伸线（追高） | 226 | 15.7% | 规则正确 |
| 涨停后开板 | 101 | 7.0% | 规则正确 |
| 北交所 | 88 | 6.1% | 规则正确 |
| **缺市值数据** | 82 | 5.7% | **数据缺口** |
| ST | 71 | 4.9% | 规则正确 |
| 成交额不足 / 量比不符 | 76 | 5.3% | 规则正确 |

结论：**约 94% 的淘汰是策略设计使然，不是数据问题**。入场模板本来就是
「$RR \ge 2$ 且能买」的稀缺组合（DECISIONS D13-09 已记录过「通过率低是预期的」），
叠加「当日涨幅前 60」这个候选池本身就偏向已涨停的票，于是形态命中率 ≈ 0。

### 顺带修出的一个真 bug

`entry_setups.evaluate_setup` 里：

```python
main_net_yi = _f(row.get("main_net_yi"), _f(row.get("main_net_amount")) / 1e8)
```

外层字段为 `None` 时**默认值表达式也会被求值**，`None / 1e8` 抛 `TypeError`
被内层 `except` 吞成 `0.0` → **「没取到」被渲染成「主力净流出 +0.00 亿」**，
用户看到的是「资金在跑」，真相是「这一项没取到」。修法：
显式区分 `main_net_yi / main_net_amount / None`，缺数据时**不淘汰、不参与打分**，
并在 reasons 里写「主力资金缺数据（不参与打分）」。

### 仍然缺什么（P0-2 的前置）

**市值**：历史日 K 没有 `mv_yi`，中军模板的「市值 ≥30 亿」硬闸门必然淘汰
→ **中军模板在回测里恒为 0 命中**。这不是模板坏了，是数据没有。
要让它进入回测，必须满足两者之一：
1. 历史数据集补市值字段（`total_market_cap_ab` 按日拉一次，或从 `float_shares × close` 推市值——**注意流通市值 ≠ 总市值，不能直接代用**）；
2. 或者在 live 侧证明这条模板确实能出票（P0-2 要做的），再回到历史侧补数据。

**顺序反过来不行**：先给历史补市值、再声称模板有效，等于用未来信息造结论。

## D15-06 首个"系统自身判断"的回测数字（P0-1a 收尾）

`python -m scripts.run_backtest --plan-source judgement --cost-bps 15`（257 交易日 / 631s）：

| 指标 | 值 |
|---|---|
| 成交笔数 | **489** |
| 胜率 | **46.4%**（227 胜 / 262 负） |
| 期望（毛） | **+0.0024 R** |
| 期望（扣费 0.41%/来回） | **−0.0017 R** |
| 累计 T+1 | −4.96%，最大回撤 6.28% |
| 撮合可信度 | solid 442 / conservative 30 / optimistic 17 |
| 按 regime | STRUCTURE 302 笔 46.0% / TREND 187 笔 47.1% / DEFENSE 0 笔 |

### 结论：**毛期望为正、扣费后为负 —— 这不是可交易的优势。**

边际利润（0.0024R）小于一个来回成本（0.41%）的量级，且胜率 46.4% < 50%。
换句话说：**这套判断在扣除摩擦成本前也只是勉强不亏，扣除后确定是负的。**

这是本项目第一次**用系统自己的判断**（而不是涨停池代理）算出来的数字。
它与 proxy 口径（−0.0055R / 胜率 35.8%）的差别在于：proxy 是"无脑接力涨停池"，
本次是"regime 择时 + 入场模板 + 可成交性过滤"，**确实更好，但仍然不够好**。

### 口径限制（必须与数字同时引用）

1. **`mv_unfiltered`**：489 笔全部来自"市值未过滤"的候选通道（历史日 K 没有市值）。
   它**不能**回答"中军模板有效吗"，只能回答"除市值外的其余判据能不能产出标的"。
2. **市值无法从现有数据推导**（实测三次）：历史 kline 只有 `o/h/l/c/v/amount`，
   而 `amount ≡ v × 成交均价`（实测 `amount/(v*c)` 恒为 1.0042），三个字段线性相关，
   **股本/市值不可推导**；按"手"解释 `v` 会得出换手率 454%/日 的荒谬结果。
   要补市值必须引入外部数据源（见 [eltdx](https://pypi.org/project/eltdx/) 的股本变迁接口）。
3. 板块涨停上下文由 `boards.json` 反算，与实盘口径略有差异。
4. 回踩确认模板 257 天 **0 命中**（`dd_20d` 依赖 20 日高点，候选池扩容后仍未覆盖；
   需要单独排查，列入 P0-1b）。

## D15-07 模板归因：489 笔全部来自「中军蓄势」，回踩确认 0 笔

补上模板类型透传（`by_setup_kind`）后实测：

```
by_setup_kind: {"中军蓄势": {"trades": 489, "wins": 227, "losses": 262, "win_rate": 0.4642}}
```

**这不是「回踩模板坏了」，而是「候选池里没有合适的回踩票」**：
回踩确认要求 `dd_20d ∈ [3%, 12%]` 且量比 ≤0.8，而候选池是「涨幅前 N ∪ 成交额前 N ∪
热门板块成分股」——热门板块里正在回踩的票本来就少。要回答「回踩模板有效吗」，
需要把候选池的第四路改成「20 日高点回撤 3~12%」的宽扫描，那是 P0-1b 的事。

### 顺带纠正一个我自己的错误推断

排查过程中我一度据 `_resistance`（前高与涨停价取更近者）推出
「中军模板在 6% 止损 + 10% 涨停幅下 RR 上限 1.67，结构性不可能达到 2」。
**这个推断是错的**：目标是「前高与涨停价中的**更近**者」，当 `high_20d` 很高时
涨停价更近（RR≤1.67），但当 `high_20d` **较低**时前高更近、而 close 可以远低于前高，
RR 就能过 2。实测 489 笔中军命中即证伪了该推断。

教训：**对规则做代数推断之前先去读实际返回的分支**，不要用「看起来是取 min」
倒推出「所以不可能」——`min` 的另一半约束正是让它成为可能的原因。

## D15-08 P0-1b 完成：真实市值 + 两个真 bug

### 1. 股本快照（市值终于是真的了）

`scripts/build_shares_snapshot.py` → `data/history/shares.json`（5582 只，1.6s）。
`Dataset.float_mv_yi(code, date) = 当前流通股本 × 当日收盘`。

**为什么不是"当前市值回填"**：那会把未来涨幅算进历史（幸存者偏差）。
固定**股本**、变动**股价**，只有送转/增发处失真；`split_suspects()` 量化了这个范围。

校验：000001 `float=194.06亿股`，与行情源自报 `turnover=1.0028` 完全自洽
（1946068 手 × 100 / 19405685000 = 1.0028%）。我一开始记成 140 亿股是**我记错了**。

`allow_missing_mv` 默认改为 **False**：有真市值后若仍默认开候选通道，
快照缺失会被"未过滤"静默掩盖 —— 等于把新修的 bug 藏起来。

### 2. 两个真 bug

**(a) `rank()` 跨模板按 RR 排序 —— 回踩稳定挤掉中军**

两类模板止损不同（中军 6% / 回踩 3%），RR 分母不同，**跨模板不可比**。
实测同一天：回踩 RR=4.62 但得分仅 5.7，中军 RR=2.91 得分 40.9。
按 RR 排 → 回踩占满 `top_n` → 508 笔里 505 笔回踩，胜率 46.9%→38.8%（全面变差）。

改为先按**得分**（同尺度）再按 RR。修复后回踩毛均 **−0.0699% → +0.1004%**。

**(b) `enrich_with_kline` 只认实盘字段名**

它读 `high/datetime/date`，历史数据集是 `h/d` → 回测里 `dd_20d` 恒为 None
→ 回踩模板 257 天命中 **0**。修复后 24 天窗口命中 0 → **1328**。

### 3. 当前决策口径全貌（257 交易日，扣费 0.41%/来回）

| 版本 | 成交 | 胜率 | 毛 R | 净 R |
|---|---|---|---|---|
| P0-1a（市值未过滤，仅中军） | 489 | 46.4% | +0.0024 | −0.0017 |
| P0-1b（真实市值，仅中军） | 486 | 46.9% | +0.0034 | −0.0006 |
| + 回踩模板（排序错） | 508 | 38.8% | −0.0007 | −0.0088 |
| + 回踩模板（排序修好） | **513** | **43.9%** | **+0.0009** | **−0.0067** |

**结论：每一种配置的净期望都是负的。** 最好的那一档（真实市值 + 仅中军）
净期望 −0.0006R，已经贴到零，但仍是负的。

这不是"还没调好"，而是**这套规则在 257 个交易日里没有找到正期望**。
下一步不该再调这两个模板的参数（那是过拟合），而应该去看
`REMEDIATION_PLAN` 的 P3-3：**记录负结果，然后换假设**。

## D15-09 P1-1 实测：校准样本卡在 7 条，根因不是"没接线"

`CalibrationStore.record()` 的写侧**已经接好了**（`memory_mirror.py:270`，
结案即采样）。样本上不去是因为**可采样的结案太少**：

| 事实 | 数值 |
|---|---|
| 结案行（非 trail） | 51 |
| 其中 `SUSPENDED` | **44** |
| 真正有结论（CONFIRMED/FALSIFIED） | **7** |
| 校准样本 | 5（低于门槛 30） |

### 根因：验证引擎的状态只存在内存里，进程一重启就回到"首次求值=只建基线"

`VerificationEngine.run()` 的基线规则（`verify.py:317-321`）规定：
**某张卡第一次被求值时只建立基线，状态一律 SUSPENDED**；从第二次起才判定。
规则本身是对的（避免"刚提出就被推翻"）。

问题是 `_state` 是**进程内 dict**，没有任何持久化。于是：

- 进程重启 → `_state` 清空 → 下一轮所有卡都成了"首次求值" → 写 SUSPENDED；
- 日终快照恰好抓到这一态，`judgement_history` 里就多一条 SUSPENDED；
- 结案率因此长期卡在 7/51，校准样本永远到不了 30。

### 证据（trail 序列，2026-12-07 J-20261207-05）

```
14:41:17 SUSPENDED    ← 基线（重启后第一轮）
14:42:44 CONFIRMED
14:46:52 CONFIRMED
14:47:42 SUSPENDED    ← 又回到基线 → 说明进程在此重启
14:48:13 CONFIRMED
14:51:55 CONFIRMED
```

同一天内 CONFIRMED/SUSPENDED 反复横跳，不是判定逻辑抖，而是**状态没活过重启**。

### 为什么不现在修

修法是「把 `_verifier._state` 落盘、启动时恢复」，属于**状态机持久化改造**
（P2/P3 规模，且会碰到 `judgement_flips` 的翻转语义）。P1 的定位是"低风险、高杠杆"，
把这件事塞进来只会变成又一个半成品。

**所以 P1-1 的状态是：写侧已通、口径已测、根因已定位，修复延到 P2。**
README 与计划里据此标注，不假装校准已可用。

## D15-10 P2-1：区间命中第一次真正进入决策，且方向表被数据推翻

### 之前的状态

`entered_kagent` 在 `scanner_core/iv_backend.py:460` **硬编码为 False**，
决策侧读取区间命中的位置是 **0 处**（只有 `api_iv.py` / `api_iv_chart.py` 读来展示）。
四个交易日 197,253 条命中，100% 未进入决策。

### 现在

- `kagent/live/iv_evidence.py`：命中 → 证据的**唯一判定处**，扫描侧与消费侧共用
- `entry_setups` 增加 `iv_evidence` 参数：**只叠分（±15 上限），不改任何准入闸门**
  （plan §0：衍生信号只交叉验证，不进入触发条件）
- `scanner_core._to_contract` 的 `entered_kagent` 由调用方决定，不再硬编码

### 过程中被数据推翻的三次

**第一次：规则名我记错了。** 凭印象写的表里 `6★` 是「放量上攻」、
`5★` 是「尾盘跳水」、`19` 是「缩量整理」。落盘数据实际是
**`6★` 缩量上涨 / `5★` 放量上涨 / `19` 放量不涨**。名称错 → 方向错。

**第二次：聚合口径错了。** 同一只票一天有 7 个区间、每区间 3 条命中，
全量累加后正负抵消（`5★ 放量上涨` +1 与 `19 放量不涨` −0.8 同区间互斥却同时命中），
结果把票判成 bearish。改为**区间内取最强、跨区间投票**后才稳定。

**第三次（最有价值）：方向表有 6/10 条与实测相反。**

用 `scripts/calibrate_iv_rules.py` 在 4 个真实交易日上检验，并**逐日**计算
「规则超额 = 规则样本均值 − 当日全样本均值」以排除日度行情偏差：

| 规则 | 语义判据 | 三天超额 | 结论 |
|---|---|---|---|
| 1★ 缩量下跌 | 抛压衰竭 → 正 | −0.46 / −0.01 / −0.28 | **反** |
| 19 放量不涨 | 滞涨派发 → 负 | +0.92 / +0.63 / +0.55 | **反** |
| 26 下跌趋势放量反弹 | 反弹出货 → 负 | +1.24 / +0.93 / +0.43 | **反** |
| 16 放量突破后缩量回踩 | 健康回踩 → 正 | −0.77 / −0.22 / −0.37 | **反** |
| 5★ 放量上涨 | 换手充分 → 弱正 | +1.28 / +1.20 / +0.60 | 一致 |

按「三天全一致且样本 ≥100」翻转这 4 条，**但只给 ±0.4 权重**——
样本只有 4 个交易日，这不是定论。

### 校准后的实测结果（诚实标注限制）

```
bullish 165 只：次日均值 +2.54%，胜率 81.2%
no_iv   2218 只：次日均值 +0.65%，胜率 64.5%
去极端值后差值：+1.82 个百分点
逐日：+1.86 / +2.35 / +1.14（三天全为正）
```

**这是本项目第一个在逐日一致性检验下为正的信号。** 但必须同时说清：

- 样本只有 **165 只 / 3 个交易日**；
- 校准与检验用的是**同一批数据**（存在过拟合风险），真正的验证需要样本外；
- `bearish` 组校准后为空（0 只）—— 说明信号被压得太保守，不是"没有负面证据"。

### 下一步（已列入计划）

IV 落盘积累到 **20+ 个交易日**后，必须用 `calibrate_iv_rules.py` 重跑，
并用**样本外**的日期检验。在那之前，这套方向表只能算"有数据背书的初稿"。

## D15-11 P3-3：策略库建立 —— 负结果排在前面，是写死的规则

### 为什么负结果必须比正结果显眼

计划原文：「负结果与正结果同等入库 —— 『任何 T+1 开盘买入涨停股次日行情的策略
都只拿得到左尾』是本项目最有价值的资产之一，它必须比任何正结果更显眼。」

这不是修辞。项目失败过一次，原因正是**没人记得已经证伪过什么**：
同类「追涨停」思路被反复重提，每次都要花几天重新发现它是负期望。

所以 `hypotheses.ranked()` 的排序是**写死的**：
1. 负结论永远在前；2. 同结论按样本降序；3. 已证伪排在「待验证」前。
`tests/test_strategy_hypotheses.py` 把这条规则钉住。

### 入库条目（全部来自实跑）

| ID | 结论 | 状态 | 样本 |
|---|---|---|---|
| H-003 回踩确认 | 负 | 已证伪 | 513 |
| H-002 中军蓄势 | 负 | 已证伪 | 486 |
| H-001 T+1 开盘买涨停 | 负 | 已证伪 | 421 |
| H-005 规则方向语义可靠 | 负 | 已证伪 | 10 |
| H-004 区间证据有区分度 | 负 | **待验证** | 165 |

H-004 的 `status` 被刻意锁在 `provisional`：表面数字很强（三天全正、胜率 81% vs 64%），
但样本只有 165 只 / 3 天，且校准与检验同批数据。有用例禁止把它改成 supported。

### 顺带逼出的一批真实缺陷

建 `tests/test_cards_null_safety.py` 时，`build_judgements` 被缺失字段打挂了
**十余次**，全是同一类问题：数据缺失时 `KeyError` / `TypeError` 让**整批卡**出不来。

- `snap["breadth"]` / `snap["liquidity"]` / `snap["size_bias"]` 硬取 → 改 `.get()`
- `b["limit_up"]` 等 5 处裸取 → 入口补默认值
- `kc["chg"] > 0` / `float(kc["chg"])` → `_tone()` / `_fmt_signed()` / `_num()`
- `{tech:+.2f}` × 4：`tech` 按设计可为 None（两个指数都缺）→ 同上
- **`.get(k, 0)` 在键存在且值为 None 时返回 None** —— 这个陷阱踩了两次

`/action` 是行动台主入口，它挂了等于整个决策界面空白。这类缺陷平时完全不显形，
只在某次取数失败时爆发。

### 一条被修掉的门禁缺陷

跑门禁时反复报「生产数据被测试改写」，追下去发现真正的写入者是
**在 8000 端口运行的后端**（`/health` 没返回 pid，门禁认不出来）。

四处修改：
1. `/health` 增加 `pid` 字段
2. 门禁兜底探测端口占用
3. 有后端时的"无法归因"由 **失败** 降为 **警告**（永远红的检查等于没有检查）
4. 结尾区分「通过」与「通过但有未验证项」

耗时基线同理：后端在跑时 40s → 77s，不再判失败。

## D15-12 P3 收尾：三项交付，其中一项按计划前提**刻意没有做完**

### P3-3 策略库（已交付）

5 条假设入库，**负结果排在前面的规则写死在代码里**。
计划说这条负结果「必须比任何正结果更显眼」——不是修辞：项目失败过一次，
原因正是没人记得已经证伪过什么。

H-004（区间证据）被锁在 `provisional`，有用例禁止把它改成 `supported`。

### P3-2 因果链（已交付）

14 条教训 → 14 条可执行断言（计划要求 ≥10）。`docs/CAUSAL_LINKS.md` 是生成的。

**核心不是登记表，是 `verify()` 会报错**：测试里专门构造了
「不存在的断言」和「会失败的断言」，确认 verify 分别标 `missing` / `failing`。
没有这两条，登记表就是又一张「看起来在守」的纸。

### P3-1 校准闭环（**部分交付，且这是刻意的**）

计划的前提是「样本 ≥30 后」。**当前 n=5。**

所以本轮做的是展示层（`confidence_calibration`：raw / calibrated / delta / n / note），
而 `calibrated` 在 n<30 时**恒为 None** 并写明 `校准样本 n=5（需 ≥30，暂不校准）`。

**没有把 `_card_confidence` 改成校准后概率**，因为用 5 个样本拟合出一条映射
再拿去指导决策，正是复盘点名批评的那件事：

> 没有停止条件的自适应 = 准确地学会一个错误的策略

同理，`H-004` 区间证据虽然表面数字很强（三天全正、胜率 81% vs 64%），
也保持 `provisional`——校准与检验用的是同一批数据，那是过拟合不是验证。

### 阻断条件与后续

P3-1 真正完成需要：
1. **结案密度上来**（P1-1 验证状态持久化已修，但要真跑数日）；
2. 校准样本自然积累到 30；
3. 之后才能把公式分替换为校准概率，并用**样本外**数据检验。

在那之前，界面上会明确显示「n=5，暂不校准」，而不是展示一个假的校准值。

## D15-13 P4 卫生债：6 项完成，2 项经评估后**不做**

计划 §5 列了 8 项。做完 6 项，2 项评估后决定不做 ——
**「不做」是决定，不是遗漏**（计划 §6 自己也这么说）。

### 已完成

| 项 | 结果 |
|---|---|
| `KAGENT_TMP_MARKER/` 空目录 | 已删（从未入库、无任何引用） |
| `tools/*.pyc` ×4 | 已清（本就被 gitignore，未入库） |
| 未使用 import | ruff F401：**132 处已修**；剩 7 处是公开导出，已加 noqa |
| `except Exception` 静默 | **82 处全部接上 faults**（见下） |
| `plan §X` 悬空引用 | 恢复存档 + 量化：**521 处引用、74% 可查、135 处 lost** |
| `ARCH_MERMAID.md` 图数 | 实为 **15 张，文档自洽**；「自称 16 张」是复盘记录有误，已订正 |

### 82 处静默异常（本轮最有价值的改动）

全部 82 处都写了原因注释（「联动是增强项，失败不影响判断」），设计意图是对的，
但**实现成了「真的不留任何痕迹」**。复盘把「静默失效」列为头号失败模式。

改法：保留 `pass`/`continue`（**控制流完全不变**），前面加一行
`_faults.record(scope, exc, kind="degraded")`。

**行内 import 是刻意的**：实测 26 个文件原本完全没有 import faults，
在顶层加 import 会让它们在被导入时就拉起 runtime 依赖。

改造前后全量都是 2227 passed —— 行为不变，但失败开始可见了。

### 不做的两项（附理由）

**① `live/api.py` 2850 行拆分**

评估结果：该文件现在是 **2956 行、102 个顶层函数，但路由数为 0**
（路由早已拆到 `api_*.py`）。它是业务逻辑中枢，不是路由大杂烩。

死代码检测：先跑出「20 个零引用函数」，逐个核实后发现**全部是
`@router.get/post` 装饰的 handler** 或注册表里引用的 stage 函数——
**没有死代码可删**。

拆一个 3000 行的核心模块属于纯重构：改动面巨大、行为收益为零、
而 P0-P3 的所有改动都依赖它。**风险与收益不匹配，不做。**

**② 7 组循环依赖**

计划建议「抽 `kagent/live/ports.py` 放协议」。这同样是跨模块重构，
且当前循环依赖**没有造成实际故障**（导入顺序已用 `test_import_order_not_fragile` 兜着）。
在没有具体痛点驱动的情况下做它，等于用稳定性换整洁度。**不做。**

### 教训

`ruff --fix` 删掉 `api.candidate_rows` 那次：**模块级再导出**被 F401 误判成未使用，
全量立刻红 3 个。自动修复必须跑全量，且 `__init__.py` 这类导出文件要显式排除。

## D15-14 审查后修复：三处「接了但没通」接上真实数据；R 口径改回逐笔

> 2026-12-15 中午。依据：对 `6292f09..7382d6c`（40 提交 / 197 文件）的独立复核。

复核发现 3 个**自报 ✅ 已交付、实际不生效**的 P2 项（P2-1 / P2-3 / P2-4），以及
R 口径、回测数据过期、GBK 门禁等硬伤。本轮逐项修复；过程与证据如下。

### 1）P2-1 区间证据：从 helper+测试 → 生产消费

- 复核：`iv_evidence` 在生产代码 **0 import**；两个 `evaluate_setup` 调用点都没传
  `iv_evidence`；`entered_kagent` 仍 **0 / 197,253**；`/iv/day` 没有 ratio。
- 修：
  - `live/api.py::_setups_for` 给候选票取当日证据并传 `evaluate_setup(iv_evidence=…)`
    （只叠分 ±15，不改闸门）；
  - `ivchannel/scan.py::scan_boundary` 落盘后调 `iv_evidence.refresh_entered_kagent(hday)`
    回写 `entered_kagent`；
  - `live/api_iv.py::iv_day` 增 `kagent_usage {total, entered, ratio}` + `entered_n/entered_ratio`。
- **口径**：`entered_kagent=True` ⇔ 该条命中**被当日证据汇总采纳**（`ev.hits`：
  每区间取最强、跨区间至多 3 条）。回填 4 个交易日：**39,612 / 197,253 = 20.1%**
  （12-09 11,634/57,026 · 12-10 11,482/56,592 · 12-11 11,259/55,965 · 12-14 5,237/27,670）。
  - 没采用「有证据的票的全部命中」（47%，≈ 全部 rule hit 行）——它和"有命中"没区分度。
- 仍缺：回测（`plan_source`）**不 import live**（C-03 用 AST 钉死），所以回测没有 iv 加分；
  `IV_CONFLICT` 未做；12-15 的 IV 扫描全部 `no_data`（分时取不到）→ 今日无新证据。

### 2）P2-3 阶段 handler：修 5 处写错的 API

- 复核：`svc.snapshot()`×3、`watchlist.load()`、`holdings_store.load()` **都不存在** →
  `hasattr`/`except` 把错误变成「空快照」→ 12-15 早上的 `phase_marks` 里
  auction/open30 payload **全 null**、premarket `watch_n=null`。
- 修：`_snapshot()` → `market_snapshot()`；`watchlist.list_items()`；
  `holdings_store.list_holdings()`。测试改为「payload 必须有数」+ 数据源 fixture
  （此前那条 `monkeypatch.setattr(..., "snapshot", boom, raising=False)` 是围着 bug 写的）。
- 实测：`open30("2026-12-15")` → `{up:1533, limit_up:31, fail_limit:30, fail_rate:0.4918, touched_limit:61}`。

### 3）P2-4 覆盖率：真实快照下不再抛异常

- 复核：`expected_from_snapshot` 把 `snap["indexes"]` 当 dict 用 `.get(code)`；
  **真实快照是 list[dict]** → 每轮 `AttributeError`，线上 `except: pass` 吞掉 →
  `coverage.rounds` **恒 0**；测试 fixture 恰好构造成 dict。
- 修：`_index_map` 兼容 dict/list；kind 名对齐（`HOLDING_STOP` / `BREADTH_COLLAPSE`，
  `T1_TRAP` 作为 `HOLDING_STOP` 别名）；止损用分板 `cost_stop_pct`；宽度阈值走
  `threshold_config("monitor.breadth_weak_ratio", 0.30)`（与 monitor 同源，新增两个阈值键）；
  去重抑制数 `AlertHub.count_would_suppress` → `suppressed_dedup`；连续 3 轮
  should>0 & did==0 → `DATA_DEGRADED` 告警；`/health.data_source` 由新
  `live/health_state.py` 写入（此前恒 `unknown/ok`）。
- 实测：真实缓存快照 `reconcile` → `should=1 (BREADTH_COLLAPSE)` 且不抛异常。

### 4）其他实测 bug 与口径

- **verify_state 并发**：固定 `.tmp` + 无锁 → 线上 `live.verify.save` 的 `PermissionError
  [WinError 32]` 在 10:00 / 10:37 / 10:43 各 1 次。修：进程内锁 + 唯一 tmp 名 + 3 次短重试
  + `dict(self._state)` 快照；新增并发回归测试。
- **校准展示层**：`scoring._calibrated_confidence` 里 `CalibrationStore()` 没传 path →
  空内存库 → 永远报 `n=0`（`data/calibration.json` 里是 5）。修：传
  `settings.calibration_store_path` → n=5。
- **GBK 门禁**：默认控制台下 `test_plan_refs` 与门禁第 7 步因打印 `✅` 抛
  `UnicodeEncodeError`（加 `PYTHONIOENCODING=utf-8` 才过 → 两种环境结论相反）。
  修：新 `scripts/_console.py`，各脚本 `__main__` 里 `force_utf8()`；gate 给子进程
  继承 `PYTHONIOENCODING=utf-8`；新增 `tests/test_console_encoding.py`。
- **回测**：
  - `r_multiple = weight × 收益/止损` → **口径错**：均 weight 0.059，使「净 −0.0067R」
    只有逐笔真实 R（约 −0.10R）的 1/15，还被拿去和 0.41% 来回成本比。改为
    `r_multiple = 收益/止损`（逐笔 R），另存 `weighted_r`（组合贡献）；summary 两份都给；
    新增 `net_win_rate` / `n_judged` / `unfilled_n`；`pending_n` 改按 status 数（原恒 0）；
    `caveats` 去掉过期的「未计成本」。
  - `--benchmark` 的结果**只打印没写进报告** → `vs_benchmark.available` 恒 false；
    现在写入 `summary.vs_benchmark` + `res.benchmarks`。
  - `build_benchmarks` 的 `market_equal` 是 O(天数×股票×bar)（325×5585×245≈4.4 亿次比较）
    → 重跑时进程 0xC0000005。改为 O(n) 预计算 `_ret_map`。
  - CLI 的 commission/stamp 默认 3/5 → 默认等于偷偷扣 0.11%，与「默认不建模」自相矛盾；
    改为默认 0。对外结论仍用 `--cost-bps 15 --commission-bps 3 --stamp-bps 5`。
- **`faults.record` 自递归**：except 里又调 `faults.record` → 改为 `return`。
- **`event_bus` 下沉**：`runtime/driver.py`、`runtime/scheduler.py` 反向 import
  `kagent.api.event_bus` → 实现搬到 `kagent/runtime/event_bus.py`，api 留 shim。
- **P1-5 死代码**：10 个零引用 `analysis/` 模块（+各自测试）、`kagent/rsi/` 整包、
  `memory/postgres_store.py`、`memory/redis_store.py`、`cli.py`（+pyproject `kagent-record`）、
  `regime.factor_by_percentile` 全部删除。`ANALYSIS_WIRING_STATUS.md` 重写为明确决定。
  **订正**：上一轮 review 说 `roles.py` / `breadth.main_net_yi` 不存在是误报 —— 两者真实存在。
- **P1-3**：`gen_types._collect` 遇到同名不同义直接 `continue`，把 iv 版 `RuleHit` 静默丢掉
  （`IntervalFeature.hits` 被推断成 base 版）→ 冲突时加模块前缀改名（`IvRuleHit`）并重写 `$ref`；
  `types.ts` 现在真正 `export type { Contract } from './types.gen'`；`package.json` 增
  `gen:types`。`tsc --noEmit` 通过。

## D15-15 回测重跑（2026-12-15）：逐笔 R 口径下的新数字

**命令**：`python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark --report var/backtest_judgement.json`
**数据**：`data/history` 实测 **325 个交易日**（2025-08-12 ~ 2026-12-15，5585 只）；其中 breadth n≥100 的
**256 个可评估交易日**（跳过 83 天：regime/门控挡掉）；耗时 354.7s。
（此前 §7 写的 317 日 / 257 日 / 数据已重建的 290 日 都是不同时间点的读数，**以本次产物为准**。）

### 决策口径（judgement）

| 指标 | 值 |
|---|---|
| 计划笔数 `n_judged` | **519** |
| 成交 | **505**（未成交 8 / 待定 0） |
| 毛胜率 / 净胜率 | **43.6%** / **37.0%** |
| 逐笔 R 毛 / 净 | **+0.0248** / **−0.1024** |
| 组合贡献（weighted_r）毛 / 净 | +0.0017 / **−0.0057** |
| 累计 / 最大回撤 | −8.83% / 10.30% |
| 按 regime | STRUCTURE 290 笔 39.0% · TREND 215 笔 49.8% · DEFENSE 0 笔 |
| 按模板 · 回踩确认 | 437 笔 · 胜率 43.7% · 逐笔 R 毛 +0.0307 / 净 −0.1058 · 净胜率 36.6% |
| 按模板 · 中军蓄势 | 68 笔 · 胜率 42.6% · 逐笔 R 毛 −0.0132 / 净 −0.0806 · 净胜率 39.7% |
| 基准（171 天，等权） | 计划等权 −0.161% → 超额 **−0.157pct**；涨停池等权 +1.471% → 超额 **−1.788pct**；全 A 等权 −0.077% → 超额 **−0.241pct** |
| probe | 候选 924,256 / 可评估 825,293（89.29%）/ setup_hit 32,877（中军 6,771 / 回踩 26,106）/ data_missing 0 / mv_unfiltered 0 / not_tradable 0 / regime_blocked 83 天 |

### 代理口径（proxy，次日开盘买入涨停池）

计划 762 / 成交 421 / 未成交 157；毛胜率 34.4% / 净胜率 32.3%；逐笔 R 毛 **−0.2149** / 净 **−0.2687**；
加权净 −0.0155R；最大回撤 39.28%；基准：涨停池等权 +1.481% vs 策略 −1.992%（超额 −3.473pct，189 天）。

### 结论（与上一版不同的地方）

- 两种口径的**净期望都为负**。逐笔口径下「净 −0.10R」≈ 每笔亏 0.1 个止损幅度
  （6% 止损 → 约 −0.6%），而不是上一版说的「−0.0067R 已贴近零」。
- **跑输全部三组基准**：计划等权 −0.157pct · 涨停池等权 −1.788pct · 全 A 等权 −0.241pct。
- 上一版「中军 486 笔 / 毛 +0.0034 / 净 −0.0006」「回踩 513 笔 / 净 −0.0067」是旧配置 + 加权口径
  的数字，**全部作废**；策略库 H-001/H-002/H-003 已按本表重写。
- 这是在同一份数据上做的回测（模板排序等调整也看过它）→ **不是样本外**，不能当「有效」的证据。

## D15-16 统计闸门 / 试验记账 / holdout 锁（落实 D15-15 的方法论）

> 2026-12-15 下午。D15-15 之后谈的「前沿方法论」落到代码与制度。

### 1）新增 `kagent/strategy/backtest_stats.py`

纯函数、固定种子：`cluster_bootstrap_ci`（**按日聚类**）、`mean_and_t`、`required_n`（power）、
`deflated_sharpe_ratio`（Bailey-López de Prado 2014，按试验次数 K 折算）、`pbo_cscv`
（Bailey 等 PBO，组合对称交叉验证）。测试 `tests/test_backtest_stats.py`（12 条）。

对现有 505 笔复核：net **−0.1024**，日聚类 95% CI **[−0.1791, −0.0225]**，t **−2.90**，
sd 0.794；gross CI [−0.0530, +0.1054]（跨 0）；power：0.10R→495 笔 / 0.05R→1980 笔 /
0.15R→220 笔。

### 2）`backtest.summarize()["robustness"]`（并回填 `var/backtest_judgement.json`）

`ci_net_r`、`ci_gross_r`、`t_net`、`sd_net`、`clusters`、`cost_r_per_trade`、
`solid_only_net_r`（−0.0878）、`cost_x1_5_net_r`（−0.1660）、`drop_top5_net_r`（−0.2088）、
`drop_worst5_net_r`（−0.0400）。以后 `docs_metrics`/README 读的 505/−0.1024 之外，
多了一组「这个数有多可靠」的字段。

### 3）数据集身份

- 新增 `history_dataset.fingerprint()`（kline/boards/names/shares/meta 的 sha256 前 16 位）；
  `Dataset.fingerprint` / `describe()["fingerprint"]` / 回测报告 `dataset.fingerprint`。
  当前：**d0133b3ad8628c05**。
- **修** `data/history/meta.json` 的 `trading_days`：它写 290（只数了 ≥2025-09-30），
  实际 325 天（2025-08-12 起）→ 改 325 / first 2025-08-12，并注 `trading_days_fixed`。

### 4）试验记账：`docs/TRIAL_LEDGER.md`

历史 K 不可考 → 保守 **K0=10**；之后每检验一个候选假设 +1。发现门槛：**t≥3.0** 且聚类
CI 下界 >0，或 DSR（n_trials=K_total）>0.95。当前 K=11（含 H-006）。

### 5）holdout：`docs/HOLDOUT.md` + `scripts/run_holdout.py` + `docs/holdout_used.json`

**本轮把原先计划的 DEV/OOS 切分真的算了一遍 → 这段数据不再有 holdout**（自认）：

| 切片 | n | net R |
|---|---|---|
| DEV ≤2026-06-30 | 280 | −0.0491 |
| OOS >2026-06-30 | 225 | −0.1687 |
| DEV TREND | 100 | **+0.0093** |
| OOS TREND | 115 | **−0.1040** |

- **H-006（只在 TREND 交易）→ rejected**：DEV 刚过零、OOS −0.1040（115 笔）。
  写进 `hypotheses`（samples=215）。**不再调**。
- **H-007（Setup.score 排序）/ H-008（持有期 T+3/T+5）/ H-009（入场/成本）**：预注册
  `status="idea"`，判据先写死。**没有在数据上跑。**
- `scripts/run_holdout.py`：把 `history_dataset.fingerprint()` + 假设 id 作键；
  同键第二次 **exit 3**；`--force` 允许但账本 `forced=true` 留痕；`--dry-run` 只查锁。
  账本进 git：`docs/holdout_used.json`。
- 新 OOS 只能来自未见过的数据：**2026-12-16 起的未来数据**（~110 交易日才够 220 笔）
  或**新抓的历史**（抓之前预注册）。

### 6）前沿依据（写入文档）

Harvey-Liu-Zhu 2016（t≥3.0）；Harvey-Sancetta-Zhao NBER 2026（相关/零分布/选择偏差 → ≥3.0）；
Hou-Xue-Zhang 2020（452 异象，65% 5% 不显著 / t>3 后 85%）；McLean-Pontiff 2016（OOS −26%、
发表后 −58%）；Bailey 等 PBO/CSCV；Arnott-Harvey-Markowitz 2019 回测协议；
Liu-Stambaugh-Yuan 2019（A 股最小 30% 壳价值）；AlphaAgent KDD 2025（LLM alpha 的 alpha decay）。

## D15-17 H-007（Setup.score 排序）→ rejected；首个按预注册执行的 DEV 实验

- 把 `Setup.score` 挂进 `backtest` 的 signal（此前 plan 有、signal 没存）；重跑 judgement
  回测（346s）拿带 score 的产物（505/505 有 score，含 robustness + fingerprint）。
- `scripts/diag_score_ic.py`（新）：日度横截面 Spearman IC + **日内**置换检验 +
  "score 最高的一只 vs 当日其余"的按日聚类 CI。测试 4 条。
- **结果（DEV ≤2026-06-30，90 个 ≥3 笔成交日 / 280 笔）**：
  - mean IC **−0.2322**，t **−3.08**；正向置换 p = 0.9995（即观察值远在负尾）
  - top1 vs 其余：**−0.1835R**，聚类 CI [−0.3728, 0.0123]（含 0）
  - 预注册判据（IC>0 且 p<0.05 且 CI 不含 0）**未通过**
- **H-007 → rejected**。注意：IC 为负**不等于**可以「反向用 score」——
  那是事后翻转的另一个假设，要重新预注册；且 top vs rest 的 CI 含 0。
- 账本 K：12（K0=10 + H-006 + H-007）。

## D15-18 H-008（持有期 T+3）→ rejected

- 按预注册判据（H-008）：`per_trade_raw_pct_net` 高于 T+1 基线 且 日聚类 CI 下界 > 0。
- 跑法（DEV only）：`--start 2025-08-12 --end 2026-06-30 --hold-days 3`（173.3s，143 天）。
- 结果：280 笔；**净 % −0.0161%**（T+1 基线 **−0.132%**，方向改善）但
  日聚类 95% CI **[−0.6297, +0.6212]** 跨 0；逐笔净 R −0.0486（基线 −0.0491，几乎没动）；
  CI_net_r [−0.2252, 0.1323]。胜率 37.1%（T+1 43.6%）。
- **未过预注册判据 → H-008 rejected**。注：中军 23 笔 net +0.445R 但 n=23，不足为凭。
- 账本 K=13。DEV 已用尽：**没有任何「DEV 通过」的候选**剩下来进新数据 OOS。

## D15-19 H-009（open 入场）→ rejected；Round 1 全灭 → Stop & Re-scope = 停

### H-009 的实现

- **Run 前修订**：原预注册表述把 limit/open 写反了 —— baseline（judgement）本来就是
  `entry_mode="limit"`（区间挂单）。改为：**把 T+1 入场从 limit 改成 open
  （T+1 开盘价直接买）后，逐笔净 % 是否更高**。
- 实现：`run_backtest(entry_mode_override=...)`（新）+ CLI `--entry-mode` 覆盖
  plan 自带的 entry_mode（此前 plan 的 "limit" 会盖掉 run_backtest 的 entry_mode 参数）。
  测试 `tests/test_entry_mode_override.py`（2 条）。
- 跑法：DEV only，`--start 2025-08-12 --end 2026-06-30 --entry-mode open`（172.3s）。

### H-009 结果（DEV 143 日 / 284 笔，n_judged 288、未成交 1）

- 毛胜率 **48.2%**、净胜率 40.5%；逐笔 **净% −0.0632**（limit 基线 −0.132，改善）
- 逐笔净 R **−0.0346**；**净% 日聚类 95% CI [−0.4789, 0.3735] 跨 0**（ci_net_r [−0.1583, 0.0912]）
- 预注册判据（净% 高于基线 且 CI 下界>0）未过 → **H-009 rejected**。
- 账本 **K = 14**。

### Round 1 全灭 → Stop & Re-scope

H-006（TREND）· H-007（score）· H-008（T+3）· H-009（open）**全 rejected**；
没有任何候选过 DEV 筛。按协议 → 该方向停火，做四选项评审（全文见 `docs/STOP_RESCOPE.md`）：

- **A 风险 overlay**：快速核查（in-sample，仅选题用）——DEFENSE 日的次日全 A 等权
  均值 −0.0142%（中位 +0.42%、56% 为正），全样本 −0.0355% → **没有 DEFENSE 该空仓
  的证据 → 否**。
- B 换数据域 / C 换问题：需新数据 + 新预注册，暂不选。
- **D 停：选**。**「T+1 入场模板选股」方向停火**；项目定位回到研究/复盘/纪律工具。

**重启条件**（写死）：只有 **新数据**（2026-12-16 起的未来数据，或抓之前预注册的新历史）
或 **新机制**（有外部依据、不是改参数/翻 sign）。重启走同一套：idea → DEV →
`scripts/run_holdout.py` 一次性 OOS → t≥3.0 且聚类 CI 下界>0。禁止换说法重试
H-006..H-009 / 把本轮 DEV 的「改善」当正证据 / 降门槛。

## D15-20 转向「项目自持」：四块上下文 + 经验聚合（并修 scanner 标的清单 / 经验重复计数）

> D15-19 Stop & Re-scope = 停之后。**停止找 alpha**，重心转到「自持」：
> 用已有能力把此刻牌面说清楚 —— 不预测、不给买卖。

### 1）新增 `kagent/live/self_context.py`

五块（全部在项目里已有；本模块只聚合）：
- `sentiment` ← snapshot.sentiment（analysis/sentiment_cycle + sentiment_wiring）+ breadth + structure；
- `probability` ← live.iv_evidence.evidence_for_codes（scanner_core 规则汇总）；
  `p_bull = 0.5 + 0.5*tanh(rule_score)`，**calibrated:false**（H-004/H-005 未过）；
- `strength` ← service.stock(code)["intraday"] 的 p/avg/v → 现价 vs 均价、涨跌、
  above_avg_ratio、range_pos → 强/弱/中性（口径写死）；
- `game` ← ivchannel.infer（多日规则迁移 + 位置 → 意图/博弈点/falsify）；
- `experience` ← memory_mirror.accuracy / verdict_ledger.stats / judgement_flips /
  review_settlement / stock_memory.for_code。

入口 `build_market_context` / `build_stock_context`；新路由
`kagent/live/api_context.py` → `GET /api/v2/context/brief(?code=)`；app 注册。

### 2）修 `ivchannel.scan._universe()` → 全天「标的清单为空」

`market_snapshot()` 的全量行键是 **`_rows`**（5578），而 `_universe()` 只找
`stocks`/`items` → 返回 [] → 今天每个区间 `no_data`。加 `_rows` 为第三候选。
`tests/test_scan_universe.py` 3 条。**这卡住了「日内分时定强弱」和
「scanner_core 规则定概率」两条链。**

### 3）修 `memory_mirror.accuracy()`：按行重复计数 + 只读 400 行

- 同一张卡盘中 trail 多次 → 765 行算成 195 confirmed / 13 falsified；
  按 `card_id` 取最新 → 21 / 5（55 张卡，confirmed_rate 0.808）。
- `_read_all()` 默认 MAX_READ=400 → 只剩 ~25 张卡；accuracy 改为读全量。
- 影响：`mirror_prompt_text` 的「历史镜」准确率此前虚高。测试 +2。

### 4）验证

- 测试：test_self_context（8 条）+ test_scan_universe（3）+ verify_memory +2。
- 实测 `build_stock_context("300666")`：sentiment overheat/过热、structure 撤退；
  strength 强（+4.52%，above_avg 0.936，range_pos 0.914）；game 中位缩量整理 neutral；
  probability 当日 no_data；experience 去重后 21/5（55 卡）。
- 文档 `docs/SELF_CONTEXT.md`。
- **未做**：还没把自持上下文接进 LLM prompt / 前端面板；概率仍未校准。
- **scanner 还差一步（14:30 实测）**：修 `_universe` 后手动跑 A2 →
  requested 5578 / ok 2718 / failed 185 / partial（120s budget）→ **no_baseline**。
  根因：`data/intraday` 为空 → 20 日同时点基线建不出来；
  `var/iv_snapshot` 有 12-09、12-11..14（12-14 的 source_hdays 到 12-11）→ 无 12-15。
  下一步：回补 20 日历史分时（`ivchannel.backfill`，~11 万请求 ≈ 2h@15QPS），
  或允许用最近 ≤hday 的快照（标 stale）。**没修，不假装。**

## D15-21 「接入自持」：自持上下文进 LLM 事实表 + 分析页

### 1）LLM 分析
- `self_context.to_fact_lines(ctx)`：五块 → 几行中文（情绪 / 规则概率（未校准）/
  分时强弱 / 多日博弈 / 经验），首行注明「不是新信号 · 不构成买卖建议」。
- `StockAnalyst._build_facts` 末尾 append 到 `FactSheet.lines` → 每次个股 LLM
  分析的 `facts.text` / `facts_text` 都带；**失败 try/except 静默不影响分析**。
- 数字白名单自动覆盖（`build_allowed_numbers(sheet.lines)`）。
- 实测 300666：facts.text 98 行含【自持上下文】段；情绪过热 75 / 结构撤退 /
  分时强 +4.82% / 多日中位整理 neutral / 经验 20 确认 5 证伪。

### 2）前端
- `frontend/src/components/SelfContextPanel.tsx`（复用 iv-infer 样式）
  + `api.selfContext(code)`（api.ts: SelfContextBrief 接口 + 方法）
  + `AnalysisPane` 在「多日推演」下新增「自持上下文」section。
- tsc -b --noEmit 通过；浏览器实测 300666 面板渲染五块（probability no_data 如实显示）。
- `frontend/dist` 不入库（vite dev 5173 直接读 src）。

### 3）验证
- tests: `test_self_context` 12 条（+4：to_fact_lines 渲染/不可用不崩、
  _build_facts 追加、自持失败不影响分析）。
- 全量 2196 passed；gate 通过。
- 重启后端（PID 17540）加载新代码；`/api/v2/context/brief?code=300666` 200。
- 已知缺口未变：probability 未校准；scanner 仍卡 `no_baseline`（见 D15-20）。

## D15-22 第三方实测（MCP）+ 修回补「假完成」；评估文档

### 1）重启与依赖
- `stop.ps1` → `start.ps1 -NoBrowser` 试跑：失败于 `ModuleNotFoundError: opentdx_protocol`
  （opentdx 的 editable finder 是旧包清单，只映射 opentdx）。
  修：`pip install -e ../opentdx --no-deps`（仓库 pyproject 已 include opentdx_protocol*）。
  重装后 start.ps1 正常起：后端 8000 / 前端 5173。

### 2）修 `BackfillWorker` 假完成
- 现象（16:34 启动自检）：`backfill running=false finished_at 只差 1 秒`、
  `done_hdays=20 天`、`done_symbols=0 total_symbols=0`；`data/intraday` 仍 0 文件。
- 根因：`_symbols()` 只从 `data/intraday` 已有文件 ∪ `dim_symbol.parquet` 取清单；
  两者都空 → [] → `_backfill_one` 的 `missing==[]` → 把每天标 done。
- 修：`_symbols()` 第 3 个来源读 `data/cache/live/market_snapshot.json` 的 `_rows`
  （5581 个 code）；`_run` 在 symbols 为空时记 `last_error` 并 return（不写 done）。
- 修后实测：coverage 0/20 → `backfilling`，total_symbols 5581，done_symbols 在涨
  （20s 166 → 约 6–8 只/秒；20 天预计 3–5 小时，后台线程）。
- 测试：`tests/test_backfill_symbols.py` 2 条（`_symbols` 回退 + 空清单不标 done）。

### 3）第三方视角实测与评估
- 文档：`docs/CAPABILITY_ASSESSMENT_20261215.md`。
- MCP `stock_*`：status/review/plan/risk/verify/quote/kline/tick/evidence/journal/badge
  均按设计工作；`stock_risk` 真的拦截（观察池空 → R1/R2）；`stock_evidence` 能抓错。
- `mcp__local__*`：行情/资金/竞价/逐笔/板块 OK；**hist_concept_* as_of 2026-09-14
  （旧快照，snapshot_ready=false）→ 今天不可用（未修）**。
- 自持：context brief 缺 probability（scanner 0/20 → no_data）；7/302 条今日
  stock_analysis 的 facts_text 含自持上下文（接入生效）。
- 结论：能辅助「复盘 / 纪律 / 风控 / 证据审计 / 上下文」；**不能**选股择时
  （回测净 R −0.1024、K=14 全灭）；没有规则概率直到回补完成。

### 补充（D15-22）
- `.gitignore` 加 `data/intraday/`（回补产出的分时是本地生成数据，5MB+/日）。
- `tests/test_ivchannel.py::test_B2_no_backfill_during_trading_hours` 非交易时段
  会真的 `start_if_needed` → 起真实回补线程写真实 `data/intraday`
  （16:42 留下一个 6 只的 2026-11-18 残片）→ 已 monkeypatch `intraday_dir` 到
  tmp_path + `_symbols=[]`（走新护栏立即退出）。

## D15-23 同花顺/通达信对账：行情与宽度准确，复盘结构自洽；情绪标签口径存疑

- 方法：读同花顺远航版窗口截图（自选 27 行 + 底栏指数 + 300666 分时）+ 通达信
  F3 上证指数页「涨跌家数」；对 Kagent `market_snapshot.json`（16:55:25）与
  `stock_review` 输出。文档 `docs/THS_CROSSCHECK_20261215.md`。
- 同花顺是自绘控件：UIA 读不到数字，CUA window 级 click/mouse/key 都送不进；
  只能截图读数 → 没拿到同花顺「涨停分析」官方涨停数，宽度用通达信当第二参考。
- **对得上**：上证 3627.56 −0.14% / 深证 10771.87 +0.21% / 创业板 2329.16 +0.28%
  逐位一致；总成交 13606亿（TDX）↔ Kagent 13605.1亿（沪深 13513.9+北交 91.04）；
  同花顺自选 25 只 A 股的价/涨幅/量/换手/成交额 25/25 一致；
  300666 分时「最新 244.11 均价 238.65」一致；上涨 2146/下跌 3261 ↔ TDX 2146/3261。
- **差 1 可解释**：上涨 2146 vs 快照 2145（688702 原始 +0.0045% 被四舍五入成 0）；
  涨停 TDX 41 vs Kagent 42（000010 *ST美丽 10% 涨停，TDX 的 A股涨停另计）。
- **对不上 / 要小心**：
  1) 主力净额：25/25 与同花顺不同（1 只反号 002579 +113.77万 vs −754.42万）→
     大单口径不同，不能混用；Kagent 未写明口径。
  2) 情绪「过热 75」：`_check_overheat` 里 `fail_rate>40` 直接判 overheat，
     与「结构撤退/下跌 3261/跌停 42」语义冲突 → 标签口径存疑。
  3) 置信度 85% = 原始 margin 1.0 − 0.15（缺 sector_concentration 输入），
     不是概率；输出只说「数据质量 ok」，未披露这 15 分。
  4) 「大小盘差」同名两义：MCP 0.89（中位总市值切分，可由 Kagent rows 复算
     large +0.128 / small −0.761）vs Kagent size_bias 0.99（上证50/中证1000 指数口径）。
- 复盘「撤退」：按其写死阈值（fail 41.7%>20% 且 跌停 42≥10）命中 reversal，
  通达信宽度也支持 → 状态分类可信，不是预测。
- 副作用说明：TDX 用 F3 翻到上证指数页（原版面-evf），窗口已最小化还原；
  同花顺窗口保持最大化（原样）。

## D15-24 反馈回路体检：为什么没真正调过 + 自我提升方案

`docs/SELF_IMPROVEMENT.md`；只读体检 `python -m scripts.feedback_health`。
结论：**不是算法不行，是入口断了 5 处**；调权被 18/20 的样本闸门**正当**挡住。

### 根因（实测）
1. **调权闸门**：review_weights.analyze() samples=18 < MIN_SAMPLES=20 → can_apply=false
   （18 里还含 4 条测试夹具 → 真实 14）。falsified 只有 cause=wrong_judgement 才计，
   26 条里 cause 空 25 → 7 条 falsified 仅 1 条有资格。
2. **theme 恒 0（bug）**：verdict_ledger.seal 读 card["theme"]（真卡是中文标签/无），
   主题序号在 seq → 20 条真实 seal theme 全 0 → _failing_factor 平摊 4 因子 →
   per_factor 全 17/1 → suggested==current → 就算过闸也是 no-op。
3. **复盘结算只 1/11 天**：archive 快照大面积坏（12-03/09/11 全 0；12-10 amount 0；
   12-04 184.9；12-13/14/15 三天完全相同 1140/1.0/20）→ _actual_for 质量闸拒绝 9 天；
   且 _next_calendar_day 用日历次日（12-04→12-05 周六、12-11→12-12 周六）。
4. **校准 n=5**：5 条全是 (0.4,true)，对不上任何 seal 的 confidence（0.3–0.9）；
   saved_at 12-14 22:04 晚于最后 seal(09:15) → 写侧 D12-14 才接，之前不补、之后无新 seal。
5. **flips 0**：verify_state 当日 3 SUSPENDED/2 CONFIRMED，没发生过 CONFIRMED→FALSIFIED。
6. **漏判无账**：只看「说过的话」；avoid/watch 无 T+1 结果。

### 这轮修了
- verdict_ledger.seal: theme 从 seq 取（_theme_id，兼容数字 theme）。
- memory_mirror.seq_by_card + review_weights 读侧回填 theme=0 → 20/20 可查，
  per_factor 有区分（persist 10/1 · concentration 11/0 · streak 4/0 · dominance 9/1）。
- review_settlement._next_trading_day + review_source.settle_all + backfill 改用它
  → 12-04→12-07 可结算（待跑 1 天）。
- scripts/feedback_health.py（只读体检）；回归测试 +3 → 2201。
- 未动：samples 18/20 仍不调权（正确）；archive 坏宽度未重建（9 天仍无 actual；
  已验证 data/history/kline 可重建：12-08 .938 / 12-10 .837 vs archive .919/.462）。

### 方案（详见 docs/SELF_IMPROVEMENT.md）
0 测量做对（invalid 标签、seal 记 data_quality）→ 1 结算每天发生（重建 archive actual）
→ 2 归因有料（theme/cause）→ 3 校准 n≥30 + 调权（20 valid 才动，人工确认、有界、
留痕、可回滚）→ 4 漏判账（T+1 混淆矩阵）→ 5 新数据 OOS。红线：不绕闸门、不自动改权重、
append-only、changed≠wrong_judgement、不在 325 日上反复调参。

## D15-25 开始修：archive 首份快照 bug、history 重建 actual、重算结算、invalid 清洗、校准重建

- **archive bug**：`archive.save` 原来同日只写一次 → 每日首份（08:53/10:41/11:26 盘前盘中）快照
  永久当「收盘档案」→ review_settlement 的「次日实际」全是盘中值。改：盘中不覆盖、
  收盘后(≥15:00)覆盖为终值（`first_saved_at`/`revision`/`is_eod_snapshot`）。
  重启后 12-15 档案被 16:55 收盘快照覆盖（saved_at 19:34:49 rev2），breadth 正确。
- **actuals_rebuild.py**：从 data/history/kline 重算 11 天收盘宽度（up_ratio/amount/limit_up/
  limit_down/median/mean；涨停=板别涨停价、pre_close round(2)、不看 ST 名字）。
  验证：12-02 对上盘后快照（.682/.6815、18331/18348.7）；今天涨停规则复现 42/42。
- **review_source**：`_actual_for` 拒绝非 eod 快照；settle_all 优先 rebuilt actual；
  expected 数字也用 rebuilt（structure 仅用 judgement_history eod 唯一值）。
  `scripts/rebuild_review_actuals.py --resettle` → 9 天 append 重算；重启后补 12-14→12-15
  → **10/11 结算**（剩 12-15→12-16）。
- **invalid 清洗**：verdict_ledger.mark_invalid/invalid_ids（verdict_invalid.jsonl，append-only）；
  scripts/feedback_cleanup.py 标 14/26（6 测试夹具 + 8 坏数据 claim）→ 有效 12
  （8 confirmed / 4 falsified，hit .6667）。review_weights 排除 invalid → samples 9/20。
- **校准重建**：scripts/rebuild_calibration.py → 清 5 条 (0.4,true) 冒烟（备份
  data/calibration.pre_d1525.json），用 12 条有效 seal 重建：n=12，ECE .3934（<30 未校准）。
- 测试 2208（+7：archive eod 覆盖、invalid×2、_actual_for eod、actuals_rebuild×3）。

## D15-26 UI 重做（按用户 6 条）：复盘报告 / 时段报告 / 大盘分时缩略图 / 当前时段判断

用户 6 条反馈 → 全部落在主区与两侧栏：

1. **复盘阶段 = 复盘报告**（`ReviewReport.tsx`）：盘后不再摆判断卡 deck + 对比图；
   今日快照（结构/涨停跌停/上涨占比/成交/炸板率/平均置信）+ **今日复盘结论（原判断卡
   并入报告，逐条可点证据）** + **历史复盘结算**（`/api/v2/review` settlement_stats +
   最近结算 dims）+ 较上一有效复盘的变化 + 明日计划/验证要点。
2. **各时段有差异**（`PhaseReport.tsx`）：按 `action.windows` 的 goal / look / do / avoid
   给出该时段「做什么 / 不做什么 / 关键读数·对照目标」；**关注标的卡** = 持仓 + 计划
   加分时缩略图（`useStock` 的 intraday）+ 关键点位（买点/止损/目标/盈亏比 或 成本/止损/MA20）。
3. **做 T 全天**：`_timeline` 的 14:00 节点 `做 T 窗口` → **尾盘**（focus 明确「做 T 全天
   盘中 09:30–15:00 可做；14:00 后收尾」）；`action.windows.intraday` time 09:30–15:00
   （含做 T）+ do 加一条；tail goal 改为「尾盘收尾」；`session_phase` T_WINDOW 说明、
   TopBar/StatusBar/orchestrator 的 T_WINDOW 显示名都改「尾盘」。
4. **删掉「判断卡上方的对比图」**：`PhaseWorkspace` 不再渲染 CompareBoard/CompareChart
   （板块/指数归一化对比图）与 JudgeStrip。
5. **大盘指数分时缩略图**：新端点 `GET /api/v2/index-tick`（6 指数 × 240 点，30s 缓存；
   `stock_tick_chart` 的 market 必须是 `MARKET` 枚举，字符串会空）。PhaseReport
   「大盘分时」6 个 `IndexMini`（`Sparkline` 组件，昨收虚线基准 + 均价虚线）。
6. **判断分层**：右栏 `JudgeRail` = **整天整体判断**（主题标签/动作词/置信+变动/标题/
   claim 摘要/下一验证；**悬停悬浮卡**显示完整 claim/why/metrics/证伪/下一验证）；
   主图下方新 `PhaseJudgement` = **当前时段具体判断**（持仓持有/减半/止损看空 + 建仓建议
   + 本时段约束，点一行跳个股分时）。

改动文件：`frontend/src/board/{Sparkline,PhaseReport,ReviewReport,PhaseJudgement}.tsx`（新）、
`PhaseWorkspace.tsx`、`JudgeRail.tsx`、`StageArea.tsx`、`BoardApp.tsx`、`TopBar.tsx`、
`frontend/src/components/{StatusBar,WatchPool}.tsx`、`frontend/src/{types,api}.ts`、
`frontend/src/board-v4.css`；后端 `kagent/live/{api,action,service}.py`、`agents/orchestrator.py`。
验证：tsc 通过、npm test 26/26、vite build 通过、契约 gen_types --check 通过、后端 action/live/trading 测试 93 passed。
备注：盘后重启后端后快照重建，concept 线 `board_members` 盘后报价为 0（数据源现象，与本轮 UI 无关）。

## D15-27 前端视觉 v5（P0–P2「都做了先看效果」）

方向：**冷静的量化终端**——降噪、提层级、统一节奏；只动视觉/展示层，不改数据语义。

- **P0 令牌 / 字阶**：新增 `frontend/src/theme-v5.css`（最后加载，只覆盖视觉；`theme.ts` 图表色同步）。
  表面 `#0b0f14 / #11161d / #161d26 / #1c2531`，文字 `#e6edf3 / #a7b4c4 / #8090a4`，
  涨 `#f0646f` 跌 `#2cbf91` 挂起 `#d9a441` 采信 `#35c9aa` 证伪 `#f87171` 修正 `#b18cff`；
  `--faint` 对 panel 的对比度 3.44 → 5.57:1。三份 CSS 的 `font-size` 22 种 → 7 档
  （11 / 12.5 / 13 / 14 / 16 / 20 / 28），CSS 内联 fontSize 41 处同步；静态 hex 115 → 83，近义色并入 token。
  运行时 1920 下 <11px 文本 372/776 → 0/767。
- **P1 壳层 / 主区**：topline 26→40px；`StanceBar` + `PositionStrip` 合并成 40px `.decisionbar`
  （建议 20px 大字 + 仓位纪律 + 持仓）；时间轴保留 32px。四条带 116px → 三条 112px。
  顶栏去重（「下一验证」只在时间轴、「挂起」只在判断栏），emoji 图标 → 统一线性 SVG（`Icons.tsx`），
  顶栏可点项改 `<button>`（可聚焦）。焦点栏长提示 → 「时段 / 复盘报告」；`AutoHint` 不再说已不存在的「默认板块对比」。
  复盘报告：区块标题 16 / 数字瓷砖 16，`今日复盘结论` 默认只展开第一条、点条目展开/收起 +
  「查看证据链 →」；「两市成交」瓦片取消 nowrap 溢出；证据表列宽与换行修复；搜索弹层 720px 单列。
- **P2 细节**：`:focus-visible` 2px 蓝环、140ms hover 过渡、`prefers-reduced-motion`、6px 滚动条、
  `color-scheme: dark`、空态/弹窗/抽屉/表格统一；`Icons.tsx` / `scripts/ui-review.mjs` 新增。
- **验收**：`tsc -b --noEmit` ✓、`npm test` 26/26 ✓、`npm run build` ✓；`scripts/ui-review.mjs`
  在 1920/1440/1366 下 barOverflow=0、docOverflowX=0、small<11=0；复测判断条目展开/收起、
  搜索（输入「中际」2 条）、告警历史、证据抽屉、个股模式通过。
- 对照图（未跟踪）：`var/ui-review/compare-1920-top.png`、`compare-1440-top.png`、`after-*.png`。

## D15-28 前端视觉 v6（Night Ledger）+ 设计技能接入

- **技能**：项目级安装 `.dsh/skills/design-taste-frontend`（tasteskill 2.5.1，来源 commit `952435f`）与
  `.dsh/skills/impeccable`（Impeccable 4.13.16，`npx impeccable install --providers=dsh --scope=project --yes`）。
  DSH 的 skill-filesystem 已能直接发现两者；Impeccable `hooks on` 已写入项目 config（DSH 无落盘 hook 清单，按引擎提示走手动 detector）。
  用户确认产品为「个人 A 股复盘与验证工作台」并允许重构主界面与视觉语言；写入 `PRODUCT.md`、`DESIGN.md`、
  `.impeccable/design.json` 与 surface brief。遥测按用户选择开启；视觉方向 `concept-seed --scope direction --mode operate`。
- **方向 Night Ledger / 夜航复盘账簿**：从「一墙等权终端卡片」改为一张连续的收盘研究手账。墨蓝底 `#071118`、
  纸面 `#0d1a22` / `#12222b`、骨白 `#edf3ef`、铜色 `#dfae5c`、A 股涨红跌绿 `#f26d78` / `#36c7a0`。
  `Noto Serif SC` 记日期/小节标题，`Noto Sans SC` 记界面，`Bahnschrift` 记数字；去掉卡片左缘彩条、渐变标题、发光与嵌套卡片。
- **布局**：四栏收成三栏——观察池 / 主舞台 / 洞察栏；整体判断与团队讨论共用右栏标签切换。1366 下
  244 / 802 / 320（1440 下 252 / 856 / 332，1800+ 288 / 1fr / 372），主报告宽度从 596px 回到 800px 左右。
  壳层 48 + 44 + 36 = 128px；≤1180 纵向堆叠，≤760 两列 KPI；页面级横向溢出始终为 0。
- **信息层级**：复盘报告改成一张连续纸面（日期 → 结构 → 六个指标横带 → 判断账本 → 结算账本）；
  `今日复盘结论` 行用状态胶囊 + 动作 + 置信 + 标题 + 下一验证六列对齐，首条展开，其余可逐条收起；
  历史结算默认三条，可展开到六条；判断账本 Tab 化后，键盘 ←/→ 与 Home/End 可切标签，右栏判断项支持键盘聚焦与悬浮详情；
  观察池行改真 `<button>`，移除无动作的叠加图标与死控件，`PositionStrip` 持仓卡改按钮。
- **字体与细节**：主看板可见文字 <12px 的叶子节点 421 → 0（`ui-review` 仍报 small<11=0）；12px 302 个、
  14px 90 个；证据抽屉 940px 并增加表格内边距；新增内联 SVG favicon，控制台 404 清零。
- **Impeccable detector**：清理旧样式 25 条警告（22 条 side-tab + 3 条 gradient-text）到 0，新增/改动文件单独扫 0 条；
  `impeccable doctor` 仅剩既有建议：`buildPath` 未记录（本轮 Operate 界面按规范走 code-led）、`DESIGN.md` 内容较长可按需 compact。
- **验收**：`tsc -b --noEmit` ✓；`npm run build` ✓（CSS 219.90 kB / JS 387.85 kB）；`npm test` 26/26 ✓；
  更新后的 `npm run smoke`（构建产物 + 真实后端）✓ — 7 节点时间轴、5 条复盘判断、5 条证据行/5 TAB、
  8 条讨论、仅风控 2 条、搜索 2 条、告警历史 3 条、11 个模型预设、0 控制台错误；
  Playwright 交互回归过关注弹窗、判断展开/收起、证据抽屉、洞察标签、整体判断悬浮、搜索、告警历史、个股模式、左栏折叠、时段报告与返回复盘；0 页面/控制台错误。
- **文件**：`frontend/src/theme-v6.css`（新增，最后由 `main.tsx` 加载）、`theme.ts`、`BoardApp.tsx`、`ReviewReport.tsx`、
  `JudgeRail.tsx`、`WatchPoolRail.tsx`、`StageArea.tsx`、`TopBar.tsx`、`PositionStrip.tsx`、`index.html`、
  相关 TSX 的 11px 内联文字→12px、旧样式去彩条/渐变、`frontend/smoke-test.mjs` 重写、`frontend/README.md`。
  截图：`var/ui-review/final2-{1440,1366,1920}.png`、`check-*.png`（`var/` 为本地忽略产物）。
- **独立 finish review：fix → ship**：首轮发现并修掉三处真实问题——390px 下 `.pjudge` 行把关键价位截断（≤760 断点
  让 `.pj-row` / `.pj-levels` / `.pj-note` 换行）、观察池龙头行情读到 0/0 时显示 +0.00% 假报价
  （`WatchPoolRail` 用同一份 bootstrap 的 `theme_lines.members` / `market.leaders` / `watchlist.L2` 按代码补全，
  补不到则显示「涨停」或「—」）、结算维度直接渲染英文 verdict（改用 `VERDICT_LABEL`）。复核 390/414/360 下
  `.pj-row` 无水平/垂直截断、无 +0.00% 假报价、无 raw verdict；独立审阅者终判 **ship**。

## D15-29 分钟复盘中间件：分钟事件 → 题材强度时序 → 可溯源时间线

用户要求按 2026-12-16 能力评估的缺口「开始补充上述中间件」。四层：

1. `kagent/live/minute_events.py`：分钟末价状态机 → `first_limit_up` /
   `limit_up_break` / `limit_up_reseal` / `first_limit_down` / `limit_down_open` /
   `limit_down_reseal` / `turn_red` / `fade_from_high`。纯函数，不读盘。
   已知边界（写进 docstring）：分钟线看不到分钟内的开合。
2. `kagent/live/minute_review.py`：读 `data/intraday/{date}.parquet` →
   逐票抽事件 → 六条热概念的 240 分钟强度序列（avg_chg / up_ratio / sealed /
   new_limit_up / break / reseal / limit_down）→ 规则叙事（带 EVT 事件 id）→
   `var/minute_review/{date}/review.json`（12-15：4428 事件，289 关键）。
3. `kagent/live/api_minute_review.py`：`/api/v2/minute-review` GET / latest /
   `{date}` / `{date}/events` / POST `{date}/build`。
4. `frontend/src/board/MinuteReview.tsx` + `minute-review.css`：复盘报告快照下方
   加「盘中时间线」段：题材 chip 可过滤、关键事件、叙事句、质量告警。

数据/口径：

- 先补了 **12-15 的全市场分钟线**：`data/intraday` 20/20、`coverage.status=ok`
  （之前 19/20、缺 12-15）；该文件 1,339,440 行 / 5581 只 / 240 分钟。
- **北交所 359 只一直没进分钟文件**：`ivchannel.datasource._market_of` 先按
  `startswith("9") → SH` 判，把 `920xxx` 判成 SH → 逐只回补静默空返回。
  改成先判 `92/8/4 → BJ`；补回 359 只后 12-15 从 5222 → 5581 只全到齐
  （12-15 的 review 也重建：4428 事件 / state 5580 / matched 5580）。
- 15:05 的 `close_pipeline` 自动起 `minute-eod` 线程：12-16 盘后 ~15:06 起开始
  回补 → 15:13:58 自动生成 12-16 的 review（events 4496 / key 264 / 六题材），
  端到端自动路径当天实测跑通。随后修涨停价的「先规整到分再乘」舍入
  （7.85×0.9=7.065→7.07 而非 7.06；12-16 曾漏 3 只跌停）；重建后 12-16 为
  4578 事件 / key 276 / quality=ok / 涨停 35/35、跌停 37/37。
- `state.json`（昨收 / 涨跌停价）由 `service._build_snapshot` 每次快照后
  `capture_snapshot_state` 落一份（as_of==今天才写，同日不重复）。12-15 的
  state 由 12-16 快照的 pre_close 回推前收 + `limit_pct` 推涨跌停价；并用
  12-15 涨停池 close/chg 校正。12-16 ST 名单与 12-15 不同 → 若分钟价超过
  按 5% 算的涨停价，按板块标准 10% 回退（修 24 只，如 ST 信通）。
- 12-15 质量：涨停封住 42/42、跌停封住 42/42；炸板 30/24、触板 72/66，
  差 6 是分钟末价看不见分钟内回封 → `quality=warn` 如实保留，不假装 0。
- 题材成员用 `hot_concepts` + 概念成分（2000 档）。500 档会漏快克智能
  （芯片 949 只成分）→ 已改 2000 档。排序用 `peak_sealed`（最高同时封板数）。
- 叙事不调 LLM：按「高板 + 最早首封 + 它们的开合 + 昨日身位票的跌停」选，
  每条含 `event_ids`（前端 title 可看）。全量事件仍在 `events`。

验收（12-15）：

- 浙江荣泰 09:42 首封二板；华昌达 09:43 首封 → 10:01 炸 → 10:07 回封；
  兆威机电 09:44 首封；新筑 09:44 → 09:47 炸 → 09:49 回封；巨轮 09:45 →
  10:15 炸 → 10:20 回封；华新精科 10:47 五板 → 多次开合 → 14:39 回封；
  快克智能 11:22、中恒电气 11:19 二板；贝岭 10:09、中旗 10:13、大港 10:27、
  电科芯片 09:31。与用户给的样例一致（普遍早 1 分钟，原文字为分钟结束读数）。
- 六题材峰值封板：机器人概念 18 / 新能源车 16 / 人形机器人 10 / 锂电 10 /
  芯片 10 / 汽车电子 8（详见 `docs/MINUTE_REVIEW.md`）。
- 新测试 `tests/test_minute_events.py`（7 条）· `tests/test_minute_review.py`（4 条），
  `test_ivchannel.py` 补一条 920xxx→BJ 回归。最终全量 pytest：**2228 passed,
  2 deselected**（407.96s）；前端 tsc + build 通过、npm test 26/26。

自动化：`close_pipeline`（15:05）会起 `minute-eod` 后台线程 → `backfill_date(today)`
→ `minute_review.build_day(today)`；失败只记 fault，不阻塞调度器。手工入口
`python -m scripts.minute_review --date ... [--backfill|--force]`。
新环境变量 `KAGENT_MINUTE_DIR`（默认 `var/minute_review`）；测试 conftest 已隔离。
详见 `docs/MINUTE_REVIEW.md`。

## D15-30 可买标的漏斗接线修复（2026-12-16 傍晚）

用户「开始修接线 / 继续修接线」。只改接线，**不动任何策略阈值**
（`selection` / `entry_setups` 的数值一个没改）。依据是只读评估
当天的可买标的漏斗评估（过程报告已清理）；那一次的教训是：
**不是没标的，是 194 个全市场模板命中被截断/互相打架的预筛吞成 2 个。**

### 1）改了五处

1. **`chg_5d/chg_20d` 真进快照**（此前 live 恒 None → `MAX_GAIN_5D=20%` 永不触发、
   position 分恒 0.5）：
   - `history_data.batch_change()`：opentdx 批量报价的 `CHANGE_5D_PCT / CHANGE_20D_PCT`，
     80 只/块；实测全市场 5,581 只 1.54s、返回 5,222（缺的 359 只全是北交，本来就被排除）。
   - `service._build_snapshot` 写入 `rows`；`_CANDIDATE_FIELDS` 增加两列；
     **`SNAPSHOT_SCHEMA 3→4`**（旧磁盘快照会丢弃重建）。
   - 今天实测 `300620 chg_5d=4.59 / chg_20d=13.99`；selection 通过数 309→300（规则生效）。
2. **拆开粗筛**：`_alternatives_for` 的 rows 直接取「热门前二全量成员 ∩ 快照候选池」，
   不再先过 `selection.evaluate_member`；selection 与 `entry_setups` **各自独立**评估
   同一批 rows。新增 `entry_setups.cheap_setup_candidate()`：中军/回踩各自的非日 K
   条件（共用同一批阈值），`_setups_for` 删除 `chg<0` 预筛。**回踩首次在 live 可达**。
3. **去截断 / 扩覆盖**：`MAX_CANDIDATES=0`（不再 `rows[:60]`）；`SETUP_KLINE_MAX=0`
   （不再按成交额取前 24）；`SETUP_OUTPUT_MAX=0`（不再 `rank(limit=5)`）；
   `HOT_CONCEPT_MEMBERS=2000`（500 档把 芯片 949/机器人概念 1245 截半）；
   所有截断字段显式（`truncated_n` / `output_truncated_n` / `coarse_n`）。
4. **剧本/观察态与 monitor**：
   - `attach_strategy` 给每只 plan 写 `playbook_action`（monitor 的 entry_gate ⑦ 读它，
     此前全仓库无人写入 → 永远是 None → 该闸门空转）。
   - `build_playbook` 给 `alternatives["watch_only"]`：`not can_open` 或 `max_total<=0`
     或 `action in (HOLD_ONLY, NO_TRADE)`。`PlaybookCard` 与新 `SetupCandidates`
     据此把标题改成「同主线观察候选（当前剧本不允许开仓）」。
   - `_setup_plans_from_payload()` 把 `setups.items` 转成 plan 形状（entry_zone=±1%、
     stop/target/actionability/playbook_action）；`_stage_action_prewarm` 仅在
     `can_open_new && max_total>0` 时把 **top `SETUP_MONITOR_MAX=10`** 追加进
     `ctx.plans` → 进入 `entry_gate` 的 7 闸 + EntryTracker 连续站稳；
     HOLD_ONLY 当天只观察，不逐只拉 `svc.stock`。
   - 日 K 进程内缓存 `_daily_kline((today,id(client),code))`：首次 317 只粗筛候选
     只取一次；第二轮 `/action` 0.24s（首轮含快照重建 + 317 次日 K ≈23s，之后当日命中）。
5. **前端（当前 UI 不是旧 PlaybookCard）**：新增 `frontend/src/board/SetupCandidates.tsx`，
   在 `PhaseReport`（所有时段）与 `PhaseExtras.PlansPanel`（盘后明日计划）展示：
   入场模板命中（by_kind / coarse / scanned / passed / 全部可展开）、同主线候选；
   HOLD_ONLY 或预算 0 时标「仅观察」。`PhaseReport` 的 TargetCard 徽章、`PhaseJudgement`
   的「建仓建议」文案同步改为「观察位 / 建仓观察 / 计划观察」。
   `PlaybookCard.tsx`（当前未被引用）也一并改了，避免将来启用时又是旧语义。

### 2）重启后端后的实测（2026-12-16 收盘后，/api/v2/action）

- `alternatives`: hot_members_n=1733、scanned_n=1733、passed_n=300、rejected_n=1433、
  items=5（天华新能/歌尔股份/赛摩智能/劲拓股份/龙迅股份，与此前 5 只不同）；
- `setups`: coarse_n=317、scanned_n=317、**passed_n=78、items=78**
  （**中军 12 + 回踩 66**，原 2 只）、truncated_n=0、output_truncated_n=0、
  kline_failed_n=0；top：宇树科技-W 95.0、光库科技 89.8、鸿富诚 86.7、拓斯达 81.3、
  阿尔特 80.0、精研科技 76.5…（回踩 top：铖昌科技 58.7、金帝股份 56.5、海能达 56.0…）。
- `playbook`: `HOLD_ONLY`、`max_total=0`、`alternatives.watch_only=true`；
  `plans[*].playbook_action='HOLD_ONLY'`（3 只）。
- `/api/v2/alerts/live`：3 条 `PLAN_BLOCKED`（原因含 HOLD_ONLY），**无 PLAN_ENTRY**——
  playbook_action 的 ⑦ 闸门第一次真的拦住；5 条告警为 BREADTH_COLLAPSE + HOLDING_NEAR_STOP + 3×PLAN_BLOCKED。
- `pulse` 首轮 48s（含首轮快照重建 + 317 次日K）；`/action` 首次（需重建快照）
  **23.1s / 20.3s**（两次重启实测），快照已在 90s TTL 内时首次 **10.3s**
  （主要 = 317 次日K 冷取），第二轮 **0.02-0.24s**（K 缓存 + action 缓存）。
  `faults.total=0`。
- 前端：tsc 通过、`npm run build` 通过、`npm test` 26/26。

### 3）测试

- 新增 `tests/test_buyable_funnel_wiring.py`（12 条）：selection 全量扫描/超过 60、
  chg_5d 追高过滤、chg 字段与批量报价解析、cheap 预筛、回踩可达、30 只精算不被 24/5 截断、
  watch_only、`_setup_plans_from_payload`、prewarm 只在可开仓时追加 setup、
  `playbook_action=HOLD_ONLY` 使 entry_gate BLOCKED。
   - 全量：**2240 passed, 2 deselected**（411.79s，后台 `pytest -q`）。
     期间唯一一次 `test_strategy` 旧 12-02 快照失败是因为它读到的磁盘快照仍是 schema 3；
     重启后端重建 schema=4 快照后该用例随全量通过（旧快照被 `_read_disk` 丢弃是预期行为）。
   - 前端：`tsc -b --noEmit` 通过、`npm run build` 通过、`npm test` 26/26。
   - 全量之后又做了两处纯展示微调（中军 `target` round 到 2 位、setup 行在 watch_only 时
     标签显示「观察」），相关 94 条（entry_setups / plan_source / candidate_pool_fields /
     iv_evidence / 新接线用例）复跑通过；再用 Playwright 实测盘后页面渲染：
     `.candblock` 1 个、78 只可展开、标题「仅观察（当前不允许开仓）」、无 console/page error。

### 4）没做的 / 仍欠

- **没有扩到全市场 5030 只的模板粗筛**：目前是「热门前二全量成员」1733 只 → 317 只粗筛
  → 78 命中；`plan_source` 的四路候选（涨幅前N ∪ 成交额前N ∪ 热门板块 ∪ 全市场回撤）
  仍只在回测侧。P1（`funnel.py` 纯函数 + 四路 union）未做。
- `SETUP_MONITOR_MAX=10`：只有 top10 setup 命中进 monitor 的 7 闸确认；其余 68 只仍在
  前端「观察」列表里，没接盘中连续确认。若要让全部 78 只进 monitor，需先解决
  30s 脉冲里 78 次 `svc.stock` 的开销（或换成快照行情 + 降级标注）。
- 纸面：`_paper_inputs` **原本就已把 alternatives.items 加进 plans**（本轮勘误了评估里
  「纸面不买替代」的误判）；本轮没有把 setups 加进纸面，也没有改 paper。
- 策略阈值未动；「命中模板」仍不是买入信号；回测负期望 / H 系列 rejected 的结论不变。
- 测试用的这一轮本地 `data/history/kline` 12-15 末根仍是 v=0 占位（`actuals_rebuild` 会跳过它）；
  live 模板现在用 `opentdx` 当日 K 线，不受该占位影响。是否该修回测数据另议。

## D15-31 「录错的持仓删除不了」：v6 把入口删丢了，补回持仓管理弹层

**现象（2026-12-16 盘后）**：`/api/v2/holdings` 有 1 笔本地手工持仓（301666 大普微-UW，
100 股，成本 311.42，建仓 2026-12-10），用户说录错后删不掉。后端
`DELETE /api/v2/holdings/{code}` 与 `holdings_store.remove_holding` 都在且有测试；
v6 看板把旧 `ActionDesk` 从主界面移走后，**「录入持仓 / 删除」两个入口一起没了**
（全前端只剩 ActionDesk 里还引用 addHolding/removeHolding，而它已不被渲染）。

**修**：新增 `frontend/src/components/HoldingsManager.tsx` + `holdings-manager.css`：
- 原生 `<dialog>.showModal()` 的「持仓管理」弹层：列出已录入持仓、两步确认删除、
  重新录入（代码 / 成本 / 股数 / 可选建仓日，带前端校验）；删除后刷新 action/auction。
- 入口两处：持仓带 `管理` 按钮（有持仓时才在）；「更多」菜单的「持仓管理」（空仓也能进，
  否则删完最后一笔就再也没办法录入）。`PositionStrip` 新增 `onManage`，`MoreMenu`
  新增 `holdings` 动作。
- ⚠️ StrictMode：effect cleanup 里的 `dialog.close()` 会派发 close；若把原生 onClose
  直接接到 `setShowHoldings(false)`，弹层刚开就关。改为 `onCancel` 自己 preventDefault →
  父级卸载，原生 onClose 不再绑定。
- 删除确认按钮放左、`取消` 放原位并 autoFocus：双击同一位置第二次命中取消，不会误删。
- 文案明确：这是「本地手工持仓 / 录入持仓」的账（`data/settings/holdings.json`），
  不是「纸面账户」的模拟成交；本轮未改 paper 的任何状态。

**已做**：通过新弹层删除 301666 → `/api/v2/holdings` 与 holdings.json 均为 `[]`，
持仓带消失，toast 提示；临时录入 000001 → 再删除，验证新增与删除通路。tsc 通过、
`npm run build` 通过、`pytest tests/test_action.py` 20 passed；Playwright 在 390 / 1366
两个宽度确认弹层可见、无横向溢出、Esc 可关、无 console/page error。

## D15-32 5 分钟量能结构 v1 pilot：拆开「绝对放量 / 相对占优」，pilot 未通过

用户「立即开始」推进 D15-31 之后的量能结构落地计划（过程文档已清理）。
本轮只做 M1（规则）+ M2（pilot 评估），**不接 action / alert / allocations / 纸面**。

### v1 改了什么（`volstruct-v1-pilot`）

- `volume_regime`：`absolute_expansion`（`up.z≥0.5` 或 `up.rel≥1.0`）/
  `relative_only`（`up.z<0 且 down.z<0`，两边都缩量）/ `mixed` / `unknown`。
- `up_efficiency` / `down_efficiency`：`sum(leg |ret%|)×100 ÷ side.rel`；
  `trend_context`：由 `position.trend/phase` 派生（`low_downtrend_late` 等）。
- `low + 下跌趋势` → `low_downtrend_rebound`（先看止跌，不再叫承接）；
  `low + 强收 + ratio≥1.25 + relative_only` → `low_relative_only`（neutral）；
  只有 `absolute_expansion` 且 `up_efficiency ≥ down_efficiency` 才 `low_absorb_candidate`；
  `up_efficiency < down_efficiency` → `low_eff_weak`。
- `high_distribution` 需要下跌段绝对放量或效率弱确认，否则 `high_weak_balanced` neutral。
- `mid_push/mid_fade` 等保留 v0 规则。`tests/test_volume_structure.py` 16 passed；
  mid bug 修复保留。

### pilot 结果（`scripts/eval_volstructure.py`）

样本：本地分钟 2026-11-17 ~ 12-16；**16 个信号日**（11-24~12-15，12-16 只做次日收益），
**89,251 个股票日 / 89,242 个有前向收益**；前向收益用下一交易日分钟价
（`next_open=09:30`、`next_close=15:00`、MFE/MAE 相对 next_open），对照同日全市场等权，
按日聚类 bootstrap 2,000 次（完整过程报告已清理，关键数字见上表）。

| 组 | n | 日均超额 | 日聚类 95% CI | 胜率 |
|---|---:|---:|---|---:|
| `low_absorb_candidate` | 551 | +0.25% | [−0.39, +0.99] | 55.7% |
| `high_distribution` | 286 | −0.40% | [−1.48, +0.58] | 46.9% |
| `low_relative_only` | 634 | −0.20% | [−0.59, +0.22] | 46.5% |
| `low_downtrend_rebound` | 56,649 | +0.01% | [−0.12, +0.12] | 52.8% |
| `mid_push` | 3,126 | −0.18% | [−0.71, +0.35] | 49.0% |

**结论：没有分支通过预写判据（所有 CI 跨 0）**；`low_absorb` / `high_distribution`
只有方向线索，不能升级。附带发现：v0 旧「低位量速占优」口径在 16 日有 11,403 只，
原始日均收益 +0.51% 但**日均超额 −0.04%** → 看起来的正收益主要是市场 beta，不是 alpha。
v1 把它收窄到 551 只，并把相对占优/下跌趋势拆成 neutral，这一步在口径上是必要的。
半样本进一步泼冷水：`low_absorb_candidate` 前 8 日 +0.70%（胜率 66.5%）→ 后 8 日
+0.005%（胜率 50.8%），方向线索基本消失；`high_distribution` 两半 −0.42%/−0.19%
（方向稳但 CI 跨 0）；`mid_push` 两半 −0.26%/−0.27%（v0 positive 语义不成立）。

### 决策 / 仍欠

- 保持 `volstruct-v1-pilot` + **display-only**；不改阈值、不进仓位/告警/纸面。
- **M4a 已做**（display-only）：面板显示 `量能形态 / 趋势语境 / 效率`；点击涨跌段
  高亮对应量能柱；`SetupCandidates` 每行「量能结构」直达个股页该页签；
  面板内新增「5 分钟价格路径与涨跌段」SVG（涨跌段底纹、点击联动、VWAP 虚线参考）
  （Playwright：光库科技 24 段、点击后 band/行/量能柱高亮、无 console error）。
  尚未做：独立证伪线/验证页/候选冲突 chip。
- **验证**：全量 pytest **2256 passed, 2 deselected**（373.70s）；前端 `tsc -b --noEmit`
  + `npm run build` 通过、`npm test` 27/27；`tests/test_volume_structure.py` 16 passed；
  批量脚本抽样 12 只与生产 `build_volume_structure` 的 summary/标签零差异。
- **M3 未做**：扩分钟历史到 60+ 日、时间 OOS 预注册后再看；当前 16 天只算 pilot。
- 下一步按计划：探 `stock_tick_chart` 历史回补（`IV_HDAYS_REQUIRED`）→ 已验证可拉更早
  （`000001` 的 11-10 / 10-20 各 240 行）；全市场 60 日约 21 万增量请求 ≈ 3.9h+，需盘后分批；
  若不足就每日落盘滚动积累；然后 OOS；OOS 不过就不升级。
- **M3 预注册（2026-12-16 21:55，写于回补未完成时，之后不得回改）**：
  已把 `IV_HDAYS_REQUIRED=60` 交给后端启动回补（缺 39 日 09-14~11-16）；
  未看过的历史测试窗口 = 最早有足够基线的 2026-09-21 ~ 2026-11-20（38 个信号日；
  原写 11-21 为非交易日笔误），
  `11-24~12-15` 只作 pilot。主假设只留两个：
  **H-VS-01** `low_absorb_candidate` 次日 open→close 相对市场等权超额 > 0；
  **H-VS-02** `high_distribution` 同口径超额 < 0。
  通过判据：日聚类 bootstrap 95% CI 排除 0、n≥300 股票日且≥20 交易日、扣 0.41% 成本后
  正向 mean net>0 / 负向 mean net<0、前后半段同向且删最好/最坏一天仍同向；
  其余 key 仅 exploratory（BH-FDR）。任一主假设不过 → 保持 pilot + display-only，记负结果。
- **M3 执行状态（2026-12-16 21:55）**：回补 worker 已运行，`coverage 21/60`、缺 39 日，
  首日 `2026-09-14` 已拉 1,600+/5,581、约 10.7 QPS，**ETA 约 5.6h**。
  已启动后台 waiter（job `pwsh-76078cd7b51746db`）：
  等 `backfill.running=false 且 missing_hdays 为空` 后自动执行
  `eval_volstructure --from 2026-09-21 --to 2026-11-21 --phase test` →
  holdout 评估（过程报告已清理）。**回补完成前不跑测试窗口**；
  中途重启会丢 env 且 waiter 会因 backend 重启暂时 poll 失败（后台 job 仍会重试）。
- **2026-12-16 23:06 回补中断与修复**：回补跑到 `coverage 29/60`、`2026-09-24`
  flush 时 `tmp.replace(p)` 报 `WinError 5 拒绝访问`（目标 parquet 被杀软/索引器短暂占用），
  `_run` 没有单日兜底 → worker 退出、waiter exit 2。已改 `ivchannel/backfill.py`：
  `tmp.replace` 对 `PermissionError` 退避重试 6 次；`_run` 按日 try/except，失败日
  记下并在全部跑完后重试一轮。`tests/test_ivchannel.py + test_volume_structure.py`
  77 passed / 1 deselected。23:08 带 `IV_HDAYS_REQUIRED=60` 重启，coverage 29/60 续补；
  新 waiter job `pwsh-b2fa35e9774a45d5` 已启动（同一脚本，`var/wait_holdout.log`）。
- **2026-12-17 02:30 第二次中断**：回补已推进到 `coverage 52/60`（09-14..11-04 完成，
  11-05 拉到 3,736/5,581 时后端进程消失；`logs/backend-20261216-230842.log` 无异常，
  waiter 从 02:30:31 起持续 `WinError 10061` 到 07:09 截止，exit 3）。数据文件 54 个，
  仍缺 8 日（11-05 ~ 11-16）。**07:10 已带 `IV_HDAYS_REQUIRED=60` 重启后端续补**
  （coverage 52/60、current 11-05、running=true），新 waiter job
  `pwsh-199b987373b24a3d` 已启动；剩余 8 日预计约 1–1.2h（若不再中断）。

### M3 测试结果（2026-12-17 09:31；回补完成，61 日文件）

回补最终完成：`data/intraday` 61 日（2026-09-14 ~ 12-16），coverage 后续为 `ok`。
waiter exit 0 → 自动生成 holdout 评估（过程报告已清理）：
**38 个信号日（2026-09-21 ~ 11-20）、211,527 个股票日 / 211,504 个有前向收益**；
前向收益仍用次日分钟 `open→close`、对照同日全市场等权，日聚类 bootstrap。

- **H-VS-01 `low_absorb_candidate`（预期超额>0）：FAIL**。n=1,518 / 38 日；
  日均超额 **−0.03%**，95% CI **[−0.45, +0.38]**，胜率 46.2%，日均净收益 −0.58%；
  前半 +0.24% / 后半 −0.30%。pilot 的 +0.25% 微弱正向未复现。
- **H-VS-02 `high_distribution`（预期超额<0）：FAIL——方向相反**。n=880 / 38 日；
  日均超额 **+0.50%**，95% CI **[+0.04, +0.96]**，胜率 45.7%，日均净收益 −0.05%；
  前半 +0.60% / 后半 +0.40%。正向显著但**不允许事后翻面当反向信号**；
  若要研究「高位放量滞涨反而强」，必须另立假设、重新预注册。
- 其余 key 仅 exploratory；`low_eff_weak` +0.27% CI [−0.11,+0.64] 等也未过。
  v0 旧低位正向口径 n=19,840，日均超额 +0.07%（仍只是 beta）。
- **决策：两个主假设均不通过 → v1 保持 `volstruct-v1-pilot` + display-only，
  不进入 action / alert / allocations / 纸面，不改阈值；M5 不做。**
  下一步若继续：只能提出新假设 + 等未来数据做真正 OOS，不能拿这 38 日调参。

## D15-33 无焦点直接敲数字 → 唤起悬浮搜索窗（2026-12-17 上午）

用户「支持一下直接输入代码查询标的」。第一版做成顶栏常驻「代码直达」输入框，被否：
「回退，不是这样，当光标没有focus时，如果直接输入数字，应当唤起之前的悬浮搜索窗口」。
→ 顶栏输入框 / 常驻样式 / 后端 search 改动**全部回退**（不改接口），只做「无焦点
键入数字唤起原 StockSearch 浮层」。

- `BoardApp` 全局 keydown：target 不在 input / textarea / select / contenteditable，
  无 Ctrl/⌘/Alt，不在 IME 组合，且搜索浮层未开时，按 `0-9` → `preventDefault()`
  + `setSearchSeed(e.key)` + `setShowSearch(true)`。首字作为 StockSearch 的
  `initialQuery` 带入；输入框挂载即聚焦且光标在末尾，后续数字照常进入同一输入框
  （连打 `300308` 得到完整值）。点「搜索」按钮打开时 seed 清空，行为不变。
- `StockSearch` 新增 `initialQuery` prop：只作首值 + 光标置尾，不改搜索 / 选择逻辑。
- 顺带修 `useDismiss`：`onClose` 改存 ref，window keydown 监听不再随看板重渲染反复
  detach/attach（此后按 Esc 不会落在空档）；搜索浮层打开时 BoardApp 的 Esc 不再
  同时把个股页退回看板 —— Esc 只关浮层。
- 验证（Playwright 1600×1000）：body 无焦点 `type('300308')` → `.searchwrap` 出现、
  input=`300308`、焦点在搜索框 → 结果中际旭创 → Enter 开个股；个股页无焦点敲 `600519`
  同样唤起；搜索框 / Ctrl+K 分时分析输入框有焦点时敲数字不触发（searchwrap=0）；
  Esc 后 searchwrap=0 且 stockpage=1；0 console error；快速连打 6 位值完整。
  顶栏回退后 `scrollWidth-clientWidth=0`。
- `npm run typecheck` / `npm run build` 通过；`npm test` **27/27**。

## D15-33 修复 `action.summary` 与 `playbook` 不同步（2026-12-17 10:30）

盘中查「是否有强烈建议建仓」时，实测 `/api/v2/action` 的旧 `summary` 仍写
`stance=按计划执行、executable=3、max_new_positions=2、max_total=0.6`，
而 `playbook` 已是 `NO_TRADE`、`max_total=0`、`allocations=[]`、`new_positions=0`；
当前 v6 UI 以 playbook 为准（显示持币观望/0%），但旧 ActionDesk / 外部读 summary 会被误导。

- 改 `live/api.py::attach_strategy`：`payload["playbook"]` 生成后，把旧的
  `summary.stance / max_total / max_new_positions / executable / headline` 统一以
  playbook 为准（`executable` 用实际 `allocations` 数，不用「此刻可成交」的 plan 数，
  否则出现 1 只可执行 / 0 只新开）。
- 验证：重启后 `/api/v2/action`（10:32）summary =
  `{stance:'不开新仓', executable:0, max_new_positions:0, max_total:0.0,
  headline:'震荡 · 同步性居中：不开新仓（市场状态或门控不允许）'}`，与 playbook 一致；
  `tests/test_action.py + test_live_v2.py + test_strategy.py` 107 passed。
- 当时 UI 仍只有「持币观望 / 仓位 0% / 上限 0% / 不新开」，无「强烈建议 / 建议建仓 /
  可买」字样；setup 候选全部 `watch_only`（观察）。

## D15-34 入场模板候选雷达（L1，只读观察；2026-12-17 12:40）

需求：用户问「如果需要，可否主动发现应该建仓的标的」，随后说「开始实现」。
先做 **L1 候选雷达**，不碰 `allocations` / 纸面 / 下单，不新增「强烈建议」档位。

- 新模块 `kagent/live/candidate_radar.py`：
  - 读 `playbook.alternatives.setups.items`；每只给 `zone_state`（`in_zone` /
    `near_zone` / `above_zone` / `below_zone` / `below_stop` / `untradable`）+ `blocked` /
    `blocked_reason`；**独立于观察池/自选**（不写 `watchlist.json`）。
  - 跨脉冲比较：首轮/新交易日只建基线（不补发 31 只假新进）；之后 `new` / `entered_zone` /
    `left_zone`；`CANDIDATE_NEW`（60min）/ `CANDIDATE_ENTER_ZONE`（15min）为
    **info + need_confirm=False**，不弹关注窗、不叫可买；`why` 写明「仅观察，不可买」或
    「仍需盘中 7 闸确认」；事件环 60 条；内存状态，重启重建基线。
  - **不改** `allocations` / `paper` / 原有 monitor 的 entry_gate 链路；候选仍只在
    `can_open_new && max_total>0` 时由 `_stage_action_prewarm` 取 top N 进监控。
- 接线：
  - `api.py`：`action()` 附加 `candidate_radar` 纯快照；新 `GET /api/v2/candidate-radar`；
    `PULSE_STAGES` 在 `evaluate` 后新增 `candidate_radar` 阶段（fault_scope 记 degraded）。
  - `monitor.py`：DEDUP_WINDOWS + `_AGENT_OF_KIND` 新增两类；`AlertHistory.tsx` 加中文标签。
  - `SetupCandidates.tsx`：标题「入场模板候选 · 雷达」；`radarbar`（N 只模板候选、X 只在
    买点区、剧本禁止→全部仅观察、观察时间、首轮基线、最近事件）；每行 `买点区内/…/
    剧本禁止/新进` 标签；CSS 追加 `theme-v6.css`。
- 实测（2026-12-17 12:38，午休）：action 31 只候选（16 中军 + 15 回踩），
  **31 只全在买点区**（entry_zone 由当前价附近生成），`blocked=true`、`NO_TRADE`、
  `max_total=0`；`/api/v2/candidate-radar` 正常；UI `.radarbar` 与标签正常，无 console error；
  截图 `var/ui-radar-20261217-1238.png`。
- 测试：`tests/test_candidate_radar.py` **6 passed**；`test_pulse_stages + test_candidate_radar +
  test_action + test_live_v2 + test_strategy` **123 passed**；前端 `tsc -b --noEmit` +
  `npm run build` 通过、`npm test` **27/27**；全量 pytest（停服务后）**2262 passed, 2 deselected**
  （387.98s；首次与在线服务并跑时一次 Windows access violation 崩溃，停服务后重跑全绿）。
- 已知限制：仍是热门前二概念成员（非全市场）；未进 allocations/纸面；L2 可执行链路与
  「强烈建议」都未做；v1 量能结构 holdout 失败、模板无正 OOS 证据，不能叫强烈建议。

## D15-35 L2：剧本允许时把 top 可成交 setup 并入 plans / allocations（2026-12-17 下午）

接续 D15-34 的 L1 只读雷达。L1 只追踪候选，不用来开仓；本轮补 L2 的第一段：
**只有市场状态与判断门控都允许、且预算>0 时**，让 top 可成交模板候选进入原有策略计划池。

- `kagent/live/api.py`：
  - 新常量 `SETUP_PLAN_MAX=10`；新 `_setup_strategy_plans(plans, alternatives, *, max_total,
    max_new, single_pct, limit)`：从 `alternatives.setups.items` 取 `actionability.tradable`
    的候选，按 score 顺序（去重、最多 10 只），生成 `_setup_plans_from_payload` 同形 plan；
    `kelly/size` 暂用单票预算上限 `single_pct`（不是独立凯利）。
  - `attach_strategy`：`gate_obj` / `alternatives` 算完后，若 `regime.can_open_new` 且
    `gate.factor>0` 且 `regime.max_total*factor>0`，将 setup plans append 到 `plans`
    （**龙头 plans 在前，setup 在后**），再交给原 `build_playbook` 做 `max_new`/凯利归一化/
    板块上限，决定谁真正拿 `allocations`；`payload["plans"]` 写回（空列表时也写回）。
  - 保护：`NO_TRADE` / `gate.factor=0` / 预算 0 时**不追加**，行为与之前一致；
    过滤不可成交 setup；不改变 head 计划的优先级；不新增「强烈建议」档位。
  - 下游：`_stage_action_prewarm` 本来就 `ctx.plans=data["plans"]` + top setup，因此 setup 会走
    `entry_gate` 7 闸；`_paper_inputs` 读 `data["plans"]`，因此纸面也看得到。
- 验证：
  - 新 `tests/test_candidate_execution_l2.py` **3 passed**（过滤/去重/上限；结构市允许时
    plans 追加 2 只 setup 且 allocations 恰为它们、sum weight ≤ max_total；`can_open_new=false`
    时不追加、allocations=[]、watch_only=true）。
  - 相关测试 `candidate_execution_l2 + candidate_radar + buyable_funnel_wiring + action +
    live_v2 + strategy + pulse_stages` → **139 passed**。
  - 全量 pytest（停服务后）→ **2265 passed, 2 deselected**（308.95s）；前端此前 `npm test`
    27/27、`tsc`/`build` 通过。
  - 当前 2026-12-17 实际仍 `NO_TRADE`，live 不触发 L2；L2 由合成 regime/gate 单测验证。
- 仍缺：`setup` 无独立凯利；扫描仍热门前二；模板无正 OOS 证据；不能叫强烈建议。
- 附：L1 午盘实测（13:03–13:06）已产生 8 条 `CANDIDATE_NEW` info 告警，含 `why=仅观察，不可买`，
  证明主动发现链路在 live 工作；`config` 目前 13:06 候选 29 只全 in_zone/blocked。

### D15-35 补：候选雷达显示真实 allocation（2026-12-17 13:20）

- `candidate_radar._decorate_allocations(payload, items)`：从 `playbook.allocations` 标
  `allocated` / `allocation_weight`；`summary.n_allocated` / `allocated_weight`；UI 行加
  「已分配 X%」标签、radarbar 显示「已分配 N 只 / 总权重 X%」。今日 `NO_TRADE` 时仍全部
  `allocated=false`，不会把候选误显示为已分配。
- 测试：`tests/test_candidate_radar.py` **7 passed**；`candidate_radar + candidate_execution_l2`
  **10 passed**；`tsc -b --noEmit` + `npm run build` 通过；Playwright 实测 36 只候选、
  `.radarbar` 显示「仅观察，不可买 / 首轮基线」，无 console error；
  截图 `var/ui-radar-l2-20261217-1319.png`。
- 最终全量 pytest（停服务后）：**2266 passed, 2 deselected**（327.30s）。

## D15-36 setup 独立凯利（2026-12-17 下午，接 D15-35）

D15-35 的 L2 把 top setup 并入策略池时，setup 的 `kelly/size` 还是写死的单票预算上限
`single_pct` —— 止损 4% 和止损 20% 拿同样仓位，不是真凯利。本轮补上：

- `kagent/live/api.py` 新增 `_apply_setup_kelly(plans, *, p_win, samples, kelly_b,
  regime_budget, confidence)`：
  - 与龙头 plan 同一份 `kelly.compute` 口径（同 `p_win/samples/kelly_b`、`cap=0.20`、
    `regime_budget=rg.max_total`、`confidence=rg.confidence`）；
  - 用 setup 自己的止损幅度 `abs(stop.pct)/100`（缺失/过小回退 `max_stop_pct`，再退 8%）；
  - 写回 `p["kelly"]` 与 `p["size"]={"pct": kelly.pct}`，`reasons` 追加
    「入场模板候选：按同口径凯利独立计算（非单票上限）」。
  - `attach_strategy` 在 `_setup_strategy_plans` 后、`plans.extend` 前调用；仍只在
    `can_open_new && gate.factor>0 && budget>0` 的路径里。
- 测试：`tests/test_candidate_execution_l2.py` 新增
  `test_apply_setup_kelly_uses_stop_width_and_regime_budget`：窄止损(-4%) vs 宽止损(-20%)
  凯利仓位不同（窄 > 宽）、`size.pct == kelly.pct`、不再等于写死 0.1、binding 非
  `setup_budget`；L2 + radar 共 **11 passed**；相关测试合计 **141 passed**；
  全量 pytest（停服务后）**2267 passed, 2 deselected**（459.99s）。
- 仍不是「独立胜率」：`p_win/samples` 沿用龙头同一份历史样本；模板自身没有正 OOS 证据，
  不能叫强烈建议。

## D15-37 阶段关注档案：时段关注标的冻结 + 进出场原因（2026-12-17 下午）

用户原话：「各个时间段关注的标的——比如建仓观察，在时间段过了之后要固定，而不是
跟着新的观察持续变化，需要在过后回来回顾；曾经观察过的也要记录为什么纳入关注、
为什么退出关注」。

- `kagent/live/watch_archive.py`（新）：按日 `data/memory/watch_archive/<date>.json`。
  6 个时段（与 `api._timeline` 节点 id 一致：premarket/auction/open30/intraday/
  t_window/close，`slot_of` 走 `session_phase()` 同一口径）。
  - **冻结**：时段切换（或读到已过 end 的 live 时段）→ `state=frozen` + `frozen_at`；
    **已 frozen 的时段再观察直接 `ignored=True`，不改名单/不改 frozen_at**（`slot_changed`
    /`slot_expired` 两种原因）。
  - **关注标的**4 类来源合并按 code 去重：`plan`（action.plans，建仓观察/建仓建议）、
    `hold`、`candidate`（candidate_radar.items）、`pool`（watchlist.L2 + market.leaders）；
    每条带 `why`（如计划立场/stance_reason、不可成交依据、模板理由、角色理由）。
  - **进出账本**：`items[code].episodes[]`；进入记 `entered_why`；退出记 `exit_reason`+
    `exit_reason_code`（`left_zone` 来自雷达事件 message；`removed_from_radar` /
    `dropped_from_plan` / `dropped_from_holding` / `dropped_from_pool` / `dropped`）；
    状态变化只记 `change` 事件、不拆 episode；重新进入开新 episode。
  - 三态 `live | frozen | unobserved`：没跑过的时段是 `unobserved`，**不当成「关注 0 只」**。
- 写入：`api.PULSE_STAGES` 新增 `watch_archive`（在 `candidate_radar` 后）→
  `_stage_watch_archive`。`API_TEST_MODE=1`（conftest 默认）不落盘——实测 fixture 日期
  2026-11-27 曾写进真实档案，已删并加门；`test_stage_is_noop_in_api_test_mode` 守着。
- 读：`GET /api/v2/watch-archive?date=` / `/watch-archive/dates`（`api_watch_archive.py`）。
- 前端：MoreMenu「回看 → 关注档案」→ `WatchArchivePanel`（时段页签 + 冻结快照 + 当日
  曾关注/退出原因）；点时间轴节点回看时 `PhaseReport` 改读该时段冻结快照，并隐藏
  「当前时段具体判断」（避免与此刻的名单混淆）。
- 测试：`tests/test_watch_archive.py` 30 例；`test_watch_archive + test_pulse_stages +
  test_silent_faults` 48 passed；全量 **2297 passed, 2 deselected**（344.43s）；
  `tsc -b --noEmit` + `npm run build` 通过；Playwright 实测弹窗渲染，0 console error。
- 文档：`docs/WATCH_ARCHIVE.md`。

## D15-38 聚焦观察：剔除封死涨停，只看加速上涨 / 题材线引领（2026-12-17 下午）

用户反馈：「目前对封死涨停板的标的关注过多，应当聚焦观察名单中的加速上涨或者
对其题材线表现出引领作用的标的」。

- `kagent/live/focus_watch.py`（新）`build_focus(snap, bootstrap)`：只读派生，
  不改剧本/风控/告警，输出 `bootstrap.focus = {as_of, items, summary, note}`。
  - 扫描范围（观察名单）：`watchlist.L2` + `snap.leaders` + `theme_lines.lines[].roles`
    的龙头/先锋/中军（今日 `n_scanned` ≈ 29~32）。
  - **封死涨停（`is_limit_up`）直接不进聚焦**（`n_sealed_excluded` 计数）；仍在
    观察池 / 关注档案 / 候选雷达里，只是不占聚焦位。
  - **加速上涨 `accel`**：`chg ≥ 3.0` 且 `vol_ratio ≥ 1.3` 且 `close/high ≥ 0.97`
    且 `chg − chg_5d/5 ≥ 1.5`（今日比近 5 日更猛）。
  - **题材线引领 `lead`**：在所属线 `roles` 中是 龙头/先锋/中军，且该线够强
    （`line.chg ≥ 3.0` 或 `heat_trend == "up"`）。跟风/成员不算。
  - 双信号优先；`score = 50*accel + 40*lead + min(chg,20)`，取前 12。
- 接入：`api._bootstrap` 末尾 `payload["focus"] = focus_watch.build_focus(snap, payload)`
  （失败记 `api.bootstrap.focus`，不拖垮首屏）。`watch_archive.build_watch_items`
  把 `bootstrap.focus` 命中标到条目：`focus/focus_signals/focus_why/focus_score`，
  `state` 含 `focus|watch`；`slots[*].summary.n_focus`。
- 前端：时段报告新增「聚焦关注」块（只数 / 剔除多少封死涨停 / 信号标签+理由）；
  WatchArchivePanel 条目带「聚焦 · 加速/引领」标签、聚焦排前、「只看聚焦」开关；
  时间轴回看冻结名单同样按聚焦排前+标签。
- 实测：`bootstrap.focus` 12 只（加速 7 · 引领 11 · 双信号 6 · 封死涨停剔除 12）；
  档案 t_window 76 条里 3 条命中 focus（扫描范围大于档案 watch 集合，见文档）。
- 测试：`tests/test_focus_watch.py` 19 例；相关 167 passed；全量
  **2316 passed, 2 deselected**（513.69s）；`tsc -b --noEmit` 通过；
  Playwright 实测「聚焦关注」12 条 + 档案 focus 标签 3 条 + 只看聚焦过滤，0 console error。
- 文档：`docs/FOCUS_WATCH.md`。

## D15-39 关注名单卡片化 + 点击进个股 + 回踩确认折叠（2026-12-17 下午）

用户反馈：「优化显示，尽量以卡片展示，可以点击直接进入个股详情，等待回踩确认的
要支持折叠」。

- 新增 `frontend/src/components/WatchCard.tsx`（共享卡片）：名字/代码/涨跌/标签
  （聚焦·加速/引领、评分）、前两条 why（`title` 放全文）、kinds、已退出状态；
  整卡 `role=button` + Enter/Space → `useFocus.getState().openStock(code, name)`。
- 三处名单改成卡片网格 `.wcards`：时段报告「聚焦关注」、回看「该时段的关注名单」、
  关注档案弹层快照；档案弹层 `WatchArchivePanel` 新增 `onOpenStock` prop
  （BoardApp 传：先关弹层 → `openInStage`），「现在盯这些标的」的 `TargetCard`
  也接了点击。
- **回踩确认折叠**：档案/回看名单分三组「聚焦 → 其他关注 → 回踩确认（等待回踩确认）」；
  回踩确认 = `label=='回踩确认'` 或 `facts.zone_state=='above_zone'`（等回踩），
  收进 `<details class="wa-fold">` 默认折叠（今天 87/107 只，折叠后一屏只余 4 聚焦 +
  17 其他）。`isPullbackWaiting()` 在 WatchCard.tsx 里，两处共用。
- 验证：`tsc -b --noEmit`、`npm run build` 通过；Playwright 实测——
  聚焦块 12 张卡、档案 107 张卡（回踩确认 85 只折叠、点开正常）、回看名单 108 张卡
  （87 只折叠）、点卡片进个股（stockmode 出现、弹层关闭），0 console error。
  后端未改（上次全量 2316 passed 仍有效）。

## D15-40 时段结论：把「现在做什么/不做什么」从规则清单变成结论并冻结存档（2026-12-17 下午）

用户原话：「目前项目各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况
和判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」。

- 新增 `kagent/live/slot_conclusion.py`：`build(payload, bootstrap)` 只读已有
  playbook（action / max_total / new_positions / allocations / blocked / gate / regime）
  + plans / holdings + market（structure / sentiment / breadth / liquidity / size_bias）
  → `verdict` + `tone` + `headline` + `do`（现在做） + `avoid`（现在不做） +
  `basis`（依据：结构/情绪/量能/宽度/状态/门控/仓位/计划/持仓） + `numbers` + `scope`。
  - 6 时段专属提示：auction 读 `breadth.open_ratio`、open30 读 `fail_rate`、
    intraday 读 `size_bias` / `liquidity.ratio`、t_window 尾盘平 T、close 明说
    「现在不能下单、是下一交易日计划」；不调 LLM；缺 playbook → `数据不足`（不编造）。
  - 实测 2026-12-17 收盘：`只做确认` / 「撤退 · 退潮 · 量能 0.89x → 只做确认：
    总仓 ≤9%，最多 1 只（≤6.1%/只），不到买点不动手」/ 首笔只给光库科技
    207.37–214.66 止损 186.31 6.1% / 不接封死电科网安、广和通。
- 存档（`data/memory/slot_conclusion/<date>.json`，`KAGENT_SLOT_CONCLUSION_DIR` 可覆盖）：
  与 watch_archive 同 6 时段 / 同 `slot_of` 口径。live 每次脉冲更新 conclusion，
  verdict/headline/tone 变了才追加摘要式 `revisions`（上限 40）；时段切换（slot_changed）
  或到点（slot_expired，读时自愈）→ `state=frozen`，**冻结后观察被忽略、不再改写**。
  迟到旧时段的观察不冻结当前 live 时段（在冻结判断前置）。未观测=unobserved，
  不出现在 `slots`、不伪造空结论。
- 接线：`api.PULSE_STAGES` 在 `watch_archive` 后新增 `slot_conclusion`
  （`_stage_slot_conclusion`，API_TEST_MODE 不落盘，fault_scope
  `api.pulse.slot_conclusion`）；`/api/v2/action` 挂 `slot_conclusion` 实时结论
  （`_attach_slot_conclusion`，失败记 `api.action.slot_conclusion` 不影响行动台）；
  新只读路由 `GET /api/v2/slot-conclusion?date=` / `/slot-conclusion/dates`
  （`kagent/live/api_slot_conclusion.py`，app.py 注册）。
- 前端：新 `SlotConclusion.tsx` 结论卡（verdict 徽标 + headline + 现在做/现在不做
  两栏 + 依据条 + 存档时间）。`PhaseReport` 头部下先显示结论卡；原来的
  `windows.do/avoid` 通用规则清单收进默认折叠的 `<details class="sc-rules">`
  「时段规则底稿」；回看只显示该时段冻结结论，不再显示此刻的关键读数/规则底稿，
  头部读数用冻结结论 numbers（标「当时」）；无存档 → 如实说没有、不回退实时。
  `PhaseWorkspace` 回看一律走 PhaseReport（含 close / 盘前；原来回看 close 会进
  「此刻的」ReviewReport 看不到存档）；实时 close/盘前在 ReviewReport 头部下显示结论卡；
  `PhaseJudgement` 的本时段约束改读 `slot_conclusion.do`（旧 windows.do 兜底）。
  「更多 → 关注档案」弹层（`WatchArchivePanel`）选中时段上方也嵌入同日该时段结论
  （review 冻结态）；可切日期看更早存档。
- 测试：`tests/test_slot_conclusion.py` 35 例（结论化 / 存档冻结 / 接线 / API）；
  `tsc -b --noEmit`、`npm test`（27）、`npm run build` 通过。
- 实测（2026-12-17 收盘，Playwright）：实时 close 结论卡（ReviewReport 头部下）、
  时间轴点 auction → 「该时段没有存档结论」如实提示；route mock 一份 auction frozen
  → 显示「该时段结论 / 已冻结 09:30」且 do/avoid/basis 是当时那份；关注档案弹层里
  嵌入 close 结论；mock 盘中 phase → PhaseReport 实时结论卡 + 规则底稿默认折叠；
  0 console error。截图 `var/ui-slotconcl-*.png`。
- 全量 pytest：单进程两次在别的测试遗留的后台线程里 access violation 崩
  （ivchannel snapshot / watchlist analyze / pydantic 栈，非本改动代码）；改按字母
  4 个 chunk（各新进程）全绿：483 + 591 + 642 + 635 = **2351 passed, 2 deselected**
  （比上次 2316 多 35 = 新增 test_slot_conclusion）。
- 文档：`docs/SLOT_CONCLUSION.md`。

## D15-41 强弱 v2 W0–W2：先关自动分配，修 live/回测 regime 三项口径（2026-12-17）

用户对强弱体系审计报告与 W0–W8 计划回复「按推荐」，只批准先做 W0–W2；W3+ 未开始。

- **W0 基线**：`5b4f823`；本地 tag `pre-strength-v2`。记录改造前读数/哈希到
  `docs/STRENGTH_BASELINE.md`，方法证据等级到 `docs/METHOD_STATUS.md`。
  改造前 live：`CONFIRM_ONLY` / `max_total=.087` / `streak_max=3`（应为4）/
  `dominance=.0065`（候选池 .1999）/ `persistence=.125`。
- **W1 安全闸门**（`kagent/strategy/method_switches.py`）：
  `KAGENT_ALLOC_AUTOMATION=0`、`KAGENT_REGIME_TRUSTED=0`、
  `KAGENT_SETUP_ALLOC_ENABLED=0`、`KAGENT_IV_SCORE_ENABLED=0`，默认全部关闭；
  `KAGENT_STRENGTH_SHADOW=1` 仅登记（影子任务留 W8）。
  `attach_strategy` 加派生的 `playbook.method_guard`：默认
  `action=NO_TRADE / can_open_new=false / max_total=0 / allocations=[]`；
  原值在 `suppressed`；`plans` 研究材料、持仓风险/止损/档案/历史都保留。
  candidate_radar 在闸门下写「尚无独立 OOS 证据，仅研究观察」；`signal_ledger.freeze`
  的 playbook 行记 `method_guard`。设置 `SETUP_ALLOC_ENABLED=0` 时 setup 不进 plans；
  `IV_SCORE_ENABLED=0` 时 `_with_iv_evidence` 不加分、`_setups_for` 不读证据。
- **W2 口径**：
  1. `max_streak` 改 **1 基实际连板数**（首板=1/五连板=5），无涨停=0、全取数失败=None；
     共享 `regime_measure.trailing_limit_up_count` 计数循环，`max_streak_detail` 报
     total/fetched/failed/coverage；`factor_streak`/展示/测试改为同一单位。
  2. `dominance` 改「top3成交额 ÷（涨停池 ∪ 涨幅前50）」；live/history 共用
     `regime_measure.dominance_from_rows`，不再用全A分母。当前快照 .0065→.1999
     （因子仍 −1，因 .1999 紧贴 DOMINANCE_WEAK=.20 下方；不是变强）。
  3. `concept_persistence` 去掉 reversed、只取 as_of 前 5 日；新增快照
     `_concepts_all`（top40，UI 的 concepts仍14）并让 history `persist_ratio` 同步
     top40 抽样；合成 `top_n=1` 案例 1.0（旧 0.0）。`Regime` 加
     `method_version=regime-v2.0`、`factors.input_digest`、`streak_coverage`；缓存键带版本。
  - 真实 3 日脚本（`scripts/check_regime_parity.py`）：12-11/14/15 的 streak=5/6/0、
    dominance=.1556/.2451/None 双方一致；persistence 在**同一 board_series** 下
    .475/.225/.200 一致。
- **当时未闭环，未宣称 `REGIME_MATH_PARITY=ok`（已在 D15-42 用官方指数补上）**：history board_series 是「成分股等权、当前
  成员」代理，live 是「官方板块指数日K」，数据源不同源；因此 `REGIME_TRUSTED` 仍默认0，
  自动分配仍关闭。影子对照仅证明修三项会改哪些字段：暂固定 persistence=.125/concentration=.6
  时 score −.08→−.00、confidence .585→.525、仍 TREND；这不是最终新 live 读数。
- **验证**：定向 156 passed,1 deselected；`scripts.check_regime_parity` exit0；
  全量单进程在15%复现已知 Windows access violation，改4个新进程分块
  588+588+586+606 = **2368 passed, 2 deselected**。文档：
  `docs/STRENGTH_W2_RESULTS.md`、`docs/METHOD_STATUS.md`。

## D15-42 强弱 v2 W2 收口：persistence 改官方概念指数历史，三项全历史同源（2026-12-17 晚）

D15-41 留下的 persistence 数据源缺口，通过补数据与统一细节口径关闭，不改任何阈值。

- 新增 `scripts/build_board_index_history.py`：opentdx `BOARD_TYPE.GN` 269个概念的
  `stock_kline` 日K，落 `data/history/board_kline.json`（gitignored，约3.7MB；存 raw close，
  不能先 round4，否则收益再到 round2 会出现边界误差）。
- `history_dataset` 加 `Dataset.source_dir`；`official_board_series(ds)` 优先读
  `<source_dir>/board_kline.json`；`board_series(ds)` 优先官方、缺文件才回退旧等权代理。
  `fingerprint()` 覆盖 `board_kline.json`。
- 全历史对照（非3日样）又暴露并按同源方向修掉：live `consecutive_limit_ups` 的涨停判定
  改用与 history/快照相同的 `data.limit_rules.is_limit_up`（原 `actionability.is_limit_up_close`
  容差不同，38天不一致）；live 连板取K由15根改60根（15根只能数到14，18连板被截；
  2026-01-20~23 实锤）；日收益 round2、并列按 code、短历史门槛与 live 删除规则一致；
  `rows_for` 校验时模拟 live 行集需排除无昨收的票，与 history 的 dominance 同候选池。
- `scripts.check_regime_parity --all`：**256/256个可回测日** streak/dominance/persistence
  三项逐位一致（`build_days` 只保留 breadth.n≥100）；另直接对325个交易日 persistence
  核对 **325/325**。缺少 `board_kline.json` 时脚本退出1，不把等权代理冒充 parity。
- 12-17 快照用官方值复算 persistence=0.175（旧代理0.125，factor仍 −1）；四项修正后的
  研究态 `TREND / score −0.00 / confidence 0.525 / max_total 0.25`；自动分配仍关闭。
- 验证：定向179 passed,1 deselected；4个新进程全量 589+588+588+606=**2371 passed,2 deselected**；
  `check_regime_parity` / `--all` exit0。文档：`docs/STRENGTH_W2_RESULTS.md`、
  `docs/METHOD_STATUS.md`。仍未打开 `REGIME_TRUSTED` / `ALLOC_AUTOMATION`，未做 W3+。

## D15-43 强弱 v2 W3：强势角色定义 v1 与龙头/题材线/focus 收口（2026-12-17 晚）

只做 W3；W4+ 未动，所有方法开关保持 W1 默认（自动分配仍关闭，阈值未调）。

- **先定本体**：新 `docs/STRENGTH_ROLE_ONTOLOGY.md`（`role_definition_version="strength-roles-v1"`）。
  市场情绪龙头从**全市场涨停池**（去 ST/北交/无有效行情）按实际连板最高、最高板全部并列，
  同板首封时间→成交额只排展示序；无涨停/无连板=[]。线内龙头同定义且带 `line_id`/`role_scope=line`；
  线内中军改「未涨停且成交额最大 ≥2 亿」；`leaders` 正名 `active_amount_leaders`，`leaders` 只留兼容别名。
- **接线**：新增 `market_emotion_leaders`/`market_emotion_leader`/`market_emotion_leaders_meta` 到 snap 与两处
  bootstrap market；判断卡证据/竞价 verdict/action windows/discussion/analyst/narrator/archive 全部读市场情绪龙头。
  `build_action` 旧计划明确是 `active_amount_leaders`「成交额活跃股计划（非龙头）」并可追溯 `plan_source`。
  L2 只认 market_emotion 或题材线自己的角色（`role_scope`/`role_label`/`line_id`），LEADER_SEALED 只跟市场情绪龙头。
- **题材线**：概念线涨停用 `buy_price_limit`/`data.limit_rules.is_limit_up`；删 `roles[:2]`；
  连板/首封随快照 boards 与首封时间补齐；`compute_stability([])`→None；低 cohesion 标 `low_confidence`
  且 stability=None；跨线 role 带 line_id。`_boards_for_limit_ups` 的日K由 15 根改 60 根（W2 漏的同源点）。
- **focus**：`chg_5d` 缺失为 None 不判 accel；accel 还须相对全 A 中位 ≥1.5pct、
  有所属线时相对最强相关线 ≥1.5pct；`lead` 跳过 low_confidence/cohesion<.45 的线；仍只读排序。
- **12-17 实测（重建）**：市场情绪龙头=`600376 首开股份`（4 连板，09:30）；旧 `leaders[0]`
  光库科技=成交额活跃股（0 连板），不再叫龙头。判断卡证据 field=`market_emotion_leaders[0]`，
  `_leader_of`、LEADER_SEALED 告警均=首开股份。L2：首开 scope=market_emotion；电科网安/广和通/
  鸣志电器 scope=line（TL-01/CV-04/CV-07，线内龙头）；光库 scope=active_amount label=成交额活跃股。
  15 条概念线 14 条有中军（CV-03 全涨停无未涨停成员可设）；`龙头+中军` 同线冲突=0；所有 role reason 非空；
  focus `n=4/n_accel=3/n_lead=1/n_scanned=43/n_sealed=28`。
- **验证**：全量 5 个新进程 `216+380+596+596+593=2381 passed, 2 deselected`；
  `npm run typecheck`、`npm test`（27）、`npm run build` 通过。详见 `docs/STRENGTH_W3_RESULTS.md`。

## D15-44 强弱 v2 W4：统一市场读数、情绪未知态与证据分门控（2026-12-17 晚）

只做 W4；W5+ 未动，所有方法开关保持 W1 默认（自动分配仍关闭，阈值未调）。

- **四维市场读数**：新增 `kagent/live/market_read.py`（`market-read-v1`）：`breadth` 宽度、
  `sentiment` 情绪阶段、`liquidity` 量能/流动性、`mainline_style` 主线+风格。
  `decision_entry="playbook"`、`is_decision=false`、`no_composite_score=true`，不造综合总分；
  `complete`/`missing` 明示缺口。snapshot、两处 bootstrap market、archive 和 MarketPulse 已接入；
  review_source/review_digest 历史对比也并排四维，unknown 记 incomparable 不当作变化。
- **结构降级**：`classify_structure` 改名 `legacy_breadth_label`（旧名只留兼容别名），
  `structure.type` 唯一来源改 `RuleEngine.evaluate_all`（中文映射，`decided_by` 如实点名），
  `reference_only=true`；旧宽度另存 `legacy_breadth_label`。修 `max_boards` 恒 0 →
  `max(boards_by_code.values())`，并传真实 size_bias。阈值统一到 `threshold_config` 的
  `rule.structure.*` / `legacy_structure.*`；RuleEngine `basis=ratio`（不拿绝对家数假装）。
- **默认不再混沌**：旧宽度标签全没命中 → 震荡，混沌只在明确规则（涨停<40 且
  20%≤炸板率<25%）命中；RuleEngine 空截面 `available=false` 用 range_bound 兜底。旧标签的
  fail_rate 缺失不走炸板率分支。archive 新增 market_read/sentiment/legacy 标签与卡 evidence_strength。
- **情绪周期三态**：`SentimentMetrics` 字段可 None；`limit_down_seal` 由 wiring 传 None 并披露
  degraded，overheat 第一支路标 unavailable；`conditions`/`missing_conditions` 记录
  matched/not_matched/unavailable。所有条件 False → `unknown`（不默认 cooling）；
  `score` 删除改 `stage_level`（0冰点/1回暖/2火热/3过热/4退潮，仅阶段序码不是概率）；
  缺关键指标 available=false，description 不再给建议仓位。
- **证据分与门控**：判断卡加 `evidence_strength`（=confidence 值）及 prev/delta，旧 confidence
  标 deprecated；frontend 24 文件文案改「证据分」，types.gen 已重建。Gating 优先读
  evidence_strength、阈值不变，并写 rule_nature=risk_preference_rule/statistical_probability=false；
  counterpart 不再有 confidence，只留 display_only 的 display_complement（不参与门控）。
  stance 保持规则。`Regime.to_dict` 增 evidence_strength；playbook 文案写「证据分，不是概率」。
- **12-17 实测**：market_read = breadth mixed / sentiment cooling / liquidity neutral /
  mainline_style observed，complete=true，missing=[]；结构 type=撤退 code=reversal
  matched=[reversal,grouping] basis=ratio evidence_strength=.85 reference_only=true；
  sentiment phase=cooling stage_level=4 conditions cooling=matched（不是兜底），seal=null、
  degraded=[limit_down_seal]；四开关仍 false/false/false/false，shadow=true。
- **验证**：全量 6 个新进程 `400+400+400+400+400+398=2398 passed, 2 deselected`；
  `npm run typecheck`、`npm test`（27）、`npm run build` 通过。详见
  `docs/STRENGTH_W4_RESULTS.md`。W5 盘中同时点量能/LLM 账本等未做。

## D15-45 强势角色 v1.1：首板不算龙头（2026-12-17 晚，用户指出）

用户看到「怎么每条线都有多个龙头」。查 12-17 快照：18 条线中 5 条多龙头，最夸张
CV-01 10 个、TL-01 11 个，原因是 W3 的「最高实际连板，全部并列」把最高板=1 的
首板线也全员当龙头（不是每条，但同板 1 板的线都批量冒出 10+ 个；全市场共 34 个线内龙头）。

- 修正语义：`LEADER_MIN_BOARDS=2`。市场情绪龙头与线内龙头都只在**实际连板 ≥2** 的
  最高板里产生；最高仅首板 → 没有龙头（`leaders=[]`、`leader_status="first_board_only"`），
  最早封板的首板只能做先锋、其余跟风/中军；≥2 板的最高板并列仍保留（同板首封→成交额→code 只排展示序）。
- `role_definition_version` 升为 `strength-roles-v1.1`；改 `roles.py`（市场 + legacy 分支）、
  `theme_lines.py`（线内）、`theme_lines_source.py`（两条 leader_status 路径）、snapshot meta；
  更新 `STRENGTH_ROLE_ONTOLOGY.md` / `METHOD_STATUS.md`，W3 记录保留加后续修订注。
- 重建实测：18 条线 → `ok` 7 条（6 条单龙头 + CV-07 思特奇/鸣志电器同 2 板并列）、
  `first_board_only` 5 条、`no_limit_up` 6 条；线内龙头总数 34→8。
  仅剩 CV-07 有 2 个并列（最高 2 板），不再有首板 10 个龙头；全市场情绪龙头仍首开股份 4 板。
- 回归：新增首板线不批量造龙头/市场仅首板=[] 的测试，更新 W3 旧「boards=1 推断涨停也应是龙头」
  断言；全量 6 个新进程 `400+400+400+400+400+399=2399 passed, 2 deselected`。

## D15-46 强势角色 v1.2：题材内唯一龙头 + 带动效应门槛（2026-12-17 晚，用户再纠正）

用户指出：市场可以不止一个龙头，但**每个题材内不会有多个**；应当是「最先最高的一个」，
而且**有带动效应才算，一个两个不算龙**。D15-45 的「同最高板仍可并列」对线内不成立。

- 线内龙头：过滤实际连板 ≥2 后，在最高板里按 `first_seal` 最早→`amount_yi` 大→code，
  **只取 1 只**（不是并列数组）；其他同板票只留先锋/跟风，`line.leaders` 最多 1 个。
- 带动效应门槛：`LINE_LEADER_MIN_LIMIT_UPS=3`，线内至少 3 只涨停才确认龙头；
  只有 1–2 只涨停 → 无龙头，`leader_status="insufficient_followthrough"`；
  最高仅首板仍 `first_board_only`，无线内涨停仍 `no_limit_up`。
- 市场层面保留并列（用户：市场可能不止一个龙头）；D15-45 的 ≥2 板资格保留。
  `role_definition_version` 升 `strength-roles-v1.2`。改 `theme_lines.py` 及其 source 的两条状态路径；测试夹具补足 3 只涨停的带动条件，新增 1–2 只无龙头、同板只取首封最早、首板批量不造龙头。
- 12-17 重建：18 条线 → `ok` 3 条（CV-02 千里科技2板 / CV-03 国光电器2板 /
  CV-07 思特奇2板，均为单龙头，无一条多龙头）；`first_board_only` 5 条；
  `insufficient_followthrough` 4 条；`no_limit_up` 6 条；线内龙头总数 8→3。
  全市场情绪龙头仍首开股份4板。
- 回归：全量 6 个新进程 `400×6=2400 passed, 2 deselected`。

## D16-01 跟风观察（Follow-Watch）：把 C-0001 研究落成只读观察板块（2026-12-23 盘后）

用户原话（C-0001 结论交付后）：「**开辟一个板块，专门用于关注这种**」——即把
「今天强封板→明天高开跟风 / 今天出货不顺利→明天高开诱多？」做成 App 里每天能看、
能对账的板块。**只读观察，不是买入建议**：不写观察池、不进 allocations / paper / 告警。

- **新模块**：`kagent/live/follow_watch.py`（`CALIBRATION` / `build_live_day` /
  `summarize_verify` / `board` / `ensure_live_day`）＋ `kagent/live/api_follow.py`
  （`GET /api/v2/follow-watch?date=`、`/api/v2/follow-watch/dates`），在
  `kagent/api/app.py` 注册。前端 `frontend/src/components/FollowWatchPanel.tsx`
  ＋ `frontend/src/follow-watch.css`；入口 = 顶栏「跟风观察」（≥1500px）与
  「更多 → 观察 → 跟风观察」；`api.followWatch()`、`types.ts::FollowWatchDay`。
- **三个区**（对照 C-0001 终稿）：`01 强封板·次日跟风`（35 只涨停：身位、一字、封板质量
  [首封/开板回封，分钟口径探索性]、量价、该分类**研究参考·次日高开率**）；
  `02 出货不顺利·诱多证伪`（六类代理：炸板 / 长上影 / 长上影+放量 / 放量滞涨 /
  冲高回落≥3% / 高位放量阴线；可点击筛选；明示「研究：29–33% < 基线 38.1% → 不是高开诱多信号」）；
  `03 昨日验证`（昨日涨停池 / 昨日代理名单 → 今日高开率、gap、开→收、晋级率、条件高开低走率，
  并带「研究参考（按昨日身位/代理加权）」「当日全市场高开股低走率」作分母参照 + 逐只兑现表）。
- **数据**：`data/cache/follow_watch/days/<date>.json`（66 日：2026-09-14~2026-12-23）。
  构建 `scripts/build_follow_watch.py`（`python -X utf8 -m scripts.build_follow_watch`，约 2.5 分钟；
  读 `data/history/kline`≤12-14 + `data/history/recent/kline`>12-14 + `data/intraday` + `data/settings/pool/limit_up_*.json`）。
  为补齐窗口一次性抓了 `data/history/recent`（`python -m scripts.build_history_dataset --days 40 --out data/history/recent`，
  实际 53 日 2026-10-12~12-23；不改旧 kline）。
- **口径（与终稿主表有意的两处收紧）**：① 涨停判定优先用 live 归档 `limit_up_<date>.json`
  （2026-11-27~12-23 共 19 日；今日与快照 `is_limit_up` 集合完全一致）；更早日期日线重算 +
  ST 修正（ST 主板 5% 且 chg≤5.5%，或 10%；其余剔 chg>lim+5pp 异常）；② 一字按 `h=l=c` 识别
  （修掉按取整涨停价算 `one_word` 漏 282 例的问题）；③ 炸板 = 最高触及涨停价且收盘未封 ——
  **含「高开炸板回绿」**（原 `touched` 要求 chg>0，会漏掉开盘=涨停、收盘翻绿的炸板）。
  因此研究基准按同口径重算：全市场 38.11%；首板/2板/3板/4板+/一字 = 61.24/63.86/67.52/71.99/86.50%，
  剔一字 = 60.59/60.15/59.63/65.43%；六代理 = 29.80/33.27/30.52/29.06/32.84/30.74%。
  **与终稿主表原口径（60.3/62.7/66.6/71.0/85.2、炸板 29.6）差 ≤1.5pp、方向一致**；文档与页面
  `calibration.definition` 均写明。前端「研究参考」对非一字取**剔一字**基准、对一字取 86.5%（买不到）。
- **昨日验证与官方口径对齐**：12-23 页面 `verify.lu`：36 只 / 高开率 41.67% / 平均 gap +1.22% /
  平均收盘 +1.41% / 晋级 6 只 16.67% —— 与 snapshot `limit_up_premium`（pool_n=36、avg_open=1.22、
  avg_close=1.41、promotion_rate=16.67）逐项一致；`verify.dist`：343 只 / 高开率 24.78% / gap −0.84%。
- **live 自动补当天**：`board()` 读 `data/cache/live/market_snapshot.json`；若快照日 > 归档最新日，
  `build_live_day(snapshot, prev_day)` 现算（含分钟封板质量）并落盘；`KAGENT_API_TEST_MODE=1` 不落盘。
- **验证**：`pytest tests/test_follow_watch.py -q` → 12 passed；`npm run typecheck` 通过；
  重启后端（原 PID 25964 → 新 PID 17896）后 `GET /api/v2/follow-watch` → date 2026-12-23、seal 35、dist 254、dates 66；
  `?date=bad`→400、未知日→404；浏览器点开面板实测三区渲染正常（截图核对）。
  ⚠ 重启后端会清空进程内纸面账户 / 告警历史（内存态），本日盘后无持仓、无影响。
- **已知边界**：历史为日线重算（与 live 快照可能差 1–3 只，最新 19 日用官方涨停池）；分钟封板质量
  是探索性（分钟收盘价口径、可能漏计开板）；单日验证不构成统计检验；不识别主力意图；不外推。
  详见 `docs/FOLLOW_WATCH.md`（已挂 `docs/INDEX.md`、`docs/METHOD_STATUS.md`）。

## D16-02 复盘看板「结论优先，证据被动」：状态拆轴、判断置顶、证据进摘要层（2026-12-23 晚，用户点名实施）

用户判断：当前项目杂乱，因为证据占据的视图比结论还大；证据要展示但要被动展示（例如 hover 弹出）；
可靠结论要比猜测中/疑似的结论更显眼。要求先给方案，确认后「按建议实施」。方案与改前实测：
`docs/UI_CONCLUSION_FIRST_PLAN.md`（改后实测见 §9）。

- **基线存档**：实施前把工作区（含此前未提交的 FollowWatch / 自评 / 其他改动）提交为 `b8416dd`，
  打 tag `archive/pre-conclusion-first-2026-12-23`；`.censorate/` 与 `data/calibration.pre_round2.json`
  属本地工具状态/备份，未入存档。
- **实测问题（1366×768 改前）**：`.rvrep` 4480px ≈ 7.9 屏；结论/动作 24.2%、条件 9.6%、
  证据/数据 45.7%、审计 20.5%；`今日复盘结论` 要到第 3.19 屏，`pjudge` 第 7.98 屏；
  `今日复盘结论` 461px 在时间线之后，右栏 5 卡与主区 5 行重复；同屏 `已采信` 16 次（4 行 × 状态词 + 动作词 × 两处）；
  `已采信 已采信` 双写；5 条判断仅 1 条有动作词（CONFIRMED 在 actionWord 早退把 stance 吞掉）；
  默认按证据分跨状态排序把待验证 J2 0.44 排到已采信 J1 0.43 前；`已采信` 与 `挂起` 实测近同色
  （57,200,167 vs 54,199,160）；`证据分` 无校准、非概率；历史同时有 0%/100%/75%/38% 四套口径；
  `JudgeRail` hover 卡第 2/3 条底部越界 53px、与行有 18px 空洞导致“查看证据链”点不到、滚动漂移、回焦重开。
- **状态与动作拆轴**：`judgeWords.ts` 的 `actionWord` 不再被 status 吃掉；CONFIRMED 不再显示成动作词；
  新增 `reliabilityOf(status)` / `groupJudgements()`；默认分组 已采信 → 待验证 → 已证伪，
  组内按证据分降序（共享 `useJudgeSort`），不跨状态混排；当前 5 条动作词恢复为
  随时准备撤退 / 随时准备撤退 / 观望·待确认 / 观望·待确认 / 观望。
  `已采信` 组头写「今日验证点全中 · 非次日已验证」；`证据 0.43` 标「非概率」；历史可信度仅进审计。
- **主区重排**：`ReviewReport`：日头（~56px）→ 今日复盘结论（置顶、默认全收起、分组）→ 时段结论 →
  下一步 → 证据与过程（默认折叠：盘中时间线/历史结算/自评校准/较上日变化）。
  新增 `JudgementLedger.tsx` / `NextSteps.tsx` / `EvidenceFold.tsx` / `EvidenceLayer.tsx` /
  `JudgementEvidence.tsx` / `conclusion-first.css`。删 `rv-tiles`、`rv-audit`/`rv-reasons` 平铺、
  `rv-insight` 平铺、`WindowChecklist`、`PlansPanel`、`VerifyPanel` 在主区的重复；`PhaseWorkspace`
  不再在报告下方重复 `pjudge`；`PhaseReport` 的「现在盯这些标的」提到结论之后。
- **证据被动展示**：`EvidenceLayer` 单例 portal 摘要卡：hover / :focus-visible → role=tooltip 只读
  （pointer-events:none）；「摘要」按钮 pin（role=region，aria-expanded/controls）；点击行/Enter → EvidenceDrawer。
  Esc/点外/外部滚动/resize 关闭；`innerHeight-400` 估算改为实测 clamp/flip、max-height 滚动；
  关闭 drawer 回焦抑制、Esc 后短暂抑制 hover 重开；修复 `Maximum update depth`（定位改写 DOM，不在 layout effect setState）。
  `依据 8 项` / 结构理由 / 复盘审计共用同一层；`SlotConclusion` 的 verdict 改中性 reference 样式。
- **证据折叠**：`MinuteReview` 默认折叠为一行（240 分钟 · 6 主线 · 255 事件 · 质量提示），展开才渲染；
  18 条/页 + 展开全部 255；`SelfImprovementPanel` embedded；历史结算默认 3 条、展开到全部（当前 16 条）。
- **同语法推广**：`FollowWatchPanel`（3 takeaways 置顶、三表 tab、初始 top10 + 展开全部、单滚动、ladder 折叠、
  研究边界一行；初始 tbody 325→10、面板文本 26,371→2,076）；`AttentionModal`（动作 key 中文化、
  判断块 claim 折叠、状态/证据分新语法）；`WatchPoolRail`（stability=null 不再误标待确认，标签 23→11）；
  `BoardApp` 自动弹窗仅 danger 级（warn/info 留顶栏角标）；`EvidenceDrawer` 验证 TAB 改读判断卡
  `verify_points / falsify / confirm`，不再展示与 falsify 冲突的全局 Verify 阈值。
- **改后实测**：1366×768 `.rvrep` 4480→**1422px**；1920×911 3972→**1354px**；1366 body innerText 8558→**2996**；
  今日复盘结论 1803→**71px**；右栏 5/5 全显；同屏 `已采信` 16→3（两处组头 + 页脚）；`已采信 已采信` 0；
  默认 fold body 0；5 条主区 + 5 条右栏 hover 摘要均 fit；跟风观察初始 tbody 10；观察池标签 11。
- **验证**：`npm run typecheck` ✓；`npm test` 32 passed；`npm run build` ✓（CSS 293.16kB / JS 490.11kB）；
  更新 `frontend/smoke-test.mjs` 对 preview 产物 + 真实后端 ✓；新增 `frontend/scripts/ui-hierarchy.mjs`
  （1366/1920/390，全部断言通过）；`fw-verify.cjs` 50/50；后端只读相关 pytest
  `test_verify_memory + test_slot_conclusion + test_review_digest` 104 passed。本轮未改后端。
- **有意留后续**：PhaseReport 的 look / focus 候选 / 指数小图尚未全部默认折叠；旧未引用组件
  （JudgeStrip / JudgeDeckMain / PhaseJudgement）待确认后删除；`VerifyPanel` 旧阈值在回看/收藏入口
  仅作规则底稿保留。DESIGN.md 已补「Information Hierarchy & Reliability Grammar」与新的
  Report sheet / Claim ledger / Settlement ledger / Insight rail 描述。

## D16-03 结论直白化 / 意图明确化：顶栏唯一决策条 + 倾向分组 + 两张观察名单（2026-12-23 晚）

用户反馈：D16-02 之后「结论还应当更明确一点，意图更直白一点，系统整理一下」。先给方案
`docs/UI_DECISION_CLARITY_PLAN.md`，用户回复「按推荐实施」。**纯前端，不改后端/阈值/证据分/falsify**。

- **问题（D16-02 后）**：四套结论并存（顶栏持币观望 / 时段结论 / 5 条判断 / 下一步观察位）；
  5 条按状态分组把背景 `板块分化 0.68` 排第一、偏空 `情绪退潮`（待验证）排最后；
  动作词不是账户动作（0 持仓却「随时准备撤退」；研究模式却「只做竞价确认」）；
  盘后 20:30 仍写「今日建议 / 今天不动手 / 今日上限」；`focus` 2 只与 `plans` 3 只两张名单没讲清。
- **顶栏唯一决策条（`StanceBar.tsx`）**：`下一交易日 12-24 · 周四 ｜ 空仓等待，不买`；
  why chips `结构 撤退 / 情绪 退潮 / 量能 0.95x / 上涨占比 13%`；独立权限 badge
  `◇ 研究观察 · 自动分配暂停`；第二行 `什么会改变：竞价 芯片、机器人概念、粤港澳 高开家数 ≥60%
  且情绪龙头高开 ≥2% → 才重新评估 · 研究模式：仍不自动开仓 · 共 17 条要点` + 仓位 /
  执行日上限 / 可开新仓 / 当前持仓。`今日建议 / 持币观望 / 今天不动手 / 今日上限` 清零；
  盘中 scope 自动写「今日」。`app3` 第二行 auto（决策条 1366/1920/1440 = 61px；390 ≈ 195–208px）。
- **口径冲突处理**：`action.windows[0].do` 的「高开 ≥50% → 按计划开首笔」与 J1 判断卡
  `falsify[0]`（高开 ≥60% 且情绪龙头 ≥2%）冲突；沿用 D16-02「以判断卡 falsify/confirm 为准」，
  顶栏「什么会改变」取最靠前防守判断（J1）的 falsify，不引用旧 windows / verification.stages；
  同时明确 `研究模式：仍不自动开仓`。`docs/UI_DECISION_CLARITY_PLAN.md` 的 50% 示例已注记修正。
- **主区重排（`ReviewReport.tsx` / `SlotConclusion.tsx`）**：`日头 → 执行边界 → 为什么这样判断 →
  验证与观察 → 证据与过程`。`SlotConclusionCard` 新增 `boundary` 模式：只留 do/avoid + 依据；
  不再输出第二套 verdict/headline；去掉重复的「盯聚焦 N 只」「不开新仓（门控…）」。
  `今日复盘结论` 更名 `为什么这样判断`（副标题仍注明 `4 条已采信 / 1 条待验证`）。
- **倾向分组（`judgeWords.ts` / `JudgementLedger.tsx` / `JudgeRail.tsx`）**：`偏空 → 偏多 → 背景`；
  状态做每行徽章；组内 `已采信 → 待验证` 再按证据分（可切按时间）；已证伪单独最后、不进入“所以”。
  今天：偏空 2（主线转弱 0.43 已采信 / 情绪退潮 0.44 待验证）→ 背景 3（板块分化 0.68 /
  权重抗跌 0.49 / 量能持平 0.37）。行内 `所以` 固定映射：偏空 `不买；反弹不追。`；
  背景 `不构成开仓理由。`；右栏同序同词表（仅状态词/证据/下一验证，无动作词）。
  证据摘要顶部加 `倾向 / 所以`；EvidenceDrawer 头部改倾向 label。
- **两张观察名单（`NextSteps.tsx`）**：`验证与观察` 取代 `下一步`，去重复 gate 文案；
  A `盘中重点盯` = `bootstrap.focus.items`（今天 2 只：奥普光电 / 海峡创新；不封板 · 只看强度，不买；
  附 focus.note「不是买入建议」）；B `计划观察` = `action.plans`（今天 3 只：九阳 / 东信 / 证通；
  均已封死涨停 · 不追一字，只看开板回踩）；行内 badge 改 `只看 · 不买`、stance 改 `已封死涨停`，
  `买点/止损/目标/盈亏比` → `回踩观察区/失效位/目标参考/参考盈亏比`；`不是买入清单` 常显。
  可执行日仍按 `can_open_new && max_total>0` 恢复 `明日计划 / 建仓建议`。
- **实测（2026-12-23 盘后）**：1366 `.rvrep` 1422→**1498px**；1920 1354→**1434px**；1440 1422→**1479px**；
  1366 顶栏决策条 61px、首屏到首条判断（top≈628px）；390 顶栏约 195–208px、无横向溢出；
  1366 旧歧义词（持币观望/今天不动手/今日上限/今日建议/随时准备撤退/只做竞价确认/观望·待确认/
  今日复盘结论）**全部 0**；5 行均有 `所以`；右栏 5/5 全显（579/579）；hover 5 主 + 5 右栏全 fit；
  390 pin 366×828 在视口内。body innerText 2996→3195（多出的是决策条和名单直白文案）。
- **验证**：typecheck ✓；npm test 32；build ✓；新 `smoke-test.mjs`（preview + 真实后端）ok；
  新 `ui-hierarchy.mjs`（1366/1920/390 + 独立键盘页）全 PASS；本轮未改后端/阈值。
- **未做 / 后续**：§8 的后端 `takeaway` / `decision_brief` 未做（当前 `所以` 是倾向固定映射，
  每卡专属一句需后端字段）；PhaseReport / 回看 / AnchorLayer 旧动作词未统一；未改 `action.windows` 等旧口径。

## D16-04 续做：每卡 `takeaway`、回看模式顶栏不冒充当时、PhaseReport/旧词收口（2026-12-23 深夜）

用户：D16-03 后「继续做，先不push」。继续完成 D16-03 末尾列出的后续；**仍不 push**。

- **后端 `takeaway`（每卡专属“所以”）**：
  - `cards.py`：J1 抱团/转弱/不明、J2 退潮/过热/中性、J3 放量/收缩/持平、J4 小盘/权重/均衡分别给一句；
    `rotation_card.py` 轮动成立 / 分化分别给一句；≤24 字，不新增事实，不写概率/仓位/价格。
  - 今天接入值：J1 `不买；高标反弹不追。`；J2 `反弹不追；等 10:00 验证。`；
    J5 `只是板块分化；不追轮动。`；J4 `风格偏防守；不追小盘题材。`；J3 `量能没方向；别把突破当真。`
  - 前端 `judgeWords.soWhatOf(j)` 优先 `takeaway`；旧数据缺字段回退 tendency 固定映射；不读 status。
    `Judgement` 类型补 `takeaway?: string`；行/摘要/aria 全部走 `soWhatOf`。
  - 新测试 `tests/test_judgement_takeaway.py`（全覆盖、默认/杀跌分支、无概率/执行词、trim）；
    `test_live_v2 + test_cards_null_safety + 新测试` 64 passed。
  - 为加载新字段重启一次 backend（PID 20392→24668）；纸面账户/内存告警历史重置；当前 0 持仓无影响。
- **回看模式顶栏**（修 D16-02 遗留的“回看 10:00 但顶栏仍是此刻结论”）：
  - `BoardApp` 订阅 `useFocus.reviewKey`；回看时 `StanceBar` 显示
    `正在回看 | 10:00 盘中监控 | 当前显示该时段冻结报告；顶栏最新决策暂不显示，避免拿此刻充当当时。| 返回实时`；
    隐藏最新决策字；点击返回实时恢复 `下一交易日 12-24 · 空仓等待，不买`。PhaseReport 的冻结结论成为唯一结论。
- **PhaseReport / 回看旧词**：
  - `PhaseReport` `TargetCard`：不可执行/封死时 badge `只看 · 不买`、意图 `已封死涨停`；
    买点/止损/目标/盈亏比 → 回踩观察区/失效位/目标参考/参考盈亏比（与 NextSteps 同词表）。
  - `WatchArchivePanel` 展示旧档案 `entered_why` / `why` 时把 `只做竞价确认` 规范成 `只看 · 不买`；
    不改存档原文。
- **清理**：删除未引用的 `BoardPanels.tsx` / `AnchorLayer.tsx` / `JudgeStrip.tsx` / `JudgeDeckMain.tsx` /
  `PhaseJudgement.tsx`（均无 import）；`judgeWords.ts` 移除 `actionWord` / `TONE_CLASS` / `WordTone` /
  `ActionWord`，旧词生成器清零；PhaseWorkspace/StageArea 注释同步。
- **验收**：`ui-hierarchy` 增加回看模式 4 条断言（`正在回看` + 10:00、`.phrep`、返回实时恢复决策条、0 console）；
  smoke 的 `soTexts` 改为每卡 takeaway（偏空两句不同、背景三句非空、组头仍 `不构成开仓理由`）。
  typecheck ✓ / npm test 32 / build ✓ / dev+preview smoke `ok` / ui-hierarchy PASS。
- **未做**：`decision_brief` 不另建字段（顶栏已由 playbook/slot_conclusion/judgements 派生，另存会造第二源）；
  `action.windows` / `verification.stages` 旧口径、`watch_archive` 存档原文不改；未 push。

## D16-05 顶栏唯一读数、快速记账回执、统一颜色语言（2026-12-23 深夜）

用户三点：
① 观察池里的涨跌停与顶部 logo 右侧提示重复，保留顶部；两市成交也上顶部，并给颜色区分强弱；
② 个股界面录入买卖未能录入成功，检查测试并修复；
③ 全面梳理高亮彩色提示，用统一的颜色语言，避免混乱。

- **涨跌停 / 两市成交只在顶栏（`TopBar.tsx`）**：
  - 涨停/跌停数字按方向着色（`--up` 红 / `--down` 绿），涨占与中位保持中性；
  - 原「量能 x · 中位」chip 改为 `两市成交 <amount> · 放量/缩量/平量 <ratio>x`（宽屏带中位）；
    `liquidityTone(state, ratio)`（`format.ts`）与全站「强=红、弱=绿、平=灰」同口径
    （EXPANDING→放量红，CONTRACTING→缩量绿，NEUTRAL→平量灰；state 缺失时 1.15/0.85 阈值回退），
    文字标签同时出现，不只靠颜色；`amountYi` 把 13190.2 亿写成 1.32 万亿；完整值在 title。
  - 顶栏宽度守卫：<1900px 隐藏「中位」（仍在 title），实测 1366/1440/1600/1920 均无横向溢出。
  - 观察池 L1 只留三大指数：`build_watchlist` 不再产出 `breadth` / `amount` 两个 metric 条目
    （snapshot 中的数据不丢）；前端 `WatchPoolRail` / `WatchPool` 仍按 `kind === 'index'` 过滤，
    兼容旧快照 / 旧后端。`test_live_v2.py` 的 L1 断言 5→3（三只指数）。
  - 顶栏「仓位」不再强制 `hot`（不是告警，不上金色）。
- **个股「记录买卖」为什么看起来没录上 + 修复（`QuickFillEntry.tsx`）**：
  - 实测确认 POST `/api/v2/fills/one` 与落库本身成功；问题是**保存成功后立刻 `setFillOpen(false)`**
    把表单和 `qf-msg` 一起卸载 → 无任何回执、无最近成交，且从不刷新回单 store
    （`loadFills` 只在 BoardApp 挂载时调过一次）→ 用户以为失败。
  - 修复：保存后保留表单并显示常驻回执（`已记账：买入 名称 代码 · 价 × 股数 · 日期 时间`），
    重复提交显示金色「这条成交已存在（未重复记账）」；下方显示「本票最近成交」（来自回填的
    key / items，保存前后都读一次）；成功后 `loadFills()` + `loadAction()` 刷新全局状态；
    记账提示从「青绿 confirmed」改为骨白成功色（与「已采信」同一色语言）。
  - 表单语义（modern-web-guidance `forms` / `accessible-error-announcement`）：div 改原生 `<form>`，
    主按钮 `type="submit"`、其余按钮 `type="button"`，输入框 Enter 提交但在 `isComposing` 时让 IME
    选词；校验失败把焦点送回对应输入框并置 `aria-invalid`；回执/错误已带 role=status/alert + aria-live。
  - 校验抽到 `components/quickFillRules.ts`（买入 100 整数倍 / 卖出不限制 / 日期时间形态），
    `fillReceiptText` 生成回执；`frontend/tests/quick-fill.test.mjs` 8 条断言。
  - 行情刷新不再覆盖手填价格：价格预填只在换标的或用户未改过价格时生效（旧 effect 依赖
    `defaultPrice`，后台报价一刷新就把输入的成交价改回去）；时间未手改时取「提交那一刻」而非
    打开表单那一刻；按钮补 `type="button"`；成功/错误用 `role=status/alert` + aria-live。
  - 新增 `tests/test_fills_api.py`（HTTP 契约：POST 落库 / 中文方向与前缀 / duplicate 200+flag /
    非法 400 / PUT 换 key / DELETE、GET）——原先只有 `fills_store` 单测，没有路由层测试。
  - `frontend/scripts/frontend-smoke-all.mjs` V05 改为断言：保存后 `.qf` 仍在、`.qf-msg` 含「已记账」、
    `.qf-recent` 含刚录的那笔；再点「记录买卖」收起。
- **统一颜色语言（`DESIGN.md` 新增 One colour language；`conclusion-first.css` / `theme-v6.css` 等）**：
  - 涨/强/放量/偏多=红，跌/弱/缩量/偏空=绿，**选中/焦点/当前=蓝**，**待验证/待确认/等待=金**，
    **已采信/已确认/成功=骨白 + ✓ 实心 pill（不占色相）**，已证伪=玫红，已修正=玫粉，中性=灰。
  - 修掉「青绿≈跌绿」：已采信 pill / rail ✓+状态词 从 `--confirmed` 改骨白；AttentionModal 同口径。
    `已修正` 在右栏原本误用金色 → 改回玫粉（与主账本一致）。
  - 金色收窄到「未定论」：页签选中下划线（`.insight-tab.on` / `.tab.on` / `.fw-tab.on`）、
    回看时间轴节点（`.tl3.review`）、设置预设选中点 都改信号蓝；决策条的日期范围、权限徽章、
    「研究模式：仍不自动开仓」、顶栏仓位 由金改中性灰。当前节点/回看节点共用蓝色下划线。
  - `MarketPulse` 的量能标签改用同一 `LIQ_LABEL` / `liquidityTone`（扩张/收缩/中性→放量/缩量/平量）。
- **验证**：`npm test` 42（新增 10）；`pytest tests/test_fills_api.py test_fills_crud.py test_live_v2.py` 75 passed；
  全量 pytest（见下一行结果）；`npm run build` ✓；`node smoke-test.mjs`（preview+真实后端）ok ✓；
  `node scripts/ui-hierarchy.mjs` 全 PASS（1366/1920/390 无横向溢出）。Playwright 实测：记账后表单仍在、
  回执「已记账：买入 广田集团 002482 · 9.87 × 100 股 · 2026-12-23 23:03」、最近成交出现该笔；
  probes 写入的测试回单均已 DELETE 清理。dist 已重建；未 push。

## D16-06 数据源与接口设计第一批（对照 streamTDX 考察，2026-12-24 凌晨）

用户「考察 streamTDX 的数据源项目和对数据库的优化，对本项目数据源和接口设计是否有优化」
→ 只读考察报告 `docs/STREAMTDX_REVIEW.md`（已归档） → 用户「开始做吧」。

- **历史日 K 数据质量**：`history_dataset.load` 剔除 `v<=0`/`amount<=0` 的空 bar
  （只剔显式零值，极简夹具无字段仍保留），`Dataset.data_quality` 记录
  `zero_volume_bars_dropped/days`；`describe()` 增 `stale_trading_days`。
  `build_history_dataset._bar` 过滤空 bar、meta 增 `last_complete_date /
  zero_volume_bars_dropped`；全量重跑清理不在保存集的旧文件。
  **已重抓** 12-24 01:56（`--days 250 --with-boards`）：5,588 成员→落盘 5,584 只，
  290 个交易日（2025-10-16~2026-12-23），9 个盘前空 bar 被丢弃；加载后
  `trading_days=290`、空 bar=0、`stale_trading_days=0`；顺手修复 4 个遗留旧文件
  （3 个退市代码删、688311 重建）。
- **分时聚合口径**：`api_iv_chart._aggregate` 改交易时段锚定桶（复用
  `scanner_core.bars.minute_index`）：缺行/半日不再整段错位；`t` 仍为块首（兼容
  `_iv_marks`/前端），新增 `bucket_start/bucket_end/bar_count/ohlc_quality=CLOSE_ONLY`
  （`bucket_end` 10:30/11:30/14:00/15:00，不跨午休）；非标准时间标记退回 legacy 切块。
- **缓存**：`cached()` 的 single-flight 从全键共用 `_build_lock` 改为 per-key
  `_key_lock`；`prune_disk_cache`（启动 `warm()` 调用；默认 14 天/1,500 文件，config
  可调）；`market_snapshot` 磁盘快速路径加 `stale=True`；异常降级磁盘也标 stale；
  新增 `kagent/live/cache_policy.py` 收敛 TTL 常量（数值保持现有节奏，不抄 3s）。
- **新鲜度 meta**：新增 `kagent/live/freshness.py`（`stamp`：request_id/server_time/
  observed_at/expires_at/finalized/stale/ttl_s/source/quality/units）。已接 `/market`、
  `/bootstrap`、`/stock/{code}`、`/tick`、`/index-tick`、`/iv/chart`、`/iv/bars`、
  `/auction` 面板、单票 auction。`/stock` 的 `data_quality.collected_at` 改为真正
  构建时刻、`quality` 按本票核心数据（quote/kline/intraday）缺失判定。
- **上游会话池**：新增 `kagent/data/gateway.py`（`TdxSessionPool`：N 个
  `TdxClient(share_connection=False)` 租借，一次调用占一个会话，不跨线程共用 socket；
  旧版/测试替身不接受 `share_connection` 时回退无参构造），`service.client()` 与
  `FastTicker._build` 接入；config `opentdx_pool_size=4`。**尚未做**多端点候选/节流/
  冷却换点（需 opentdx 客户端侧）与 P1-2 历史分钟源、P2 SSE 推快照。
- **测试**：新增 `tests/test_freshness_meta.py`、`test_live_cache_keys.py`、
  `test_tdx_pool.py`；`test_ivchannel.py` +2（时段锚定、60m 边界）；
  `test_history_dataset.py` +2；`test_live_v2.py` +2（meta）。
  - 完整 pytest 首轮 2544 passed / 2 failed（既有测试缺陷：before-close 时间窗夹具、
    17 处既有静默点未接 faults——用 `scripts/silent_faults.py` 一并修）；第二轮
    2545 passed / 1 failed（既有 `test_phase3` 的 LLM 文案关键词断言 flaky，改成只守
    非空后 `tests/test_phase3.py` 42 passed）；相关定向回归 231 passed、cloud 等 83 passed。
  - 未改数据源语义（仍 opentdx 0.2.4 直连）；未 commit/push。

## D16-07 第二批：P1-2 streamTDX 历史分钟源 + P2 SSE tick/market 快照（2026-12-24 上午）

- **P1-2（可选，默认关）**：新增 `kagent/data/history_source.py`；只有 `KAGENT_STREAMTDX_URL`
  设置时才尝试 `GET /api/v1/history/minutes/CN.SH.600000?date=`；只接受
  `meta.source=="canonical" && finalized && count==240 && len(points)==240`，其它来源/
  不完整/非 200 → 回退本地 `data/intraday` 读法（不改变默认行为）。连接失败熔断 30s、
  单日 miss 缓存 1h（≤512 天）；`_load_history` 异常也回退本地。
  实测离线 streamTDX：`CN.SH.600000 / 2026-12-18` → 240 行、`streamtdx:canonical`、0.498s；
  `2026-12-23`（无 canonical）→ 本地 240 行。
- **P2 SSE**：`/api/v2/stream?topics=tick,market`：`stream.ready` → `tick.snapshot` /
  `market.snapshot` 完整快照；只在内容变化时再发；无 delta 重放；15s ping + 告警/分析/
  脉冲保持原样；未知 topic 400。抽出 `_tick_payload()` / `_sse_market_payload()`（后者
  不冷启动全 A 构建）。前端 `BoardApp` 改 EventSource 订阅 + `useStore.ingestTick/
  ingestMarket`，删除 tick 1s/5s 与 market 15s/60s 的 setInterval；watchlist/judgements/
  analysis 轮询暂不动。
- **验证**：`npm run typecheck` / `npm run build` / `npm test`（42 passed）；新增
  `tests/test_history_source.py`（8 passed）、`tests/test_stream_topics.py`（3 passed）；
  相关后端定向 232 passed / 2 deselected；第二批完整回归 **2,557 passed, 2 deselected**
  （0:34:09，日志 `var/pytest_streamtdx_p2.log`）；`npm test` 42、typecheck、build 全过。
- 未 commit/push。

## D16-08 第三批：streamTDX 数据源直接迁入 Kagent（不改 opentdx，2026-12-24 10:30）

用户：不改 opentdx，而是把 streamTDX 的数据源直接迁移过来。

- **迁入内容**：`vendor/streamtdx/`（cpp_server/src + third_party + build.ps1 + schema +
  bin/tdx_server.exe + duckdb.dll，共 37.8MB）；`data/streamtdx/warehouse/2026_12_parquet/`
  （1,578 文件 / 4.49GB canonical 仓库，gitignore）；状态库 `data/streamtdx/state/`、
  日志 `logs/streamtdx.out.log`。**opentdx 仓库源码未改**。
- **服务管理** `kagent/data/streamtdx_service.py`：`warm()` 后台线程
  `ensure_started()` → 默认端口 8790（空闲顺延）拉起服务、探活、写
  `KAGENT_STREAMTDX_URL`；app 关闭 `stop()`；外部 URL 只探活不接管；
  `KAGENT_STREAMTDX_AUTOSTART=0` 可关；找不到二进制/仓库→None 不阻塞。
  `kagent.spec` 带上 vendor（4.5GB 仓库不入包）。实测 ensure_started 0.61s healthy。
- **适配器** `kagent/data/streamtdx_client.py`：`/api/v1/klines`（adjust=1 QFQ）→ Kagent
  日 K dict；`/api/v1/intraday` → `{time,price,avg,vol}`；接入 `_build_stock`
  （日 K/分时优先 streamTDX，失败回退 opentdx；`meta.source=streamtdx+opentdx`）与
  `_fetch_live_intraday`。实测 `_build_stock("600000")` 1.73s、250 日 K、65 分时点、
  quality ok。历史分钟继续走 `history_source`。
- **仍走 opentdx**：全 A 快照/板块/资金流等文档型数据。实测
  `/api/v1/documents/mac.board_members_quotes` 可用但 70 页 ~15.2s（0x122c TTL 3s，
  每次快照重抓）→ 暂不替换；等 streamTDX 加全 A 一等端点/TTL 调优后再迁。
- **验证**：新增 `tests/test_streamtdx_service.py`（5）、`tests/test_streamtdx_client.py`
  （5）；相关定向 202 passed / 1 deselected；完整回归 **2,567 passed, 2 deselected**
  （0:35:13，日志 `var/pytest_streamtdx_migration.log`）。未 commit/push。

## D16-09 回退 streamTDX 迁入，改迁 tdxview 数据源与数据库（2026-12-24 11:50）

- **用户纠正**：数据源不是 streamTDX，是 `C:\Users\Lison\Desktop\EvfWorkSpace\tdxview`。
- **回退 D16-08 + D16-07 的 streamTDX 数据源部分**：删除 `vendor/streamtdx/`、
  `data/streamtdx/`、`kagent/data/streamtdx_service.py`、`streamtdx_client.py`、
  `history_source.py`、对应 3 个测试；移除 `warm()` 自启、`app.py` stop、
  `_build_stock`/`_fetch_live_intraday`/`_load_history` streamTDX 分支、`.gitignore`
  streamTDX 条目、`kagent.spec` vendor 条目。**保留** P2 SSE（`/api/v2/stream?topics=tick,market`）
  与 P0 缓存/新鲜度/线程池、历史数据集空 bar 修复等通用改进（不依赖 streamTDX 数据源）。
- **迁入 tdxview**：
  - `kagent/data/tdxview/data_service.py`（原 `tdxview/app/worker/data_service.py`，原样；
    仅 `qlib_alpha158` 改相对导入、`close()` 异常接 faults）+ 同包 `qlib_alpha158.py`
    + `LICENSE` / `THIRD_PARTY_NOTICES.md`；
  - `data/warehouse/2026_12_parquet/`（从 `tdxview/data/warehouse/...` 复制：1,578 文件 /
    4.49GB；`data/warehouse/` gitignore）；`schema/` 3 文件（tables/fields/views sql）；
  - 未迁 `live_service.py` / tdxview vendored `opentdx/`：Kagent 实时层仍用原 opentdx
    （未改）；
  - `pyproject.toml` 加 `duckdb>=1.0`。
- **接入**：新增 `kagent/data/tdxview_bridge.py`（懒加载单例、路径解析、`load_day_minutes`/
  `latest_minutes`/`daily_bars`/`symbol_of`）；`api_iv_chart._load_history` 先读 tdxview
  `md.intraday_minute`（`tdxview:md.intraday_minute`，未覆盖回退本地 parquet）；
  `warm()` 预热 DuckDB 视图；`app.py` 关闭 `close_data_service()`。实测 `600000/2026-12-18`
  240 点 0.35s（首 09:30 10.54/avg 10.5135/vol 15672；末 14:59 10.41/avg 10.4449/vol 66084）；
  `health` asOf=2026-12-18、minuteDays=725。
- **测试**：新增 `tests/test_tdxview_bridge.py`（6）；与 test_silent_faults 定向 12 passed。
  完整回归 **2,554 passed, 2 deselected**（0:34:53，日志 `var/pytest_tdxview_migration.log`）。
  未 commit/push。

## D16-10 行情数据完整路径收口（2026-12-24 下午）

用户：行情数据路径不应该三种方案互相打架，本质上都是同一种 TDX 通信协议。

- 结论写入 [`docs/MARKET_DATA_PATH.md`](docs/MARKET_DATA_PATH.md)：**一个协议（通达信二进制
  TCP）→ 一个客户端入口 `kagent/data/gateway.py` → 两个数据面**（实时：opentdx 会话池 +
  内存缓存 + SSE；历史：tdxview canonical Parquet + DuckDB DataService）。streamTDX 已删、
  tdxview `live_service.py`/vendored 旧 `opentdx` 不启用、tdxview `quote_snapshot` 只作历史。
- **收口运行时客户端创建**：`kagent/` 内不再有直接 `TdxClient()`（只剩 gateway.py 两行 +
  config 注释）。新增 `gateway.get_pool(name,size)/release_pool/reset_pools_for_tests`
  命名连接车道（只是按用途隔离连接，不是另起协议栈）：
  - `ivchannel/intraday.py`：`_clients_pool()` 8 个独立 `TdxClient()` → `get_pool("iv-scan",
    size=IV_LIVE_WORKERS)`；`fetch_universe` 改为租借池，`close()` → `release_pool`；
  - `ivchannel/datasource.py`：`_ensure_client()` 自建 `TdxClient(host/port 可选)` →
    `get_pool("iv-backfill", size=1)`；`close()` → `release_pool`；去掉 OPENTDX_HOST/PORT 分支；
  - `data/adapter.py`：`TdxClient()` + `.connect/.closed` → `make_session_pool(size=1)`，
    `close()` 走 pool.close；测试 fake client 仍支持（有 close 才调）；
  - `data/health.py`：`with TdxClient()` → `_probe_live()` 经 gateway 临时池（1 条）；
    `tests/test_health.py` 改为 monkeypatch `_probe_live`。
- 清理 streamTDX 的现行口径注释（cache_policy/freshness/gateway/api_iv_chart），docs/INDEX
  加 MARKET_DATA_PATH 链接；STREAMTDX_REVIEW 顶部标“最终状态看 MARKET_DATA_PATH”。
- **仍留在旧路径（文档 §5 已列，未在本轮改）**：`history_dataset`/`build_history_dataset`
  仍读/建 `data/history` JSONL（未切 canonical 725 天日线）；`ivchannel/backfill` 仍写
  `data/intraday` 旧回退集；离线 scripts 仍直接 `TdxClient()`；canonical 仓库无自动 ingestion
  asOf 停在 2026-12-18）；opentdx 侧多端点/节流/冷却未做。
- **验证**：新增 `tests/test_gateway_registry.py`（1）；定向 207 passed / 1 deselected；
  完整回归 **2,555 passed, 2 deselected**（0:33:17，日志 `var/pytest_market_path.log`）。
  未 commit/push。

## D16-11 回测日线数据集切到 tdxview canonical 仓库（2026-12-24 下午）

- 用户“继续”：落实 D16-10 的下一步——`history_dataset` 日线源从旧 opentdx JSONL 切到
  canonical `md.bar`。
- `scripts/build_history_dataset.py` 新增 `--source {auto,tdxview,opentdx}`（默认 auto：
  有仓库优先 tdxview；`--source opentdx` 保留回退/对照）。新增 `_build_from_tdxview(args)`：
  - 直接 DuckDB 读 `v_bars`（`md.bar`，725 交易日 2023-12-21..2026-12-18，5,583 只）；
  - 价格用 DataService `_adjust_multipliers(df,"qfq")` 同一复权链；成交量保留**原始未复权
    股数**（实测 600519 与旧 JSONL 一致 2,390,963，不采用 `ohlcv(qfq)` 的除权 volume）；
  - 旧数据集里 `d > asOf(2026-12-18)` 的尾部（12-21..12-23）逐票合并保留；
    旧文件里 301639 只有 12-23 一根（仓库未覆盖的新股）也保留；
  - names 沿用已有，缺失用 `v_instruments` 补；boards/shares/board_kline 沿用已有文件
    （canonical board_member 视图未落地）；
  - meta 记 source/source_as_of/canonical_days/tail_rows_from_previous_dataset 等。
- **真实重建**：先备份 `data/history` → `var/history_pre_tdxview`（170.4MB/11,185 文件），
  再 `python -m scripts.build_history_dataset --source tdxview --days 725 --out data\history`：
  **533.5s，落盘 5,583 只/跳过 0，交易日 728 个（2023-12-21..2026-12-23），尾部沿用
  16,724 行，保留尾部新股 1 只，文件 437.5MB**。`history_dataset.load()`：5,584 codes /
  728 days，`data_quality.dropped=0`，`stale_trading_days=0`；`build_days(2026-12-17..12-23)`
  5 天正常（12-23 breadth n=5574、limit_up=40、plans 3）。
- 文档 `docs/MARKET_DATA_PATH.md` 更新 §3/§5；`history_dataset.py` / builder 顶部说明更新。
- 新增 `tests/test_history_builder_tdxview.py`（1）；`test_history_dataset/test_dataset_fingerprint/
  test_tdxview_bridge` + 新测试 → 35 passed / 1 deselected。
- **仍未做**：canonical 自动 ingestion（asOf 12-18）、实时→落盘闭环；`Dataset.load` 读
  437MB JSONL 约 16–60s（仅离线/脚本）；其余离线直连脚本；opentdx 多端点/节流/冷却。
- **完整回归**：首次 `pytest -q` 在 ~9% 处进程级 `Windows fatal exception: access violation`
  （GC 中，`test_backfill_symbols`；单跑该测 2 passed）；立即重跑完整套件
  **2,556 passed, 2 deselected**（0:36:33，日志 `var/pytest_history_source_rerun.log`）。
  未 commit/push。

## D16-12 全部消费者切到 tdxview DataService + canonical 日常 ingestion（2026-12-24 傍晚）

- **统一读入口** `kagent/data/intraday_store.py`：`available_days(before=)` /
  `load_day_rows` / `load_day_frame` / `load_symbol_day_frame` / `day_symbol_count` /
  `missing_symbols` / `day_amount_curve`。生产默认（无 `IV_INTRADAY_DIR`）读 tdxview
  `v_minutes`；`base`/环境变量显式指定时仍读 legacy parquet（测试兼容）。
- **消费者迁移**：
  - `ivchannel/coverage.py`：`check_coverage`/`missing_symbols` 默认走 canonical
    （实测 20/20 covered、status ok）；
  - `ivchannel/snapshot.py::build_snapshot`：默认 20 日基线从 canonical 读（传
    `intraday_dir` 的测试仍走旧 parquet）；
  - `api_iv_chart`：`iv_chart_days`、`_previous_history_day`、`iv_vol_structure` 默认日、
    `iv_bars_page` 的日期集全部 `intraday_store.available_days`（当前 729 天）；
  - `scanner_core/iv_backend._load_history`、`live/same_time.compute`（canonical SQL 聚合
    `SUM(price*volume*100)`）、`live/volume_structure.load_same_time_baseline`、
    `live/minute_review._load_intraday/_last_price_from_intraday`、
    `live/follow_watch._intraday_quality`、`ivchannel/scan._universe` fallback；
  - `scripts/eval_volstructure.py` 改 `intraday_store`。
- **canonical 日常 ingestion**：新增 `kagent/data/canonical_ingest.py` +
  `scripts/ingest_canonical.py`（`--auto/--date/--days/--minutes-from legacy|gateway|none/
  --no-daily/--workers/--force`；幂等、原子写、schema 从现有 parquet 读）。
  - 分钟：`ingest_minutes_frame` 写 `md/intraday_minute/trade_date=.../data_0.parquet`
    + `_meta`；旧 parquet 的 `symbol_key/time/price/vol/avg` 映射 canonical 列
    （volume 手，volume_multiplier=100，avg 原值，source_protocol=HistoryOrders）；
  - 日线：`fetch_daily_rows` 经 gateway `stock_kline(NONE+QFQ)` 拉 30 根窗口，用
    `f=qfq_close/raw_close` 反推 `pre_close=(f_prev/f_cur)*prev_close`，unadjusted OHLC
    写 `md/bar/year=YYYY/data_ingest_YYYYMMDD.parquet`；同时更新 `ref/trading_day`、
    `ops/ingest_run`；
  - **真实回填 12-21..24**：分钟 12-21..23 从旧 `data/intraday` 转写（1,339,680 /
    1,339,680 / 1,339,920 行）+ 12-24 从 gateway 拉（1,340,160 行 / 5,584 只）；
    日线 12-21..24 分别 5575 / 5575 / 5574 / 5584 行（45s 拉取）；`ref.trading_day`
    +12 行；canonical 现 **asOf=2026-12-24、minuteDays=729、dailyBars=3,921,863、
    minuteRows=941,812,320、tradingDays=729**。校验：12-21..23 qfq 与旧数据集逐票一致；
    000166 的 12-21 除权 pre_close=4.23（旧算法会误用 4.28）。
  - 旧 `data/intraday`（66 天 / 774.8MB）先移到 `var/intraday_pre_canonical/` 验证默认
    不读，完整回归通过后已删除（`var/history_pre_tdxview` 170.4MB 也已删）；canonical
    coverage 20/20、backfill 不会触发（backfill 代码保留 legacy）。
- **回测日线重建**：`--days 729` 重跑；pandas 版两次原生 access violation（0xC0000005，
  800/3600 只处），新增纯 Python `kagent/data/tdxview_history.py`（`_qfq_mult` 复刻
  DataService 公式，无 pandas/numpy）成功：5,584 只 / 729 天 / 2023-12-21..2026-12-24 /
  303.6s / `tail_rows=0` / `zero_volume_bars_dropped=16`；`history_dataset.load()`：
  5,584 codes / 729 days；600000 末根 12-24 c=10.81。`build_history_dataset._build_from_tdxview`
  改调纯 Python；旧 pandas 版保留为 `_build_from_tdxview_pandas_legacy`。
- 文档更新 `docs/MARKET_DATA_PATH.md`（§1/§3/§5 现状 + ingestion 命令）、
  `data/warehouse/README.md`、`kagent/data/tdxview/README.md`。
- 新增测试 `tests/test_intraday_store.py`、`tests/test_canonical_ingest.py`；更新
  `test_tdxview_bridge.py`/`test_history_builder_tdxview.py` 的 12-24 期望。
- **验证**：定向（bridge/intraday_store/canonical_ingest/history_dataset/fingerprint/
  iv_snapshot/volume_structure/minute_review/same_time/silent）78 passed / 1 deselected；
  消费者迁移后旧目录已移走，相关测试 167 passed（1 个旧日期期望已改）。完整回归
  **2,561 passed, 2 deselected**（0:39:26，日志 `var/pytest_canonical_final.log`）；
  优化 intraday_store（meta 快速计数）后 `test_intraday_store + test_canonical_ingest +
  test_tdxview_bridge + test_ivchannel + test_silent_faults` = 80 passed / 1 deselected。
  未 commit/push。

## D16-13 数据模块复盘 + Mermaid 完整流程 + 清理（2026-12-24 晚）

- 新增 [`docs/DATA_FLOW.md`](docs/DATA_FLOW.md)：3 张 Mermaid 图（总览 flowchart /
  每日 ingestion sequence / 历史分时读取 sequence）+ 模块职责表 + 唯一事实/已清理清单 +
  验收命令；`docs/INDEX.md` 与 `MARKET_DATA_PATH.md` 已链接。
- 清理：
  - `scripts/build_history_dataset.py`：删除已废弃的 pandas 版
    `_build_from_tdxview_pandas_legacy`（约 180 行）；`_build_from_tdxview` 保留为
    `kagent/data/tdxview_history.py` 的薄封装；脚本 302 → 235 行；
  - `api_iv_chart._load_history`：删除已退役 `data/intraday` 的本地 pyarrow 回退
    （约 20 行）→ 只读 tdxview；未命中返回 `[], "missing", "local:missing"`；
  - `minute_review._intraday_path`、`scripts/eval_volstructure.INTRADAY` 删除；
  - `canonical_ingest`/`intraday_store`/`tdxview_history`/`gateway`/`tdxview_bridge`
    ruff 清理（imports/unused）；新增模块 lint 0 error。
- 复盘结论：运行时只有一种协议（opentdx→TDX TCP）；gateway 是唯一 `TdxClient` 创建点；
  实时只写内存/缓存；历史唯一权威为 canonical（729 天，asOf 12-24）；`data/history`
  是 canonical 的物化缓存；`streamTDX` / 旧 opentdx 副本 / 旧 `data/intraday` 均已退役。
  仍保留的 legacy：`ivchannel/backfill.py`+`datasource.py`（canonical coverage 足够时不
  触发）、`data/adapter.py`+`health.py`（旧 plan/fixture 任务）、离线 `build_shares_snapshot`
  等直连脚本。
- 验证：清理后定向 `test_tdxview_bridge + test_history_builder_tdxview + test_history_dataset +
  test_canonical_ingest + test_intraday_store + test_volume_structure + test_ivchannel +
  test_same_time_ratio + test_silent_faults` → 126 passed / 2 deselected；此前完整回归
  2,561 passed / 2 deselected。未 commit/push。

## D16-14 收敛为两个发行版：无后端 local / 云端网关 cloud（2026-12-24 晚）

用户决定只保留两个版本，其他功能与表现一致：

1. **local（无后端桌面版）**：不连接远端，不需要 `--remote-url` / 机器码 / 遥测；
   「更多 → 模型接入」恢复可见，用户自行配置 OpenAI 兼容 LLM 接口。
2. **cloud（云端网关版）**：当前分支的远端链路保持不变；本地不挂载
   `/api/v2/llm/*`，LLM 模型与 key 由后端管控。
3. **数据源统一**：两版都使用迁入的 `kagent/data/tdxview/DataService` 与
   `data/warehouse/2026_12_parquet`；local 不启动额外数据库/worker 服务，进程内
   DuckDB 直接读随包 Parquet；实时层仍是同进程 opentdx 会话池。

- 新增 `kagent/edition.py`：`--edition` > `KAGENT_EDITION` > 打包目录名 /
  `edition.txt` > 分支默认（`main`=`local`，`cloud`=`cloud`）；`desktop.py` 按版本决定是否初始化 Sub2API 会话、
  `/cloud/v1/*` 透视桥与行情遥测，`start_backend(edition=...)` 同步传给 app。
- `create_app(..., local_llm=...)`：默认随 `client_cloud` 关闭；云版本地 LLM 配置路由
  404；新增 `GET /api/v2/app/mode` 让前端拿到 `edition / local_llm / cloud_account`。
- 前端 `main.tsx` 启动先 `syncAppMode()`（local 会清掉旧 WebView 里残留的云端标记），
  `BoardApp` 在非云版渲染 `<LlmSettings />` 并在「更多」里给入口；云版仍显示
  `CloudAccount`。`MoreMenu` 增加 `llmSettings`。
- 云版 LLM 覆盖文件改为 `settings/llm.cloud.json`（`KAGENT_LLM_SETTINGS` 未显式设时），
  不覆盖 local 用户自己的 `settings/llm.json`。
- 打包：`kagent.spec` 输出 `Kagent-local` / `Kagent-cloud`，显式收
  `collect_all("duckdb")`、`schema/` 与 canonical 仓库；`build_win.ps1` 增加
  `-Edition local|cloud`、`-NoWarehouse`，冒烟检查 DuckDB 原生扩展 / schema / 仓库并写
  `edition.txt`。
- 文档：新增 `docs/EDITIONS.md`，更新 README / DESKTOP / CLOUD / INDEX。
- 验证：定向 `test_editions + test_desktop_packaging + test_cloud_split +
  test_cloud_gateway + test_llm_settings + test_llm_models + test_llm_switch +
  test_llm_hard_switch + test_tdxview_bridge` → **135 passed**；前端 `npm test` 44 passed、
  `npm run typecheck` 与 `npm run build` 通过；`ruff check kagent/edition.py
  tests/test_editions.py` 通过；PowerShell 构建脚本语法解析通过。未实际执行 4.5GB
  PyInstaller 打包（产物路径与 spec 内容由测试约束），未跑完整 2,561 项全量回归，未 commit/push。

## D16-15 补齐数据源迁移：TDX 客户端 vendor 进仓库（2026-12-25）

用户纠正：「应当是将 tdxview 里面的数据源方案迁移进来，而不是依赖」。

- 复查结论：D16-09 只迁了 `DataService` / `qlib_alpha158` / canonical 仓库 / schema；
  **实时 TDX 客户端仍在仓库外**——Kagent 全程从 site-packages 导入 `opentdx`
  （本机 editable 指向 `TRADE/opentdx`），PyInstaller 打包也依赖那次安装。Kagent 没有
  tdxview 路径依赖，但不能算把方案完整迁入。tdxview 的方案是「vendor TDX 客户端
  + canonical Parquet/DuckDB + DataService」，缺口是客户端源码。
- **迁入**：把当前使用的 `opentdx` 0.2.4 工作树（基线 commit `45d9e9f`，含
  `share_connection` / `query_date` 等修正）里的 `opentdx/` 与它拆出的
  `opentdx_protocol/` 复制到仓库根；带 `opentdx/LICENSE` 与 `opentdx/VENDORED.md`
  （来源、许可、升级步骤）。**不使用 tdxview 自带的那份旧快照**（缺 `share_connection`、
  `query_date`，会破坏 gateway 会话池与实时层）。
- **依赖**：`pyproject.toml` 移除 `opentdx==0.2.4`，只保留其 CLI 用的 `click`；
  packages.find 加 `opentdx*` / `opentdx_protocol*`，package-data 带 `VENDORED.md`、
  `LICENSE`、protocol compliance JSON；`kagent.spec` 仍 `collect_all` 两个包，注释从
  “editable 在仓库外”改为“仓库内 vendor”，protocol 收集不再 try/except 容忍缺失。
- **边界**：不照搬 tdxview 的 `live_service.py` / `ingest_service.py` /
  `backfill_service.py`——Kagent 已有 `gateway.py` + `LiveMarketService` +
  `canonical_ingest.py` / `ivchannel/backfill.py` 对应实现；它们现在全部使用仓库内
  客户端。tdxview 仍是只读来源，运行时不读其目录。
- **清理修正**：2026-12-25 早先清理把 `data/history` 全删后，`/api/v2/search` 的全称
  搜索（依赖 `names.json`）回归失败；已从 `dist/Kagent-local` 的随包资源恢复
  `data/history/names.json`（1.2MB）与 `data/history/kline/`（5,584 文件 / 405.6MB）。
  两者是行情页、量能结构兜底、名称搜索的运行必需数据，不再是可清理缓存。
- **验证**：新增 `tests/test_vendored_opentdx.py`（4）；定向
  `test_vendored_opentdx + test_tdx_pool + test_gateway_registry +
  test_data_layer_isolation + test_app_wiring + test_live_v2 + test_canonical_ingest +
  test_tdxview_bridge + test_desktop_packaging + test_editions + test_cloud_split`
  → **123 passed**；另跑前端 typecheck / `npm test`。未重建 4.5GB PyInstaller 包，
  未跑完整 2,561 项回归，未 commit/push。

## D16-16 空库首启 + 运行时自动落库（2026-12-25）

用户：「在本地没有 parquet 的情况下，可以运行时自动开始落库吗？」→「开始补」。
补齐 tdxview 的 `warehouse_schema` + `IngestService` 对应能力（移植到 Kagent 现有
canonical_ingest/gateway，不复制 live/backfill 的重复路径）。

- **空库可启动**：迁入 `kagent/data/tdxview/warehouse_schema.py`；DataService 恢复
  tdxview 的 empty-view 语义（六张视图为零行带类型关系），`hasHistory`、`refresh()`
  恢复；`tdxview_bridge.warehouse_root()` 对显式环境变量不再回退仓库已有库，
  `ensure_warehouse_root()` 在 `<data_root>/warehouse/2026_12_parquet` 建空目录骨架
  （含零行 `ref/trading_day/data_0.parquet`）。缺 parquet 时 DataService 不再抛
  FileNotFoundError。
- **canonical_ingest 空库可写**：`_schema()` 在无样本文件时从 warehouse_schema 生成
  Arrow schema（另补 `md.intraday_minute_meta` / `ops.ingest_run` 的辅助列定义）；
  `_update_trading_day` 与 `_append_ingest_run` 在缺文件时自动建零行表。分钟列顺序
  按实际 parquet（`trade_date` 在最后）对齐，避免 `from_arrays` 位置错位。
- **运行时服务**：新增 `kagent/data/runtime_ingest.py`。启动时建空库/空视图后起后台线程；
  30s 轮询，目标=最近已收盘交易日（本地 15:30 后取当天，否则上一交易日）；空库启动
  / 15:30 后 / 启动 catch-up 自动跑；失败退避 10 分钟；`KAGENT_AUTO_INGEST=0` 可关；
  `KAGENT_AUTO_INGEST_POLL` / `KAGENT_INGEST_WORKERS` 可调。流程：股票池（本地
  `list_universe_codes`，空则上游 `stock_board_members(CATEGORY.A)`）→ 全市场分钟
  `fetch_minutes_day` → `ingest_daily`（workers 与 gateway 会话池沿用配置）→
  `DataService.refresh()` → 校验 `hasHistory`/`asOf`。幂等跳过 asOf 已追平的日期。
  只做逐日累积，**不自动重建过去 729 天**；`quote_snapshot`/`quote_metric` 仍不写。
- **入口**：`/api/v2/ingest/status`（阶段/进度/错误/asOf）、`POST /api/v2/ingest/run`
  （后台触发）；`api/app.py` lifespan 启动 `data.api.start_auto_ingest()`、关闭
  `stop_auto_ingest()`；`application` 边界仍只经 `kagent.data.api`（隔离测试通过）。
  `kagent.spec` 隐式导入补齐 `runtime_ingest` / `canonical_ingest` / `warehouse_schema` /
  `api_ingest`。
- **空态 UI**：新增 `frontend/src/components/IngestBanner.tsx` + `ingest-banner.css`，
  `BoardApp` 挂载；轮询状态，显示「本地暂无历史行情数据 / 正在拉取分钟/日线」、错误与
  「重试/开始落库」按钮，落库完成自动刷新页面。
- **验证**：新增 `tests/test_runtime_ingest.py`（6：空库零行视图、ensure+首日落库、
  幂等跳过、后台线程自动触发、API 路由、create_app 挂载）；定向
  `test_runtime_ingest + test_data_layer_isolation + test_canonical_ingest +
  test_tdxview_bridge + test_intraday_store + test_editions + test_desktop_packaging +
  test_app_wiring + test_live_v2` → **105 passed**；前端 `npm run typecheck`、`npm run build`
  与 `npm test`（56 passed）通过。
  真实 canonical 保持 `asOf=2026-12-24 / 729 天`（测试用 env 指向 tmp 仓库，不再污染
  生产库）。未重建 PyInstaller 包、未跑完整回归，未 commit/push。

## D16-17 首启 60 日回补 + 连接池扩容 + ETF 筹码/量能（2026-12-25 晚）

用户确认按建议修复，并要求 ETF 也补筹码/量能结构。

- **空库首启 60 日**：`runtime_ingest` 新增 `backfill_days`（env `KAGENT_BACKFILL_DAYS`，
  默认 60，0=只补最新）和 `recent_trading_days` / `trading_days_after`。空库回补最近
  60 个交易日；已有库只补 `asOf` 之后的缺口；分钟分区已存在则跳过（断点续传）。
  状态新增 `backfillDays/daysTotal/daysDone/currentDay`；workers 默认 8。
- **池扩容**：`gateway.get_pool(name, size=N)` 对已存在的池调用 `ensure_size(N)` 原地补
  连接，修复发现股票池 size=1 把后续 8 并发锁成单连接；`_discover_universe` 改用
  独立 `universe-discovery` 池。
- **A+ETF 全市场**：`discover_etf_codes()` 取 `CATEGORY.ETF`（1841 只）；空库发现
  A+ETF，已有库 catch-up 也并入；ETF 分钟合并用 `fetch_minutes_day(..., merge=True)`，
  日线合并用 `ingest_daily(..., merge=True)`；`scripts/ingest_canonical.py` 增加
  `--etf-backfill N`，可跳过已并入的交易日。回填中修复：pandas 3 ArrowStringArray
  `str.match` 切片 UnicodeDecodeError（symbol 校验改 Python list）、旧时间列
  `dt.strftime` 的 OverflowError/SystemError（改 Arrow to_pylist 格式化）、坏
  Decimal 使整日写入失败（`_dec_vals` 写 NULL）。并发现 canonical 原 `12-03`
  仅 2 行、`12-21..24` A 股日线只在 `data_ingest_*`：补 12-03 全市场分钟、恢复
  12-21..25 全市场日线。
- **分时筹码切 canonical**：`chip_intraday` 改经 `kagent.data.api.load_symbol_day_frame`
  读 v_minutes；旧 `data/intraday` 路径删除；多日按旧→新算、last_close 取最新日。
  `volume_structure` 继续走 canonical，ETF 20 日基线现可用。
- **实测**：真实 2 日空库（隔离 env）A+ETF 7430 只成功，1,772,400 分钟行/日，
  daily=14,672；生产 12-25 catch-up 89.5s（分钟 1,782,240 行、日线 7,345），
  60 日 ETF 回补后 `asOf=2026-12-25`、730 日、968,002,080 分钟行、4,030,810 日线；
  510300 筹码 1d/5d 与 vol-structure（baseline 20 日）均可算。
- **测试**：定向 22 文件 **153 passed**；前端 56 passed、typecheck、build:electron 通过。
  新增/更新：池扩容、3 日回补计划、已有库只补缺口、交易日历、分钟/日线合并保留
  A 股、60 日窗口 count=65、ArrowString/坏 Decimal、chip 读 canonical；并更新 12-25
  日期敏感的原有断言（含 12-18 day_symbol_count 5583→7336）。

## D16-18 自动对账与门禁修复（2026-12-25 深夜）

用户要求直接修复上一轮深查发现的 P0：

- **到期验证改为“检查时点快照”**：`prediction_ledger` 新增
  `data/memory/prediction_snapshots.jsonl`（`KAGENT_PREDICTION_SNAPSHOTS_PATH` 可覆盖；
  测试用 `KAGENT_PREDICTIONS_PATH` 时自动落到同目录）。`evaluate_due` 在检查时点后
  首次 bootstrap 时捕获快照（宽限 600s，同一 `(as_of, slot)` 只记第一条，只存
  indexes/breadth/liquidity/size_bias/rotation 等检查所需的紧凑字段，不存 `_rows`），
  之后只用这份快照、并把检查时点本身作为 `evaluate_check(now=...)` 求值；晚到
  10:05/11:00 的行情不能改写 10:00 的答案。检查时点未捕获快照的预测在当日 15:05
  记 `expired`，不再拿晚到盘面补考；`stats()` 新增 `expired` 计数。
- **判定语义对齐生成器**（`judgements_parts/counterparts.py`）：J1 的多条证伪证据、
  J2 退潮的证伪与确认、J5 的两极证据各收进一个 `any`/`all` 复合检查，不再让
  “所有 confirm 点都命中”把退潮确认变成必须跌停 ≥97 才可能成立；仍有独立的
  confirm/falsify 点，`verdict_of` 的“多数证伪 + 全部确认”口径不变。
- **无人值守**：Electron 关闭窗口改为隐藏到托盘（真正退出用托盘菜单/`app.quit`），
  保证 pulse、收盘冻结与核对继续运行；打包版托盘菜单可勾选“开机自启（最小化到
  托盘）”（`--hidden`），不默认写注册表。
- **旧账只读**：移除“更多 → 证伪档案”旧 `VerdictLedger` 入口；旧 `/api/v2/verdicts/ledger`
  写接口返回 410；`memory_mirror` 在 `prediction_ledger.available()` 后不再向
  `verdict_log` 追加 eod seal（旧记录保留供迁移审计）。旧的 `journal` 15:00 job
  改接 `job_handlers.journal`（只触发复盘结算补算/留痕，不再默认跑旧 LangGraph
  `run_day`）；`/pulse` 的 `_trigger_selfcheck` 改读 `create_app` 留下的实例，
  修掉线上 `ImportError: cannot import name 'app'`。
- **门禁修复**：`ivchannel.backfill._run` 在标的清单为空时直接返回，不再进入
  finally 的“回补完成→重建基线/分钟复盘”（此前测试因此读生产 canonical，卡死
  且 2.7GB）；`minute_panel` 改走 `kagent.data.api` 公共入口（新增
  `minute_panel_rows/minute_ok_days`），并在 strict 研究入口剔除 `last_price<=0`
  的停牌/未上市 ETF 行。`test_shadow_live` 的 9 条 5 日真实回放/报告用例标
  `slow`（与文档里的分层一致，默认门禁不再被真实数据回放拖住）。
- **验证**：见 `docs/TESTING.md` 当前基线（2682 collected，默认跳过 11 条 slow/live）。
  前端 `npm run typecheck` 通过、`npm test` **58 passed**。定向：prediction ledger
  8、verification contract + persistence 26、verify timing 18、data-layer isolation
  + minute panel 6、scheduler/isolation/verdict 161、phase/runtime/app/live/desktop
  115 均通过。全量（`var/review_pytest_fixed_full2.log`）：**2658 passed / 12 failed /
  1 skipped / 11 deselected，17:41**；12 条失败是旧 `verdict_log` 自动结案用例没隔离
  session 共享的预测账本路径（预测文件已被其他用例创建 → 新口径生效 → 旧自动结案
  被有意停写），以及 `decision_audit` 11 处静默 except 未接 faults。已修：三个
  fixture 显式指向不存在的 tmp 预测文件；`decision_audit` 全部接 `faults.record`。
  修后重跑 `test_verdict_cause + test_verify_memory + test_verify_timing +
  test_silent_faults` → **71 passed**，`test_decision_audit + prediction_ledger +
  verification_contract + minute_panel + data_layer_isolation + backfill_symbols`
  → **33 passed**。未再重跑一次 18 分钟全量；重打本地包也留待提交前一起做。

## D16-19 按用户要求解除默认关闭的分配闸（2026-12-26）

用户问「是否具备主动发现可买入机会的能力」，说明后明确要求：
**「解除默认关闭的闸，不需要自动下单」**。只解除分配侧闸门，不做券商接入。

- **默认值改动**（`kagent/strategy/method_switches.py`）：三个**分配闸**
  `KAGENT_ALLOC_AUTOMATION`、`KAGENT_REGIME_TRUSTED`、`KAGENT_SETUP_ALLOC_ENABLED`
  的默认值 False → True。`automation_allowed()` 随之为 True，`apply_playbook_guard`
  不再把可开仓剧本无条件收起为 `研究观察 · 自动分配暂停`。
- **未动**：`KAGENT_IV_SCORE_ENABLED` 仍默认 False——它是给 setup score 的
  证据加分开关（H-004/H-005 未过样本外验证），不是分配闸；
  `KAGENT_STRENGTH_SHADOW` 仍 True。不接券商、没有任何下单路径。
- **仍可显式关回**：任一总闸设 `0` 即恢复研究观察态（收起新仓/纸面分配，
  保留持仓风险与观察）。这是安全边界，不是删掉。
- **不是保证买入**：闸门解除后仍要过市场状态（`regime.can_open_new` /
  `max_total`）、判断门控、剧本预算与单票上限、plan 可买性、7 道建仓确认闸。
  2026-12-25 快照的 regime 为「防御 · 赚钱效应消失」（`can_open_new=False`、
  `max_total=0`），所以当次仍是 NO_TRADE，这是行情判定而非方法闸。
  2026-12-28 起有新行情时各环节才可能给出计划/分配（纸面；非真实订单）。
- **测试**：`test_strength_guardrails.py` 改为断言默认开启 + 显式 0 可关回；
  `test_candidate_execution_l2.py` 的研究观察态用例改用显式 0 关回。
  定向：guardrails + candidate_execution_l2 + iv_evidence + candidate_radar
  → **45 passed**；action + buyable_funnel_wiring + strategy + paper +
  quant_hardening → **174 passed**。前端/桌面打包未重建。
- **全量回归**：`python -m pytest -m "not slow" -q`（日志
  `var/review_gate_unlock_pytest.log`）→ **2672 passed / 1 skipped /
  10 deselected，17:49**。后端已重启生效：`/api/v2/playbook` 的
  `method_guard.active=false`、switches 三个分配闸全 true；
  因 12-25 regime=DEFENSE（`can_open_new=false/max_total=0`），
  当前动作从「研究观察 · 自动分配暂停」变为「只处理持仓 HOLD_ONLY」
  ——这是行情状态判定，不是方法闸。

## D16-20 数据层切到 opentdxd + 精简 canonical catalog（2026-12-26）

用户要求在新分支上把外部 opentdx 替换进来试效果，清理、精简数据层，工作量不设限。

- **分支**：`refactor/opentdx-cpp-data-layer`（工作区原有未提交改动保留在同一快照）。
- **实时**：vendor 外部 `opentdx`（`unify/dual-server`，commit `5812523`）的 C++17
  服务到 `vendor/opentdx/`；`kagent/data/opentdxd.py` 管理子进程生命周期。
  默认 `--no-http` 只开 `127.0.0.1` 随机 TDX Socket 兼容口，语义缓存三层 TTL
  压到 1s；lifespan 启动/回收，`/api/v2/ingest/status` 增加 `opentdxd` 观测字段。
- **批处理隔离**：`canonical-ingest` / `iv-scan` / `iv-backfill` 三个命名池直连
  上游，不把海量一次性请求写进 opentdxd 的 DuckDB 状态库；其余走 daemon。
- **C++ 本地补丁**：新增 `--no-http`；`mini_json.hpp` + `codecs_mac_series.cpp`
  对 GBK 原始中文名做完整 UTF-8 安全序列化（含 overlong/代理区/NUL 控制字节），
  保留 `*_hex` 供协议重编码。修复前
  0x122e/0x122d/0x1218 落库报 `Invalid unicode`；修复后 10 个高层实时方法中
  9 个数据方法的返回与直连逐项一致，`server_info` 正常返回；冷启动 kline
  131ms，命中 TTL 后 <1ms。
- **历史**：删 `kagent/data/tdxview/`（data_service 1,257 + qlib 690 + bridge 323
  + init）与 `tdxview_bridge.py`，合并为 `kagent/data/catalog.py`（DataService
  只留 health/refresh/ohlcv(1D/1W/1M)/_query/_one/close）；列定义移到
  `kagent/data/warehouse_schema.py`。tdxview MIT 许可留在
  `kagent/data/LICENSE.tdxview`。
- **schema/数据口径**：`warehouse_tables.csv` 56→57 表（补
  `md.intraday_minute_meta`），`warehouse_fields.csv` 1,039→1,051；计数按
  Kagent 730 天仓库重建（非照抄外部 725 天）。`canonical_ingest` 现在同步补
  `ref.trading_session`；已补 2026-12-21..25 的 30 行（总 4,380）。
- **生命周期清理**：app shutdown 先 `stop_monitor()`（停 1s FastTicker 与告警
  轮询）→ `close_pools()` → `stop_opentdxd()`；`stop.ps1` 兜底停止
  `tdx_server.exe`。`BackfillWorker._run` 在已 `stop()` 时跳过最终
  `build_snapshot`/`minute_review`，避免关闭/测试后后台线程继续重建 20 天矩阵。
- **打包**：`kagent.spec` 增加 `vendor/opentdx/bin` → `_internal/vendor/opentdx/bin`；
  `stop.ps1` 保持 UTF-8 BOM；`frontend/src/api.ts` 的 `IngestStatus` 增补 `opentdxd`。
- **验证**：`tests/test_opentdxd.py` 单元 4 + live 1；数据相关 + bootstrap +
  packaging + silent-faults 64 passed；bridge/desktop/editions/live_v2 71 passed；
  `test_ivchannel + test_orchestrator_interrupt` 72 passed；后半 73 个测试文件
  1,301 passed / 9 deselected。`scripts.ingest_canonical --help`、`build_history_dataset
  --help`、`audit_data_capabilities --help` 冒烟通过；前端 `npm run typecheck` 通过。
  一次全量在 51% 时被旧 `BackfillWorker` 泄漏线程的 DuckDB 原生访问冲突打断；
  已加 stop 后跳过重建 + `KAGENT_API_TEST_MODE` 禁用真实回补线程的修复并重跑：
  `var/full_pytest_opentdx_rerun2.log` → **2,676 passed / 1 skipped / 12 deselected，
  14:47**（exit 0）。
- **口径边界**：外部 catalog 的视图写死绝对路径，不直接复制；`DataService` 的
  universe/search/因子查询已删除。最近 60 天 Kagent 自入库 meta 的 `pre_close/
  first_avg_increment_raw` 仍 NULL，opentdxd 的 canonical HistoryOrders 快路径
  会回退上游，未在本次伪装成已修。

## D16-21 全量统一 opentdxd / 移除 Python 直连旁路（2026-12-26 上午）

用户追问批量车道直连原因后明确要求：**统一走 opentdxd，全量语义缓存试试，
python 直连去掉**。

- **网关**：删除 `gateway.BATCH_POOL_NAMES` 与 `use_daemon` 参数；
  `canonical-ingest` / `iv-scan` / `iv-backfill` 与实时池一样走同一个
  opentdxd。`new_tdx_client()` 在 `active_endpoint()` 为空时调用
  `ensure_started()` 并始终带 `endpoint` 构造；daemon 不可用时抛
  `RuntimeError`，不再有无参数/直连回退。opentdxd 启动失败只记错误，由上层
  降级，不能悄悄绕过数据源。
- **opentdxd 模式**：删除 `KAGENT_OPENTDX_DAEMON=0` 回退与
  `KAGENT_OPENTDXD_MODE=relay` / `--forward-ephemeral` 分支；daemon 恒为
  semantic，仍只开回环 Socket（HTTP 默认关闭）。TTL 保持 1s。
- **脚本**：audit_data_capabilities / backfill_dataset_names /
  build_history_dataset / build_shares_snapshot / probe_mcp_live(2) 的
  `TdxClient()` 直连全部改为 `gateway.new_tdx_client()`；运行时已无
  `TdxClient(` 直连上游实例（仅 gateway 带 endpoint 构造）。
- **测试**：`test_opentdxd.py` 改断言所有命名池都走 daemon、daemon 不可用时
  fail-closed、显式 endpoint 来自 opentdxd、HTTP 开也不会打开 ephemeral；
  `test_tdx_pool.py` 删掉“旧版零参 TdxClient 回退”用例；`test_vendored_opentdx.py`
  改用 fake active_endpoint 并断言 `_endpoint`。live 测试不再对比 Python 直连。
- **实测（隔离临时状态库）**：canonical-ingest 历史分时 240 点、iv-scan
  实时分时 240 点、iv-backfill 历史分时 240 点均经 semantic opentdxd 返回，
  daemon 日志 0 FAIL，state.wal 约 128KB（3 份文档）。
- **明确代价**：全量语义缓存下 `canonical-ingest` 数万到数十万历史 key 会写入
  DuckDB 状态库，显式历史日期 finalized 不 prune；`iv-scan` 每轮约 5,500 只
  也会持续写。单连接全局锁会与实时请求竞争、state DB 会增长；需要监控磁盘并
  安排收盘/维护窗口，这是用户选择该模式的直接代价，不再用直连旁路规避。
- **收尾**：`app` 退出顺序改为先 `stop_auto_ingest` / `_iv_shutdown` /
  `scheduler.stop`，再停 monitor / 关池 / 停 daemon，避免全量模式下退出阶段
  后台线程把 daemon 自动拉起；`opentdxd.status()` 增加 `stateBytes/stateWalBytes`
  供监控。全量回归：**2,678 passed / 1 skipped / 12 deselected，17:56**，exit 0
  （`var/full_pytest_unified2.log`）。

## D16-22 方案 A：结构化语义应答去掉 C++ 装配 + Python 二次解析（2026-12-26 中午）

用户选择「方案 A」：在现有回环 Socket 上加结构化语义应答，不做 HTTP 迁移。

- **协议**：Python 在普通 10B 请求头里发 msg `0x7FFE`，body 为
  `[0x7FFE][原始 TDX 请求帧]`；C++ 原 Socket 入口识别后调用
  `SemanticService::handle_extra(..., structured_only=true)`，以
  `b"TDXJ" + uint32 长度 + JSON envelope` 回包（同一 Socket，不新增端口）。
  JSON 复用已解析的 `document_json`；未覆盖的协议继续走旧 TDX 帧。
- **C++ 去重**：`try_extra_ready` 的 structured 分支不再 `json_parse +
  codec.build`；`refresh_extra` 落库后用内存 `document` 直接应答，不再
  lookup/parse/build 回读；NoCache 分支 structured 也跳过 build。旧 binary
  API 默认参数 `false`，行为不变。
- **Python**：`Transport.send_structured` 负责 8B 结构化头；`BaseClient.
  call_structured` 更新心跳并取 `document`；`MacClient` 增加
  `structured_docs` 分支，覆盖 9 个 Kagent 实际使用方法及分页/校验：
  `stock_kline / stock_tick_chart / stock_auction / stock_board_list /
  stock_board_members / stock_belong_board / stock_capital_flow /
  stock_quotes_fields / stock_symbol_info`。适配器在
  `opentdx/client/structured_docs.py`，把 `*_hex` 按 GBK 还原、market 还原
  枚举、股本单位按 `×10000`、`SymbolInfo` padding 字段解码，返回与旧
  parser 逐项相等。`gateway.new_tdx_client()` 传 `structured_docs=True`。
- **验证**：临时 daemon 下 new/old 客户端对 11 组调用（含 tick 实时/历史、
  HANDICAP）逐项相等；分页 kline 750、boards 200、members 100、quotes 81
  也相等；`tests/test_structured_transport.py -m live` 通过。
- **性能实测（warm median）**：kline 0.66→0.68ms、tick 1.83→1.73ms、
  members 2.33→1.43ms、boards 0.74→0.72ms、quotes 0.66→0.62ms、info
  0.56→0.61ms 等；整体基本持平（JSON 解码+适配器成本接近旧的 build+parse），
  目标是消除重复协议转换而非速度大改。`server_info` 未结构化，仍走旧帧。
- **全量回归**：**2,682 passed / 1 skipped / 13 deselected，17:21**，exit 0
  （`var/full_pytest_structured.log`；新增 4 个适配器单测，live 对账 1 个
  默认 deselect，已用 `-m live` 单独通过）。
- **收尾清理**：结构化应答的 JSON 拼装在 `main.cpp` 抽成 `build_structured_reply()`（不再堆在 `handle_client` 主循环）；删除未用 `_f32` 参数/导入、`test_tdx_pool` 遗留导入，新建/测试文件做 ruff 导入排序；移除 `var/structured_shapes` 与 `bin/obj` 临时产物。结构化对账 live 再次通过。

## D16-23 彻底精简：删除 Python opentdx/opentdx_protocol，请求构造迁入 C++（2026-12-26）

用户要求「彻底精简」：不能只去掉响应二次解析，要把请求构造也搬进 C++，让 Python
只传方法参数，Python 协议包退出运行时与打包。

- **C++ 方法级 RPC**：新 msg `0x7FFD`，body = JSON
  `{"method":"stock_kline","params":{...}}`；`main.cpp::build_method_reply()` 负责
  9 个方法的原始 TDX 请求装配（参数/位图/GBK code 补零），再走
  `SemanticService::handle_extra(..., structured_only=true)`，以 `TDXJ` JSON 返回。
  覆盖 stock_kline / stock_tick_chart / stock_auction / stock_board_list /
  stock_board_members / stock_belong_board / stock_capital_flow /
  stock_quotes_fields / stock_symbol_info；分页和适配仍在 Python。
- **Python 瘦客户端**：`kagent/data/semantic_client.py::SemanticClient` 只做
  JSON-RPC + socket 生命周期 + 分页 + 调用本地适配器；`gateway.new_tdx_client()`
  返回它。`kagent/data/semantic_adapters.py` 承载 JSON→旧返回形状；本地
  `kagent/data/enums.py`（原 const）与 `kagent/data/fields.py`（原 bitmap/字段常量）
  替代协议包；所有 kagent 模块改从本地 enums/fields 导入。
- **删除**：整个 `opentdx/` 与 `opentdx_protocol/`（约 4,200 行 Python）、
  `tests/test_vendored_opentdx.py`、旧 `scripts/probe_mcp_live*.py`；pyproject
  去掉 `click`/opentdx 包声明与 package-data，kagent.spec 去掉 collect_all /
  collect_submodules("opentdx*") 收集。
- **健康探活**：`health._probe_live()` 从 `server_info()`（旧 Python parser）改为
  `stock_symbol_info(MARKET.SH, "000001")`（结构化方法）；未支持的其他旧方法不再
  在运行时提供。
- **脚本/data**：audit_data_capabilities 去掉 transaction 探针；build_history /
  build_board / build_shares / backfill_names / fixture recorder 改本地 types +
  new_tdx_client；`scripts/probe_mcp_live*.py` 删除并更新 README。
- **测试**：structured adapters 测试改为导入 kagent.data.semantic_adapters；
  live 改为 SemanticClient smoke；opentdxd 测试去掉 TdxClient/MacClient；
  data_layer 隔离白名单允许 kagent.data.enums/fields（公开协议类型）。
- **验证**：C++ 重编译通过；方法级 RPC 新客户端对 9 个运行时方法逐项通过
  （K线/实时与历史分时/竞价/板块列表/成分/所属板块/资金流/报价/个股信息）；
  `tests/test_structured_transport.py` 与 `tests/test_opentdxd.py -m live`
  通过；全量回归 **2,678 passed / 1 skipped / 13 deselected，18:23**，exit 0
  （`var/full_pytest_no_opentdx2.log`）。

## D16-24 清理多余代码、脚本、文档、截图（2026-12-26 下午）

用户要求「清理多余代码、脚本、文档、截图」。原则：只删无入口 / 已落地 / 已被新链路取代
的内容；运行时必需数据与 README 用图不动；过程决策留在本文件。

- **死代码**：删除 `kagent/live/discussion.py`（旧模板讨论，无生产 importer；
  `tests/test_live_v2.py` 两条同步删，api 里 `discussion: []` 兼容字段保留）。
  删除 16 个全仓零引用 helper（`_public_snap` `_round4` `is_limit_price_settings`
  `_round_price` `reset_rotation_analyst` `_snapshot_note` `_fmt_num` `_hm`
  `_load_for_write` `_resolve_bar_index_deprecated` `_ret_from_entry` `_repo_root`
  `coverage_to_json` `_norm_code` `_exclude_byte` `_PoolLike`）。清掉 kagent 内
  F401/F841（未用局部变量删整句而不是留空表达式），
  `ruff check kagent --select F401,F811,F821,F841` → 0 error。
- **修清理残留 bug**：
  - `/api/v2/trade-types` 的 `regime_factors` 从已不存在的 `kagent.strategy` 改回
    `kagent.live`（此前 `except` 吞掉 ImportError，`light={}`，streak/persist 恒空、
    LIMIT_UP 恒不成立）；
  - `kagent.spec` 删 3 个已删除的 tdxview hiddenimports（`tdxview_bridge` /
    `tdxview.data_service` / `tdxview.warehouse_schema`）；
  - `start.ps1` 依赖探测 `opentdx` → `duckdb`（否则干净环境永远探测失败）；
  - `scripts/build_win.ps1` 打包冒烟从 `_internal/opentdx*` 改为校验
    `_internal\vendor\opentdx\bin\tdx_server.exe`；
  - `tests/test_iv_infer.py` 去掉注入仓库外 `../../opentdx/scanner` 的 sys.path；
  - `scripts/calibrate_iv_rules.py` 补 `SEMANTIC_SIGN` 导入（原 F821）。
- **脚本**：删除 17 个一次性 / 已落地 / 坏脚本：`a2_invalidate` `g5_cache` `h1_auc`
  `i1_hist` `shot_ui` `docs_metrics` `verify.ps1` `mock_llm_server` `ornith_ask`
  `pilot_intraday_loop` `check_regime_parity` `eval_volstructure` `feedback_cleanup`
  `rebuild_calibration` `rebuild_review_actuals` `calibrate_regime`
  `backfill_dataset_names`；删除 `tools/backfill_iv.py`、`tools/simulate_shadow.py`。
  `test_gate.py` 去掉 docs_metrics 步骤并重编号 1/7..7/7；`scripts/README.md` 按现存
  脚本重写。保留 `iv_evidence_value.py`（`calibrate_iv_rules.py` 依赖它）。
- **文档**：删 `docs/DATA_FLOW.md`、`docs/MARKET_DATA_PATH.md`、
  `docs/architecture/*.png`（均已被 DATA_LAYER 取代 / 图仍画旧 opentdx）；
  `ARCHITECTURE_MAP.md` 重写为清理后的目录/运行链；同步
  `INDEX` `README` `PRODUCT` `CLOUD` `DATA_SOURCE_CAPABILITIES`
  `FORWARD_EVALUATION` `frontend/README` `TESTING` `DATA_LAYER`。
  保留 `docs/ui-shots/`（README 用图）、`docs/spec/`（历史计划存档，`plan_refs` 与
  `test_plan_refs` 守卫）、`docs/contracts/`、`CAUSAL_LINKS`/`STRATEGY_LIBRARY`。
- **前端**：删 7 个无引用 / 已失效脚本（`cdp-shots` `check-1366`
  `check-desktop-window` `gen_ui_proposal` `proto-shot` `smoke` `ui-audit`），
  `package.json` 去掉 `check:desktop`，`TopBar.tsx` 注释同步。保留 npm test /
  typecheck / 构建 / readme-shots / ui-hierarchy / ui-review / frontend-smoke-*。
- **截图 / 临时产物（未入库）**：删 `var/` 下评审截图（clarity-phase-*.png、
  clarity-ui-initial.png、ui_decision_audit_wide.png、agent_review_*_png、
  time_segments_review_png、3 份 review md）、`var/` 临时库/探针/日志、
  `frontend/var/` 3 张 png、`__pycache__`、`.pytest_cache`、`.ruff_cache`、`build/`、
  `vendor/opentdx/bin/obj`，合计约 207MB。保留 `var/iv`、`var/iv_snapshot`、
  `var/minute_review`、`var/forward_baseline_eval.json` 与 data 全部运行数据。
  **未动**（需用户确认）：`dist/`（约 17GB，12-25 旧包 + 与 Kagent-local 同哈希的
  backend 中间副本）、`var/warehouse_backup_20261225_pre_etf`（4.6GB，无文档说明
  可删）、`data/cache`（运行中 opentdxd 在用）、`frontend/node_modules`（dev 进程在用）、
  `.dsh`、`docs/spec` 历史存档。
- **验证**：默认后端全量 2674 passed / 2 failed / 1 skipped / 13 deselected；
  2 条失败是 apply_patch 剥掉 `start.ps1` 的 UTF-8 BOM（`test_bootstrap`），
  补回 BOM+CRLF 后 `tests/test_bootstrap.py tests/test_console_encoding.py`
  13 passed → 2676 passed。随后清 F841 又跑了相关目标回归 **450 passed /
  1 deselected**（action / entry_gate / fills / iv_evidence / self_context /
  watchlist / live_v2 / history_memory / iv_infer 等）。当前收集 **2690**
  （2677 selected）。前端 `npm test` **58/58**、`npm run typecheck` 通过；
  `gen_types --check`、`strategy_library --check`、`causal_links`、
  `plan_refs --check` 均通过。
