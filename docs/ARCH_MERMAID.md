# Kagent 全流程架构图（Mermaid）

> 基线：仓库 HEAD `dfc7518`（2026-12-13）。每一条边都能在源码里找到出处，节点名后注了文件位置。
>
> **两张图严格分开，互不引用节点：**
>
> - **图一 · Agent 工程链路**：数据怎么进来 → 怎么被切成时间段 → 怎么转换 → 谁来判断 → 结论怎么汇总 → 怎么显示到 UI；**记忆的读写**与**总 Agent 的把控**贯穿其中。
> - **图二 · 市场分析方法论**：判定用了哪些方法、理论依据、合理性边界。只讲「怎么想」，不讲「怎么跑」。

---

# 图一 · Agent 工程链路

## 图 1-A 总览：四条主线 × 一个门

```mermaid
flowchart TB
    subgraph IN["① 数据采集 Data Layer"]
        direction LR
        TDX["opentdx 0.2.4 行情源<br/>全A板块成分 / 指数 / 分时 / 逐笔 / 竞价 / 概念"]
        ADAPTER["DataAdapter<br/>kagent/data/adapter.py"]
        SERVICE["LiveMarketService<br/>kagent/live/service.py<br/>TTL缓存 + 磁盘降级 + _retry"]
        FAST["FastTick 1s 逐笔层<br/>kagent/live/fast.py"]
        SCANNER["区间计算层 kagent/scanner_core<br/>差分VWAP重建 / 区间向量 / 规则匹配"]
        TDX --> ADAPTER --> SERVICE
        TDX --> FAST
        TDX --> SCANNER
    end

    subgraph TIME["② 时间驱动 Triggers"]
        direction TB
        SCHED["TradeScheduler · APScheduler<br/>9 个 cron/interval job + 区间边界 DateTrigger"]
        PULSE["AlertHub 后台线程 pulse<br/>分时段轮询 20/30/120/300/600s"]
        IVC["区间时钟 clock.py<br/>9 个评估区间 O1-O3 M1-M2 A1-A3"]
        SCHED --> IVC
    end

    subgraph CONV["③ 转换 Transform"]
        direction TB
        SNAP["market_snapshot()<br/>breadth / indexes / liquidity / size_bias / hot_concepts"]
        FEAT["区间特征 + 规则命中<br/>ivchannel/scan.py → var/iv/*.parquet"]
        CONTRACT["pydantic 契约层 kagent/contracts<br/>→ JSON Schema → 前端 types.ts"]
        SNAP --> CONTRACT
        FEAT --> CONTRACT
    end

    subgraph JUDGE["④ 判断（双轨）"]
        direction TB
        ORCH["LangGraph 总 Agent<br/>orchestrator.py · recursion_limit=50"]
        LIVE["在线判定 live/*<br/>判断卡 / regime / gating / 七道建仓闸门"]
        ORCH -.->|"共享同一套契约与阈值"| LIVE
    end

    subgraph LLM["⑤ LLM（只读表达）"]
        NARR["JudgementNarrator<br/>5 张卡 × 5 个文本字段"]
        ANALYST["PhaseAnalyst / StockAnalyst<br/>阶段分析 / 单票分析"]
        GUARD["校验链<br/>JSON → 字段 → 数字白名单 → 禁止词 → 证伪"]
        NARR --> GUARD
        ANALYST --> GUARD
    end

    subgraph AGG["⑥ 结论汇总"]
        BADGE["BadgeProjection<br/>三段验证 → 徽章"]
        ACTION["ActionSummary<br/>metrics/action_builder.py"]
        DISC["discussion 讨论流<br/>各 Agent 发言 + 置信标记"]
    end

    subgraph MEM["⑦ 记忆层（分层）"]
        direction LR
        WORK["工作记忆<br/>work_set current_phase / trade_date / risk_tone"]
        SEM["语义记忆<br/>PG 18 张表 / threshold_config / rule_versions / prompts"]
        EPIS["情景记忆<br/>JSONL judgement_history · trail/eod"]
        PROC["程序记忆<br/>factor_weights / lessons / playbook"]
    end

    subgraph UI["⑧ 呈现"]
        BOOT["GET /api/v2/bootstrap"]
        SSE["GET /api/v2/stream · SSE"]
        FE["React 看板<br/>PhaseWorkspace / JudgeStrip / EvidenceDrawer"]
        BOOT --> FE
        SSE --> FE
    end

    GATE{"质量门 quality_gate<br/>DATA_MISSING → 禁止开仓"}

    IN --> CONV --> JUDGE
    TIME -->|"到点触发"| JUDGE
    JUDGE --> LLM --> AGG --> UI
    JUDGE --> GATE
    GATE -->|"不通过则强制 pending"| BADGE
    MEM -.->|"读写"| JUDGE
    MEM -.->|"读写"| LLM
    AGG -.->|"落库"| MEM
```

## 图 1-B 一个交易日的阶段状态机（总 Agent 的把控）

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> AFTER_HOURS: ReviewAgent 四维复盘 + 结构判定
    AFTER_HOURS --> PLAN_READY: PlanAgent 三档预案
    PLAN_READY --> PLAN_READY_BLOCKED: 未人工确认（A-07）
    PLAN_READY_BLOCKED --> PLAN_READY: resume 人工决策
    PLAN_READY --> CLOSE: cost_used 超 budget（A-05）
    PLAN_READY --> PREMARKET: confirm 或 amend
    PREMARKET --> AUCTION: AuctionAgent 竞价验证
    AUCTION --> OPEN_VERIFY: Open30Agent 开盘 30 分验证
    OPEN_VERIFY --> RISK_HALT: 证伪且持仓
    OPEN_VERIFY --> INTRADAY
    INTRADAY --> RISK_HALT: 双维度 STYLE_SHIFT
    INTRADAY --> T_WINDOW
    T_WINDOW --> CLOSE: JournalAgent + 徽章收口
    RISK_HALT --> CLOSE: 仅允许减仓建议
    CLOSE --> [*]: 一个交易日闭环，次日新启一次 invoke

    note right of PLAN_READY
        人工点：interrupt() 挂起
        resume 值统一归一为 HumanDecision
        confirm / reject / amend
        未识别的动作默认 reject（fail-closed）
    end note

    note right of CLOSE
        强制收口：
        · 徽章 100% 来自 verification_records
        · 执行偏差记录 100% 生成
        · 无事件也写空列表日志
    end note
```

## 图 1-C 时间驱动的四个层面（从粗到细）

```mermaid
flowchart LR
    subgraph L1["第 1 层 · 自然日"]
        A1["交易日历 is_trading_day<br/>周末 / 法定休市 → IDLE"]
    end
    subgraph L2["第 2 层 · 会话阶段 session_phase"]
        B1["PREMARKET 08:30-09:15"]
        B2["AUCTION 09:15-09:30"]
        B3["OPEN_VERIFY 09:30-10:00"]
        B4["INTRADAY_MONITOR 10:00-14:00<br/>（11:30-13:00 午休降频）"]
        B5["T_WINDOW 14:00-15:00"]
        B6["CLOSE_JOURNAL 15:00-17:00"]
    end
    subgraph L3["第 3 层 · 评估区间 ivchannel"]
        C1["PRE · O1 · O2 · O3 · M1 · M2 · A1 · A2 · A3<br/>每个区间独立算量价特征与规则命中"]
    end
    subgraph L4["第 4 层 · 脉冲 pulse"]
        D1["竞价 20s · 开盘 30s · 盘中 30s<br/>收盘 120s · 午休 300s · 盘后 600s"]
    end
    L1 --> L2 --> L3 --> L4
```

> 为什么要有第 3 层：`INTRADAY_MONITOR` 这一个阶段横跨 M1/M2/A1/A2/A3 五个评估区间，是 1:5 的关系。
> `clock.py` 明确写着「两者同名不同义，禁止互相赋值」——这是本项目对「时间粒度」最清醒的一处设计。

## 图 1-D 在线主链路：脉冲 → 快照 → 判断 → 告警 → 推送（逐节点）

```mermaid
flowchart TD
    T0(["AlertHub 线程醒来<br/>interval 由 poll_interval(phase) 给出"]) --> T1{"session_phase 在交易时段？"}
    T1 -- 否 --> T9(["continue 什么都不做"])
    T1 -- 是 --> S1["get_service().market_snapshot()"]
    S1 --> S2{"缓存未过期？"}
    S2 -- 命中 --> S3["返回内存快照"]
    S2 -- 未命中 --> S4["opentdx 全A成分 + 指数 + 概念"]
    S4 --> S5{"取数成功且 >1000 行？"}
    S5 -- 是 --> S6["组装 breadth / indexes / liquidity<br/>写内存 + 写磁盘 _schema"]
    S5 -- 否 --> S7["_retry 退避 4 次 → 读磁盘备份"]
    S7 --> S8["标记 quality=degraded<br/>+ quality_reason"]
    S8 --> S9["faults.record(scope) 记一笔故障"]
    S6 --> B1
    S3 --> B1

    B1["build_judgements(snap)<br/>4-5 张判断卡（模板，不含 LLM）"]
    B1 --> B2["_attach_theme_lines<br/>判断 ↔ 题材线双向联动"]
    B2 --> B3["_verifier.run + apply<br/>盘内实时求值 checks 打徽章"]
    B3 --> B4["_attach_corrections<br/>纠正记录"]
    B4 --> B5["_attach_intraday_points<br/>挂当前阶段可验证的时间点"]
    B5 --> B6["_attach_review_context<br/>历史同类判断的结算结果"]

    B6 --> E1{"该键是否需要 LLM 叙述？<br/>_schedule_enrich 判定"}
    E1 -- 否 --> E5["保留规则模板文本"]
    E1 -- 是 --> E2["后台线程调 JudgementNarrator.enrich"]
    E2 --> E3{"五道校验全过？"}
    E3 -- 是 --> E4["覆盖 5 个文本字段<br/>source=llm"]
    E3 -- 否 --> E5
    E5 --> E6["标记 fallback_used<br/>并写明失败原因"]
    E4 --> M1
    E6 --> M1

    M1["evaluate(snap, cards, holdings, plans, fills)<br/>monitor.py 全量规则评估"]
    M1 --> M2{"entry_tracker.roll(as_of)<br/>读取脉冲间状态"}
    M2 --> M3["产出候选告警<br/>HOLDING_STOP / NEAR_STOP / PLAN_ENTRY / PLAN_BLOCKED ..."]
    M3 --> M4{"AlertHub.push 去重<br/>同一 kind+code 在 DEDUP_WINDOWS 内？"}
    M4 -- 是 --> M8["静默丢弃（不打扰）"]
    M4 -- 否 --> M5["分配 seq，入环（上限 60 条）"]
    M5 --> M6["_record_messages → 讨论流（保留 80 条）"]
    M5 --> M7["ledger.freeze_alerts<br/>当日计数冻结"]

    M6 --> P1["SSE /api/v2/stream 推 type=alert"]
    M7 --> P2["SSE 推 type=message"]
    M1 --> P3["_pulse_state.seq++<br/>SSE 推 type=pulse"]
    P1 --> UI1["前端 AttentionModal 弹窗"]
    P2 --> UI2["DiscussionFlow 讨论流"]
    P3 --> UI3["BoardApp 收到 pulse 后重拉 bootstrap"]

    B6 --> W1["memory_mirror.record（盘中 force=True，仅变化≥0.05 落行）"]
    W1 --> MEM1[("data/memory/judgement_history.jsonl<br/>mode=trail")]
    S9 --> FAULT[("faults 计数器<br/>/pulse.faults 亮黄灯")]
```

## 图 1-E 离线主链路：§1-B 状态机的节点级展开

```mermaid
flowchart TD
    subgraph BOOT["应用启动 lifespan"]
        L0["warm_live 预热线程"] --> L1["start_monitor 启动 pulse 线程"]
        L1 --> L2["TradeScheduler.register_defaults<br/>+ iv_scan 区间边界 job"]
        L2 --> L3["catch_up_on_start 补跑今日已过时刻"]
        L3 --> L4["trigger_owners.check<br/>两套调度职责边界自检"]
        L4 --> L5["check_yesterday_completion<br/>昨日未闭环则补跑 journal"]
    end

    L5 --> N1["invoke_orchestrator(initial)<br/>recursion_limit=50"]
    N1 --> N2["_validate_initial<br/>拒绝未知状态键（LangGraph 会静默丢弃）"]

    N2 --> A1["AFTER_HOURS"]
    A1 --> A2["ReviewAgent.run<br/>四维复盘 + RuleEngine 结构判定"]
    A2 --> A3["StructureHypothesis<br/>可证伪假设卡"]
    A3 --> A4["build_action_summary(AFTER_HOURS)"]

    A4 --> B1["PLAN_READY"]
    B1 --> B2["PlanAgent.run<br/>三档预案：超预期 / 符合预期 / 低于预期"]
    B2 --> B3{"human_in_the_loop?"}
    B3 -- 否 --> B5["human_confirm 恒 False"]
    B3 -- 是 --> B4["_ask_human → HumanDecision<br/>留痕 human_decisions"]
    B4 --> B6{"confirm 或 amend？"}
    B5 --> B7["PLAN_READY_BLOCKED<br/>停留待审"]
    B6 -- 否 --> B7
    B6 -- 是 --> C1["PREMARKET"]

    C1 --> C2["PreMarketAgent<br/>隔夜公告是否改变主线逻辑"]
    C2 --> C3["AUCTION"]
    C3 --> C4["AuctionAgent.run<br/>高开兑现 / 溢价是否被吃 / 板块高开占比"]
    C4 --> C5["force_pending_on_degraded<br/>数据质量≠ok → pending"]
    C5 --> C6["竞价人工复核（可 reject，不阻断闭环）"]

    C6 --> D1["OPEN_VERIFY"]
    D1 --> D2["Open30Agent.run<br/>板块涨停家数 / 龙头封板时点 / 炸板率 / 非主线上涨"]
    D2 --> D3["force_pending_on_degraded"]
    D3 --> D4{"有持仓？"}
    D4 -- 是 --> D5["双源冲突裁决<br/>side_a=本次判定 / side_b=竞价阶段朝向"]
    D4 -- 否 --> D6
    D5 --> D6{"判定 falsified 且持仓？"}
    D6 -- 是 --> R1["risk_halt = True"]

    D6 -- 否 --> E1["INTRADAY"]
    R1 --> R1b["INTRADAY"]

    E1 --> E2["IntradaySentinel.run<br/>结构维度 + 资金维度"]
    E2 --> E3{"是否有一维命中？"}
    E3 -- 否 --> F1
    E3 -- 是 --> E4{"双维度同时命中？"}
    E4 -- 是 --> E5["STYLE_SHIFT → risk_halt"]
    E4 -- 否 --> E6["单维度 SignalEvent"]
    E5 --> E7["EventDedup.should_emit 长生命周期去重"]
    E6 --> E7
    E7 --> F1["T_WINDOW"]

    F1 --> F2{"有持仓且有分时？"}
    F2 -- 否 --> G1
    F2 -- 是 --> F3["TTradingAgent.run → TradeIntent"]
    F3 --> F4["RiskAgent.check（R4 做 T 规则）"]
    F4 --> F5{"passed？"}
    F5 -- 是 --> F6["risk_approved=True"]
    F5 -- 否 --> R2["risk_halt + 记录拦截原因"]

    F6 --> G1["CLOSE"]
    R2 --> G1
    G1 --> G2["JournalAgent.run<br/>偏差记录 + 假设准确率 + 讨论摘要"]
    G2 --> G3["BadgeProjection.of<br/>徽章 100% 来自 verification_records"]
    G3 --> G4["check_execution_deviation<br/>建议规模 vs 人工确认规模"]
    G4 --> G5["build_action_summary(CLOSE)"]
    G5 --> END(["END"])

    N2 -.->|"每次节点返回 declared 键"| ST["AgentState 共享状态<br/>signal_events / discussion / verification_records<br/>conflict_records / human_decisions 用 operator.add 追加"]
```

## 图 1-F 记忆层：读写全景（分层记忆 × 双写路径）

```mermaid
flowchart LR
    subgraph READ["读"]
        R1["阈值 threshold_config"]
        R2["历史判断 judgement_history"]
        R3["因子权重 factor_weights"]
        R4["教训 lessons"]
        R5["准确率 memory_mirror.accuracy"]
    end

    subgraph DEC["判定引擎"]
        D1["RuleEngine"]
        D2["regime.classify_regime"]
        D3["gating.gate"]
        D4["kelly.compute"]
        D5["build_judgements"]
    end

    subgraph WRITE["写"]
        W1["work_set 工作记忆<br/>current_phase / trade_date / risk_tone"]
        W2["insert_* 语义记忆<br/>review_card / hypothesis / scenario_plan"]
        W3["insert_verification<br/>written_by 白名单校验"]
        W4["append_event 事件流"]
        W5["record_journal + insert_deviation"]
        W6["memory_mirror.record<br/>eod 日终 / trail 盘中"]
        W7["decisions_store JSONL<br/>人工决策留痕"]
        W8["faults.record<br/>被吞掉的失败记账"]
    end

    R1 --> D1
    R1 --> D2
    R2 --> D5
    R3 --> D2
    R4 --> D3
    R5 --> D5

    D1 --> W2
    D2 --> W2
    D3 --> W2
    D4 --> W2
    D5 --> W6
    D5 --> W7
    W2 --> W1
    W2 --> W3
    W2 --> W4
    W2 --> W5

    subgraph BACKEND["存储后端"]
        B1["InMemoryMemoryStore<br/>（当前默认，进程内）"]
        B2["PostgresMemoryStore<br/>（18 张表 DDL 已就绪，未接线）"]
        B3["Redis<br/>redis_store.py（未接线）"]
        B4["JSONL 只追加<br/>judgement_history / decisions / ledger / fills / holdings"]
    end
    W1 --> B1
    W2 --> B1
    W3 --> B1
    W4 --> B1
    W5 --> B1
    B1 -.->|"待接线"| B2
    B1 -.->|"待接线"| B3
    W6 --> B4
    W7 --> B4

    subgraph LAYER["分层语义"]
        S1["工作记忆：当日上下文，TTL 22 小时至次日 8:30"]
        S2["语义记忆：阈值 / 规则版本 / Prompt 版本，人工确认后生效"]
        S3["情景记忆：每天的结论与轨迹，可回放、可比较"]
        S4["程序记忆：权重 / 教训 / 剧本，复盘反哺"]
    end
    B1 -.-> S1
    B2 -.-> S2
    B4 -.-> S3
    B4 -.-> S4
```

## 图 1-G LLM 硬边界：数字怎么进、怎么出、怎么被拦

```mermaid
flowchart TD
    F1["事实表 facts<br/>全部是带数值的格式化字符串"] --> F2["数字白名单池<br/>事实值 / 价差 / 求和 / 百分比推算"]
    F2 --> P1["Prompt（只含事实与模板骨架）<br/>禁写推测词 / 禁改写数字"]
    P1 --> L1{"provider 构建成功？"}
    L1 -- 否 --> X1["offline 模板"]
    L1 -- 是 --> L2["complete() 调用<br/>超时 300s / 输出 16000 token"]
    L2 --> L3{"返回可解析 JSON？"}
    L3 -- 否 --> X2["记录 failure_kind"]
    L3 -- 是 --> V1{"① 结构：卡数 / id 对齐 / 字段齐全"}
    V1 --> V2{"② 禁止词：禁止的推测性措辞"}
    V2 --> V3{"③ 数字白名单：每个数字必须在池内"}
    V3 --> V4{"④ 引用命中：evidence_refs 命中真实字段路径"}
    V4 --> V5{"⑤ 结构冲突：不得改写结构类型"}
    V5 --> V6{"⑥ 一致性：交易计划与现价 / 持仓口径"}
    V6 -- "全部通过" --> OK1["accepted=True<br/>source=llm"]
    V6 -- "任一失败" --> X3["保留模板 + degraded=True<br/>+ failed_checks 逐条写明"]
    X1 --> OUT
    X2 --> X3
    X3 --> OUT
    OK1 --> OUT["返回：只有 5 个文本字段被替换<br/>数字 / 置信度 / 证伪条件原样不动"]

    OUT -.->|"LLM_STRICT=1"| STRICT["禁止任何静默降级<br/>失败直接红字报错"]
    OUT -.->|"默认"| QUIET["静默降级但 UI 明示<br/>「这是规则版不是 LLM 结论」"]
```

---

# 图二 · 市场分析方法论（与工程链路无关，只讲「怎么想」）

## 图 2-A 方法论总览：四层判定 × 一条闭环

```mermaid
flowchart TB
    subgraph L0["底层事实：用能直接观测的量"]
        O1["涨停 / 跌停：比对涨停价而不是涨幅阈值"]
        O2["炸板率：失败封板 ÷ 曾封板"]
        O3["区间量价：分段差分 VWAP，不是全天均价"]
    end

    subgraph L1["第 1 层 · 结构（今天是什么市）"]
        S1["7 档结构类型<br/>撤退 / 高潮退潮 / 高位杀跌 / 情绪高潮 / 普涨 / 抱团 / 妖股 / 混沌 / 震荡"]
        S2["多标签：命中即记录，主类型取优先级最高"]
    end

    subgraph L2["第 2 层 · 状态（这种市该怎么打）"]
        G1["四因子：持续度 / 集中度 / 梯队高度 / 龙头集中度"]
        G2["加权合成 structure_score ∈ [-1,+1]"]
        G3["四态：结构市 / 轮动 / 趋势震荡 / 防御"]
    end

    subgraph L3["第 3 层 · 门控（听谁的）"]
        M1["否决优先：DEFEND ≥0.60 一票否决"]
        M2["多数观望：OBSERVE ≥60% 只做确认"]
        M3["分歧降档：ATTACK 与 DEFEND 并存 → CONFLICT"]
    end

    subgraph L4["第 4 层 · 执行（能不能真买到）"]
        E1["五档可执行性：封死 / 一字板 / 开板 / 高位延伸 / 可成交"]
        E2["七道建仓闸门：位置 / 空间 / 盘口 / 分时 / 量能 / 持续性 / 剧本"]
        E3["凯利分数定仓：负期望归零，单票硬顶 20%"]
    end

    subgraph LOOP["闭环 · 证伪与归因"]
        V1["三段验证：竞价 → 开盘 30 分 → 盘中"]
        V2["徽章：采信 / 证伪 / 挂起"]
        V3["四类归因：模式内亏损 / 被欺骗 / 执行偏差 / 运气"]
        V4["只提建议不改规则：auto_applied 恒为 False"]
    end

    L0 --> L1 --> L2 --> L3 --> L4
    L4 --> LOOP
    LOOP -.->|"反哺权重与阈值（需人工确认）"| L2
```

## 图 2-B 结构判定：OR 规则的优先级树

```mermaid
flowchart TD
    START(["收盘快照 MarketSnapshot"]) --> P1{"撤退<br/>炸板率>25% 或 上涨<1500 或 跌停≥10"}
    P1 -- 命中 --> R1["撤退 reversal<br/>confidence = 触发信号最大强度"]
    P1 -- 未命中 --> P2{"情绪高潮<br/>涨停≥80 且 连板高度≥5 且 炸板率<20%"}
    P2 -- 命中 --> R2["情绪高潮 euphoria"]
    P2 -- 未命中 --> P3{"普涨<br/>上涨≥3500 且 涨停≥60 且 跌停≤5 且 大小盘同涨"}
    P3 -- 命中 --> R3["普涨 trend_continuation"]
    P3 -- 未命中 --> P4{"抱团<br/>单板块涨停≥8 或 主线连板≥3 且中军稳"}
    P4 -- 命中 --> R4["抱团 grouping"]
    P4 -- 未命中 --> P5{"妖股<br/>独立连板≥3 且 涨停总数<40 且 无中军"}
    P5 -- 命中 --> R5["妖股炒作 speculation"]
    P5 -- 未命中 --> P6{"混沌<br/>无≥5 家板块 且 炸板率高 且 涨停分散"}
    P6 -- 命中 --> R6["混沌 chaos"]
    P6 -- 未命中 --> R7["震荡 range_bound（默认）"]

    R1 --> M1["多标签 evaluate_all<br/>matched 记录全部命中，主类型取优先级最高"]
    R2 --> M1
    R3 --> M1
    R4 --> M1
    R5 --> M1
    R6 --> M1
    R7 --> M1
    M1 --> Q1["占比化换算<br/>有 total_count 时家数阈值→占比阈值<br/>防止 A 股扩容把阈值自动放松"]

    DG(["数据质量≠ok"]) --> DP["强制 pending<br/>不把『不知道』当『默认通过』"]
```

**理论依据与合理性**

| 判据 | 理论来源 | 合理性 | 已知边界 |
|---|---|---|---|
| 炸板率 | 打板策略的「承接力」度量 | 炸板率高 = 高位接力资金撤退，先于宽度崩坏出现 | 小基数市场（涨停<30）噪声大 |
| 涨停/跌停极值 | A 股涨跌停制度造成的「情绪极值点」 | 极值点是最干净的离散信号，不受浮点误差影响 | 需要按板块分档（ST 5% / 主板 10% / 双创 20% / 北交所 30%） |
| 连板高度 | 情绪周期理论（接力高度 =  risiko 偏好强度） | 连板梯度是「赚钱效应传导」的直接证据 | 新股/次新无涨跌幅限制，必须排除 |
| 多标签 | 真实市场是叠加的，不是互斥分类 | 一个撤退日同时满足混沌条件，单标签会吸收样本 | 主类型仍靠优先级，优先级本身是人工先验 |

## 图 2-C 市场状态：四因子合成（回答「同一个词『混沌』吞掉了两种市」）

```mermaid
flowchart LR
    subgraph F["四个因子（全部可用 opentdx 现有数据）"]
        F1["持续度 persistence<br/>今日前 8 强概念在过去 5 日<br/>进入当日前 20% 的天数占比"]
        F2["集中度 concentration<br/>涨停股落在同一批概念并集内的比例"]
        F3["梯队高度 streak_max<br/>涨停池最高连板数"]
        F4["龙头集中度 dominance<br/>前 3 名成交额占候选池比例"]
    end

    F1 --> N1["线性映射到 [-1,+1]"]
    F2 --> N1
    F3 --> N1
    F4 --> N1
    N1 --> W1["加权合成 structure_score<br/>基线常量 → 复盘学习的可调权重 → 顾问偏好乘数<br/>三层逐层叠加，任何一层异常退回上一层"]
    W1 --> T1{"score ≥ 0.25？"}
    T1 -- 是 --> S1["结构市 STRUCTURE<br/>有主线、有梯队、有接力"]
    T1 -- 否 --> T2{"score ≤ -0.25？"}
    T2 -- 是 --> S2["无主线轮动 ROTATION<br/>概念每天换人，谁追谁套"]
    T2 -- 否 --> T3{"宽度定性 breadth_state_of"}
    T3 -- 上涨 --> S3["趋势 TREND"]
    T3 -- 下跌 --> S4["防御 DEFENSE"]
    T3 -- 持平 --> S5["震荡 TREND（flat）"]

    D1["可用因子 < 2"] --> DM["DATA_MISSING<br/>证据不足 → 不许开新仓"]
    D2["指数破位 ≤ -2%"] --> DF["直接进防御态 DEFENSE<br/>总仓归零"]

    S1 --> CAP["每个状态自带总仓上限<br/>REGIME_MAX_TOTAL"]
    S2 --> CAP
    S3 --> CAP
    S4 --> CAP
```

**合理性**：这是全项目最有洞察力的一层。2026-12-02 的实测里，涨停 107 家、上涨占比 68% 被旧宽度口径判成「混沌」，而「混沌」在代码里等价于**什么都不说**——行动台照旧给出 3 个买入计划。四因子把「有主线」和「每天换人」拆开，直接回答了「今天该做龙头还是该空仓」。

**边界**：四个因子都需要额外取数；取不到时**不参与加权**（不当 0 分悄悄拉低），可用因子 < 2 直接判 `DATA_MISSING`。这是对的——但代价是数据不全的日子里判定会退化，需要人工兜底。

## 图 2-D 判断门控：从「五张卡各说各话」到「今天听谁的」

```mermaid
flowchart TD
    C["五张判断卡：J1 主线方向 / J2 情绪位置 / J3 流动性 / J4 大小盘风格 / J5 板块轮动"] --> S["每张卡带立场：ATTACK / OBSERVE / DEFEND + 置信度"]
    S --> G1{"有 DEFEND 卡且置信度 ≥ 0.60？"}
    G1 -- 是 --> V1["HOLD_ONLY 只处理持仓<br/>不开新仓（判断层否决）"]
    G1 -- 否 --> G2{"OBSERVE 卡占比 ≥ 60%？"}
    G2 -- 是 --> V2["CONFIRM_ONLY 只做确认<br/>高分那张大概率是噪音"]
    G2 -- 否 --> G3{"ATTACK 与 DEFEND 同时存在<br/>且都 ≥ 0.60？"}
    G3 -- 是 --> V3["CONFLICT 分歧<br/>仓位打 0.5 折，列出双方"]
    G3 -- 否 --> V4["OPEN 可开新仓"]

    V1 --> R["每条判定附 reason + cited<br/>UI 直接显示『今天听谁的、为什么』"]
    V2 --> R
    V3 --> R
    V4 --> R
```

**理论依据**：多数决 + 一票否决的**混合决策规则**（不是简单多数也不是全票通过）。理由是「高分卡在四张都没方向的背景下大概率是噪音」。这是对「单一强信号陷阱」的经验性防御，本身不可由数据证明，属于**人工先验**——但它被写成了可复算的纯函数，所以至少可以被质疑、被调参、被回测。

## 图 2-E 执行层：可执行性 × 七道闸门 × 凯利

```mermaid
flowchart TD
    P1["计划给出买点区间"] --> A1{"买点现在能不能成交？<br/>actionability 五档"}
    A1 --> A2["封死 SEALED / 一字板 ONE_WORD"]
    A1 --> A3["开板 LIMIT_UP_OPEN / 高位延伸 EXTENDED"]
    A1 --> A4["可成交 TRADABLE"]
    A2 --> Z1["仓位直接归零<br/>买不到的买点不算买点"]
    A3 --> Z2["降档或放弃"]
    A4 --> E1["七道建仓闸门"]

    E1 --> E2{"① 位置：在区间内且不追高"}
    E2 --> E3{"② 空间：距涨停 ≥2.5%"}
    E3 --> E4{"③ 盘口：买一有承接、卖压不异常"}
    E4 --> E5{"④ 分时：站均价之上、回落 ≤3%"}
    E5 --> E6{"⑤ 量能：量比 0.6~4.0"}
    E6 --> E7{"⑥ 持续性：连续 3 次脉冲站稳"}
    E7 --> E8{"⑦ 剧本：HOLD_ONLY / NO_TRADE 直接拦"}

    E8 -- "全过" --> K1["READY 可建仓"]
    E8 -- "只差持续性" --> K2["ARMED 上膛（不是买入建议）"]
    E8 -- "位置/空间不满足" --> K3["WAIT 等回踩"]
    E8 -- "盘口/剧本有硬伤" --> K4["BLOCKED 今日作废"]

    K1 --> K0["凯利定仓"]
    K0 --> K5["分数凯利（半凯利）<br/>负期望即 0<br/>单票硬顶 20%"]
    K5 --> K6["门控折价<br/>max_total = 状态预算 × 门控系数<br/>只往下打不往上抬"]

    K4 -.->|"发出停止建仓后"| K7["该标的当日作废<br/>价格回来也不再提示"]
```

**合理性**：这一层是整个方法论里最务实的一环。「上膛 ≠ 击发」把「价格碰了一下买点」升级成「值得动手」，直接对应用户原话「草率给出建仓建议，不多久后又撤销，或者到涨停才证实已经失去了意义」。三条症状分别对应单点判定、无冷却、无前瞻——每一条都被翻译成了一个独立闸门。

## 图 2-F 证伪闭环与归因：项目的方法论公理

```mermaid
flowchart LR
    H["判断卡：guess + 冲突面 / 对立面"] --> D1["三段验证点：竞价 / 开盘 30 分 / 盘中"]
    D1 --> V1{"数据质量 ok？"}
    V1 -- 否 --> P0["强制 pending<br/>不被当作证伪，也不被当作通过"]
    V1 -- 是 --> V2["逐条求值：命中记 hit，未中记 miss"]
    V2 --> B{"命中过半？"}
    B -- 确认点过半 --> BB1["已采信 CONFIRMED"]
    B -- 证伪点过半 --> BB2["已证伪 FALSIFIED"]
    B -- 都不足 --> BB3["挂起 PENDING"]
    BB1 --> L1["verdict_ledger 落账<br/>seal / amend 留痕"]
    BB2 --> L1
    BB3 --> L1
    L1 --> R1["每笔盈亏四类归因"]
    R1 --> A1["模式内亏损：规则正常运转 → 不改"]
    R1 --> A2["被盘中走势欺骗 → 收紧入场确认"]
    R1 --> A3["执行偏差 → 修执行纪律"]
    R1 --> A4["运气：无法归因 → 样本剔除"]
    A1 --> F["只提建议，auto_applied 恒为 False<br/>改阈值永远由人拍板"]
    A2 --> F
    A3 --> F
    A4 --> F
```

**方法论公理（本项目最值钱的一条）**

> 系统里没有「我说的准」，只有「这条被证实了 / 被证伪了 / 还挂着」。

配套的三条纪律：

1. **结论必须带证伪条件**，否则不许出现在卡片上；
2. **每个数字都要能追到字段路径**，`stock_evidence` 可以逐条反查；
3. **证伪过半数才翻案**——避免单点误判让一张卡在盘中反复翻转。

第三条有一个已知代价：卡片可能同时显示「已采信」和「一条证伪条件已命中」。`USER_EVAL_AND_TUTORIAL.md` 建议在徽章旁标注「证伪 1/3 已命中」，让分歧程度可见，而不是二值化。

## 图 2-G 区间量价与多日推演：为什么它不做方向预测

```mermaid
flowchart LR
    subgraph W["为什么要切区间"]
        W1["全天均量会把区间差异完全抹平"]
        W2["实测：A2 午后成本区以『1★ 缩量下跌』为主<br/>O2 却以『6★』为主"]
        W1 --> W2
    end

    subgraph M["方法"]
        M1["差分 VWAP 重建<br/>同时点基线<br/>区间向量"]
        M2["规则匹配：区间内的量价特征命中哪条规则"]
        M3["跨日序列：把近 N 日的规则命中<br/>按 交易日 × 区间 排成带"]
        M4["规则构成比较：换手 / 加速 / 衰竭 / 反复<br/>即『规则层面的状态迁移』"]
        M5["结合位置 pos120 / pos250<br/>给出资金意图候选与博弈点"]
        M1 --> M2 --> M3 --> M4 --> M5
    end

    subgraph C["三条硬纪律"]
        C1["不输出买卖<br/>只出偏多 / 偏空 / 中性 / 待定"]
        C2["证据不足即待定<br/>命中天数<3、位置缺失、规则自相矛盾 → unclear"]
        C3["每条结论带 evidence 与 falsify<br/>看不到证据的结论不许出现"]
    end

    M5 --> C
    E["实测：区间级量价效应的 ρ 只有 0.01~0.09"] -.->|"所以它明说不做预测"| C1
```

**这是全项目最诚实的一段自我限定**：区间级量价效应与次日收益的相关系数只有 0.01–0.09，指望它给方向会失望。所以它只做三件**可被反查**的事——序列、变化、推演，并且把「不硬编一个故事」写成硬纪律。

## 图 2-H 分板规则：制度约束是分析的物理地基

```mermaid
flowchart LR
    CODE["股票代码 + 名称"] --> B1{"板块判定 board_of"}
    B1 --> B2["主板 MAIN 10%"]
    B1 --> B3["ST 5%"]
    B1 --> B4["创业板 GEM 20%"]
    B1 --> B5["科创板 STAR 20%"]
    B1 --> B6["北交所 BJ 30%"]

    B2 --> T1["涨停价 = round(pre × 1.10, 2)<br/>用价格判，不用涨幅阈值"]
    B3 --> T1
    B4 --> T1
    B5 --> T1
    B6 --> T1

    T1 --> T2{"有跨日错位迹象？<br/>价格口径判涨停但涨幅差 >1 个百分点"}
    T2 -- 是 --> T3["判为 pre_close 与 close 不同源<br/>以涨幅为准"]
    T2 -- 否 --> T4["以价格为准"]

    T4 --> X1["追高上限 chase_open_max"]
    T4 --> X2["成本止损 cost_stop_pct"]
    T4 --> X3["做 T 偏离 t_dev_pct"]
    T4 --> X4["止盈回撤 trail_profit_pct"]
    T4 --> X5["高位延伸 extend_ratio"]
    X1 --> N["全部按板块分档<br/>同一套规则在不同板块给出不同数值"]
    X2 --> N
    X3 --> N
    X4 --> N
    X5 --> N
```

**合理性**：通用 Agent 在 A 股第一个坑就是「不知道 ST 涨跌幅不同」。把制度参数写成**分板查表**而不是统一常数，是把领域知识下沉为代码的第一性原理，而不是在提示词里提一句。

---

## 附：两张图的边界说明

| | 图一 · Agent 工程链路 | 图二 · 市场分析方法论 |
|---|---|---|
| **回答什么** | 数据怎么流、谁在什么时候被触发、谁做决定、结论怎么到用户眼前 | 判定用了什么判据、判据从哪来、在什么条件下不成立 |
| **可替换性** | 换领域只换时刻表、规则表、卡片 schema | 换领域要重写全部判据 |
| **失败模式** | 静默失效（跑了但没产出）、口径不一致、送达不到 | 判据在小样本或极端行情下失效 |
| **对应的工程机制** | `faults` 记账、`trigger_owners` 自检、`quality_gate` | `DATA_MISSING`、可选因子不参与加权、证据不足即待定 |
| **共同公理** | 失败必须显式化 | 结论必须可被证伪 |
