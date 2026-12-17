# 时段结论（Slot Conclusion）

> 2026-12-17 实现（D15-40）。**只读派生 + 只追加记录**；不改变任何判定 / 仓位 / 告警。
> 代码：`kagent/live/slot_conclusion.py`（生成 + 存档）+ `kagent/live/api_slot_conclusion.py`（只读 API）
> + `frontend/src/board/SlotConclusion.tsx`（结论卡）。

## 它解决什么

用户原话：

> 「目前项目各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况
> 和判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」

原来的「现在做什么 / 现在不做什么」来自 `action.windows[].do/avoid`——是**通用规则清单**：

- 「高开家数 ≥50% 且 龙头高开 0~3% 有量 → 按计划开首笔」
- 「高开 <40% 或龙头低开 → 今天不开新仓」
- 「炸板率 >25% → 停止加仓，持仓减半」

它把**所有分支**都念了一遍，却不回答「**此刻**这个市场该干什么」。而且这些文字
每个时段、每一天都一样，事后回看也分不清「当时系统到底怎么判断的」。

时段结论层把同一份快照 / 剧本 / 门控**翻译成一句当下的结论**，并在该时段冻结存档：

- 例（2026-12-17 收盘实测）：

  > **只做确认**　撤退 · 退潮 · 量能 0.89x → 只做确认：总仓 ≤9%，最多 1 只（≤6.1%/只），不到买点不动手
  >
  > 现在做：当前空仓：没有要卖的持仓，也不为做 T 而交易 / 首笔只给 光库科技：207.37–214.66 才买，
  > 止损 186.31，仓位 ≤6.1% / 收盘：现在不能下单——上面是给下一交易日的计划 …
  >
  > 现在不做：总仓不超过 9%、单票不超过 6.1% / 不接封死涨停：电科网安、广和通 / 不在确认前先手开仓 …
  >
  > 依据：结构 撤退 · 炸板率 38%>25% ｜ 情绪 退潮 · 40 分 ｜ 量能 0.89x ｜
  > 状态 震荡·同步性居中 ｜ 门控 只做确认 ｜ 仓位 总仓 ≤9% = 25% × 0.35 ｜ 计划 13 只·可买 11 只

## 结论怎么来（全部可追溯，不新造判定）

`build(payload, bootstrap, slot=..., now=...)` 只读这两份已有产物：

| 来源 | 用到什么 |
|---|---|
| `action.playbook` | `action` / `action_label` / `can_open_new` / `max_total` / `new_positions` / `allocations` / `blocked` / `gate` / `regime` |
| `action.plans` | 买点区间、止损、可买性（`actionability.tradable` / `entry_unreachable`） |
| `action.holdings` | `action` / `reason` / `stop`（止损离场 / 减半观察 / 持有） |
| `action.trading` / `next_trading_day` | 此刻可执行 / 下一交易日执行（`scope`） |
| `bootstrap.market` | `structure.type` + reasons、`sentiment`、`breadth`、`liquidity`、`size_bias` |
| `bootstrap.focus` | 聚焦观察前 3 名（只作为「盯哪些」的观察提示） |

输出字段：

| 字段 | 含义 |
|---|---|
| `verdict` / `tone` | `playbook.action_label` + 语气（attack / probe / confirm / hold / none / unknown） |
| `headline` | 一句话结论（市场状态 + 动作 + 仓位上限 / 只数 / 单票上限） |
| `do[]` | 现在做：持仓处置 → 首笔 / 不挂新单 → 该时段专属提示 → 聚焦观察 |
| `avoid[]` | 现在不做：仓位上限、不接封死、不在确认前先手、退潮不追高…… |
| `basis[]` | 依据：`{k, v, note}`（结构 / 情绪 / 量能 / 宽度 / 状态 / 门控 / 仓位 / 计划 / 持仓） |
| `numbers` | 可复核的原始读数（`fail_rate`、`up_ratio`、`max_total`…) |
| `scope` | 「此刻（盘中）可执行」或「下一交易日（YYYY-MM-DD）执行」 |
| `slot` / `slot_label` / `time` / `date` / `at` | 时段与生成时刻 |
| `note` | 边界声明：只读派生，不改任何判定 |

**各时段专属提示**（`_slot_line`，只用该时刻的字段）：

| slot | 专属提示 |
|---|---|
| premarket | 这份结论先当预案，09:15 竞价验证前不提前挂单 |
| auction | `breadth.open_ratio` 过半 / 不足一半 → 按剧本确认 / 等开盘 30 分钟 |
| open30 | `breadth.fail_rate` >25% → 停止加仓先减仓；>20% 不加仓；否则只按计划确认 |
| intraday | `size_bias.spread`（+状态）与 `liquidity.ratio` → 不押风格切换 |
| t_window | 不留新仓过夜，未了结的 T 仓 14:57 前平掉 |
| close | 现在不能下单——上面是下一交易日的计划 |

### 缺数据不编

- `playbook` 缺失 → `verdict = "数据不足"`、`tone = "unknown"`、headline 明说等
  `/api/v2/action` 就绪；`do` / `avoid` 仍有可执行的保守条目；
- `breadth.open_ratio` 缺失 → 竞价提示退回「只认竞价验证结果」；`fail_rate` 缺失同理；
- `trading` 缺失 → `scope = "以实际时段为准"`。

## 存档（冻结语义，与 watch_archive 同一套）

存储：`data/memory/slot_conclusion/<YYYY-MM-DD>.json`（`KAGENT_SLOT_CONCLUSION_DIR` 可覆盖，测试用）。

- **6 个时段**与 `watch_archive.SLOTS` / 时间轴节点一致：`premarket / auction / open30 /
  intraday / t_window / close`（`slot_of()` 直接复用 `session_phase()` 口径）。
- **live**：本时段每次脉冲都更新 `slots[slot].conclusion`（实时结论随行情变）。
  「verdict / headline / tone」变了才往 `revisions[]` 追加一条摘要（at / verdict /
  headline / tone），上限 40 条；`observations` 计数。
- **frozen**：时段切换（`slot_changed`）或到点（`slot_expired`，读时自愈）→
  `state = "frozen"` + `frozen_at` + `frozen_reason`。**已冻结的时段之后任何观察都被
  忽略，不改 conclusion、不改 frozen_at**。
- 迟到的旧时段观察 → `ignored`，而且**不会**把当前正在 live 的新时段误冻掉。
- **unobserved**：没观测过的时段不出现在 `slots`，`slot_status` 显示 `unobserved`；
  不会伪造「当时结论是空仓」。

```jsonc
{
  "date": "2026-12-17",
  "current_slot": "close",
  "slots": {
    "close": {
      "id": "close", "label": "收盘复盘", "time": "15:00–17:00",
      "state": "live",             // live | frozen
      "opened_at": "…", "first_observed_at": "…", "last_observed_at": "…",
      "frozen_at": null, "frozen_reason": null,
      "observations": 3,
      "conclusion": { /* 上面 build() 的完整输出 */ },
      "revisions": [{"at": "…", "verdict": "只做确认", "tone": "confirm", "headline": "…"}]
    }
  },
  "observations": 3
}
```

## 写路径（脉冲阶段）

- `api.PULSE_STAGES` 新增 `slot_conclusion`（在 `watch_archive` 之后），
  `_stage_slot_conclusion` 读 `action()`（其中带 `slot_conclusion` 实时结论）与 `ctx.data`，
  调 `slot_conclusion.observe_from_action(...)`；`fault_scope="api.pulse.slot_conclusion"`，
  失败记 faults，**不拖垮脉冲**。
- `API_TEST_MODE=1` 时不落盘（同 `watch_archive` 的门）。
- `/api/v2/action` 末尾通过 `_attach_slot_conclusion(payload, bootstrap)` 挂
  `payload["slot_conclusion"]`（实时结论，UI 直接读；失败记 `api.action.slot_conclusion`）。

## 读接口

- `GET /api/v2/slot-conclusion?date=YYYY-MM-DD`（缺省 = 有档案的最新一日）→
  `{date, exists, slots, slot_list, slot_status[], summary, ...}`
  - `slot_status[i] = {id,label,time,state,verdict,headline,frozen_at,_observations}`
  - `summary = {n_slots_observed, n_slots_frozen, n_slots_live, by_slot}`
- `GET /api/v2/slot-conclusion/dates` → `{dates:[...], latest}`

## 前端

- 新组件 `SlotConclusion.tsx`：`verdict` 徽标 + `headline` 大字 + 「现在做」/
  「现在不做」两栏 + 依据条（`basis`，悬停看 note）+ 时间戳。
  - 实时：`action.slot_conclusion`，脚注「更新于 HH:MM:SS · 时段结束后自动冻结存档」；
  - 回看：`/api/v2/slot-conclusion?date=` → `slots[reviewKey]`，显示
    「该时段结论 / 已冻结 HH:MM · 当时那份，之后不再改」。
- `PhaseReport`：
  - 头部下方先显示结论卡（实时或回看冻结）；
  - 原来的 `windows.do/avoid` 通用规则清单收进 `<details class="phrep-do sc-rules">`
    「时段规则底稿 · 通用阈值清单，仅对照（按上面的结论执行）」，**默认折叠**；
  - 回看时不再显示此刻的「关键读数 / 对照目标」和「规则底稿」（那些是此刻的），
    头部宽度 / 成交量优先用该时段冻结结论的 `numbers`（标「当时」）——
    真回看读当时，而不是拿当前数冒充；
  - 回看没有该时段结论 → 如实显示「该时段没有存档结论…」，不回退实时结论。
- `PhaseWorkspace`：**回看一律走 PhaseReport**（包括 close / 盘前节点）；
  原来回看 close 会进「此刻的」ReviewReport，看不到当时冻结的结论。
- `ReviewReport`（实时 close / 盘前）：头部下方也显示实时时段结论卡
  （否则收盘阶段的结论没地方出现）。
- `PhaseJudgement` 的「本时段约束」改读 `action.slot_conclusion.do`（旧 `windows.do`
  仍作兜底），标签改「本时段结论」。
- 「更多 → 关注档案」弹层（`WatchArchivePanel`）：选中时段的关注名单上方也嵌入该时段
  结论（同一日 `/api/v2/slot-conclusion`，`review` 冻结态）；可切日期查看更早的存档。
- 类型：`SlotConclusion` / `SlotConclusionSlot` / `SlotConclusionDay`；`ActionPayload.slot_conclusion?`。

## 限制 / 不做

- 不是新判定：措辞只组合已有 playbook / 门控 / 结构 / 情绪 / 宽度 / 量能，不改任何阈值；
- 不调 LLM：确定性模板（同样输入 → 同样结论，便于测试与复核）；
- 不改卡片中的「主题线 / 判断卡 / 告警 / 纸面」链路；
- 存档只保留每时段最后一份 live 结论 + 摘要式修订记录（不是每一步；
  每一步的原始轨迹仍在 `memory_mirror` 等既有档案里）；
- 旧日期（功能上线前）的时段是 `unobserved`，不会补造一份「当时结论」。

## 验证

- `tests/test_slot_conclusion.py`：结论化（结构化依据、do/avoid、各 action 语气、
  时段专属提示、缺数据如实、6 时段）＋ 存档（冻结 / 不可变 / 迟到旧时段不误冻 /
  读时补冻结 / unobserved / revisions / 持久化 / 手动冻结）＋ 接线（脉冲阶段、
  测试模式不落盘、`_attach_slot_conclusion`、API 路由）。
- 相关：`tests/test_pulse_stages.py` 的 `EXPECTED_STAGES` 已加 `slot_conclusion`。
