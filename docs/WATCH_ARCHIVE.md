# 阶段关注档案（Watch Archive）

> 2026-12-17 实现。**只读记录层，不是买入建议**；不改变任何判定 / 仓位 / 告警。
> 代码：`kagent/live/watch_archive.py`（核心）+ `kagent/live/api_watch_archive.py`（只读 API）
> + `frontend/src/components/WatchArchivePanel.tsx`（回看面板）。

## 它解决什么

看板上的「现在盯这些标的」（时段报告）、「当前时段 · 具体判断」（建仓观察 / 建仓建议）、
「入场模板候选 · 雷达」都是**实时**从 `action.plans` / `action.holdings` /
`candidate_radar` 算出来的——下一秒又换一批。于是：

- 上午 09:34 系统让我盯的是哪几只？现在点回那个时段，看到的是**此刻**的名单；
- 某只票昨天被列为建仓观察，后来不见了——它**为什么被纳入**、**又为什么退出**？
- 想拿历史关注名单做反思/调权，却没有一份「当时的账本」。

阶段关注档案把「**当时说盯谁**」按时间段冻结，并给每只票留下进退理由。

## 数据模型

按交易日一个文件：`data/memory/watch_archive/<YYYY-MM-DD>.json`（`KAGENT_WATCH_ARCHIVE_DIR` 可覆盖，测试用）。

### 时间段（6 个）

与看板时间轴（`api._timeline`）的节点 id 一致：

| id | 标签 | 时间 | session_phase |
|---|---|---|---|
| premarket | 盘前归因 | 08:30–09:15 | PREMARKET |
| auction | 竞价验证 | 09:15–09:30 | AUCTION |
| open30 | 开盘 30 分钟 | 09:30–10:00 | OPEN_VERIFY |
| intraday | 盘中监控 | 10:00–14:00 | INTRADAY_MONITOR（午休仍属盘中） |
| t_window | 尾盘 | 14:00–15:00 | T_WINDOW |
| close | 收盘复盘 | 15:00–17:00 | CLOSE_JOURNAL |

`slot_of(now)` 完全走 `session_phase()` 的同一口径（不再自己写边界）。`IDLE` → `None`
（收盘后/周末不产生新时段）。时间轴里的「三档预案（plan）」没有对应的会话阶段/pulse，故不在此列。

### 关注标的（`kind` 四类，按 `code` 合并）

| kind | 来源 | 例子 |
|---|---|---|
| `plan` | `action.plans` | 「建仓观察 · 只做竞价确认」`／「建仓建议」（剧本允许开仓且可成交） |
| `hold` | `action.holdings` | 持仓处置 |
| `candidate` | `candidate_radar.items` | 入场模板候选 · 中军蓄势 |
| `pool` | `watchlist.L2` + `market.leaders` | 观察池 · 龙头／先锋／中军／跟风 |

同一只票可同时在多类里出现：`kinds` 列出全部来源，`label` 取优先级最高
（plan > hold > candidate > pool），`why` 汇总所有来源的理由。

每条快照项：

```jsonc
{
  "code": "300638", "name": "广和通",
  "kind": "plan", "kinds": ["plan", "pool"],
  "label": "建仓观察", "labels": {"plan": "建仓观察", "pool": "先锋"},
  "why": ["计划：只做竞价确认 — 今日已涨停，次日开盘价决定一切，不追高开",
          "不可成交：已封死涨停",
          "窗口 auction → open30 · 买点 21.14–21.89 · 止损 19.75 · 目标 25.06 · RR 2 · 仓位 12%",
          "观察池：先锋 — 涨停中最早封板 09:35"],
  "facts": {"close": 21.25, "chg": 19.99, "tradable": false, "actionability_label": "已封死涨停", "…": "…"},
  "state": "plan|建仓观察||False||只做竞价确认"   // 状态签名：变了就留 change
}
```

### 时段记录（`slots[slot_id]`）

```jsonc
{
  "id": "auction", "label": "竞价验证", "time": "09:15–09:30",
  "state": "frozen",                   // live（进行中）| frozen（已冻结）
  "opened_at": "…", "first_observed_at": "…", "last_observed_at": "…",
  "frozen_at": "2026-12-17T09:30:05", "frozen_reason": "slot_expired",
  "observations": 42, "items": [...], "summary": {"n": 65, "by_kind": {...}, "by_label": {...}}
}
```

**冻结规则**（核心）：

- 观察到一个**不同** slot → 把旧 slot 冻结（`slot_changed`）；旧 slot 的 `items` 原样成为快照；
- 读到时已过该 slot 的 `end` → 自动补冻结（`slot_expired`，即便进程中途停了，`day()` 读时也会落定）；
- **已 frozen 的 slot 之后任何观察都被忽略**（返回 `ignored=True`），不改名单、不改 `frozen_at`。

### 进出账本（`items[code]`，当日「曾经关注过」）

```jsonc
{
  "code": "688519", "name": "南亚新材",
  "first_seen_at": "…", "first_slot": "auction",
  "last_seen_at": "…", "last_slot": "open30",
  "still_watched": false,
  "slots": ["auction", "open30"],
  "episodes": [
    {
      "entered_at": "…", "entered_slot": "auction",
      "entered_label": "中军蓄势",
      "entered_why": ["模板候选：中军蓄势", "模板理由：主线中军…", "买点状态：买点区内", "可买性：…"],
      "entered_facts": { "score": 99.1, "zone_state": "in_zone", ... },
      "exited_at": "…", "exited_slot": "auction",
      "exit_reason": "离开买点区（高于买点区）",
      "exit_reason_code": "left_zone",
      "exit_reason_basis": "候选雷达事件 left_zone",
      "last_label": "中军蓄势", "last_state": "…"
    }
  ]
}
```

- **进入**（第一次或被退出后重新进入）→ 新开 episode，带 `entered_why`；
- **退出**（上一轮观察在、这一轮不在）→ 关闭 episode，带 `exit_reason` / `exit_reason_code`；
- **状态变化**（still_watched，但 `state` 签名变了，如 `in_zone → above_zone`、可买性变化）→
  只记一条 `change` 事件，不拆 episode、不算退出重进。

#### 退出原因码

| code | 含义 | 来源（当时可观测事实） |
|---|---|---|
| `left_zone` | 离开买点区 | 候选雷达事件 `left_zone` 的 `message` |
| `removed_from_radar` | 移出候选池 / 不再命中入场模板 | 候选雷达名单中消失 |
| `dropped_from_plan` | 移出计划名单 | `action.plans` 中消失 |
| `dropped_from_holding` | 移出持仓 | `action.holdings` 中消失 |
| `dropped_from_pool` | 移出观察池 | `watchlist.L2` / `leaders` 中消失 |
| `dropped` | 不再关注（无更细依据） | 最新观察中消失 |

> **不臆测**：原因只来自当时能观测到的事实（雷达事件 message、名单消失）。
> 没有直接依据时如实写「不再在名单中」并标 `dropped`。

## 写路径（脉冲阶段）

`api.PULSE_STAGES` 新增 `watch_archive`（在 `candidate_radar` 之后）：
每次脉冲 `_stage_watch_archive` 读 `action()` 与 bootstrap，调
`observe_from_payload(...)`。`fault_scope="api.pulse.watch_archive"`（记录失败记 faults，
**不拖垮脉冲**）。

## 读接口

- `GET /api/v2/watch-archive?date=YYYY-MM-DD` → 当日档案
  - `slots`（dict）/ `slot_list`（有序数组）/ `slot_status`（6 时段的状态 + 条数）
  - `items`（当日曾关注账本，含 episodes）/ `events`
  - `summary`（`n_items` / `n_exited` / `n_still_watched` / `exit_reason_counts` / …）
  - `exists`；`date` 缺省 → 最新有档案的一日（都没有 → 今天，`exists=false`）。
- `GET /api/v2/watch-archive/dates` → `{dates: [...], latest: ...}`

**三态不是两态**：`slot_status[i].state ∈ live | frozen | unobserved`。
没被观察过的时段显示 `unobserved`，明确区分「没跑」与「关注 0 只」；
`day()` 不会为没有记录的时段伪造空名单。

## 前端

- 「⋯ 更多 → 回看 → 关注档案」→ `WatchArchivePanel`（只读弹窗）：
  - 顶部时间段页签（状态/条数）；左侧选中时段的冻结快照（每条带 label + `why`）；
    右侧「当日曾经关注过」（仍在关注 / 已退出；展开看每个 episode 的进入理由与退出原因）。
- 点时间轴节点回看时，`PhaseReport` 的关注名单区改读**该时段冻结快照**
  （不再显示实时名单）；同时隐藏底部「当前时段具体判断」（那是此刻的，避免混淆）。
  没有该时段档案时如实说「该时段没有被观测过」。
- 实时（未回看）时，PhaseReport 的名单照旧是实时 action —— 未变。

## 限制 / 不做

- 不是判断卡：不参与徽章、风控、纸面或下单；
- 关注名单的来源是「看板当前展示的那些」；`action.windows` 的读点/纪律不在名单里；
- 冻结后不可改：如果当时观测有误（数据坏了），档案保留当时的原样——修正应追加，
  不是覆盖（与项目「只追加/可证伪」一致）；
- 退出原因只覆盖「从名单消失」这一直接事实；不推断因果。
- 状态变化事件只记 `change`，历史态在事件里（`from_state` / `to_state`），不单独回放。

## 聚焦观察（focus，D15-38）

用户反馈「对封死涨停板的标的关注过多」。关注档案的条目上多了一个 `focus` 标记
（来自 `bootstrap.focus`，口径见 `docs/FOCUS_WATCH.md`）：

- 条目字段：`focus: bool`、`focus_signals: ["accel"|"lead"]`、`focus_why: [...]`、`focus_score`；
  `state` 签名里也带 `focus|watch` → 同一只票进出聚焦会留 `change` 事件；
- `slots[*].summary.n_focus` 该时段聚焦只数（注意 focus 的扫描范围含题材线 roles，
  可能大于本档案的 watch 条目集合，`bootstrap.focus.n` ≥ 档案里的 `n_focus`）；
- 前端档案面板：聚焦条目排前、带「聚焦 · 加速/引领」标签、「只看聚焦」开关；
- 不是「不记录封死涨停」：封死涨停仍在档案/观察池里，只是不进聚焦位。

## 卡片化与折叠（D15-39）

- 三处名单统一用 `frontend/src/components/WatchCard.tsx` 的**卡片网格**：
  时段报告「聚焦关注」、时间轴回看「该时段的关注名单」、关注档案弹层快照；
- **整卡可点 → 个股详情**（`useFocus.openStock`，回看态自动清除）；档案弹层里的卡片
  会先关弹层再打开个股；键盘 Enter/Space 同样可点；
- 档案/回看名单按 「聚焦 → 其他关注 → **回踩确认（等待回踩确认）**」 分组：
  回踩确认（`label == '回踩确认'`，或 `facts.zone_state == 'above_zone'` 等回踩）常几十只，
  收进 `<details class="wa-fold">` **默认折叠**，点 summary 展开/收起；
  聚焦条目始终在折叠外先展示（即使它也是回踩确认）；
- 「现在盯这些标的」的 `TargetCard` 也接上了点击 → 个股详情。

## 验证

- `tests/test_watch_archive.py`：30 个用例（时段映射、建项/合并理由、首次进入、
  change 不拆 episode、时段切换冻结、冻结后忽略新观察、超时读时补冻结、
  radar 事件退出理由、plan/pool 退出理由、重新进入新 episode、
  持久化/汇总、pulse 阶段注册与接线、API 三态）。
- `python -m pytest tests/test_watch_archive.py tests/test_pulse_stages.py -q`
