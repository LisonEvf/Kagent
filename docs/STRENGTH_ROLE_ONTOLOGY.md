# 强势角色定义 v1.2（W3 合同，D15-45/46 修订）

> 生效：2026-12-17（D15-43） · `role_definition_version = strength-roles-v1.2`
>
> **D15-45/46 修订（2026-12-17 晚，用户纠正）**：
> 龙头资格 = **实际连板 ≥2 板**。全市场情绪龙头可以并列（最高板全部保留）；
> **每个题材线内最多一只龙头**：同最高板中取**首封最早**的一只（首封缺→成交额→code），
> 其余同板票做先锋/跟风。且要**有带动效应**：线内至少 **3 只涨停**；
> 只有 1–2 只涨停 → `leader_status="insufficient_followthrough"`、`leaders=[]`。
> 最高仅 1 板 → `leader_status="first_board_only"`、`leaders=[]`。
>
> 这是一份**定义合同**，不是预测能力声明。角色是规则判读，只用于观察/解释/聚焦排序；
> 默认 `ALLOC_AUTOMATION=0`、`REGIME_TRUSTED=0`，它们不能自动进入 allocations/paper。

## 1. 只保留四种有 scope 的名字

| 名字 / 字段 | scope | 定义 | 不采用的旧口径 |
|---|---|---|---|
| **市场情绪龙头** `market_emotion_leaders` | 全市场 | 当日**全部**涨停池（不是成交额榜）：去 ST/*ST、北交所、无有效行情（`amount<=0` 或 `close<=0`）。在可确认涨停的票中取**实际连板数最高且 ≥2 板**；**最高板的全部并列**为龙头，同板按首封时间早→晚、成交额大→小、code 升序排列（只决定展示次序，不再二选一）。无涨停/最高仅首板 = `[]`，不能拿涨幅最高者冒名；仅首板时 `status=first_board_only`。连板/涨停数据不可确认时 = `[]` + `status=unknown`。 | `leaders[0]`、成交额最大者、热概念里筛过的局部池。封死涨停**不**被排除：连板本身就是涨停结果。 |
| **线内龙头** `line.roles[role=龙头, role_scope=line]` | 单条题材线 | 线内**有效成员**中取实际连板最高且 **≥2 板**；**最多一只**：同最高板中首封最早→成交额→code 的第一只，其余不叫龙头。**带动效应门槛**：线内涨停 ≥3 只；只有 1–2 只涨停 → `leader_status="insufficient_followthrough"`、无龙头。最高仅首板时 `leader_status="first_board_only"`、无龙头（最早封板者标先锋）。每只都带 `line_id`、`reason`。 | `roles[:2]` 截断、同板并列全叫龙头、无涨停时拿成交额最高/涨幅最高者冒名、概念线用 `close/high≥0.999` 猜涨停。 |
| **线内中军** `role=中军, role_scope=line` | 单条题材线 | 线内**未涨停**、`amount_yi ≥ MAIN_MIN_AMOUNT_YI=2.0` 的成员中成交额最大者；并列按 code。低于门槛/无线内未涨停 = 不设中军。不再用市值 `mv_yi`。 | 「市值最大且未涨停」、`roles[:2]` 把中军挤掉。 |
| **成交额活跃股** `active_amount_leaders` | 展示观察 | 原 `snap.leaders` 的内容原样迁到新字段：热概念相关强势股成交额榜，字段可能不是涨停股。**它不是龙头**。`snap.leaders` 只留兼容别名（deprecated），所有文案都要用「成交额活跃股」。 | 把 `leaders[0]`/`leaders[:3]` 叫龙头、给龙头强度/龙头封板时间等标签。 |

其它局部角色（先锋/跟风/观察）只作为**线内或指定局部池**的辅助标签；不产生新的「全市场龙头」。
`先锋` = 线内除龙头外最早封板；`跟风` = 线内其余涨停；`观察` = 未入选中军/跟风的非涨停成员。

## 2. 市场情绪龙头的计算边界（防歧义）

1. **分母**：当日 `snap._rows` 全 A 行中 `is_limit_up=true` 的票；不是 `snap.leaders`（原列表按成交额截断，只有 26/8 条）。
2. **连板数**：与 W2 的 `streak_max` 同源（`boards_by_code` 全量涨停池日 K，1 基；首板=1）；不能用「几天几板」或成交额替代。
3. **ST / 北交**：`is_st` / `is_bj`（或名称含 ST、交易所以外代码）一律不参加。ST 的角色不能成为全市场情绪龙头。
4. **不可交易**：无有效成交（amount≤0）/无有效收盘/停牌的票不参加。**涨停封死本身不算不可交易**，否则龙头定义自相矛盾。
5. **封板时间**：优先用当日分时的首次触板；取不到时写空并在 reason 说明，不作为编造。排序仍可退到成交额；但**不会因为时间缺失而丢掉并列**。
6. **并列**：最高板的全部候选都是 `market_emotion_leaders`（不止一个）；展示顺序按首封→成交额→code。`market_emotion_leader` 仅为旧单值消费者的第一项兼容别名，不能解读为唯一。
7. **无涨停 / 缺失**：`[]` + `status=unknown` / `no_limit_up`；禁止退回到成交额最大、涨幅最高或 `leaders[0]`。
8. **跨线**：同一票可以同时是多条线的线内龙头；每条 role dict 必须有 `line_id`，`focus`/API 列表展示时也带 `line_id`，不把两个 scope 混成一个单值。

## 3. 字段合同（追加为主，旧字段兼容）

- `snap.market_emotion_leaders`: `[{code,name,chg,close,amount_yi,turnover,main_net_yi,boards,first_seal,role,role_scope,role_label,role_reason,...}]`
- `snap.market_emotion_leader`: 第一条兼容别名（可能 None）；`snap.market_emotion_leaders_meta`: `{version,status,n_board_max,universe_n}`。
- `snap.active_amount_leaders`: 原 `snap.leaders` 的内容；`snap.leaders` 只作 deprecated alias，未改任何内部文案前不得被用作龙头。
- `snap.theme_lines.lines[*]`：`leaders`（并列数组，追加）、`leader`（第一条兼容）、`leader_scope="line"`、`role_scope="line"`；`roles[*].line_id` / `role_scope`。旧字段不删，另加 `leader_status`（`ok` / `no_limit_up` / `unknown`）。
- L2 每项：`role` + `role_scope` + `role_label` + `role_reason`，若为市场情绪龙头必须能追到 `market_emotion_leaders` 的同一 code。
- 版本：`snap.role_definition_version = "strength-roles-v1.1"`。

## 4. 验收（W3）

- 2026-12-17 真实快照：观察池里的「鸣志电器=龙头」必须与判断卡采用的 market_emotion_leaders 同一 code、同一口径；光库科技（0 连板）不得再被写成「龙头强度」。
- 同一票不能同时被标为 `中军` 与 `龙头`（按 role/scope 校验）。
- 每条题材线的 `roles` 保留全部角色，不再 `[:2]` 截断；有合格未涨停成员时有中军；无涨停线不得有龙头并给出 `no_limit_up`；最高仅 1 板时无龙头并给出 `first_board_only`；有最高板但线内涨停不足 3 只时无龙头并给出 `insufficient_followthrough`。同一题材最多 1 只龙头（全市场可并列）。
- 概念线涨停身份用交易所 `buy_price_limit`/`data.limit_rules.is_limit_up`，不是 `close/high` 启发式。
- 概念线稳定性由历史同簇计算；无历史 = None/待确认，禁止常量 1.0。
- 低 cohesion 线可见但不叫主线：`low_confidence=True` 且 `stability=None`，不进入风格切换的硬切换。
- `focus`：缺 `chg_5d` 不得算加速；加速要同时相对自身 5 日均、市场（全 A 中位）和所属线（最强相关线）有超额。
