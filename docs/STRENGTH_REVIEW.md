# Kagent 强弱判断方法与理论依据回顾

> 审计时点：2026-12-17 16:24（收盘后）。对象：当时工作树中的代码、当前快照与 `DECISIONS.md` / `STRATEGY_LIBRARY.md`。
> 本文是方法审计，不是投资建议，也不改动任何判定或阈值。

## 0. 结论先行

1. **项目没有一个统一的「强弱」变量，而有四套不同的强弱：**
   - 市场结构：`classify_structure` 的中文结构标签；
   - 策略状态：四因子 `regime` 的 `STRUCTURE/TREND/DEFENSE/ROTATION`；
   - 板块强弱：`rotation.strong/weak` 与 `theme_lines`；
   - 个股强弱：`leaders`、观察池角色、`focus`、候选模板的 `score`。
   它们经常不同向。以 16:24 的快照为例：结构是「撤退」、情绪是「cooling」、量能 `0.89x`（`NEUTRAL`）、策略 `regime=TREND, score=-0.08`、最终 `CONFIRM_ONLY / max_total=8.7%`。这不是必然矛盾，但不能把它们混称为「市场强/弱」。

2. **工程上最扎实的是数据留痕和风控，不是强弱预测。** 涨停价优先用交易所限价、炸板率分母只取触板样本、缺数返回 `None`、判断卡冻结、回放与账本、按日聚类置信区间等，都是正确方向。

3. **多个关键实现与其文档口径不一致，已足以否定「实盘 regime 已按回测同样口径计算」这个前提：**
   - 连板高度：实盘 `max_streak()` 返回「连板数 − 1」，历史数据集返回真实连板数；同一输入在两边差一档。
   - 龙头集中度 `dominance`：实盘的分母是**全 A 成交额**，回测的分母是**涨停池 ∪ 当日涨幅前 50 的候选池**；当前快照复算分别为 `0.65%` 和 `19.99%`。
   - 概念持续度：实盘把日 K 倒序后求收益，回测按时间正序且**不含当日**；实盘还多算当日。已用最小例子复现（**更正：必须用 `top_n=1`**；默认 `top_n=8` 时 8 个零涨幅概念会以并列名次进入命中分母，旧/新都约为 0.25，不能用作复现）：一个每天 +10% 的强概念、其余持平，按定义应得 1.00，实盘旧函数得到 0.0。
   因此，**净 R −0.1024 之类的回测结论，不能直接解释或背书现在 live 的数值和仓位。**

4. **「龙头」仍是多套并存的定义，且当前实时数据中已经自相矛盾。** 规则角色把 **鸣志电器**（2 连板）判为龙头、把 **光库科技** 判为中军（未涨停中成交额最大）；但判断卡证据、竞价面板、阶段分析仍直接把 `leaders[0]`（成交额最大、当前 0 连板的光库科技）写成「龙头」。`snap.leaders` 本质是「涨停或涨幅≥9% 的成交额榜前 26，再按热概念筛出的展示名单」，不是龙头名单。

5. **量能方法有正确的内核，但主行情量能比在盘中缺时间归一。** `liquidity.ratio` 用当日累计成交额除以前五个完整交易日均值，阈值 `≥1.15 扩张 / ≤0.85 收缩`，未见同一时刻基线。收盘后没问题；盘中若用当日未完成日 K，早盘几乎必然判「缩量」。项目内部已有一个更正确的「同时点基线」体系（5 分钟量能结构、scanner_core），但两者没有统一，且都有样本外失败记录。

6. **LLM 的输入很丰富，输出有防编造校验，但「反馈」不是闭环。** 单票 LLM 能看到规则结构、情绪、分时强弱、未校准规则概率、历史自己的话、持仓等；返回 `action/confidence/p_bull/plan/falsify`。这些结果只被展示、记忆和再喂给 LLM，**不进入** `plans/allocations/凯利/7 闸`。且人工分析不写信号账本；自动写入的账本行在当前数据里 186 条全为 `avoid`、`entry_hint=0`、无结算结果。系统学到的只是「自己说过什么」，几乎没有「说完之后发生了什么」。

7. **实证结论仍是：没有通过预注册样本外检验的强弱 alpha。** H-001～H-009 中八条已 rejected（其中 H-005 是规则方向检验，不是交易假设）；唯一未 rejected 的 H-004 只是 3 天、与校准同数据的 provisional；5 分钟量能结构两个主假设 holdout 均失败。`confidence` 是公式分，不是概率。项目自己的 README 也写明回测净期望为负。

一句话：**当前系统适合当「有证据链的复盘和纪律工具」；其强弱标签可以描述盘面，不能当作经过验证的预测或胜率。**

---

## 1. 先把「客观事实」「规则构造」「主观判断」分开

### 1.1 客观输入与可复核事实

这些是行情/账户原始事实，或无需解释就能由原始事实直接算出的量：代码、名称、昨收、OHLC、成交额、换手、量比、5/20 日涨幅、市值；涨停/跌停价与是否收在限价、触板/炸板；上涨/下跌/平盘家数、涨跌中位数、成交额及其五日倍数；指数涨跌幅、MA20 偏离；连板数、首封时间；所属行业/概念；持仓成本、股数、T+1 可卖状态。

但「客观」不等于「无口径风险」：主力净流入来自供应商，D15-23 与同花顺 25/25 不一致且有 1 只反号；`vol_ratio` 的供应商算法未在仓库内定义；`theme_lines` 的可交易性判断在概念线里用 `close/high ≥ 0.999` 猜涨停，而不是用交易所限价。因此这些应叫**可复核数据输入**，不能叫无误差的真相。

### 1.2 规则构造出的指标（可复现，但定义和阈值是人定的）

| 输出 | 实际定义（当前代码） | 下游影响 |
|---|---|---|
| `breadth` | 全 A 家数/占比；`fail_rate=炸板/(涨停+炸板)`；晋级率、亏钱效应来自昨涨停池 | 规则结构、卡片、L2 角色、LLM 事实表 |
| `liquidity` | 当日沪深成交额（指数日 K 口径）/ 前 5 日（指数日 K）均额；`≥1.15` 扩张、`≤0.85` 收缩 | J1/J3 方向分与置信度、模板、LLM 叙述 |
| `size_bias` | 中证1000 − 上证50 当日涨跌幅；`±1pct` 为界 | J1/J4、LLM |
| `structure` | `classify_structure()` 的中文标签（见 §3.1） | 提示、Phase 模板、叙事；不是 `regime` |
| `sentiment` | 晋级率、亏钱效应、炸板率、连板高度等五阶段规则 | 自持上下文、LLM、UI；不直接进仓位 |
| `rotation` | 板块净涨停数 → 板块涨跌幅 → 两极/轮动 | 轮动卡、LLM、观察 |
| `leaders` | 涨停或涨幅≥9% 的成交额前 26，再取热概念成员前 8 | 计划只取前 3；观察池取前 6 算角色；但很多文案仍用 `[0]` |
| 角色 | 局部池内：涨停连板最高=龙头、最早封板=先锋、未涨停成交额最大=中军（题材线却是**市值**最大=中军） | 观察池、告警、题材线、聚焦 |
| `focus` | 观察名单内：加速上涨 `accel` 或线内引领 `lead`，剔除涨停，按手写加权取前 12 | 只读优先级；不进买入 |
| `alternatives/setups` | 热门前二概念全量成员的过滤 + 两模板 + RR≥2 + score | 候选雷达、L2 计划（只有条件允许时） |
| `confidence` | 有符号方向分绝对值映射到 0.30–0.90；`stance` 再看方向与阈值 | 判断门控、凯利折扣 |
| `regime.score` | 四因子加权（持久 40% / 集中 30% / 连板 20% / 龙头集中 10%） | `can_open_new`、`max_total` |

`regime` 的权重理论上还可由 `factor_weights` 和挂载顾问的 `weight_bias` 改写；审计时 `factor_weights` 为基线 40/30/20/10，顾问为 `neutral` 且 `mounted=false`，`review_weights` 因 9/20 样本被闸门拦住。当前没有生效的自适应调权，下面评价的是这套基线。

### 1.3 主观判断

- **LLM 文本与数值**：`action`、`confidence`、`p_bull`、结构/背驰/资金解读、多空因素及权重、目标价、止损、RR、`kelly_pct`、`falsify`。
- **手写权重与阈值的语义选择**：如 50/40/20 的聚焦分数、资金/量能/位置 45/30/25、各 `_signed` 的跨度、0.60 门控线。它们不是从数据拟合出来的概率。
- **「龙头」「主线」「强势」「加速」「承接」「退潮」这些词本身**：是对行情的解释，不是观测事实。当前实现把它们操作化了，但操作化不等于定义正确。

### 1.4 谁真正影响「该不该做、做多少」

```
service 快照
  ├─ 涨停/宽度/量能/结构/情绪/轮动 ─┐
  ├─ leaders → 计划前 3 只 ───────────┤
  └─ 热概念成员 → selection/setups ───┤
                                      ▼
             4~5 张规则判断卡（stance + confidence）
                                      │
                     gating（否决/观望/冲突）→ factor
                                      │
              strategy.regime（四因子、能否开新仓、预算）
                                      │
                actionability / 凯利 / build_playbook
                                      ▼
                      plans / allocations / 纸面
```

- `focus`、`watch_archive`、`slot_conclusion`、`minute_review`、`volume_structure`、`self_context` **均不直接改**上面的分配链。它们只改 UI、提示和 LLM 输入。
- 单票 LLM 与 LLM 叙述/阶段分析也不在该链上。**真正决定仓位的主要是规则卡、门控、regime、可买性和凯利。**
- `score` 与区间证据有例外：它们只「排序」，但排序会决定 L2 取哪 10 只，因此不是纯展示。

---

## 2. 逐题回答

### 2.1 龙头怎么认定

#### 现在的实际口径

1. `service._build_snapshot` 先选「非北交、非 ST、涨停或涨幅≥9%」的成交额前 26；再用这 22～26 只是否属于当前热概念筛出最多 8 只，**按成交额降序**放进 `snap.leaders`。[service.py:944](../kagent/live/service.py#L944) [service.py:1033](../kagent/live/service.py#L1033)
2. 观察池只用 `leaders[:6]`，再用 `roles.assign_roles`：
   - 龙头 = 这批涨停股里 **boards 最大**，同高取成交额最大；
   - 先锋 = 其余涨停股里首封最早；无时间取涨幅最高；
   - 中军 = 未涨停中 **成交额最大**；
   - 其余跟风/观察。[roles.py:125](../kagent/live/roles.py#L125) [watchlist.py:35](../kagent/live/judgements_parts/watchlist.py#L35)
3. 题材线有两套：市场线在成交额前 N+涨停+高换手池上聚类；概念线在热概念各自前 60 只成交额股里聚类。线内龙头 = **线内涨停且连板最高**；但题材线的中军定义是「**市值最大**且未涨停」，与观察池的「成交额最大」不是一个口径。[theme_lines.py:242](../kagent/live/theme_lines.py#L242) [theme_lines_source.py:536](../kagent/live/theme_lines_source.py#L536)
4. `focus` 的「引领」直接使用题材线的角色名单。[focus_watch.py:93](../kagent/live/focus_watch.py#L93)
5. 但 `cards.py` 的 `lead=leaders[0]`、`action.py` 的计划只遍历 `leaders[:3]`、`analyst.py`/`discussion.py`/`api.auction_panel` 的「龙头」也仍取 `leaders[0]`/前 3。它们**没有**走 `roles._leader_of()`。[cards.py:83](../kagent/live/judgements_parts/cards.py#L83) [action.py:350](../kagent/live/action.py#L350) [auction.py:295](../kagent/live/auction.py#L295)

#### 这定义正确吗

**作为「局部池中的连板高度标签」可接受；作为「全市场龙头」不正确。**

- 候选集先按成交额截到 26，再按热概念和成交额筛到 8。真正最高连板的小成交额股可能根本没进来。观察池的「龙头」其实只是这 6 只里的龙头。
- 「连板最高」是情绪高度/接力身位的代理，不是产业龙头、资金龙头或领涨核心。股价连板可能是小盘、低流动性、事件驱动；把它当全市场龙头需要额外证据（成交额、换手、首封、开板次数、板块宽度、持续性）。
- 「同高取成交额最大」「最早封板=先锋」「成交额或市值最大=中军」都没有回测或外部证据；只是一组直观启发式。
- 最能说明问题的是当前快照的并行输出：**观察池 L2 明写 `鸣志电器 龙头 2 连板 / 光库科技 中军`，同一页判断卡证据却把 `光库科技` 标为「龙头强度」，且它 `boards=0`、未涨停。** 这也是为什么用户会看到「龙头反复跳」的另一种残留：不是列表位置，而是不同模块各取各的「龙头」。

**建议：**作废 `leaders[0]=龙头` 的所有文案与验证；只保留「局部池 leaders」与「题材线角色」两类明确定义；要做全市场龙头，必须从**全部涨停池**按连板/首封等规则重算，并显式说明这是「情绪龙头」而非「产业龙头」。

---

### 2.2 关注标的怎么筛选

这里至少有五套互不等价的名单，必须分开看：

| 名单 | 选入方法 | 是否决策入口 |
|---|---|---|
| **观察池 L2** | `leaders[:6]` 按角色排序；不是全市场扫描 | 用于展示、告警；**不直接开仓** |
| **自选 watchlist** | 用户手工加入 ≤20 只；规则只负责何时复算 | 用户关注，不入规则分配 |
| **聚焦 focus** | 观察名单（L2 + market leaders + 题材线龙头/先锋/中军）中：未涨停，且 `accel` 或 `lead`；按 `score=50*accel+40*lead+min(chg,20)` 取前 12 | **只读排序**，不改剧本/仓位 |
| **selection 替代候选** | 热门前二概念真实成员 ∩ 快照候选池；排除 ST/北交/涨停/开板；成交额≥2亿、量比≥1、5日涨幅<20%、当日涨幅<涨停幅×55%；按资金 45% + 量能 30% + 位置 25% 取前 5 | 展示候选；不直接分配 |
| **entry_setups 模板** | 只评估热门前二概念成员（≤2000 全量档）；中军蓄势 / 回踩确认；RR≥2；按 score 排全部 | **候选雷达/R2**；条件允许时 top10 进 plans |

细节：

- 聚焦「加速」= `chg≥3% 且 vol_ratio≥1.3 且 close/high≥0.97 且 chg−chg_5d/5≥1.5pct`；「引领」= 所在线涨幅≥3% 或 `heat_trend=up`，且角色是龙头/先锋/中军。[focus_watch.py:141](../kagent/live/focus_watch.py#L141)
- 聚焦明确排除了所有 `is_limit_up`；缺 `chg_5d` 被 `_f()` 当 **0**，会把普通涨幅高估成「加速」——文档已承认。[focus_watch.py:151](../kagent/live/focus_watch.py#L151) [FOCUS_WATCH.md:100](FOCUS_WATCH.md#L100)
- **`lead` 的「中军」大面积不可达：** 概念线 `roles = [r for r ... if role in (龙头,先锋,中军)][:2]`；`assign_roles` 的返回顺序固定为龙头→先锋→中军→跟风，所以只要一只有先锋，中军必被切掉。当前 15 条概念线中 9 条只剩「龙头+先锋」，只有 6 条出现中军。此外概念线的涨停身份用 `close/high≥0.999` 猜测，可能把只是收在最高价的非涨停股当涨停，进而影响角色。[theme_lines_source.py:514](../kagent/live/theme_lines_source.py#L514) [theme_lines_source.py:537](../kagent/live/theme_lines_source.py#L537)
- **概念线的稳定性是常数 1.0**，不是按历史簇计算的；`heat_trend` 只给主组。`style_shift` 的「稳定性≥0.6」因此对概念线几乎恒真。当前 15 条概念线的 `stability` 全部为 1，cohesion 却只有 0.167–0.402。[theme_lines_source.py:563](../kagent/live/theme_lines_source.py#L563) [theme_lines.py:58](../kagent/live/theme_lines.py#L58)
- **中军蓄势**：未涨停/未开板，2%≤chg<涨停幅×55%，量比 1.2–3.0，主力净流入>0，市值≥30亿，成交额≥2亿，RR≥2，止损=max(6% 或当日最低，取更远)，目标=前高/涨停价中更近者。[entry_setups.py:80](../kagent/strategy/entry_setups.py#L80)
- **回踩确认**：距前 20 日高点（不含当日）回撤 3%–12%，未涨停，当日 >−6%，量比≤0.8，RR≥2，止损= max(3% 或当日最低，取更远)；缺 `dd_20d` 或日 K 就淘汰。[entry_setups.py:433](../kagent/strategy/entry_setups.py#L433) [entry_setups.py:543](../kagent/strategy/entry_setups.py#L543)
- 模板缺少主力资金时中军仍可能通过，资金分记 0（不是缺失中性）；缺市值则实盘淘汰。这个区分在 D15 修过。

**正确性判断：**漏斗的接线、可成交性、赔率门槛在工程上明显比旧版好，且「能买到」是硬约束是对的。但「关注谁」仍是**多重、局部、手写且未标定的排序**。focus 只依赖已进入观察名单的票，无法发现新龙头； `accel` 也没有相对市场/板块超额、波动率或流通市值调整，牛市中普涨股和强势股不分。

---

### 2.3 量能怎么判断

项目至少有五套量能算法，阈值不一致是常态，不是例外：

| 层面 | 实际算法 | 阈值/用途 | 评价 |
|---|---|---|---|
| 市场量能 `liquidity.ratio` | 当日沪深成交额（指数日 K 口径）/ 前 5 个交易日**全天**均额；即 `daily[-1].amt_total_yi / mean(前5日)` | ≥1.15 扩张，≤0.85 收缩；J1 方向权重 35%，J3 置信度权重 85%；Phase 模板按 <1 说「量能不足」 | 收盘后合理；**盘中分母是完整日均，分子是当日未完成 bar，没有同时点归一**；阈值未标定。还把 0.89 标 NEUTRAL，却同时在 J1 里作负分、模板说「不足」。 |
| 个股量比 `vol_ratio` | 供应商直接给；回测里用「当日总量 / 前5日均量」近似 | selection 过滤≥1、评分峰值 2.5；中军 1.2–3.0、峰值 1.8；回踩≤0.8；focus≥1.3 | 同一量比在不同模块有不同健康区间；供应商口径未定义，回测是全天的，盘中是否同时点不明。 |
| 日 K 事实 | 最新一根量 / 前 5 根均量 | 仅给 LLM 描述 | 有意义，但也是全天口径。 |
| 5 分钟量能结构 | 1 分钟→5 分钟桶；差分 VWAP 定方向；上涨/下跌桶**每分钟量**比；相对该股过去 20 天**同一 5 分钟桶**的均值/标准差；位置截至昨日 | z、倍数、效率；v1 `ratio=1.25` 等为未校准启发式 | 方法论最正确的一支：避免早盘量密度、区分绝对放量 vs 仅相对占优。但只有总成交量，没有主动买卖方向；**pilot + 38 日 OOS 均失败，display-only**。 |
| scanner_core 区间量能 | 同一区间历史同时点均值/方差、z=Δ/σ；σ 用 √Σσ² 合成；n_valid<5 不出方向 | z≥1.5 放量、≤−0.8 缩量、≥2 超放量；`thresholds.yaml` 明写 `calibration.status: uncalibrated` | 基线方法严谨；但所有阈值是初始猜值，规则方向又被 H-005 部分推翻。 |
| 竞价量比 | 上一次竞价保存量作分母算出的 `vol_ratio`；但 `auction_verdict` 恒返回「缺昨日同期竞价量」，且判定分支完全不看这个字段 | 阈值 1.2 | **接了口径但没进判定**；「竞价三看」实际只有高开家数、龙头高开、追高上限。 |
| 做 T/诱多诱空 | 当前点量 / 前一点量；T 偏离要求 3–5%、量能衰减 | 衰减越多分越高 | 用瞬时相邻分钟量，噪声大；没有同时点基线。 |

证据：[service.py:393](../kagent/live/service.py#L393)、[service.py:1136](../kagent/live/service.py#L1136)、[cards.py:478](../kagent/live/judgements_parts/cards.py#L478)、[entry_setups.py:358](../kagent/strategy/entry_setups.py#L358)、[volume_structure.py](../kagent/live/volume_structure.py)、[scanner thresholds](../kagent/scanner_core/config/thresholds.yaml#L5)、[auction.py:311](../kagent/live/auction.py#L311)、[api.py:1946](../kagent/live/api.py#L1946)。

#### 理论依据与问题

- 「量价确认」「放量突破更可信」有合理的行为金融和微观结构基础，但**成交量是结果，不是独立的因果信号**；高量既可能是承接也可能是派发。没有买卖方向时，「上涨桶量/下跌桶量」只能说明同向价格运动的成交量，不可称「资金承接」。
- 正确做法是同时点、同资产分布标准化；scanner 与 5 分钟结构已这样做，市场量能没做。**这是当前最值得先修的计量错误。**
- 绝对量有规模/时段/波动率偏差；`liquidity.ratio` 已按自身 5 日平均，但仍是全市场同分母，不同日子成分结构、北交所纳入、节假日前后都不可比。`amt_total` 来自沪深指数日 K，展示 amount 来自全 A（含北交），两者也非严格同源。
- 阈值是从语义或少量案例拍的。`D15-32` 明确说 `1.25/0.80/0.50` 是未校准；`thresholds.yaml` 全表 `uncalibrated`。

**结论：**量能判断里最正确的部分是「同时点 z / 相对同资产历史 / 区分绝对放量与相对占优」；最弱的是市场量能盘中口径、供应商量比未定义、及同一个量比多套阈值。量能结构目前不能作为正向预测，连其作者都把它限定为 hypothesis。

---

### 2.4 分析给 LLM 什么，LLM 回馈了什么

#### A. 单票 `StockAnalyst`（思考量最大，也最像「交易建议」）

**输入事实表**（`build_stock_facts` + `self_context.to_fact_lines`）：

1. 行情：现价、涨跌、昨收、开高低、成交额、换手、量比、当日/5日主力；
2. 日 K 最近 30 根（开收高低量）、MA5/10/20 偏离、区间分位、今日量/前 5 日均量；
3. 缠论简化日线：走势、最近中枢、最新笔、背驰、买卖点；55/233 均线与 ABCD 突破；
4. 资金+位置：主力一致/背离、可用的 openkph 三层大单、量价关系、涨幅位置、铁律命中；
5. 「十全十美」技术信号、五种手板风险、筹码分布、所属行业/概念/板块涨停、全市场结构/情绪/量能；
6. 持仓：成本、股数、浮盈、规则止损、T+1 可卖、仓位占比；
7. 记忆：本票最近 3 条旧 `action/confidence/falsify`；`.hermes` 历史会话最近 4 条；当前自持上下文（情绪、未校准 p_bull、分时强弱、多日博弈、历史确认率/教训）；
8. 允许 0–2 次只读工具：K 线明细、资金流、三层资金、筹码、板块同侪、市场涨停梯队。[stock_facts.py:469](../kagent/live/stock_facts.py#L469) [analysis_tools.py:266](../kagent/live/analysis_tools.py#L266)

**输出：** `action=buy/watch/avoid/sell`、`confidence`、`p_bull`、八节研判（结构、背驰、买卖点、情绪、资金、形态、多空因素、judgement）、plan（entry/target/stop/RRR/kelly_pct）、`dont_do`、`falsify`。随后经白名单、禁止词、方向/止损算术、持仓一致性校验；失败降级为 `source=rules, action=watch, confidence=0.3`。[stock_analyst.py:341](../kagent/live/stock_analyst.py#L341) [stock_analyst.py:951](../kagent/live/stock_analyst.py#L951)

**评价：**

- 输入不是「原始 120 根 K」，而是选择性、已人工命名的派生结论（缠论、三套游资方法论、十全十美）。这些标签**锚定**模型：LLM 多数时候是在复述这些有偏的派生标签。模型被邀请「与你的判断冲突可以推翻」，但没有独立验证路径。
- 事实表+数字白名单是好的工程手段，但有三个边界：
  - 数字「在事实表出现过」不等于「表述正确」；例如把数字归到错误指标、把相关性写成因果，校验拦不住。
  - **历史旧判断里的数字也被加入白名单**；白名单因此可能自我合法化旧错。[stock_memory.py:15](../kagent/live/stock_memory.py#L15)
  - prompt 要求 `falsify≥2`，服务端实际只要求非空（`if not falsify`）；`confidence` 无校准；多空因素「权重 +30%」是自由文本，不参与任何计算。[stock_analyst.py:456](../kagent/live/stock_analyst.py#L456) [prompt:123](../kagent/prompts/stock_analysis.py#L123)
- 工具描述的细节有错：`get_kline_detail` 说「含量比」，实际不返回 `vol_ratio`；`get_market_ladder` 的 `top_limit_up=rows[:10]` 是未排序的切片，不是「前排」。这会向 LLM 提供错误语义。
- 最大结构问题：**README/契约说「规则判断、LLM 只负责说清楚」，但 `StockAnalysis` 明确让 LLM 输出 `buy/sell`、目标止损和 `kelly_pct`。** 这些建议不进入实际 `plans/allocations`，却会以同等视觉语言出现在个股页，用户无法自然区分哪一个是仓位依据。
- 持仓时 `buy` 需 `p_bull≥0.50`、`p_bull<0.4` 不得买；但 `confidence` 与 `p_bull` 都没有可靠性检验，且缺 `p_bull` 会用 `confidence` 兜底，语义混用。

#### B. 判断卡叙述 `JudgementNarrator`

- 输入：快照事实表（宽度、量能、指数、结构、热点、龙头、大小盘、前日对比）、历史镜、规则骨架（title/claim/trigger/why/how/stance）、最多 3 条个股观点。
- 输出：**仅 5 个文本字段**。id 必须匹配、长度、禁止词、数字白名单通过才替换；否则保留规则模板。置信度、stance、规则命中、证伪条件不允许 LLM 改。[narrator.py:46](../kagent/live/narrator.py#L46) [narrator.py:527](../kagent/live/narrator.py#L527) [counterparts.py:255](../kagent/live/judgements_parts/counterparts.py#L255)
- 这是最干净的边界，应保留。唯一注意：它把当日个股观点只用于「语气对齐」；但 `_stock_views_text` 取 `stock_memory.tail(60)`，**没有按 `as_of` 过滤**，代码注释写「当日」但可能带入旧日观点；且这些观点可能是第 3 种（规则降级）而非 LLM。

#### C. 阶段分析 `PhaseAnalyst`

- 输入：`narrator.build_facts(snap)` + 最多 3 条最近非-watch 个股观点 + tick 指数 + 竞价高开比/龙头开盘。输出 `headline/view/confidence(0.3–0.9)/evidence/falsify`，仅进讨论流和 `_analysis_state` 内存，**不进 gate/仓位**。可用就 LLM，失败用模板；但模板也只基于 structure 硬编码置信度。[analyst.py:255](../kagent/live/analyst.py#L255)
- `confidence` 是模型自报后裁剪，不是校准概率；它在 UI 里仍可能被理解为可信度。

#### D. 轮动观察 `RotationAnalyst`

- 输入压缩事实（含允许字段路径）+ 已有规则结论 + 历史镜；输出仅 1–3 条 `pattern∈{ROTATION,STYLE_SHIFT,DIVERGENCE,CONTRADICTION,NONE}`，必须 `evidence_refs` 在允许路径内、数字白名单、有 falsify、置信度 0–1。异步生成，**仅显示观察，不进卡片/门控**。[rotation.py:40](../kagent/live/rotation.py#L40) [api.py:1098](../kagent/live/api.py#L1098)
- 这是好的「让 LLM 发现规则没覆盖的东西」的结构，但 `confidence` 同样只是自报；observation 不进入任何后验计分，所以无法知道它是否比规则有增量。

#### E. 回馈链：现在到底闭环到哪一步

**从分析→再进入 LLM（存在）：**
- 个股下次分析带最近 3 条旧动作/置信度/证伪；
- 阶段分析与总叙述最多带 3 条近期个股观点；
- 经验块给全局确认/证伪计数、证伪台账命中率、教训、单票近期分析；
- 历史镜里有过去判断与后来的结果（按 card 去重），是有限的「结果反馈」。

**从结果→规则/仓位（几乎没有）：**
- 单票 LLM 的 `action` 不进入 `plans`、`allocations`、凯利、7 闸。它是另一条展示/提醒通道。不是 bug，但如果 UI 让用户以为是组合建议，就是严重语义。
- 人工触发的单票分析在 `api_stock_analysis._run_job` 只写 JSONL，**不调用** `signal_ledger.freeze_stock_analysis`；只有自选后台 `_watch_on_result` 才调用。因此「系统自己深聊过并明确说买/卖」的样本不一定入账。[api_stock_analysis.py:50](../kagent/live/api_stock_analysis.py#L50) [api.py:198](../kagent/live/api.py#L198)
- 账本中的 `stock_analysis`：当前 `ledger.read()` 返回窗口里 186 条，全部 `action=avoid`（buy/sell 为 0）、`entry_hint=0`、没有 `status/outcome`。`ledger.py` 只有 `freeze_stock_analysis`，没有对应的解析/结算函数；`entry_hint` 读 `data.get("price")`，但 `StockAnalysis` 无 `price` 字段（只有 `plan` 与 `facts`），所以恒 0。[ledger.py:189](../kagent/strategy/ledger.py#L189) [ledger.py:225](../kagent/strategy/ledger.py#L225)
- 即使这些行有 status，`avoid/watch` 的胜负定义也未定；`watch` 被明确排除在账本外，漏判没有结果。
- 复盘调权 `review_weights` 只吃 `wrong_judgement` 的证伪卡，样本 <20 不生效（审计时实测 9/20，`can_apply=False`；审计里的权重改动是 test 并已 reset）。但它的主题→因子映射明显不对：J3 是流动性/量能，却归给 `persist_ratio`；J4 是大小盘风格，却归给 `concentration+dominance`，而这两个因子在读卡公式里不用于 J4。若将来生效，是在**调错权重**。[review_weights.py:41](../kagent/strategy/review_weights.py#L41)

**结论：**输入的丰富度远高于反馈的质量；这是一个开放回路：分析 → 存档/显示/再叙述，而不是 预测 → 冻结 → 结果 → 校准 → 改进。模型容易锚定自己的旧判断和旧数字，而不是从结果学习。

---

## 3. 其他决定「强弱」的市场层规则

### 3.1 结构标签：`classify_structure` 才是实盘主标签

实际主判据在 [service.py:1695](../kagent/live/service.py#L1695)，按顺序：

1. `涨停≥80 且上涨占比≥70%` → 情绪高潮；
2. `上涨≥3500 且涨停≥60 且跌停≤5` → 普涨（**绝对家数**）；
3. 昨日涨停≥150 或（≥60 且今日≤昨日60%）+ 今日跌停≥10 + 科技强度≤−2% → 高潮退潮；
4. 科技强度≤−3% 且跌停≥20 → 高位杀跌；
5. 上涨占比<35% 且（跌停≥40 或 跌停≥涨停 或 涨停<40）→ 撤退；
6. 炸板率>25% → 撤退（OR，且排在普涨之后）；
7. 其余全部 → **混沌**（代码没有返回「震荡」）。

而 `rules.engine.RuleEngine` 自己另有一套**占比化**阈值（上涨≥80%、涨停≈1.4% 等）与 `range_bound` 默认；但在构建快照时是 `RuleEngine().evaluate_all(..., max_boards=0)`，只把 `matched` 标签写进 `structure.matched`，**不是** `structure.type` 的来源，且 `max_boards=0` 让 euphoria/speculation 根本不可能命中。[service.py:1176](../kagent/live/service.py#L1176) [rules/engine.py:58](../kagent/rules/engine.py#L58)

因此：
- 「结构」和「规则引擎」不是同一分类器；当前可能是 `structure.type=撤退` 同时 `matched=[reversal, grouping]`。多标签不是错，但文档/注释说「规则引擎判定」容易误导。
- `classify_structure` 的家数阈值又回到绝对家数（3500/60），与 RuleEngine 的占比化方向冲突；A 股扩容后就不等价。
- 在无触板样本（`fail_rate=None`）时，它在最后仍返回「混沌」；「中性/无数据」都被命成最强情绪词之一。经最小调用验证：5000 只、2500 涨、涨停30、跌停10、炸板10% → 「混沌」。
- 阈值（80/70/3500/60/25%等）是保留的经验值，没有在仓库中做过预注册 OOS 检验。可作为「风险提示规则」，不能当概率。

### 3.2 情绪周期：五阶段是一个有兜底的规则分类器

`promotion_rate`（昨日涨停今日仍涨停）、`loss_effect`（昨日涨停今日平均涨幅取负）、`fail_rate`、`breadth_ratio`、`streak_max` 进入 `sentiment_cycle`：
- overheat: `(promotion>70 and limit_down_seal>0) or fail_rate>40`
- hot: `promotion>50 and 连板≥5 and breadth>0.6`
- ice: `(promotion<20 and loss_effect>3) or (breadth<0.3 and 连板≤2)`
- warmup: `20≤promotion≤40 and 连板≤3 and 0.3≤breadth≤0.5`
- else cooling。

问题：
- `score` 是固定标签分（0/25/50/75/40），不是连续强度。
- `limit_down_seal` 数据源没有。接入层把它设为 **0**，同时只在 `degraded` 写它；`overheat` 的第一条分支（promotion>70 且跌停封单>0）因此永远为假。注释说「不知道就保持 None」，但实际传了 0。
- 无任何条件命中也判「cooling」，没有 `unknown/neutral`。数据不缺失时，它不会返回未知。
- 当前快照 `phase=cooling(40)`；这与 `structure=撤退`、`regime=TREND` 的语义重叠但不相同。它不直接控制仓位，更多是 LLM 上下文。

### 3.3 板块强度与轮动

- `_build_rotation` 的探针是「成交额前24 + 涨幅前6 + 跌幅前6」非 ST/BJ，最多 36 只；板块归属来自 `belong_board`；板块涨跌幅优先用板块自带的 close/pre_close，探针均值只作降级参考。这个修法正确。
- 排序先比 `涨停数−跌停数`（且各板块 limit_up 取 max(板块自带, 探针内累加)），同分比板块涨跌幅；`switching` 需价差≥2pct、净涨停差≥2、≥3板块、强端净>0、弱端净≤0。阈值与 `net_limit` 的绝对差都没有统计标定；「轮动」是描述，不是预测。当前没有把 `rotation.tracking` 之外的连续两日验证接到实际仓位。
- `theme_lines` 的全市场/概念内聚类用 90 日残差相关阈值图。支持理论是「市场自己共动结构」比静态分类更贴近交易；但：只取成交额前列/换手前 60 等有偏样本；90 天相关长度固定；一天相关性不表示因果关系；簇内平均相关高不代表有 leader-follower 结构。它不是可交易信号，且当前概念线放 `min_cohesion=0.1`、`stability=1.0`，与模块文档的 0.45 / 历史稳定度量不一致。
- `style_shift` 用最近两次排名快照 + 稳定性：稳定性阈值对概念线被恒等 1.0 架空；两次脉冲依赖轮询频率，30 秒和数分钟的「两个脉冲」不是同一个时间信息强度。

### 3.4 判断卡、门控与「置信度」

- J1/2/3/4 的 `confidence = 0.30 + 0.60*|加权有符号分|`，即**证据极端度**，不是「判断正确的概率」。当方向分 0（无信号）时是 0.30，不是不确定程度；当方向为强烈看空时也能到 0.90。`stance` 才看正负。项目文档说了不是概率，但卡名、门控门槛 0.6/0.62 仍按概率式阈值使用。
- Gating：一张 DEFEND 且 confidence≥.60 可一票否决；`OBSERVE` 占≥60% 一律只做确认；多空都强→CONFLICT 仓打五折。简单风险优先有合理性，但用 4–5 张**高度相关**的卡做「多数票」不合统计独立假设；各卡共用 tech/ratio/spread/涨幅，实际不是五票。J4 永远 OBSERVE；J5 只有 switching 时才有 ATTACK/DEFEND；旋转卡方向分 55% 用板块价差、45% 用资金差，且无校准。
- 反向卡 `counterpart.confidence = 1 − primary.confidence` 只是在同一轴上的文本占位，不能证明两个互为补概率；它不参与门控（只是显示），但概念上不应作为「另一种判断的置信度」。
- 凯利的数学形式正确（`f*=(bp−q)/b`，再除止损幅度），但需要可靠的 `p`。当前 `p` 来自 1 笔成交/账本（显示 `win_rate=1.0, samples=1`），会向 35% 先验收缩；模板还用与龙头计划**同一份** p_win。D15-36 明确承认模板没有独立胜率。`confidence` 只用作折扣。**不要因为显示 90% 就认为仓位/胜率是 90%。**

---

## 4. 全量正确性判断：对象—存在问题—理论依据

| 对象 | 实现是否正确 | 理论是否站得住 | 结论 |
|---|---|---|---|
| 涨停价/跌破价、炸板率、首封时间 | 交易所优先、分母正确；首封用分钟价近似（有 6 家偏差已记录） | 定义明确 | **可用，保留**；分钟非逐笔的误差要标注 |
| 宽度/中位数/晋级率/亏钱效应 | 算术正确；亏钱效应取负是约定 | 宽度是情绪的有效描述，非预测 | **描述可用**；不要叫「强弱概率」 |
| 市场量能比 | **盘中同时点未归一**；展示额与比值分子并非同一来源；阈值未标定 | Dow 量价确认只支持「量是确认」，不支持无条件高量看多 | **收盘可参考，盘中需修正** |
| 5 分钟量能结构 | 同时点基线、差分 VWAP、绝对/相对放量区分设计正确 | 只有总成交量，无主动买卖；不能称真实资金意图 | **display-only，OOS 失败** |
| scanner z 量能 | 公式/方差合成/缺失处理严谨 | 阈值未校准、规则方向被 H-005 部分推翻 | **只能做辅助特征，不能作校准概率** |
| `classify_structure` | 阈值绝对/占比两套、默认混沌、`RuleEngine` 不决定 type | 宽/涨停/炸板/跌停的 OR 规则偏粗糙 | **风险提示标签，不是预测** |
| 情绪周期 | 缺 `limit_down_seal` 仍填 0；固定 score；无未知类 | 情绪周期有直观合理性，但五阶段阈值未验证 | **展示/LLM 上下文，不进仓位** |
| `regime` 四因子 | **live/backtest 有三处口径不一致（见 P0）** | 持续度/集中度/连板高度/龙头集中度作为结构市代理有一定解释力 | **先修口径，再谈回测** |
| 板块轮动 | 排序清楚，官方指数优先修正过探针偏差；阈值/净涨停和并集有争议 | 轮动是真现象，但净涨停差是离散粗代理 | **观察参考，不直接下注** |
| `theme_lines` 共动聚类 | 概念线放 0.1、stability 1.0、涨停启发式、角色截断；市场线也有局部池 | 共动=相关，不是因果/领导；同一天用于标签会循环 | **只作发现线索；需重做后再用** |
| 龙头角色 | 五套定义并存；实盘文案仍用 leaders[0] | 连板是情绪身位代理，非产业/资金龙头 | **语义失真；必须统一** |
| focus | 透明可复核；但缺 `chg_5d` 当 0；没有相对市场超额；概念角色有 bug | 聚焦观察的动机合理（买不到的不占注意力） | **只读排序可用；不能叫强股池** |
| selection 评分 | 规则实现大体正确，但权重/阈值手写且没验证 | 资金/量能/位置三分法有传统依据 | **展示候选** |
| entry_setups | 代码较扎实，RR 与止损口径修过多轮；但 H-007 score 已被拒；`iv_evidence` 代码 bug 会改排序 | RR≥2、趋势/回踩模板有交易常识，但未证明；无波动率/成本/流动性调整 | **候选，不是 alpha；score 不应决定 top10** |
| confidence/门控 | 公式与 stance 清楚；但把「方向强度」当概率式置信度，相关卡投票 | 风险优先合理，不能计量 | **作风险闸门可，勿称概率** |
| 凯利 | 公式正确、负 EV 不开仓、有上限/收缩 | p 必须校准；当前样本远不足 | **先验式小仓约束，不是获利证据** |
| 判断卡叙述 LLM | 五字段权限 + 数字/结构校验，边界好 | 文本层不改变规则，合理 | **保留** |
| 单票 LLM | 输出方向/kelly 却未入决策；账本不结算、entry_hint=0、白名单吸旧数字 | 不能把「像分析师」当 alpha；样本外未验 | **只能当观点/复盘材料，需显著分离** |
| 学习回路 | `stock_analysis` 无人结算；review_weights 主题→因子映射错 | 没有结果就不能校准；自我叙事不是学习 | **未闭环** |

---

## 5. 明确的实现问题（按优先级）

### P0：会让「回测结果」不能解释「实盘判断」

1. **`streak_max` 两套单位，差一小档。**  
   实盘 `max_streak()` 返回 `consecutive_limit_ups(...) - 1`（[regime_factors.py:123](../kagent/live/regime_factors.py#L123)）；回测 `history_dataset.streak_max()` 返回真实连续涨停数（[history_dataset.py:339](../kagent/strategy/history_dataset.py#L339)），`factor_streak()` 的说明也按 0=无、k=k+1。  
   当前 `snapshot.streak_max=4`，live API 的 `regime.factors.streak_max=3`；代入 `factor_streak` 得 0.6，而回测同一天会得 1.0。**权重 0.20 × 因子差 0.40 = 0.08 综合分差**，足以改变 TREND 边界上的档位。

2. **`dominance` 分子相同、分母不同。**  
   实盘 = top3 leaders 成交额 / 全 A 成交额（[regime_factors.py:241](../kagent/live/regime_factors.py#L241)）；回测 = top3 /（涨停池 ∪ 涨幅前50）成交额（[history_dataset.py:530](../kagent/strategy/history_dataset.py#L530)）。当前快照按**全部行（含 ST/北交，与回测同口径）**复算：全 A 分母 0.0065；候选池分母 0.1999（69 只候选、432.08 亿、top3 86.37 亿；先前报告写的 20.11% 是过滤掉 ST/北交的近似，已更正）。在 `[0.20,0.35]` 的因子区间里，实盘的值几乎永远贴地板，而回测可达中性以上；**阈值是按哪个口径定的也没有说明**。

3. **`concept_persistence` 倒序求收益，且多算当日。**  
   实盘 `ks = reversed(kl)` 后再 `p1/p0−1`（[regime_factors.py:157](../kagent/live/regime_factors.py#L157)）；历史数据集 `history_dataset.persist_ratio` 显式 `hist = ...[:i]` 不含当日（[history_dataset.py:508](../kagent/strategy/history_dataset.py#L508)）。最小复现：10 个概念中一个每天 +10%、其余不动，取 `top_n=1`，按回测口径应 1.00，实盘旧函数返回 0.0。**live 的 persistence 因子目前不可信。**

4. **校准后的 IV 方向被原 scanner 方向覆盖。**  
   `summarize_hits` 先取 `_RULE_SIGN[rid]`，随后当 `h["direction"]` 为 bearish/bullish 时覆盖符号（[iv_evidence.py:203](../kagent/live/iv_evidence.py#L203)）。scanner 仍输出原语义方向（例如 `19`=bearish、`1★`=bullish，[rules.py:156](../kagent/scanner_core/rules.py#L156)/[328](../kagent/scanner_core/rules.py#L328)），而 `RULE_SIGN` 已按 D15-10 翻转。实测：`19` 的校准符号 `+0.4`，传入 `direction=bearish, M1, strength=.45` 得 `score=-0.18`，仍按原语义。**H-005 的「6/10 方向被数据推翻」修复在热点路径上等于没生效。**
   - 而且该分经 `_with_iv_evidence` 最多 ±15 分叠加，再按 score 决定 `top10` 进 plans（[entry_setups.py:193](../kagent/strategy/entry_setups.py#L193)、[api.py:812](../kagent/live/api.py#L812)）。「只影响排序」实际能影响分配名单。
   - 即使修了，H-004 只是 3 天、校准/检验同数据的 provisional；不应当作为已完成验证的依据。

5. **已被拒的 `Setup.score` 仍被当作 top10 排序依据。**  
   H-007 预注册判据未通过，DEV 90 天/280 笔，mean IC −0.2322、t −3.08；文档明确说不能事后翻面用（[STRATEGY_LIBRARY.md:48](STRATEGY_LIBRARY.md#L48)）。但 `rank()` 仍按 `(-score,-risk_reward)`，L2 仍从 setups 按 score 取 top10。**这是继续使用一个负结果 ranker**；此外 `leaders` 的静态排序本身不是收益模型，只有可买性与 RR 把门。

6. **`auction` 的「量比≥1.2」从不参与结论。**  
   `auction_panel` 已计算 `vol_ratio` 存放在每条 leader；但 `auction_verdict` 不接收它，check 固定 `ok=False`，level 分支只看 `board_ratio/open_pct/over`；因此量比缺失也能给出 `ok`（「竞价达标」）。[api.py:1946](../kagent/live/api.py#L1946) [auction.py:311](../kagent/live/auction.py#L311)  
   同时它取 `leaders[0]` 当作「龙头」，受 §2.1 污染。

### P1：会显著扭曲解释

7. **同一天多个「龙头」**：见 §2.1，实时输出已证明。
8. **当前市场量能比没有同时点基线**；`amt_ratio` 用前五日完整均额，盘中分子是未完成日；量能状态 `NEUTRAL` 与模板/权重内的 `<1` 语义不一致。
9. **概念线的角色/稳定性/涨停标记不可靠**：中军被 `[:2]` 截掉；`close≈high` 当涨停；`stability=1.0`；`min_cohesion=.1`；都是直接进 focus/风格切换的。
10. **`classify_structure` 与 RuleEngine 分叉**：绝对阈值 vs 占比阈值、默认混沌 vs range_bound、`max_boards=0` 导致标签不可能包含 euphoria/speculation；标题仍称「规则引擎判定」。
11. **情绪缺 `limit_down_seal` 被当 0**；`_score` 固定；无未知类。导致 `promotion>70` 的唯一 overheat 支路失效，只用 fail_rate 兜底。
12. **LLM 反馈账本断点**：人工分析不 freeze；自动 freeze 的全是 avoid；无 status/outcome；`entry_hint=data.price` 恒 0；`stock_memory` 的原始旧数字会进入白名单；`review_weights` 主题→因子映射不对。
13. **LLM 结果可执行性/权限不一致**：`stock_analysis` 给 buy/sell/kelly，却与 `plans` 无关；`confidence` 不校准；`falsify` 服务端仅非空检查，低于 prompt 的≥2 要求。
14. **`focus` 缺 `chg_5d` 当 0；缺 `_rows` 回退到 leaders 时 `vol_ratio` 缺失**（所以可能只剩 lead）。源数据缺失会产生假的「加速」。[focus_watch.py:151](../kagent/live/focus_watch.py#L151)
15. **`stock_facts` 的缺省 `_f(...)=0`** 在多处把量比/涨幅缺数显示成 0.00；与「缺数不造」原则不一致。LLM 仍会基于 0 推理。
16. **`analysis_tools` 描述不实**：`get_kline_detail` 不含 `vol_ratio`；`top_limit_up` 只是未排序前10。

### P2：治理与文档

- threshold_config 声称唯一来源，但 `classify_structure`、`sentiment_cycle`、`focus_watch` 和许多常量直接写字面量；同一阈值的多份拷贝。
- `liquidity.ratio` 与展示的 `liquidity.amount_yi` 并非同一分子口径：比值用沪深指数日 K，展示额来自全 A（含北交）。
- 文档描述「LLM仅叙述」与单票分析相反；「回测同 live」在修 P0 之前不能成立；H-007 被拒后不影响排序的事实应显著披露。
- `README` 声称「置信度不是概率」是正确的，但卡片/LLM的命名与门槛没有把这个限定带进交互语言。

---

## 6. 现有实证证据怎么读

- 规则回测（D15-15，按逐笔 R）：505 成交，毛 R +0.0248、净 R −0.1024；净胜率 37%；回测期 2025-08-12~2026-12-15，**不是样本外**。
- H-001（T+1 买涨停）、H-002（中军蓄势）、H-003（回踩）、H-006（TREND）、H-007（score）、H-008（T+3）、H-009（open）全部 rejected；H-006 DEV 微正、OOS −0.1040。
- H-004（bullish 区间证据）表面 165 只/3 天显著，但与校准同批数据、bearish 为空、仅 provisional；**不可当确认**。
- H-005：10 条 IV 规则 6 条与实测反向；所以其方向分最多是弱先验。
- 5 分钟量能结构：pilot 16 日全部 CI 跨 0；M3 holdout 38 日两主假设失败，H-VS-02 反向 +0.50%（CI[+0.04,+0.96]），文档明确禁止事后翻转。当前 display-only。
- 因此：
  - 「结构/情绪是撤退/冷却」这种**当期描述**可以有，但说「所以明天会跌/这个票会强」没有模型证据。
  - 最严格的诚实口径是：**这些标签只用于提示检查，不赋予概率或期望收益。** 项目 README 自己已经承认回测净期望为负、置信度不是概率；本审计只是把原因落到代码。

---

## 7. 建议的整改顺序与理论边界

### 先停止使用的错误结论

1. 停止把 `leaders[0]`/`leaders[:3]` 叫龙头；没有 `roles._leader_of` 的地方统一改掉；计划候选也是 `leaders[:3]`，要么正名「成交额候选」，要么换成角色过滤。
2. 停止把 live `regime` 当已校准/已回测一致；修 `streak_max` 单位、`dominance` 分母、`concept_persistence` 方向并加同一个 fixture 的 live/backtest 对照测试后，才允许谈历史业绩。
3. 停用 IV 加分（或修符号覆盖后重新预注册并锁 OOS）；在 H-007 被拒后，不能再用 `Setup.score` 决定分配排序。
4. 修复市场量能同时点归一；盘中不要让「量能 <1」直接生成「停止加仓/持仓减半」的 AI/模板文案，除非这本身只是提示且没有硬闸。
5. 将 `focus` 的「加速」改成相对自身行业/市场/波动率的超额，缺 `chg_5d` 记 unavailable 不记 0；把「题材线引领」限制为完整、可成交、未涨停的证据，不把同一日共动标签当预测。

### 再修方法

- **统一「强」的定义：**「情绪身位（连板/首封/炸板）」和「资金强（成交额/净流入/回封承接）」以及「趋势强（相对收益/量价）」是不同构念，不应共用一个 `confidence` 或一个龙头。把定义、对象池、时间窗、失效率先写进一个表，不要跨层互借。
- **所有打分先预注册 OOS：** 排序器必须看逐日 rank IC / 分组单调 / 日聚类 CI / 成本后 net / dropout；至少样本外。已有基础设施（`backtest_stats`、holdout、fingerprint）足够，不要再调阈值后说「有效」。
- **把 confidence 改名/换义：** 现在的 `_card_confidence` 是 `evidence_extremity`；若当决策概率，需校准与 Brier/reliability 检验。门控可以继续「否决优先」的规则纪律，但不要包装成统计上多数投票。
- **修复 LLM 闭环：** 单票分析要结果可追踪：人工/自动都写同一种账本，解析 T+1/T+3 方向，把「预计 vs 实际」附到下次事实表；否则不要把旧 `avoid/置信度` 当经验。LLM 只能给可引用观点；若要给交易动作，必须与规则分配分开页面、分开命名、分开权限。`prompt说≥2 falsify` 与后端只查1 要对齐；历史数字不应无条件变白名单。
- **删掉重复和死路：** `rules.engine` 与 `classify_structure` 二选一；`sentiment_cycle` 不完整输入返回 unknown；`review_weights` 的主题映射要按真实卡驱动因子重建；`stability=1.0`、`close/high` 猜涨停、`roles[:2]` 这些小修不能算新证据。

### 什么可以继续信任

- 原始行情/涨停判定的正确性（在数据源质量前提下），以及「缺数据不猜、证据可追溯、错误要白盒」这些工程纪律；
- 风控：可用性、RR硬门、仓位上限、负期望零仓、`HOLD_ONLY` 的否决；
- 5 分钟 z 基线的**方法**（不是其当前信号），用于后续研究；
- 一个事后可复盘的冻结档案与失败记录。**它们不能反过来证明强弱判断正确。**

---

## 8. 本次审计的最小复现

以下均在只读数据上：

- `snapshot.streak_max=4`；`/api/v2/action` 的 `playbook.regime.factors.streak_max=3`（同一天）。`max_streak` 的 `-1` 在 [regime_factors.py:123](../kagent/live/regime_factors.py#L123)。
- 当前快照 `dominance()` 返回 `0.0065`；按 `history_dataset.dominance` 的候选池口径对同一快照复算 `0.1999`（全部行口径；先前写的 0.2011 已更正）。
- 合成 10 个概念、一个每日 +10%、其余持平，取 `top_n=1`：旧 `regime_factors.concept_persistence` 返回 `0.0`，正确时间序列应 `1.00`。默认 `top_n=8` 时 8 个零涨幅概念按并列排名进分母，旧/新都约 0.25，不是有效反例（[regime_factors.py:157](../kagent/live/regime_factors.py#L157)）。
- `summarize_hits("x", [{"rule_id":"19","direction":"bearish","evidence_level":"M1","strength":.45,"iv_code":"i1"}])` → `score=-0.18, verdict=neutral`，尽管 `_RULE_SIGN["19"]=+0.4`。
- `classify_structure({'n':5000,'up':2500,'down':2400,'flat':100,'limit_up':30,'limit_down':10,'up_ratio':.5,'fail_rate':.10}, 1.0, 0.0)` → 「混沌」；中性盘不是「range_bound」。
- 当前 `data/memory/signal_ledger.jsonl` 的 400 行窗口内：186 条 `kind=stock_analysis`，全为 `action=avoid`、`entry_hint=0`、无 `status/outcome`。
- 当前本地 `stock_analysis.jsonl`：429 条，`source=llm` 328、`rules` 101；结构标签、角色和 `focus` 的现场输出均取自上述 16:24 的 snapshot/API。
