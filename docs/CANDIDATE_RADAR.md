# 入场模板候选雷达（L1，只读）

> 2026-12-17 实现。**只读观察层，不是买入建议**；不进入 `allocations` / 纸面 / 下单。

## 它解决什么

「观察池 / 自选观察」回答的是**谁值得盯**：

- 左栏观察池：L1 指数/宽度、L2 题材线龙头/先锋/中军/跟风/观察（角色规则）、L3 持仓；
- 自选观察：用户手动加入（≤20 只），LLM 盘中复算 `last_action`。

「入场模板候选」回答的是**哪些票符合规则买点**：来自
`playbook.alternatives.setups.items`（中军蓄势 / 回踩确认），有买点区间、止损、目标、
RR、score；它**独立于观察池/自选**，不写进 `watchlist.json`。同一时刻两者可以零重合。

雷达只做候选的状态跟踪，不新增买入判断：

| `zone_state` | 含义 |
|---|---|
| `in_zone` | 现价在 `entry_zone` 内 |
| `near_zone` | 高于上沿 ≤ 2% |
| `above_zone` | 高于上沿 > 2%（等回踩） |
| `below_zone` | 低于下沿但未跌破止损 |
| `below_stop` | 现价 ≤ 计划止损 |
| `untradable` | `actionability` 不可成交（如已封死涨停） |

每个候选同时带 `blocked` / `blocked_reason`：`watch_only`、`can_open_new=false` 或
`max_total<=0` 时，**全部只观察，不可买**。即使剧本允许，也只表示「进入盘中 7 闸确认链路」，
不等于 `PLAN_ENTRY`。

## 状态与事件

- 模块：`kagent/live/candidate_radar.py`（内存状态）。
- 每个 pulse 的 `candidate_radar` 阶段（在 `evaluate` 之后）观察一次 `action()`：
  - 进程启动 / 新交易日**首轮只建基线**，不补发「31 只全是新进」的假事件；
  - 之后新进入模板 → `new` 事件 / `CANDIDATE_NEW` info 告警；
  - 从非区间进入 `in_zone` → `entered_zone` 事件 / `CANDIDATE_ENTER_ZONE` info 告警；
  - 离开 `in_zone` → `left_zone` 事件（不告警）；
  - 事件环最多 60 条；`dedup_key = kind:day:code`。
- 两类告警都是 `level=info`、`need_confirm=False`：不弹「关注标的」窗，只进告警环/历史；
  标题带「候选雷达」；`why` 明确写「仅观察 / 不可买」或「仍需盘中 7 闸确认」。
- `DEDUP_WINDOWS`：`CANDIDATE_NEW` 60 分钟、`CANDIDATE_ENTER_ZONE` 15 分钟。
- 状态只在内存；重启后重新建基线（不补发历史事件）。

## API / 数据

- `GET /api/v2/candidate-radar`：当前雷达快照（同 action 的 `candidate_radar`）。
- `GET /api/v2/action` 新增 `candidate_radar` 字段：
  `summary`（n / n_in_zone / n_near_zone / n_new_today / blocked）、`items`、`events`、
  `blocked_reason`、`baseline_only`、`note`。
- 没有改 `allocations` / `paper` / `_run_monitor` 的买入评估；候选仍只在剧本允许开仓时
  由原有 `_stage_action_prewarm` 取 top `SETUP_MONITOR_MAX` 进入 entry_gate 监控。

## 前端

- `frontend/src/board/SetupCandidates.tsx`：标题改为「入场模板候选 · 雷达」；
  顶部 `radarbar` 显示「N 只模板候选 · X 只在买点区 · 剧本… → 全部仅观察」、
  观察时间、首轮基线提示、最近 3 条事件；
- 每行新增 `买点区内 / 接近买点 / 高于买点区 / … / 剧本禁止 / 新进` 标签；
- 独立于左栏观察池/自选；没有「强烈建议」或「可买」按钮；
- `AlertHistory` 新增 `CANDIDATE_NEW` / `CANDIDATE_ENTER_ZONE` 中文标签。

## L2 可执行接入（2026-12-17 下午）

> 前提仍是「不改变今日 NO_TRADE 行为」：只有市场状态与判断门控都允许、且预算>0 时才会发生。

- `attach_strategy` 在 `gate_obj = gating.gate(cards)` 与 `alternatives = _alternatives_for(...)` 之后：
  - 若 `regime.can_open_new` 且 `gate.factor > 0` 且 `regime.max_total × factor > 0`：
    调 `_setup_strategy_plans(...)`，从 `alternatives.setups.items` 里取 **actionability 可成交**、
    按 score 排序的前 `SETUP_PLAN_MAX=10` 只，去重后 append 到 `plans`（**龙头 plans 在前，setup 在后**）；
  - 再交给原有 `build_playbook`：`max_new` / 凯利归一化 / 板块上限决定谁真正拿 `allocations`；
    setup 的 `kelly/size` 由 `_apply_setup_kelly` 按**同口径独立凯利**计算：用自己的止损幅度
    `abs(stop.pct)/100`、同一份 `p_win/samples/kelly_b`、`cap=0.20`、`regime_budget=rg.max_total`、
    `confidence=rg.confidence`；`size.pct == kelly.pct`，不再写死单票上限；
  - 若龙头全封死、setup 有可成交候选 → `tradable` 不再为空 → `can_open` 可成立，allocation 落到 setup；
  - `_stage_action_prewarm` 本来就取 `data["plans"]` + top `SETUP_MONITOR_MAX` setups，因此 setup
    进入 `entry_gate` 7 闸；`_paper_inputs` 读 `data["plans"]`，因此纸面也能看到 setup；
  - `candidate_radar` 读取 `playbook.allocations` 给每条候选标 `allocated` / `allocation_weight`；
    `summary.n_allocated` / `allocated_weight` 同步；UI 对已分配候选显示「已分配 X%」标签，
    L2 不会把「候选」和「已分配」混为一谈；
  - `NO_TRADE` / gate factor=0 / 预算 0 时：**不追加 setup**，行为与之前完全一致。
- 当前 2026-12-17 仍是 `NO_TRADE`，所以今天 live 不会走到 L2；L2 由合成 regime/gate 单测验证。

## 已知限制

- 扫描范围仍是热门前二概念成员（由 `_alternatives_for` 决定），不是全市场 5,000 只；
- L2 只接 top10 可成交 setup；其余仍在候选雷达里只观察；独立凯利已接（D15-36），
  但仍是原 `kelly.compute` 的同一份胜率样本，模板本身没有独立验证过的胜率；
- 今天 `NO_TRADE`，雷达仍全部 `blocked`；「今天没有可执行标的」这一事实不变；
- 模板/量能结构尚无通过 OOS 的正超额证据 → 不能叫「强烈建议」；L2 只是让「剧本允许时」
  的模板候选进入原有分配/7 闸/纸面链路，不是给它们背书。

## 验证

- `tests/test_candidate_radar.py`：7 passed（状态分类、基线静默、new/entered/left、
  允许开仓分支、跨日重置、view 快照、pulse stage 接线、allocation 标记）。
- `tests/test_candidate_execution_l2.py`：4 passed（过滤不可成交/去重/上限；允许开仓时
  setup 进 plans 并拿到 allocations；剧本禁止时不追加；独立凯利按止损宽度不同）。
- 相关测试合计 `candidate_execution_l2 + candidate_radar + buyable_funnel_wiring + action +
  live_v2 + strategy + pulse_stages` → **141 passed**；独立凯利后全量 pytest（停服务后）
  **2267 passed, 2 deselected**（459.99s）；前端 `npm test` 27/27。
- 实测（2026-12-17 12:38）：31 只候选，全部 `in_zone`、`blocked=true`、`NO_TRADE`；
  `/api/v2/candidate-radar` 返回；UI `.radarbar` 可见，无 console error。
- 午盘实测（13:03–13:06）：产生 8 条 `CANDIDATE_NEW`（长芯博创、唯科科技、珠海冠宇、
  维宏股份、国机精工、华天科技、远东股份、双杰电气），全部 `need_confirm=false`、
  `why` 写明「剧本「不开新仓」· 总仓 0% → 仅观察，不可买」；见 `/api/v2/alerts/live`。
