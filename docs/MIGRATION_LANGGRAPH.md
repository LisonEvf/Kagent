# LangGraph 状态机 vs 在线判定：谁更有优势、迁移要改什么、会付出什么代价

> 基线：HEAD `dfc7518`。**本文的所有数字都来自本机实测**，复验命令见文末。

---

## 0. 结论先行

| 问题 | 结论 |
|---|---|
| **谁更有优势？** | **形态上 LangGraph 更有优势，竞争力上在线链路更有优势。** 两者的优势不在同一维度，直接比较「谁赢」是错的提问方式 |
| **改不改？** | **改，但不要移值。** 把在线链路「接进」图（图负责时序与编排，在线判定作为节点），而不是把在线逻辑「翻译成」节点 |
| **最大的坑** | **不是性能**（实测 17.7 s 里 16.2 s 是 LLM 网关探测超时，图本身 ≈ 1.1 s），而是**切换会推翻一个用户可见的产品契约**：在线链路的判断每 30 秒变一次，状态机的一天只有一格 |

---

## 1. 两条链路的实测对照（同一份 5500 只快照输入）

```
[LangGraph]  invoke_orchestrator     17763.7 ms   输出 32 个键
             auction_verdict / open30_verdict / verification_records(2) / overall_badge
             structure_hypothesis / review_card / scenario_plan / journal_entry / discussion(2)
             signal_events = []   ← 空

[live]       build_judgements          11.6 ms   → 4 张判断卡 J1-J5（含 checks 与证伪条件）
[live]       evaluate                   0.0 ms   → 0 条告警
```

### 1.1 那 17.7 秒花在哪：**不是图，是网关探测**

cProfile 结果（610 个函数，前 18 项已能解释全部耗时）：

```
invoke_orchestrator                        17.340 s
 └ langgraph pregel.main.invoke             17.340 s
    └ ... 9 个节点 runnable.invoke           17.331 s
       └ LLMClient.__init__          ×4       17.317 s   ← 每一次 new 都在建 provider
          └ gateway.build_provider   ×4       17.317 s
             └ httpx.get(/health)    ×4       16.192 s   ← 单次 5.0 s 超时（本机没有网关）
```

`PreMarketAgent.__init__` 写的是 `self.llm = llm or LLMClient()`，而 `LLMClient.__init__`
无条件走 `gateway.build_provider()` → `httpx.Client(timeout=3.0).get("/health")`。

**单独测量**：

```
build_provider  5016 ms  -> FallbackLLMProvider
```

> 只看调用次数会被骗：profile 显示 `httpx.get` 只被调 **4** 次，却吃掉 16.2 s。
> 如果只测一遍、只测一次 profile，很容易得出「图很慢」的错误结论。

**去网络后的真实开销**：`compile_orchestrator` 5.8 ms、`build_graph` 4.2 ms，
单次 invoke ≈ 1.1 s（≈ 17.3 s − 16.2 s），其中包含 9 个节点的 Pydantic 构造与状态合并。
**图的框架开销不是瓶颈，节点里「顺手 new 一个带网络探测的客户端」才是。**

---

## 2. 谁更有优势：分维度看

### 2.1 形态与范式 —— **LangGraph 明显领先**

| 维度 | LangGraph 状态机 `agents/` | 在线判定 `live/` |
|---|---|---|
| 阶段流转 | **显式 StateGraph**，11 节点、3 条条件边 | `session_phase()` 返回字符串，**流程在 `_run_monitor` 里平铺** |
| 断点续跑 | `interrupt()` + checkpointer，`run_day_checkpointed` 可从 checkpoint resume | 无（重启即从头） |
| 人工介入 | `HumanDecision` 契约统一，未识别动作默认 reject（fail-closed） | `POST /decision` 留痕，不阻断流水 |
| 状态约束 | `_validate_initial` 拒绝未知键（LangGraph 会静默丢弃），32 个键显式声明 | 22 处 `snap["breadth"]` 裸取，缺键即 KeyError |
| 依赖装配 | `AgentRegistry` 显式装配 + 装配期 selfcheck | 模块级单例 + 裸 import |
| 防失控 | `recursion_limit=50`、`cost_used > budget_tokens → CLOSE` | 靠 LLM 预算与去重窗口，无全局熔断 |

**这一块 LangGraph 赢得很干净**：它回答的是一个在线链路根本不敢正面回答的问题——
**「一个交易日」到底是一个什么对象？** 在线链路里它是隐式的（靠 `as_of` 字符串和
`_pulse_state` 拼出来），状态机里它是显式的（一次 `invoke_orchestrator` = 一天闭环）。

### 2.2 实时性与信息密度 —— **在线链路压倒性领先**

| 维度 | LangGraph | live |
|---|---|---|
| 判断产物 | 假设卡 + 三段验证结论（面向「日」） | 4–5 张判断卡（含 checks / 证伪条件 / 对立面，面向「此刻」） |
| 刷新频率 | **一天一次**（`journal` job 调 `run_day`） | 30 秒一次（`pulse`），且 30 秒内可多次 |
| 产出字段 | 32 个键，`signal_events=[]` | 22 处快照字段驱动，告警 20+ 种 |
| 消费方 | 无 UI 直接消费 | 1 个 `bootstrap` 撑起整个看板 |
| 用户可见性 | 影子运行 / 探针 | 每一屏 |

**实测最有说服力的一行**：同一个输入，状态机产出的 `signal_events` 是**空列表**——
因为它的 `sector_anomalies` / `divergences` 入参是空。而在线链路的同一时刻，
`evaluate()` 会拿快照算出告警。**状态机缺的不是能力，是「每 30 秒喂一次数据」的驱动。**
它现在的输入是一次性传入的 `initial` 字典，等价于「一天只睁眼一次」。

### 2.3 领域正确性 —— **在线链路赢，而且赢得致命**

状态机的 `OPEN_VERIFY → INTRADAY → T_WINDOW` 是**线性推进**，走进去就出不来。
在线链路里 `session_phase()` 是**每次重新求值**的纯时间函数：

```
14:09 判「撤退」→ 总仓 0%  …  14:31 盘面修复 → 自动判回「无主线轮动」
```

`DECISIONS.md` 的 D12 记录正是这个场景（14:09 剧变）。**盘中的判断必须可逆**，
而状态机一旦走过 `OPEN_VERIFY → RISK_HALT`，只能顺着边走，回到 `INTRADAY` 需要人为加边。

### 2.4 结论

> **LangGraph 的优势在「形态」，在线链路的优势在「内容」。**
> 现在的问题是：**形态最好的那条链路产出的信息最少，产出最多的那条链路形态最松。**

这正是「接进图」而不是「二选一」的理由。

---

## 3. 用 LangGraph 需要改什么

按**改动风险从低到高**排序。前 3 项是不做也不行、且风险极低的部分；第 4 项之后是真正的工作量。

### 第 0 档 · 前置卫生（不改就会放大迁移风险）

| # | 改什么 | 为什么必须 | 状态 |
|---|---|---|---|
| P-1 | `PreMarketAgent` 的 `LLMClient()` 改为**惰性创建**（`@property` + setter，注入实例原样返回） | 每 invoke 白烧 5 s × 4 次网络超时；迁移后节点更多会成倍放大 | ✅ 已完成 |
| P-2 | `gateway.build_provider` 探测结果**进程级缓存**：成功 600 s / 失败 30 s（失败必须能过期，否则网关后启动接不上） | 同上；且这是全仓多处共用的隐患 | ✅ 已完成 |
| P-3 | 修 `state.py` 里 `_UNKNOWN_KEYS` 与代码 `UNKNOWN_KEYS_GUARD` 的命名不一致 | 文档与代码漂移正是本项目自己列出的 R9 事故类型 | ✅ 已完成 |

**实测收益（改完之后重跑）**：

```
invoke x3 ms: [4732.4, 5.3, 4.3]     ← 改之前是 [17663.7, 17845.7, 17869.9]
probe 1st=4514 ms  2nd=0.01 ms  3rd=0.00 ms
```

单次 invoke **17.7 s → 5 ms**（稳态）；首次 4.7 s 里那 4.5 s 是进程启动后的**唯一一次**探测。
这是这次迁移最便宜的一笔收益，而且**与是否迁移无关**，早改早赚。

回归测试：`tests/test_llm_probe_cache.py`（8 例，0.62 s）。守四件事——探测只发生一次、
按 base_url 分别缓存、失败按 TTL 过期可自愈、端到端 invoke 不许被网关阻塞。

### 第 1 档 · 让图能承接在线数据（核心工作）

| # | 改什么 | 具体改法 | 影响面 |
|---|---|---|---|
| 1 | **快照字段补全** | 状态机读 `market_snapshot[dict]`，在线读 `snap["breadth"]` / `snap["liquidity"]` / `snap["size_bias"]["spread"]`。`cards.py` 里有 **22 处裸取**，缺键直接 KeyError（本次实验就踩了 `count` 与 `main_net_yi` 两处） | `contracts/market.py` + `judgements_parts/*` |
| 2 | **`MarketSnapshot` 契约扩容** | 现在只承载涨停宽度；需要增加 `liquidity.main_net_yi`、`hot_concepts[].count`、`daily[]` 等判断卡必需字段 | 契约导出 → 前端 `types.ts` 联动 |
| 3 | **脉冲驱动节点** | 把 `pulse` 的每一次评估变成图的一次执行（或把 `evaluate()` 包成一个 `INTRADAY` 节点），**节点输入是本次快照，输出追加到 `signal_events` / `discussion`** | `orchestrator.node_intraday` |
| 4 | **状态机支持同阶段内部循环** | `INTRADAY → INTRADAY`（下一个脉冲）而不是 `INTRADAY → T_WINDOW`。需要 `recursion_limit` 按「每脉冲多次重入」重算，否则 50 次上限在 30 秒脉冲下只能撑 25 分钟 | `build_graph` + `RECURSION_LIMIT` |
| 5 | **`run_day` 语义拆分** | 现在的 `run_day` = 一次性跑完整天。要拆成 `run_phase(phase, inputs)`：**每个阶段独立可调、可重入、可重放** | `runtime/driver.py` |

### 第 2 档 · 让图能替掉 scheduler 与两个"隐形调度器"（代价最大）

| # | 改什么 | 说明 |
|---|---|---|
| 6 | **`iv_scan` 并入图** | 现在 `iv_scan` 是独立注册的 `JobSpec`，`clock.py` 用 `DateTrigger` 一次性展开 240 天。并入图后需要 `boundary` 作为状态键传入 |
| 7 | **两套调度器收敛为一套** | `trigger_owners.py` 已经承认「两套调度并存」，其解法是**划边界 + 自检**，不是合并。用 LangGraph 意味着**要真的合并** |
| 8 | **跨脉冲状态必须外置** | 最关键的一处：`EntryTracker._streak`（连续 N 次站稳才确认建仓）。图是无状态重入的，「上膛→击发」的持续性必须落到 checkpointer 或 Redis，**否则七道闸门里的第 ⑥ 道直接失效** |
| 9 | **`memory_mirror` 的 trail 逻辑** | 盘中轨迹（变化 ≥0.05 才落一行）现在是 `pulse` 里直接调的。进图后要么变成节点，要么继续在图外——**这一步决定记忆层是否也在"图里"** |
| 10 | **SSE 事件源** | `/stream` 现在读 `_alerts` 环形缓冲 + `_pulse_state`。进图后要从图的 `astream` 取事件，SSE 协议要重新对齐（前端 `types.ts` 里的 `alert` / `pulse` / `ping` 三种消息） |

### 第 3 档 · 测试与运维（迁移真实成本的大头）

| # | 改什么 | 规模 |
|---|---|---|
| 11 | 状态键变更 → **`tests/test_orchestrator*.py`、`test_runtime_driver.py`、`test_e2e_day.py`、`shadow_run/*` 全量适配** | 直接依赖 `invoke_orchestrator` 的测试文件 **6 个**，`shadow_run` 2 个 runner |
| 12 | 在线链路的 `tests` 打桩点 | ✅ **审计完成，见 §6 —— 结论比预估好得多** |

## 6. 打桩点审计结果（已实测，不是估算）

对 `tests/*.py` 里所有 `monkeypatch.setattr(live_api, "...")` 做了统计：

| 被 patch 的符号 | 次数 | 迁移后是否失效 | 说明 |
|---|---|---|---|
| `_service` | **15** | **不会失效** | 它是**服务对象**，不是流程函数。换编排器仍要从同一处取快照 |
| `_analyst` / `get_analyst` / `get_narrator` / `llm_allowed` | 9 | 不会失效 | 都是**能力对象**，与谁编排无关 |
| `_fast` / `_archive_backfilled` | 2 | 不会失效 | 同上 |
| **`_run_monitor`** | **0** | —— | **没有任何测试 patch 它** |
| **`_bootstrap`** | **0** | —— | **没有任何测试 patch 它** |

> **这是本次最重要的实测结论**：我在 §3 预估的「打桩点大面积失效」**不成立**。
> 测试全部打在**对象**上（`_service` 等），没有一个打在**流程函数**上
> （`_run_monitor` / `_bootstrap`）。原因很值得记一笔——设计者刻意把依赖做成
> **可注入的对象**，而不是让测试去 mock 流程。`Kagent-教学评析 §3.4` 记录的那个
> 「monkeypatch 静默失效」的坑，在这部分**已经被绕开了**。

**对迁移计划的影响**：

- 第 3 档测试成本从「未知，可能很大」降到 **「基本为零」**；
- 真正需要适配的只剩 §3 第 11 项：直接吃 `invoke_orchestrator` 的 6 个测试文件 + 2 个 shadow runner；
- 也就是说，**迁移的真实障碍回到 §3 第 1 档的技术工作（状态机自循环 + 跨脉冲状态外置），而不是测试塌方。**

---

## 4. 对当前状态的影响

### 4.1 会变好的

| 项 | 现在的状态 | 迁移后 |
|---|---|---|
| 单次 invoke 耗时 | 17.7 s（其中 16.2 s 是网络超时） | **≈ 1.1 s**（这是 P-1/P-2 的收益，不依赖迁移） |
| 一天的流程可回放 | 不可能（在线链路无 checkpoint） | `thread_id = 交易日`，checkpoint 可 resume |
| 人工点语义 | 两个入口两套写法（`/decision` 与 `interrupt`） | 统一为 `HumanDecision` |
| 未声明状态键 | 在线链路 22 处裸取会 KeyError | 入口校验，装配期暴露 |
| 「没人看的时候」 | pulse 只在前端开着时才有效 | 图可离线跑完，天然适合影子运行 |

### 4.2 会变差的（必须提前接受）

| 风险 | 具体后果 | 缓解 |
|---|---|---|
| **实时性** | 图的一次执行 ≈ 1.1 s，30 秒脉冲下占用 3.7% CPU 时间片；但**若某节点阻塞（LLM），整条脉冲被拖住** | 节点必须分「同步快节点」与「异步慢节点」，LLM 走图外旁路 |
| **可逆性丧失**（最危险） | 线性状态机 + RISK_HALT 单向，盘中判断一旦翻转，回不去 | 显式加回边 `RISK_HALT → INTRADAY`，并定义「解除冻结」的判定 |
| **调试复杂度** | 现在断点在一个函数里打；之后断点在一张图里，**必须先知道是哪条边走到了这里** | 强制 `astream` 输出节点级事件 |
| **成本** | 一次脉冲 = 一次图执行，checkpoint 会按脉冲落库 | 只在阶段切换时落 checkpoint，脉冲不落 |
| **测试成本** | 6 个测试文件 + 2 个 shadow runner 直接依赖 `invoke_orchestrator` | 先做**打桩点审计**，再动架构 |

### 4.3 不会变的

- `kagent/rules`、`kagent/strategy`、`kagent/live/monitor.evaluate` 都是**纯函数**，
  与谁编排无关——这是项目最值钱的架构资产，迁移**不应该碰它们**；
- 判断卡、证伪闭环、徽章投影的**口径**不会因为换编排器而变；
- 前端的 `bootstrap` 契约可以保持不变（只要 `build_judgements` 照旧被调用）。

---

## 5. 建议路径（如果只做三件事）

1. **先做第 0 档**（P-1 / P-2）：17.7 s → 1.1 s，改两处、无架构风险、不迁移也能享。
2. **做一次「打桩点审计」**：找出所有依赖 `api._run_monitor` / `api._bootstrap` 的测试，
   这是迁移真实成本的唯一准确估计方式（现在写的都是猜的）。
3. **只接一个节点进图试水**：把 `evaluate()` 包成 `INTRADAY` 节点，让 `INTRADAY → INTRADAY`
   自循环一个交易日。**用一个节点的成败来回答「要不要全接」**，而不是先改 32 个状态键。

> 反直觉但重要：**这次迁移最大的风险不是技术，是"看起来完成度更高"**。
> 状态机有 1754 个测试、有 checkpoint、有状态图，迁移完会显得「架构更正规」；
> 但如果 `EntryTracker` 的跨脉冲状态没处理好，**用户会先感知到「建仓建议又开始抽搐了」**——
> 而那正是七道闸门最初要解决的问题。

---

## 7. 试水结果（已执行，不是计划）

按 §5 的第 3 步做了最小可验证单元：`kagent/agents/intraday_tick.py` +
`build_graph(with_intraday_loop=True)`。**默认关闭**，既有闭环输出结构一字未改。

### 7.1 真实节奏下的表现

```
ticks        = 480 / 480        ← A 股一天 4 小时 × 30 秒脉冲
elapsed      = 4.61 s  (9.61 ms / tick)
phase        = CLOSE
journal      = 有        badge = falsified
tracker.as_of= 2026-12-11       ← 跨 480 次重入，跨脉冲状态没丢
RESULT       = PASS
```

**§3 第 4 项警告的「`recursion_limit=50` 只够撑 25 分钟」问题，已用显式 tick 预算解决**：
不用图的递归上限当熔断（那会以异常中断整条闭环），而是数 `intraday_ticks`，
到上限**平滑出圈**到 `T_WINDOW`。480 次重入下 `recursion_limit` 自动放宽到 1010。

### 7.2 试水暴露的两个真实设计问题

| 问题 | 现象 | 处理 |
|---|---|---|
| **孤岛节点** | 试水路径下原 `INTRADAY` 节点仍被注册，连不进去却出现在图里 | 拆成 `INTRADAY_SEED`（进场前跑一次原 sentinel 判定，保持入场语义）+ `INTRADAY_LOOP`（自循环） |
| **入场语义可能丢失** | 直接 `OPEN_VERIFY → INTRADAY_LOOP` 会跳过风格切换 / 诱多诱空的首次判定 | 保留 `INTRADAY_SEED`，它置了 `risk_halt` 就照旧转 `RISK_HALT` |

第二条是试水最重要的收获：**图化时最容易丢的不是数据，是「第一次的语义」**。

### 7.3 试水结论

**图能承接 30 秒级重入**（9.6 ms/tick，远低于 30 秒预算），
**跨脉冲状态能活过节点边界**（`EntryTracker.snapshot()`/`bump()` 复用生产接口，JSON 往返无损）。

因此 §5 第 3 步的答案是「**可以继续接**」——
接下来真正的工作在第 2 档：把 `iv_scan` 并入、收敛两套调度、对齐 SSE 事件源。

---

## 8. 第 2 档 · 第 1 步：IV_SCAN 并入图（已完成）

`kagent/agents/iv_scan.py` + `build_graph(with_iv_scan=True)`，**默认关闭**。
节点夹在 `AFTER_HOURS → IV_SCAN → PLAN_READY` 之间：先知道「今天各区间被哪些规则
扫过」，再据以出预案。

### 8.1 一处必须自我修正的错误

§3 第 7 项我写过「用 LangGraph 意味着要真的合并，**边界自检随之失效**」。
**读完 `trigger_owners.check()` 的实现后，这个判断是错的。**

`check()` 只做登记一致性校验：调度器注册了但 OWNERS 没登记、登记为
`deferred` 却没写原因、某个类别多个 owner。它**不校验「谁真的在跑」**。
所以无论是 APScheduler 调还是图调，自检结论都成立，**不会失效**。

> 教训：迁移风险评估里，「某项机制会失效」必须读代码确认，不能靠"感觉它依赖旧架构"。

### 8.2 节点的三条契约（都有对应用例）

| 契约 | 为什么 | 实测 |
|---|---|---|
| **`status` 原样保留** | `no_vector` / `backend_missing` / `disabled` / 命中，四种状态压成一个数就分不清「没信号」和「没跑」 | 4 种状态各一例 |
| **边界幂等** | 补跑/重启后同一 `(hh,mm,code)` 不得重复计入「今天扫了几个区间」 | 同边界连跑两次，`iv_scanned` 仍为 1 项 |
| **计算层缺失不是错误** | 扫描抛异常记 `status=error`，**不中断闭环**、不假装成功 | 桩抛异常 → 状态里有原因 |

**`no_vector` 不计入分母**：PRE（不在 09:30–15:00 分钟网格）与 POST（无 Bar）
本就不产生向量，把它们算进「已扫区间」会让覆盖率错位。

### 8.3 与试水节点的关系

两个开关**叠加而非互斥**：`build_graph(with_iv_scan=True, with_intraday_loop=True, ...)`
同时出现 `IV_SCAN` / `INTRADAY_SEED` / `INTRADAY_LOOP`，已有对应用例。

## 9. 第 2 档剩余工作

| # | 任务 | 状态 | 说明 |
|---|---|---|---|
| 6 | `iv_scan` 并入图 | ✅ 节点 + 调度侧均已切换 | `app.py` 的 `iv_scan` JobSpec 改用 `make_graph_job_handler()`；`KAGENT_IV_VIA_GRAPH=0` 可回退旧直调 |
| 7 | 两套调度器收敛 | ⬜ 未开始 | 产品级决策；风险见 §8.1 修正后 |
| 10 | SSE 事件源 | ⬜ 未开始 | `/stream` 读 `_alerts` 环形缓冲；图化后事件要来自 `astream` |

### 9.1 调度侧切换的两个细节

**① 逃生门。** `make_graph_job_handler()` 默认走图，`KAGENT_IV_VIA_GRAPH=0`
回退到旧直调路径。两条路径**落库结果一致**，区别只在是否经过节点/状态语义——
切换期出问题可以一个环境变量切回去，不用回滚代码。

**② 边界级幂等。** 进程内 `_DONE_TODAY` 用 `f"{date}:{iv_code}"` 去重，
补跑或重启触发同一边界不会重复扫描。跨进程去重仍由 `scan_boundary`
自己落库的 meta 与幂等键负责——**两层各管一段，不重叠也不留缝**。

---

## 复验命令

```bash
# 1) 两条链路的耗时与产出对照（约 20 秒）
set PYTHONPATH=%CD%
set LLM_PROVIDER=offline
python scripts/bench_graph_vs_live.py

# 2) 确认 17.7 s 里多少是网关探测
python -c "import time;t=time.perf_counter();from kagent.llm.gateway import build_provider;build_provider('http://localhost:8000','');print(f'{(time.perf_counter()-t)*1000:.0f} ms')"

# 3) 试水：480 次脉冲（真实 4 小时节奏）能不能跑完一整天
python scripts/pilot_intraday_loop.py

# 4) 两个开关的全部验收用例
python -m pytest tests/test_intraday_loop.py tests/test_iv_scan_node.py -q
```
