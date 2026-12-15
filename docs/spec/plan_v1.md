<!--
  ⚠️⚠️⚠️  历史存档，不是当前规范  ⚠️⚠️⚠️

  本文件是从 git 历史（f3fcd0f^）恢复的**旧版** plan.md。
  代码里约 26% 的 plan §X 引用**在本文件里查不到**（见 docs/spec/PLAN_REFS.md），
  说明它们指向的是**更新版本**的 plan，而那份文档已经无法从历史恢复。

  请勿把本文件当作"当前设计规范"引用。要理解某个决定为什么这么定，
  请看 DECISIONS.md（按编号）或对应模块的 docstring。

  恢复理由：让"这个字段照哪份规格做的"这类注释至少有个可查的落脚点，
  而不是指向一个 404 的文件。
-->
# 交易复盘与盘中验证 Agent 系统实施规格书 v1.0

**文档性质**：自包含实施文档，可直接交付实施 Agent 执行。本文档包含全部必要上下文、边界、数据契约、Agent 规格、规则、UI 规范、实施步骤、验收标准、测试与交付清单。实施 Agent 不得再依赖任何对话记录；遇到本文档未定义项，按“最小可行实现”处理并记录到 `DECISIONS.md`，不得自行扩大范围。

**读者对象**：实施 Agent、前端工程师、后端工程师、测试人员。

**版本**：v1.0。所有阈值、规则、Prompt 均版本化；变更需人工确认。

---

## 0. 实施 Agent 执行协议

1. 按 Phase 0 → Phase 6 顺序实施，每阶段结束提交 DoD 证据（测试报告、截图、日志、数据库抽样）。
2. 不得修改本文档定义的硬边界；不得接入券商下单 API；不得让资金流进入触发条件；不得让 LLM 决定结构类型或风控裁决。
3. 所有 Agent 输出必须含 `input_refs`、`reasoning_chain`、`rules_hit`；缺一 UI 不渲染徽章。
4. 情景记忆只追加不修改；徽章只能由验证 Agent 写入；阈值变更必须人工确认。
5. 遇到歧义：优先保证“验证闭环”和“白盒可追溯”，其次保证 UI 可用，最后优化性能。
6. 每阶段交付物放入本文档第 13 节指定目录；测试 fixture 放入 `tests/fixtures/`。

| Harness 特性 | 参考 | 本项目做法 | 不用的理由 |
|---|---|---|---|
| 一切皆插件（Cordis 微内核） | 中 | Agent/Tool/Prompt/UI 面板做成可替换模块，MVP 先硬编码 | 初期过度设计增加复杂度 |
| 仅追加会话日志 | 高 | 情景记忆只追加；讨论流不可编辑 | 直接采纳 |
| Trajectory 按来源追溯 | 高 | 证据链四 TAB + 讨论流 event_id 双向链接 | 直接采纳 |
| 四种运行模式 | 中 | 极简=复盘只跑规则；标准=盘中完整链 | 后期按场景切换 |
| 子 Agent 调度 | 低 | Agent 职责固定，不收编外部 Agent | 场景不匹配 |
| 原生看图 | 低 | 交易复盘不需要 | 不采纳 |

---

## 1. 目标、边界与术语

### 1.1 目标
构建非对话式交易工作台：盘后复盘输出可证伪的结构假设卡与三档预案；次日竞价、开盘 30 分钟、盘中三段验证；验证结果以“采信/证伪”徽章回写；UI 展示结论、证据链、Agent 讨论流、可点击 K 线/分时/成交额核验面板；风控 Agent 有否决权；人工确认后执行。

### 1.2 硬边界
1. 不接券商下单 API，只输出 `TradeIntent`。
2. 资金流只做交叉验证，不进入任何 `SignalEvent` 触发条件。
3. `opentdx` 锁版本 `0.2.4`，仅学习用途，控制轮询频率。
4. LLM 只做非结构化文本归类和推理链摘要，不决定结构类型、阈值比较、风控拦截。
5. UI 主界面无聊天输入框；唯一文本输入是预案证伪条件、复核理由、阈值修改，行内表单提交留痕。

### 1.3 术语
| 术语 | 含义 |
|---|---|
| 结构假设卡 `StructureHypothesis` | 复盘输出的可证伪市场结构判断，含 guess、三段验证点、证伪条件 |
| 三档预案 `ScenarioPlan` | 超预期/符合预期/低于预期三档“如果…就…”动作 |
| 验证裁决 `VerificationVerdict` | 竞价/开盘/盘中三段对假设卡的 confirmed/pending/falsified |
| 徽章 | 结论卡上的 ⏳/✅/❌/⚠️/🔁 状态标识 |
| 证据抽屉 | 结论卡右侧四 TAB：自动输入/LLM 推理/规则命中/验证记录 |
| 讨论流 | 右栏群聊式 Agent 消息流，含 @ 引用和 event_id |
| 核验面板 | 点击标的名唤起的 K 线/分时/成交额图表，叠加验证标记 |
| 工作记忆 | Redis，当日状态和事件流，TTL 到次日 8:30 |
| 情景记忆 | PostgreSQL，复盘卡/预案/验证记录/偏差，只追加 |
| 语义记忆 | PostgreSQL，阈值/龙头档案/板块映射，版本化 |
| 程序记忆 | PostgreSQL，Prompt 和规则版本 |

---

## 2. 总体架构

```mermaid
flowchart LR
    subgraph DATA["数据层"]
        O["opentdx 0.2.4"] --> A["DataAdapter"]
        A --> L["自建涨停池/板块统计表"]
    end
    subgraph MEM["记忆层"]
        W["Redis 工作记忆"]
        E["PostgreSQL 情景记忆"]
        S["PostgreSQL 语义记忆"]
        P["PostgreSQL 程序记忆"]
    end
    subgraph AG["Agent层"]
        OR["Orchestrator"]
        R["ReviewAgent"]
        F["FlowAgent"]
        PL["PlanAgent"]
        AU["AuctionAgent"]
        O30["Open30Agent"]
        IS["IntradaySentinel"]
        TT["TTradingAgent"]
        RK["RiskAgent 否决权"]
        J["JournalAgent"]
    end
    subgraph UI["UI层"]
        CARD["结论卡+证据抽屉+徽章"]
        LOG["讨论流"]
        CHART["核验面板"]
    end
    A --> OR
    OR --> AG
    AG --> MEM
    AG --> UI
```

**技术选型**：后端 Python + LangGraph（StateGraph + PostgresSaver Checkpoint）+ APScheduler + Redis Pub/Sub + PostgreSQL。前端 React + TypeScript + Zustand + lightweight-charts + CSS Grid；行情 WebSocket，Agent 事件 SSE。

| 类别 | 库/工具 | 版本 | 用途 |
|---|---|---|---|
| 数据 | opentdx | ==0.2.4 | 行情、分时、逐笔、竞价、板块、资金流、K线 |
| Agent | langgraph | >=0.2 | 状态图、Checkpoint、人工中断 |
| Agent | langgraph-checkpoint-postgres | 配套 | 盘中人工确认恢复 |
| 调度 | apscheduler | >=3.10 | 定时状态切换 |
| 存储 | psycopg2-binary / asyncpg | 最新稳定 | PostgreSQL |
| 存储 | redis-py | >=5.0 | 工作记忆、Pub/Sub |
| 后端 | fastapi + uvicorn | 最新稳定 | API + SSE |
| 校验 | pydantic | >=2.0 | Schema 校验 |
| 前端 | react + typescript | 最新稳定 | 工作台 |
| 前端 | zustand | 最新稳定 | 状态广播 |
| 前端 | lightweight-charts | >=4.0 | K线/分时/成交额 |
| 前端 | sse.js 或原生 EventSource | — | Agent 事件流 |
| 测试 | pytest + pytest-asyncio | 最新稳定 | 单元/集成 |
| 测试 | respx 或 vcrpy | 最新稳定 | opentdx fixture 回放 |

---

## 3. 数据层：opentdx 适配器

### 3.1 适配器职责
所有 Agent 只依赖 `DataAdapter` 方法签名，不直接调用 `opentdx`。适配器输出统一带 `source="opentdx"`、`collected_at`、`quality`（`ok|degraded`）、`derived`（布尔）。

### 3.2 方法清单
| 方法 | opentdx 调用 | 说明 |
|---|---|---|
| `get_market_snapshot()` | `stock_quotes_list(CATEGORY.A)` | 聚合上涨/下跌/涨停家数；涨停按涨跌幅≥9.8%，ST 单独规则 |
| `get_sector_limit_stats(board_code)` | `stock_board_members` + 过滤 | 板块涨停家数、成分股 |
| `get_auction_data(codes)` | `stock_auction` | 竞价量价 |
| `get_intraday_snapshot()` | `stock_tick_chart` / `stock_tick_charts(days=5)` | 分时、多日分时 |
| `get_chart_data()` | `stock_kline` + `stock_tick_chart` + `stock_transaction` | K 线/分时/成交额 |
| `get_flow_divergence()` | `stock_capital_flow` | 个股级；板块级对成分股求和；只标注 |
| `get_size_bias_timer()` | `index_info` | 大小盘背离计时 |
| `get_sector_anomaly_count()` | 轮询 `board_members` | ≥3 只同时异动计数 |
| `get_yesterday_limit_premium()` | 昨日涨停池 + 今日报价 | 昨日涨停溢价 |

### 3.3 自建任务
- **涨停池 `limit_up_pool`**：每日收盘任务筛选涨停股写入，次日用历史记录算连板高度；ST 单独规则。
- **炸板率降级**：MVP 用“涨停家数环比 + 高位股失败数”派生，字段标 `derived: true`；不得标为原始数据。
- **板块级资金流**：对 `board_members` 求和，仅复盘时低频计算。

### 3.4 健康检查与降级
- 每日开盘前跑 `quote/index/board/auction/tick_chart` 健康检查。
- 失败降级到缓存并标 `quality: degraded`；下游不得据此触发交易，只允许告警。
- 盘前预热连接，避免竞价首次请求超时。轮询频率≥30 秒一次。

---

## 4. 记忆层

| 记忆 | 存储 | 写入 | 读取 | 过期 |
|---|---|---|---|---|
| 工作记忆 | Redis Hash + Stream | 盘中每个 SignalEvent | Sentinel 每轮 | 次日 8:30 清空并归档 |
| 情景记忆 | PostgreSQL 多表 | 复盘后、预案确认后、验证后、收盘后 | 盘前/竞价/复盘 | 永久，只追加 |
| 语义记忆 | PostgreSQL 版本表 | 人工确认阈值变更后 | 所有 Agent 启动 | 版本化，不删除 |
| 程序记忆 | PostgreSQL | Prompt/规则变更 | Agent 启动 | 版本化 |

**硬约束**：所有写入带 `agent_id`、`timestamp`、`rule_version`；情景记忆证伪不覆盖原卡，追加 `verification_record`；阈值建议进入 `pending_threshold_changes`，人工采纳后生效。

---

## 5. Agent 规格

### 5.1 Orchestrator 状态机
状态：`IDLE → AFTER_HOURS → PLAN_READY → PREMARKET → AUCTION → OPEN_VERIFY → INTRADAY → T_WINDOW → CLOSE → IDLE`；异常进入 `RISK_HALT`（仅允许减仓建议）。

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> AFTER_HOURS: 15:00
    AFTER_HOURS --> PLAN_READY: 复盘卡+预案+人工确认
    PLAN_READY --> PREMARKET: 次日8:30
    PREMARKET --> AUCTION: 9:15
    AUCTION --> OPEN_VERIFY: 9:30
    OPEN_VERIFY --> INTRADAY: 情景确认
    OPEN_VERIFY --> RISK_HALT: 证伪且持仓触发
    INTRADAY --> T_WINDOW: 14:00
    T_WINDOW --> CLOSE: 15:00
    RISK_HALT --> CLOSE: 仅减仓建议
    CLOSE --> IDLE
    INTRADAY --> RISK_HALT: 重大风险
```

**防死循环**：LangGraph `recursion_limit=50`；日成本预算 `cost_used` 超限强制 CLOSE；同 `event_type+target` 30 分钟内只写一条；SignalEvent 单写者。


| 时间 | 主责 Agent | 关键动作 |
|---|---|---|
| 15:00—16:30 | ReviewAgent + FlowAgent | 四维复盘、结构假设卡、资金背离标注 |
| 16:30—17:00 | PlanAgent | 三档预案、观察池、证伪条件 |
| 17:00—17:30 | 人工审核 | 确认/驳回预案，锁观察池 |
| 次日 8:30—9:15 | PreMarketAgent | 外盘/公告归类，判断逻辑是否改变 |
| 9:15—9:25 | AuctionAgent | 对照 verify_points.auction 打勾/叉 |
| 9:25—9:30 | PlanAgent + RiskAgent | 确认情景档位，锁定仓位上限 |
| 9:30—10:00 | Open30Agent | 量能/龙头/梯队三验证，输出 new_structure_hint |
| 10:00—11:30 / 13:00—14:00 | IntradaySentinel | 风格变换双维度、诱多诱空、加速 |
| 14:00—14:57 | TTradingAgent | 仅持仓股做T建议，风控预检 |
| 15:00 | JournalAgent | 偏差记录、假设准确率、阈值建议 |

### 5.2 Agent 职责矩阵
| Agent | 职责 | 关注 | 输出 | 权限 |
|---|---|---|---|---|
| ReviewAgent | 四维复盘、结构定性、大小盘热度、板块搬家 | 大盘/板块/个股/自我 | `ReviewCard` + `StructureHypothesis` | 只读，写情景记忆 |
| FlowAgent | 资金背离标注 | 板块级优先、个股级 | `DivergenceFlag[]` | 只验证，不触发 |
| PlanAgent | 三档预案、观察池、证伪条件 | 主线核心/持仓 | `ScenarioPlan` | 建议，人工确认 |
| PreMarketAgent | 盘前逻辑变更判断 | 外盘/公告/政策 | `PreMarketBrief` | 只读 |
| AuctionAgent | 竞价验证 | 核心竞价量价、溢价、板块高开 | `VerificationVerdict(auction)` | 预警 |
| Open30Agent | 开盘三验证 | 量能/龙头/梯队 | `VerificationVerdict(open30)` + `new_structure_hint` | 预警 |
| IntradaySentinel | 风格变换/诱多诱空/加速 | 观察池 L1/L2、关键位、板块异动、大小盘背离 | `SignalEvent` | 预警 |
| TTradingAgent | 做 T 建议 | 仅持仓股 | `TradeIntent` | 建议，人工确认 |
| RiskAgent | 风控否决 | 预案、事件、仓位、做 T | `RiskVerdict` | BLOCK 不可覆盖 |
| JournalAgent | 偏差记录、假设准确率 | 预案 vs 实际 | `DeviationRecord` | 只读，写待确认建议 |

TTradingAgent 职责
**仅限持仓股，三类场景：**
1. **分时均线回归**：偏离 3%–5% 且量能衰减。正T在低点缩量企稳；反T在高点放量滞涨。
2. **板块节奏错位**：龙头封板后，持仓中军缩量回踩，做正T。
3. **关键位第三次测试**：昨高/今开反复测试，第三次缩量，先反T后接回。

**铁律**：仓位≤1/3；当日了结；必设证伪；加速行情不做反T；退潮行情不做正T；非持仓股不做T。

### 5.3 工具清单
每个 Agent 工具硬编码、读写分离、参数枚举严格。写操作后回读校验。工具失败记录 `(tool_name,args_hash)`，同参数不重试。

| Agent | 工具 |
|---|---|
| ReviewAgent | `get_market_snapshot`、`get_sector_ranking`、`get_flow_divergence`、`write_review_card` |
| PlanAgent | `get_review_card`、`get_threshold_config`、`write_scenario_plan` |
| AuctionAgent | `get_auction_data`、`get_yesterday_limit_premium`、`write_verification_verdict` |
| Open30Agent | `get_intraday_snapshot`、`write_verification_verdict` |
| Sentinel | `get_key_levels`、`get_sector_anomaly_count`、`get_size_bias_timer`、`write_signal_event` |
| RiskAgent | `check_rule`、`write_risk_verdict` |
| JournalAgent | `get_day_events`、`write_deviation_record` |

---

## 6. 规则与阈值（默认值，可配置，人工确认后生效）

### 6.1 结构类型判定
| 类型 | 特征 |
|---|---|
| 普涨 | 上涨≥3500，涨停≥60，跌停≤5，炸板率低，大小盘同涨 |
| 抱团 | 涨停集中 1–2 板块（≥8 家），龙头连板，中军稳 |
| 情绪高潮 | 涨停≥80，连板高度≥5，溢价高，炸板率低，妖股加速 |
| 撤退 | 涨停骤降、跌停增多、炸板率>25%，高位股批量跌停，上涨<1500 |
| 妖股炒作 | 独立连板妖股，换手高，无中军配合 |
| 混沌 | 涨停分散，无≥5 家板块，炸板率高，轮动快 |

### 6.2 验证阈值
- 竞价：龙头高开≥2% 且竞价量≥昨日同期 1.2 倍；板块高开家数≥50%。
- 开盘：板块涨停≥6 家（抱团）；龙头封板不晚于昨日；炸板率>25% 为证伪。
- 盘中风格变换：结构维度证伪 + 资金维度（原流入板块失血且新板块≥3 只同时异动，或大小盘强弱反转持续≥30 分钟）同时满足才触发；单一维度记“待定”。
- 诱多：突破关键位但 5 分钟量能萎缩；龙头封板但板块涨停不增且炸板率上升。
- 诱空：跌破关键位但缩量；龙头弱而中军稳、跌停未增；跌破后放量收回。
- 加速：龙头封板早于昨日且封单更大；30 分钟内板块涨停从 2–3 家增至≥5 家；开盘 30 分钟量能≥昨日全天 30% 且价格同步走强。
- 做 T：分时均线偏离 3%–5% 且量能衰减；龙头封板后中军缩量回踩；关键位第三次测试缩量。仓位≤1/3，当日了结，必设证伪。

### 6.3 风控规则 R1–R9
| 规则 | 拦截 |
|---|---|
| R1 | 预案外标的开仓 |
| R2 | 追后排（非 L2 观察池） |
| R3 | 仓位超上限 |
| R4 | 做 T 仓位>1/3 或未设当日了结 |
| R5 | 无证伪条件的交易意图 |
| R6 | 低于预期情景下开新仓 |
| R7 | 加速行情反 T / 退潮行情正 T |
| R8 | 假设卡被开盘验证 falsified 后禁止新开仓 |
| R9 | 新结构未达“≥3 只同时异动+人工确认”禁止入池开仓 |

**BLOCK 不可被其他 Agent 覆盖**；人工复核可覆盖但需留理由并记录。

---

## 7. 数据契约（关键字段）

### 7.1 统一输出信封
```json
{
  "agent_id": "Open30Agent",
  "event_id": "EVT-20261126-0945-001",
  "timestamp": "2026-11-26T09:45:00",
  "rule_version": "v1.3",
  "input_refs": ["snapshot_20261126_0945", "hypothesis_H-01"],
  "inputs": [{"field":"sector_limit_up","value":4,"source":"opentdx","collected_at":"09:44:58","quality":"ok","derived":false}],
  "reasoning_chain": [{"step":1,"input":"sector_limit_up=4","rule":"R_STRUCT_02","conclusion":"低于抱团阈值6"}],
  "llm_raw": {"prompt_id":"P_OPEN30_01","response_excerpt":"..."},
  "rules_hit": [{"rule_id":"R_STRUCT_02","result":"fail"}],
  "conclusion": {"judgement":"falsified","confidence":0.88,"new_structure_hint":"撤退"},
  "verification_of": "H-20261125-01",
  "badge_update": {"target":"H-20261125-01","from":"⏳","to":"🔁"},
  "ui_links": {"chart_marks":[{"time":"09:45","type":"falsify"}]}
}
```

### 7.2 StructureHypothesis
```json
{
  "date": "2026-11-25",
  "structure_type": "抱团",
  "structure_confidence": 0.75,
  "evidence": {"limit_up":62,"limit_down":8,"fried_board_rate":0.18,"advance_decline":{"up":2800,"down":1900},"concentration":"机器人9家，其余≤2家","leader_boards":4},
  "size_bias": {"bias":"小盘","strength":"中","evidence":"中证1000 +1.3% vs 上证50 +0.2%"},
  "sector_flow": {"outflow":["算力"],"inflow":["机器人"],"switch_confirmed":true,"note":"算力涨停7→2，机器人3→9"},
  "guess": "存量抱团机器人，非主线失血；若次日龙头溢价维持且板块涨停≥6，则抱团延续",
  "verify_points": {
    "auction": ["龙头A竞价高开≥2%且有量","机器人板块高开家数≥50%"],
    "open30": ["板块涨停≥6","龙头封板不晚于昨日","非主线上涨家数不继续恶化"],
    "intraday": ["大小盘背离是否持续30分钟","是否有新板块≥3只异动"]
  },
  "falsify_conditions": ["龙头A竞价低开或高开无量","开盘30分钟板块涨停<4家","炸板率>25%且跌停增多"],
  "fallback_structure": "若证伪，优先假设撤退或混沌，仓位≤40%"
}
```

### 7.3 VerificationVerdict
```json
{"stage":"open30","hypothesis_id":"H-20261125-01","result":"falsified","matched_points":["板块高开家数55%"],"failed_points":["板块涨停9→4","炸板率18%→25%","龙头封板晚于昨日"],"new_structure_hint":"撤退","suggested_action":"仓位≤40%，持仓触发证伪即减仓，暂停观察池开仓"}
```

### 7.4 SignalEvent
```json
{"event_id":"EVT-20261126-1032-001","type":"BULL_TRAP","target":"龙头A","scenario_judgement":"诱多嫌疑","confidence":0.72,"evidence":{"price":"突破昨高后长上影","volume":"突破5min量能萎缩","structure":"炸板率18%→25%","flow_crosscheck":"资金净流出，仅疑问标注"},"suggested_action":"暂停观察池开仓","falsify_condition":"回踩昨高不破且放量收回","need_human_confirm":true}
```

### 7.5 ChartData
```json
{"target":{"code":"XXXXXX","name":"龙头A"},"period":"intraday","bars":[{"t":"09:30","o":10.2,"h":10.5,"l":10.1,"c":10.4,"v":120000,"amt":12500000}],"key_levels":[{"type":"prev_high","value":10.8,"source":"ReviewCard"},{"type":"open","value":10.3,"source":"今日开盘"}],"verification_marks":[{"time":"09:22","stage":"auction","result":"pending","event_id":"EVT-001"},{"time":"09:45","stage":"open30","result":"falsified","event_id":"EVT-002","evidence":"板块涨停9→4","link":"H-01"}],"sector_role":{"sector":"机器人","role":"龙头","boards":4},"related_conclusions":["H-20261125-01"]}
```

### 7.6 ReviewCard
```json
{
  "date": "2026-11-25",
  "market": {
    "index": {"sh": {"close": 3380.2, "chg": 0.62}, "cyb": {"close": 2210.5, "chg": 1.1}},
    "volume_vs_prev": 1.08,
    "advance_decline": {"up": 2800, "down": 1900},
    "limit_up": 62, "limit_down": 8, "fried_board_rate": 0.18,
    "fried_board_rate_derived": true
  },
  "main_sectors": [{
    "name": "机器人", "limit_up_count": 9,
    "leader": {"code": "XXXXXX", "name": "龙头A", "boards": 4},
    "vanguard": {"code": "XXXXXX", "name": "先锋B"},
    "mid_cap": {"code": "XXXXXX", "name": "中军C"},
    "day_started": 3
  }],
  "flow_divergence": [{"target": "机器人板块", "type": "价涨+资金净流出", "note": "仅标注待验证"}],
  "self_review": {
    "plan_executed": true,
    "impulse_trades": 0,
    "good_loss_bad_win_note": "按计划止损1笔，虽亏但流程正确；无冲动盈利单"
  }
}
```

### 7.7 ScenarioPlan
```json
{
  "date": "2026-11-26",
  "base_position_cap": 0.6,
  "scenarios": {
    "above": {"condition": "龙头竞价高开≥3%且竞价量≥昨同1.2倍；板块高开家数≥60%", "action": "持仓核心可持有；开仓只等分歧确认，不追后排"},
    "inline": {"condition": "龙头竞价高开0~3%且有量；板块高开家数40%~60%", "action": "严格按观察池执行，不临时扩池"},
    "below": {"condition": "龙头低开或高开无量；板块高开家数<40%；昨日涨停溢价为负", "action": "持仓触发证伪即减仓/止损；放弃所有开仓计划"}
  },
  "watchlist": {
    "L1_market": ["上证量能", "涨停家数", "炸板率", "涨跌家数"],
    "L2_sector_core": ["机器人龙头A", "先锋B", "中军C"],
    "L3_holdings": [{"code": "YYYYYY", "logic": "主线中军", "falsify": "跌破昨日低点且板块涨停家数减半"}]
  }
}
```

### 7.8 PreMarketBrief
```json
{
  "date": "2026-11-26",
  "logic_changed": false,
  "affected_sectors": [],
  "note": "外盘平稳，无政策扰动；机器人主线逻辑未变",
  "requires_human_confirm": false
}
```

### 7.9 TradeIntent
```json
{
  "event_id": "EVT-20261126-1420-001",
  "type": "T_SELL",
  "target": {"code": "YYYYYY", "name": "持仓中军"},
  "size_ratio": 0.3,
  "must_close_today": true,
  "falsify": "放量突破今日高点则T飞不追回",
  "reason": "分时偏离均线+4.2%且量能衰减",
  "risk_precheck": "PASS"
}
```

### 7.10 DivergenceFlag
```json
{"target": "机器人板块", "level": "sector", "type": "price_up_flow_out", "evidence": "板块涨停9家但资金净流出5.2亿", "note": "仅交叉验证，不触发交易", "derived": true}
```

### 7.11 DeviationRecord
```json
{
  "date": "2026-11-26",
  "expected_scenario": "inline",
  "actual_scenario": "below",
  "deviation": "开盘30分钟后炸板率升至0.25，板块涨停9→4",
  "plan_vs_execution": "未执行预案外交易；持仓按证伪减半",
  "hypothesis_accuracy": {"structure_correct": true, "verify_point_hit_rate": 0.5},
  "threshold_suggestion": "炸板率阈值0.20→0.18（待人工确认）"
}
```


---
# 第 8 节 UI 规范（完整补充版）

以下替换原文档第 8 节，包含全部布局示意图与组件规范。所有图均为 Mermaid，可直接渲染。

---

## 8.1 整体布局骨架

```mermaid
flowchart TB
    subgraph SCREEN["工作台 1440x900"]
        direction TB
        subgraph TOP["① 状态条 StatusBar 常驻 高48"]
            T1["时钟/状态机阶段"] --- T2["市场基调灯 攻/守/观"] --- T3["仓位占用 42%/60%"] --- T4["风控状态 绿/黄/红"] --- T5["折叠开关"]
        end
        subgraph MID["② 主工作区 可变"]
            direction LR
            subgraph LEFT["③ 左栏 WatchPool 280px/48px"]
                L1["L1 大盘情绪"] --- L2["L2 主线核心"] --- L3["L3 持仓与候选"]
            end
            subgraph CENTER["④ 主舞台 MainStage 随状态切换"]
                C1["当前状态主面板"]
            end
            subgraph RIGHT["⑤ 右栏 SignalFeed+RiskDesk 320px/48px"]
                R1["讨论流"] --- R2["风控裁决"] --- R3["人工决策台"]
            end
        end
        subgraph BOTTOM["⑥ 时间轴 Timeline 常驻 高64"]
            B1["15:00复盘 → 8:30盘前 → 9:15竞价 → 9:30验证 → 盘中 → 14:00做T → 15:00日志"]
        end
    end
    TOP --> MID --> BOTTOM
```

**折叠规则**

| 面板 | 默认 | 自动展开 | 自动折叠 |
|---|---|---|---|
| 左栏 WatchPool | 盘中折叠为图标条 | 复盘/盘前/竞价/开盘验证 | 进入盘中且无事件 |
| 主舞台 | 常驻 | 随状态切换内容 | 不折叠 |
| 右栏讨论流 | 常驻窄条 | 有 PASS/WARN 事件 | 事件清零且非做T窗口 |
| 右栏 RiskDesk | 折叠 | BLOCK / RISK_HALT | 人工处理完毕 |
| 事件抽屉 | 隐藏 | 新 SignalEvent | 确认/忽略后 3 秒收起 |
| 顶部横幅 | 隐藏 | 风控拦截、情景证伪 | 人工确认 |

---

## 8.2 各状态布局示意图

### S0 夜间/空闲 IDLE

```mermaid
flowchart TB
    subgraph S0["IDLE 夜间"]
        direction TB
        A["状态条: 空闲 · 次日8:30盘前 · 预案已就绪 ●"]
        B["主舞台: 昨日复盘卡摘要 + 次日三档预案卡 只读"]
        C["右栏: 折叠为图标 · 偏差库角标 3"]
        D["时间轴: 停在 15:00 日志"]
    end
```

左栏折叠，主舞台只读摘要，不做任何推送。

---

### S1 盘后复盘 AFTER_HOURS_REVIEW

```mermaid
flowchart TB
    subgraph S1["盘后复盘 · 白盒化"]
        direction LR
        subgraph L["左栏 展开"]
            L1["大盘证据卡 带输入溯源"]
            L2["板块搬家桑基图 可点板块核验"]
        end
        subgraph C["主舞台: 四维复盘工作区"]
            C1["TAB1 大盘 | TAB2 板块 | TAB3 个股 | TAB4 自我"]
            C2["结构假设卡: guess + 验证点 + 证伪条件"]
            C3["证据摘要行 + ⏳待验证徽章"]
            C4["按钮: 证据 | 日志 | 核验"]
        end
        subgraph R["右栏: 讨论流"]
            R1["ReviewAgent发言 + FlowAgent背离标注"]
            R2["@PlanAgent 待生成预案"]
        end
    end
```

---

### S2 预案待审 PLAN_READY

```mermaid
flowchart TB
    subgraph S2["预案待审"]
        direction TB
        T["顶部横幅: 预案待确认 · 剩余 12:00"]
        subgraph C["主舞台: 三档情景卡 并排"]
            direction LR
            C1["超预期 条件/动作/仓位"]
            C2["符合预期 条件/动作/仓位"]
            C3["低于预期 条件/动作/仓位"]
        end
        subgraph C2b["主舞台下部: 观察池可编辑表"]
            W["L1/L2/L3 行 · 每行含证伪条件 · 删除杂毛"]
        end
        F["底部操作条: 驳回 / 修改阈值 / 确认发布"]
    end
```

唯一需要键盘输入的界面（证伪条件、阈值），以表格行内编辑呈现，不是对话框。

---

### S3 盘前 PREMARKET

```mermaid
flowchart TB
    subgraph S3["盘前"]
        direction LR
        subgraph L["左栏 展开"]
            L1["市场基调: 守 基础仓位≤60%"]
            L2["L2 核心: 龙头A / 先锋B / 中军C"]
            L3["L3 持仓: YYYYYY 逻辑/证伪"]
        end
        subgraph C["主舞台"]
            C1["外盘/公告/政策 归类卡"]
            C2["逻辑是否改变: 否绿 / 是红需人工确认"]
        end
        subgraph R["右栏"]
            R1["昨日涨停溢价统计"]
            R2["今日待验证清单"]
        end
    end
```

---

### S4 竞价 AUCTION

```mermaid
flowchart TB
    subgraph S4["集合竞价"]
        direction TB
        H["顶部: 假设卡对照条 · 每条验证点 ✅/❌/⏳"]
        subgraph C["主舞台: 竞价三宫格"]
            direction LR
            C1["核心标的 龙头A +2.1% 竞价量0.9x ⚠无量"]
            C2["昨日涨停溢价 +1.0%"]
            C3["板块高开家数 55%"]
        end
        subgraph C2b["每格下方: 输入溯源 + 数据源标识"]
            I1["字段/值/采集时间/quality"]
        end
        subgraph R["右栏"]
            R1["AuctionVerdict: pending · 徽章⏳ · 证据|日志|核验"]
            R2["RiskAgent: pending→仓位上限60%"]
        end
        B["时间轴: 竞价节点高亮 · 倒计时至9:25"]
    end
```

---

### S5 开盘验证 OPEN_VERIFY

```mermaid
flowchart TB
    subgraph S5["开盘验证态"]
        direction TB
        H["顶部横幅: ❌ 开盘验证证伪 · 板块涨停9→4"]
        subgraph C["主舞台: 假设卡 vs 验证结果"]
            direction LR
            C1["原假设卡 灰度+删除线 🔁已修正徽章"]
            C2["新结论卡: 撤退 ⏳待盘中验证"]
        end
        subgraph E["证据三联 可展开"]
            E1["涨停家数 9→4 ✅输入"]
            E2["炸板率 18%→25% ✅输入"]
            E3["龙头封板晚于昨日 ✅输入"]
        end
        subgraph R["右栏"]
            R1["讨论流: Open30Agent@RiskAgent"]
            R2["风控裁决: R8拦截 · 仓位≤40%"]
        end
        X["点击任一证据 → 核验面板跳转对应分时点"]
    end
```

---

### S6a 盘中常态 INTRADAY_MONITOR 无事件

```mermaid
flowchart TB
    subgraph S6a["盘中 常态"]
        direction LR
        L["左栏折叠为图标条 · 角标 L2:3"]
        subgraph C["主舞台"]
            C1["观察池实时小卡: 龙头A 分时+关键位线"]
            C2["风格切换雷达: 大小盘背离 0min / 板块异动 1"]
        end
        R["右栏窄条: 信号流空 · 风控绿"]
    end
```

---

### S6b 盘中预警 INTRADAY_MONITOR 有事件

```mermaid
flowchart TB
    subgraph S6b["盘中 预警态"]
        direction TB
        H["顶部横幅: ⚠ 诱多嫌疑 · 龙头A · 置信度0.72"]
        subgraph C["主舞台: 证据三联"]
            direction LR
            C1["价格: 突破昨高后长上影"]
            C2["量能: 突破5min量萎缩"]
            C3["结构: 炸板率18%→25%"]
        end
        subgraph D["右下事件抽屉"]
            D1["建议动作: 暂停观察池开仓"]
            D2["证伪条件: 回踩昨高不破且放量收回"]
            D3["按钮: 采纳 / 忽略 / 转人工复核"]
        end
        R["右栏讨论流展开 · 风控黄"]
    end
```

---

### S7 做T窗口 T_WINDOW

```mermaid
flowchart TB
    subgraph S7["做T窗口"]
        direction LR
        subgraph L["左栏: 仅持仓"]
            L1["YYYYYY 分时偏离 +4.2% 量能衰减"]
            L2["板块龙头封板状态: 已封"]
        end
        subgraph C["主舞台: 做T卡"]
            C1["类型: 反T · 仓位≤1/3 · 当日了结"]
            C2["证伪: 放量突破则T飞不追回"]
            C3["按钮: 提交风控 → 人工确认"]
        end
        subgraph R["右栏: 风控预检"]
            R1["规则校验: 持仓✅ 仓位✅ 加速期反T❌"]
        end
    end
```

---

### S8 风控拦截/熔断 BLOCK / RISK_HALT

```mermaid
flowchart TB
    subgraph S8["风控拦截"]
        direction TB
        T["顶部红色横幅: 🚫 已拦截 · 规则 R2_R5 · 预案外追加开仓且无证伪条件"]
        subgraph C["主舞台 置灰锁定"]
            C1["当前操作卡变灰 · 不可提交"]
            C2["仅保留: 减仓 / 止损 / 放弃 三个按钮"]
        end
        subgraph R["右栏 RiskDesk 强制展开"]
            R1["拦截原因 + rule_id"]
            R2["人工复核: 填写理由后可覆盖 留痕"]
            R3["按钮: 确认拦截 / 申请复核"]
        end
        B["时间轴: RISK_HALT 节点红色 · 仅减仓建议"]
    end
```

---

### S9 收盘日志 CLOSE_JOURNAL

```mermaid
flowchart TB
    subgraph S9["收盘日志"]
        direction LR
        subgraph C["主舞台: 偏差对照"]
            C1["预期 inline ── 实际 below"]
            C2["偏差: 炸板率升 板块涨停9→4"]
            C3["执行: 无预案外交易 · 持仓减半"]
            C4["假设准确率: 结构判对/验证点命中率"]
        end
        subgraph R["右栏"]
            R1["讨论摘要 JournalAgent生成"]
            R2["阈值建议: 炸板率0.20→0.18 待人工确认"]
            R3["偏差库链接"]
        end
    end
```

---

## 8.3 证据链抽屉

```mermaid
flowchart LR
    subgraph DRAWER["证据链抽屉 右侧480px"]
        direction TB
        subgraph TABS["TAB: 自动输入 | LLM推理 | 规则命中 | 验证记录"]
            direction LR
            T1["自动捕获输入"] --- T2["LLM输出"] --- T3["规则命中"] --- T4["验证记录"]
        end
        subgraph BODY["当前TAB内容"]
            B1["数据快照卡 + 时间戳 + 数据源 + quality + derived"]
        end
        subgraph FOOT["底部"]
            F1["原始JSON | 复制 | 标记存疑"]
        end
    end
```

**四 TAB 规范**

| TAB | 内容 | 白盒要求 |
|---|---|---|
| 自动捕获输入 | 字段名、值、采集时间、数据源、quality、derived | 异常值高亮（延迟>5s 标黄，derived 标灰） |
| LLM 推理 | 编号步骤，每步引用输入字段名；prompt_id + response 摘要 | 每步 `input` 可链接到 TAB1 对应行 |
| 规则命中 | 规则 ID、阈值、结果；资金流标注“不进入触发条件” | 与 LLM 输出分开展示 |
| 验证记录 | 按时间列验证节点，点击跳转 K 线/分时 | 每条带 event_id 和徽章变更 |

---

## 8.4 讨论流

```mermaid
flowchart TB
    subgraph LOG["讨论流 · #盘中监控"]
        direction TB
        M1["🧑‍💼 ReviewAgent [复盘] 15:02<br/>结构判定: 抱团 置信度0.75<br/>→ 证据 | 引用H-01"]
        M2["📋 PlanAgent [预案] 16:40<br/>@ReviewAgent 采纳抱团假设<br/>生成三档预案，验证点已写入"]
        M3["🔍 FlowAgent [验证] 16:42<br/>资金背离: 机器人价涨+净流出<br/>⚠仅标注，不触发"]
        M4["⚖️ RiskAgent [风控] 09:25<br/>@AuctionAgent 竞价pending，仓位上限60%"]
        M5["📊 AuctionAgent [竞价] 09:22<br/>龙头高开2.1%但有量不足<br/>判定: pending"]
        M6["📈 Open30Agent [开盘] 09:45<br/>❌ 证伪! 板块涨停9→4 炸板25%<br/>@RiskAgent 建议降档"]
        M7["⚖️ RiskAgent [风控] 09:46<br/>🚫 触发R8: 假设证伪禁止新开仓<br/>仓位降至40%"]
        M8["👤 你 [人工] 09:47<br/>确认降档，持仓减半"]
    end
```

**规范**：每条带 `event_id`、`rule_version`、`input_ref`；@ 形成责任链；角色色：复盘蓝、预案紫、验证青、风控红、人工绿、资金灰；同结论重复验证合并，仅状态变更产生新消息；支持按 Agent/标的/结论过滤和“只看证伪”；消息可展开原始输入，否则标“不可核验”。

---

## 8.5 核验面板

```mermaid
flowchart TB
    subgraph PANEL["核验面板 点击标的唤起"]
        direction TB
        H["头部: 标的名 代码 现价 涨跌幅 · 关闭"]
        subgraph TABS["周期TAB"]
            T["分时 | 5日 | 日K | 周K"]
        end
        subgraph CHART["图表区"]
            C1["K线/分时主图 + 成交量/成交额副图"]
            C2["标注层: 关键位线 / 验证点标记 / 事件标记"]
        end
        subgraph INFO["信息区 可折叠"]
            I1["当日资金流 标注推算"]
            I2["所属板块 + 板块内角色 先锋/中军/龙头"]
            I3["相关结论卡引用"]
        end
        subgraph MARK["标注工具"]
            M1["在图上打点: 标记验证点/存疑点"]
        end
    end
```

**标注层规则**：竞价验证点画竖线+徽章；开盘验证点画区间框+判定；盘中验证点画事件标记；关键位（昨高/今开/分时均线）水平虚线；点击标记弹出证据抽屉验证记录 TAB。图表用 lightweight-charts，Canvas 叠加标注层，不修改图表库渲染逻辑。

---

## 8.6 组件规范汇总

| 组件 | 出现位置 | 必含元素 | 交互 |
|---|---|---|---|
| 结论卡 | 所有状态 | 判定+置信度+徽章+证据摘要+来源+四按钮 | 证据/日志/核验/采纳 |
| 证据抽屉 | 右侧 480px | 四 TAB | 底部原始 JSON |
| 讨论流 | 右栏 TAB | Agent 消息+@引用+event_id | 过滤/双向链接 |
| 标的芯片 | 全文 | 名称+代码+可点 | 唤起核验面板 |
| 核验面板 | 主舞台右侧滑出 | 分时/5日/日K/周K+标注层 | 打点/跳转验证事件 |
| 采信徽章 | 结论卡标题行 | 5 态+验证时间+event_id | 点击跳验证记录 |
| 验证对照条 | 竞价/开盘态顶部 | 每验证点 ✅/❌/⏳ | 点击展开证据 |

| 原则 | 含义 | 反例 |
|---|---|---|
| 不靠结论取信 | 每个判断旁必须有证据入口 | 只显示“抱团延续”，不显示涨停家数和炸板率 |
| 不靠对话交互 | 操作是卡片按钮、勾选、档位切换 | 让用户输入“今天怎么样” |
| 不靠刷新发现 | 折叠面板带角标，颜色继承状态 | 用户不知道左栏折叠后有新事件 |

---


## 8.7 颜色与动画


| 语义 | 颜色 | 用途 |
|---|---|---|
| 通过/采信 | 绿 | 徽章 ✅、风控绿 |
| 警告/待定 | 黄 | 徽章 ⏳、风控黄、事件抽屉 |
| 拦截/证伪 | 红 | 徽章 ❌、风控红、顶部横幅 |
| 资金背离 | 灰蓝虚线 | 仅标注，不进入触发 |
| 已修正 | 灰 + 删除线 | 原结论卡保留 |

动画只用于徽章状态变更（脉冲一次）；不做持续性动画；折叠/展开用 CSS Grid 模板切换，不卸载 DOM，避免图表重绘闪烁。
---

## 9. 实施阶段、步骤与 DoD

### Phase 0：工程基建与数据契约（1–2 天）
**步骤**：仓库与依赖锁 `opentdx==0.2.4`；PostgreSQL/Redis；定义第 7 节全部 JSON Schema；建表 `review_cards/structure_hypotheses/scenario_plans/signal_events/verification_verdicts/risk_verdicts/human_decisions/deviation_records/threshold_config/agent_prompts/rule_versions/limit_up_pool/sector_daily_stats/pending_threshold_changes`；`DataAdapter` 骨架 + 健康检查；录制 3 只个股 + 2 个板块 fixture。
**DoD**：健康检查成功且失败可降级；Schema 校验缺字段失败；表创建且情景表只追加；fixture 可离线回放。

### Phase 1：数据层与记忆层（第 1 周）
**步骤**：实现适配器全部方法；涨停池每日任务；炸板率 MVP 派生；四层记忆读写；LangGraph 状态机骨架。
**DoD**：连续 5 日涨停池落库，抽样 10 只准确率≥95%；MarketSnapshot 含涨跌/涨停家数；3 只个股竞价/分时/K 线/成交额可输出；opentdx 失败标 degraded 且不触发交易；任意交易日可从 DB 回放。

### Phase 2：复盘与预案 Agent（第 2 周）
**步骤**：ReviewAgent 规则判定结构类型；FlowAgent 只标注；PlanAgent 三档预案；Prompt 三段式；人工审核 API。
**DoD**：ReviewCard 含龙头/先锋/中军；StructureHypothesis 含可证伪 guess、三段验证点、≥2 证伪条件；每结论含 input_refs/reasoning_chain/rules_hit；三档均为“如果…就…”；L3 每持仓有证伪条件；人工可确认/驳回。

### Phase 3：竞价、开盘验证与风控（第 3 周）
**步骤**：AuctionAgent 对照打勾；Open30Agent 输出裁决和新结构提示；徽章只由验证 Agent 写；RiskAgent R1–R9；事件去重。
**DoD**：情景 A/B/C 回放通过；徽章 100% 来自 verification_verdicts 且可回溯；风控测试用例 100% 拦截；同事件 30 分钟不重复。

### Phase 4：UI 骨架与白盒证据（第 4 周）
**步骤**：React 工作台三栏+状态条+时间轴；结论卡；证据抽屉四 TAB；折叠规则；无对话。
**DoD**：复盘卡/预案/验证卡可展示；结论卡徽章和四按钮；缺证据显示“证据不完整”；证据抽屉可定位输入字段；折叠有角标；首屏<2s。

### Phase 5：讨论流与核验面板（第 5 周）
**步骤**：SSE 讨论流；标的芯片；lightweight-charts 渲染；Canvas 标注层；双向链接。
**DoD**：点击标的 500ms 内打开图表；验证标记可见可点；讨论流可展开原始输入、可过滤、@可跳转；折叠不闪烁。

### Phase 6：盘中监控、做 T、日志与影子运行（第 6 周）
**步骤**：Sentinel 双维度风格变换、诱多诱空、加速；TTradingAgent 仅持仓；JournalAgent 偏差和准确率；影子运行 5 日。
**DoD**：完整交易日闭环；风格变换仅双维度触发；做 T 100% 经风控；5 日无未捕获异常；偏差记录完整率 100%；阈值变更待人工确认。

---

## 10. 测试策略

1. 单元测试：适配器字段映射、涨停/ST 规则、规则引擎阈值、徽章状态机。
2. 集成测试：opentdx fixture 离线跑，不依赖实时服务器。
3. 场景回放：情景 A 抱团延续采信；情景 B 竞价证伪→撤退；情景 C 盘中风格变换。
4. 故障注入：opentdx 超时→degraded；Agent 超时→低置信度不触发；重复事件→去重；并行写→单写者。
5. 影子运行：5 个交易日只记录不执行，人工对照偏差。

**情景 A**：复盘假设抱团；竞价 pending；开盘 confirmed；盘中背离未达阈值不触发；收盘徽章✅，验证点命中 2/2。
**情景 B**：竞价龙头高开无量 falsified；开盘板块涨停 9→3、炸板 25% falsified，新结构撤退；R8 拦截新开仓；仓位≤40%；原卡灰度删除线，新卡并排。
**情景 C**：竞价+开盘 confirmed；盘中 11:05 结构维度⚠+资金维度⚠（算力 4 只异动、背离 35 分钟）触发 STYLE_SHIFT；机器人卡✅→🔁；新卡“算力试探”⏳；11:30 算力涨停 5 家升级待确认。

---

## 11. 常见坑与规避

| 坑 | 规避 |
|---|---|
| opentdx 接口变动 | Adapter 隔离 + 锁版本 + fixture 测试 |
| 无现成涨停池/炸板率 | 自建涨停池；炸板率 MVP 派生并标 derived |
| LLM 幻觉 | LLM 只做文本归类和推理链摘要；结构/风控走规则 |
| Agent 死循环 | recursion_limit + 日成本预算 + 事件去重 |
| 并行写竞争 | SignalEvent 单写者；Redis 锁 |
| 记忆污染 | 公告只进 LLM 归类，trusted:false 不进规则引擎 |
| UI 图表闪烁 | Grid 模板切换不卸载 DOM；Canvas 标注独立 |
| 假成功 | 写后回读校验，失败抛异常 |
| 上下文截断 | 关键数据从 DB 加载，不依赖对话历史 |
| 权限越界 | 工具按 Agent 隔离，写操作 RBAC |

---

## 12. 性能与合规

- 首屏<2s；图表打开<500ms；证据抽屉<500ms。
- opentdx 轮询≥30 秒；盘前预热；锁版本 0.2.4；仅学习用途；不接下单 API。
- 所有 Agent 输出审计留痕；人工决策记录理由；阈值变更待确认。
- 资金流字段在 UI 和证据中标注“仅交叉验证，不触发交易”。

---

## 13. 交付清单与目录结构

```
project/
  data/adapter.py
  data/jobs/limit_up_pool.py
  memory/
  agents/orchestrator.py
  agents/review.py flow.py plan.py auction.py open30.py sentinel.py t_trading.py risk.py journal.py
  prompts/
  rules/
  ui/
  tests/fixtures/
  docs/contracts/
  shadow_run/
  DECISIONS.md
```

交付物：适配器、涨停池任务、四层记忆、全部 Agent、Prompt 版本、规则 R1–R9、React 工作台、证据抽屉、讨论流、核验面板、fixture、JSON Schema、影子运行报告、DoD 证据包。

---

## 14. 总验收清单

- [ ] 任意交易日可从 DB 回放复盘卡、预案、验证记录、偏差。
- [ ] 每结论含 input_refs+reasoning_chain+rules_hit；徽章可回溯 event_id。
- [ ] 竞价/开盘/盘中三段验证写入，原卡保留并更新徽章。
- [ ] R1–R9 测试 100% 拦截；BLOCK 不可被 Agent 覆盖。
- [ ] opentdx 失败标 degraded，下游不触发交易。
- [ ] UI 无聊天主界面；标的全可点；图表标注可点；折叠有角标。
- [ ] 首屏<2s；图表<500ms；证据抽屉<500ms。
- [ ] 情景 A/B/C 回放通过；5 日影子运行无未捕获异常。
- [ ] 资金流不进入触发条件；不接下单 API；opentdx 锁版本。

---

## 15. 附录：Prompt 模板

### 15.1 通用三段式
```
[角色与边界]
你是 {AgentName}。你只负责 {职责}。禁止 {越界行为}。所有输出必须符合 {SchemaName}。

[输入数据与规则约束]
输入：{JSON inputs}
规则：{rules_hit 候选}
约束：每步推理必须引用具体输入字段名；不得虚构字段；不得输出交易指令。

[输出格式]
{JSON Schema}
```

### 15.2 ReviewAgent 要点
LLM 只生成 `guess` 和 `reasoning_chain` 摘要；结构类型由规则引擎判定后传入；`guess` 必须是可证伪陈述，禁止“可能上涨”类模糊表述。
```
只生成 guess 和 reasoning_chain 摘要；structure_type 由规则引擎传入，不得自行判定。
guess 必须是可证伪陈述，格式：“若{条件}则{结构}延续/切换，否则{反向}”。
每步推理必须写 input 字段名，禁止“根据盘面”类无来源表述。
```

### 15.3 PlanAgent 要点
每档必须“如果…就…”；证伪条件≥2 条；不设定阈值；不生成观察池外标的。
```
每档必须“如果{条件}就{动作}”；证伪条件≥2条；不得生成观察池外标的；
不得设定阈值（阈值从语义记忆读取）；动作不得含具体下单指令。
```

### 15.4 Open30Agent 要点
证伪由规则引擎比较后传入；LLM 只生成 `new_structure_hint` 说明文本；不决定是否证伪。
```
是否证伪由规则引擎比较后传入，你只生成 new_structure_hint 说明文本；
不得自行判断 confirmed/falsified；不得建议仓位数字。
```

### 15.5 JournalAgent 要点
偏差叙述引用原始 event_id；不生成阈值建议（规则统计生成）；建议进入待确认队列。
```
偏差叙述必须引用原始 event_id；阈值建议由规则统计生成，你只写说明；
不得直接修改 threshold_config。
```

### 15.6 AuctionAgent 要点
```
纯规则对照，不调用 LLM 做判断；只输出 matched_points / failed_points / result。
```


### 15.7 IntradaySentinel 要点
```
只描述已触发的阈值，不得添加新判断；evidence 每条必须引用一个输入字段；
资金流只能写入 flow_crosscheck 字段并标注“仅疑问”。
```
# 补充章节：LLM 使用规范（可追加为实施文档第 16 节）

原文档对 LLM 只给了“只做文本归类和推理链摘要”一句话，不足以交付实施。以下为完整 LLM 规范，实施 Agent 按此执行，不得扩大 LLM 职责。

---

## 16.1 LLM 使用边界（硬约束）

**LLM 只做四类事：**
1. 非结构化文本 → 结构化字段归类（公告、政策、复盘叙述）。
2. 生成可读的 `reasoning_chain` 摘要（每步必须引用输入字段名）。
3. 生成 `guess` 文本、`new_structure_hint` 说明、讨论摘要、偏差叙述。
4. 对规则引擎已判定的结论做自然语言解释。

**LLM 绝对不做：**
- 不判定结构类型（普涨/抱团/撤退等）——规则引擎判定。
- 不做阈值比较、不决定 `confirmed/falsified`——规则引擎判定。
- 不做风控拦截、不输出仓位数字、不输出买卖指令。
- 不自行计算涨停家数、炸板率、资金流等指标——只使用传入的结构化字段。
- 不修改阈值配置、不写情景记忆的结论字段。

**校验原则**：LLM 输出若与规则引擎结论冲突，以规则引擎为准，LLM 输出标记 `conflict: true` 并告警；不得让 LLM 覆盖规则结论。

---

## 16.2 模型选择与调用封装

| 项 | 规范 |
|---|---|
| 模型 | 可配置，默认 `deepseek-chat` 或 `gpt-4o-mini`；本地模型可选 `qwen2.5-7b-instruct` 用于脱敏场景 |
| 温度 | 0.1–0.3（确定性优先） |
| 输出格式 | JSON mode / function calling，强制 Schema |
| 超时 | 15s；重试 2 次，指数退避 |
| 缓存 | 同 `prompt_hash + model + temperature` 缓存 1 小时，命中不重复计费 |
| 预算 | 日 token 预算，超限后非关键调用降级为规则模板文本 |
| 脱敏 | 发送外部模型前，持仓明细、账户信息脱敏为代码+角色，不传金额 |

**统一封装 `LLMClient`：**
```python
class LLMClient:
    def call(self, prompt_id: str, inputs: dict, schema: dict,
             temperature=0.2, max_tokens=800) -> LLMResult:
        # 1. 加载 prompt 版本（程序记忆）
        # 2. 输入截断：只传白名单字段，超长截断并标记 truncated
        # 3. 缓存查询
        # 4. 调用模型，JSON mode
        # 5. Schema 校验 + 禁止词校验 + 字段引用校验
        # 6. 失败重试一次；再失败返回 fallback（规则模板文本）
        # 7. 记录 llm_raw、tokens、latency、validation_result
```

`LLMResult` 必须含：`prompt_id`、`prompt_version`、`model`、`temperature`、`raw_response`、`parsed_output`、`validation`（pass/fail+原因）、`fallback_used`、`tokens`、`latency_ms`。

---

## 16.3 各 Agent 的 LLM 调用点

| Agent | 调用时机 | 输入（白名单字段） | 输出 Schema | 阻塞 | 失败降级 |
|---|---|---|---|---|---|
| ReviewAgent | 复盘生成 guess 与推理链摘要 | 结构类型（规则传入）、涨停/跌停/炸板率、涨跌家数、主线板块及龙头/先锋/中军、大小盘涨跌幅差、板块流入流出 | `{guess, reasoning_chain[]}` | 是 | 用规则模板生成 guess：“若{条件}则{结构}延续，否则{fallback}” |
| PlanAgent | 生成三档动作描述 | 结构假设卡、阈值配置、持仓角色 | `{scenarios:{above,inline,below}}` | 是 | 用规则模板：“如果{condition}就{action}” |
| PreMarketAgent | 公告/政策归类 | 公告标题+摘要（截断500字）、板块映射表 | `{logic_changed, affected_sectors[], note}` | 是 | 默认 `logic_changed=false`，标 `fallback_used`，转人工 |
| Open30Agent | 生成 new_structure_hint 说明 | 规则判定结果、失败验证点、板块涨停变化、炸板率 | `{new_structure_hint_text}` | 否 | 直接使用规则枚举值作为文本 |
| IntradaySentinel | 生成 SignalEvent 的 evidence 摘要 | 已触发的阈值、价格/量能/结构字段 | `{evidence_text}` | 否 | 用字段拼接模板 |
| JournalAgent | 讨论摘要、偏差叙述 | 当日 event_id 列表、预案 vs 实际、验证点命中率 | `{summary, deviation_narrative}` | 否 | 用规则统计文本 |
| AuctionAgent | **不调用 LLM** | — | — | — | — |
| RiskAgent | **不调用 LLM** | — | — | — | — |
| TTradingAgent | **不调用 LLM 做判断**，仅可生成说明文本 | 规则判定结果 | `{reason_text}` | 否 | 字段拼接 |

**关键**：AuctionAgent、RiskAgent、TTradingAgent 的判定逻辑全部走规则；LLM 只允许在 TTradingAgent 生成“说明文本”，不参与是否做 T 的判定。

---

## 16.4 Prompt 模板（具体可执行）

### 16.4.1 通用系统提示
```
你是交易复盘系统的文本生成模块。你只做文本归类和解释，不做交易决策。
规则引擎已给出结论，你不得修改结论、不得新增判断、不得输出买卖建议。
所有输出必须是合法 JSON，严格符合给定 Schema。
推理链每一步必须引用输入中的具体字段名，禁止“根据盘面”“感觉”等无来源表述。
禁止出现“建议买入/卖出/加仓/减仓”等指令性词语。
```

### 16.4.2 ReviewAgent Prompt
```
[输入]
structure_type: {规则引擎判定}
evidence: {涨停家数, 跌停家数, 炸板率, 涨跌家数, 主线板块及角色, 大小盘涨跌幅差, 板块流入流出}
fallback_structure: {规则引擎给出的备选结构}

[任务]
生成 guess 和 reasoning_chain。
guess 格式必须是：“若{可观察条件}则{structure_type}延续，否则{fallback_structure}”。
reasoning_chain 为数组，每项 {step, input_field, rule, conclusion}，input_field 必须是上述输入中的字段名。

[输出Schema]
{"guess": "string", "reasoning_chain": [{"step":1,"input_field":"limit_up","rule":"R_STRUCT_02","conclusion":"string"}]}
```

### 16.4.3 PlanAgent Prompt
```
[输入]
structure_hypothesis: {guess, verify_points, falsify_conditions}
threshold_config: {相关阈值}
holdings: [{code, role, logic}]

[任务]
为 above/inline/below 三档各生成 condition 和 action。
每档必须是“如果{条件}就{动作}”；action 不得含具体下单指令；不得设定阈值数字（引用 threshold_config 字段名）。
每档必须包含至少一条 falsify 条件。

[输出Schema]
{"scenarios":{"above":{"condition":"string","action":"string","falsify":["string"]},"inline":{...},"below":{...}}}
```

### 16.4.4 PreMarketAgent Prompt
```
[输入]
announcements: [{title, summary(截断500字), sector_tags}]
main_sector_logic: {当前主线逻辑摘要}
sector_map: {板块-个股映射}

[任务]
判断公告是否改变主线逻辑；只输出 logic_changed 布尔、affected_sectors、note。
不确定时 logic_changed=false，note 写“需人工确认”。

[输出Schema]
{"logic_changed": false, "affected_sectors": [], "note": "string", "confidence": 0.0}
```

### 16.4.5 Open30Agent Prompt（仅说明文本）
```
[输入]
rule_verdict: {result: confirmed|falsified, failed_points[], matched_points[]}
sector_stats: {涨停变化, 炸板率, 龙头封板时间}
fallback_structure: {规则给出的新结构}

[任务]
只生成 new_structure_hint_text 一段说明，不得改变 rule_verdict，不得输出仓位数字。

[输出Schema]
{"new_structure_hint_text": "string", "evidence_refs": ["field_name"]}
```

### 16.4.6 JournalAgent Prompt
```
[输入]
events: [{event_id, agent, type, conclusion, timestamp}]
plan_vs_actual: {expected_scenario, actual_scenario, execution_note}
verify_hit_rate: {命中数/总数}

[任务]
生成讨论摘要和偏差叙述；每条叙述必须引用 event_id；不得生成阈值建议（阈值建议由规则统计生成）。

[输出Schema]
{"summary":"string","deviation_narrative":"string","cited_event_ids":["EVT-..."]}
```

---

## 16.5 输出校验与幻觉控制

每次 LLM 返回后依次校验，任一失败则重试一次，再失败走 fallback：

1. **JSON Schema 校验**：字段齐全、类型正确。
2. **字段引用校验**：`reasoning_chain` 每步 `input_field` 必须存在于本次输入白名单；不存在则失败。
3. **禁止词校验**：不得含“买入/卖出/加仓/减仓/满仓/清仓/建议仓位”等；命中则失败。
4. **格式校验**：`guess` 必须匹配 `^若.+则.+否则.+$`；三档必须含“如果…就…”。
5. **一致性校验**：LLM 输出的结构类型/验证结果必须与规则引擎结论一致；不一致标 `conflict: true`，以规则为准并告警。
6. **长度校验**：单字段不超过设定上限（如 note≤200字），超长截断并标记。

**降级模板示例**（ReviewAgent fallback）：
```python
def fallback_guess(structure_type, fallback_structure, evidence):
    cond = f"涨停家数维持{evidence['limit_up_threshold']}以上且龙头溢价为正"
    return f"若{cond}则{structure_type}延续，否则转向{fallback_structure}"
```

---

## 16.6 白盒化记录（写入证据链 llm_raw）

每次调用写入 `llm_calls` 表，并在证据抽屉“LLM 推理”TAB 展示：

```json
{
  "call_id": "LLM-20261125-1602-001",
  "agent_id": "ReviewAgent",
  "prompt_id": "P_REVIEW_01",
  "prompt_version": "v1.2",
  "model": "deepseek-chat",
  "temperature": 0.2,
  "input_refs": ["snapshot_20261125_1500"],
  "input_tokens": 812,
  "output_tokens": 236,
  "latency_ms": 1840,
  "raw_response": "{...}",
  "parsed_output": {"guess": "...", "reasoning_chain": [...]},
  "validation": {"schema": "pass", "field_refs": "pass", "forbidden_words": "pass", "consistency": "pass"},
  "fallback_used": false,
  "cached": false
}
```

UI 的“LLM 推理”TAB 展示：推理链步骤 + 每步引用字段可点击定位到“自动输入”TAB；底部显示 `model/prompt_version/tokens/latency`；若 `fallback_used=true` 显示黄色角标“规则模板降级”。

---

## 16.7 成本、缓存与性能

| 项 | 规范 |
|---|---|
| 日预算 | 按 token 计，超 80% 告警，超 100% 非关键调用全部降级 fallback |
| 缓存 | 同 `prompt_hash+model+temperature` 缓存 1 小时；复盘/预案调用可缓存，盘中事件不缓存 |
| 异步 | Open30、Sentinel、Journal 的说明文本可异步生成，不阻塞规则判定和 UI 徽章更新 |
| 批量 | PreMarketAgent 公告归类可批量合并一次调用，单次不超过 20 条 |
| 截断 | 公告摘要截断 500 字；输入字段只传白名单，不传全量行情 |

---

## 16.8 测试要求

1. **Schema 测试**：每个 Prompt 用 fixture 输入，断言输出符合 Schema。
2. **引用测试**：断言 `reasoning_chain` 每个 `input_field` 在输入白名单中。
3. **禁止词测试**：构造诱导性输入，断言输出不含交易指令词。
4. **一致性测试**：规则引擎结论与 LLM 输出冲突时，断言系统以规则为准且标 `conflict`。
5. **降级测试**：模拟模型超时/返回非法 JSON，断言 fallback 生效且 `fallback_used=true`。
6. **缓存测试**：同输入两次调用，第二次 `cached=true` 且不重复计费。
7. **白盒测试**：每次调用必须写入 `llm_calls`，缺记录则测试失败。

---

## 16.9 版本管理

- `agent_prompts` 表存 `prompt_id`、`version`、`template`、`schema`、`effective_from`、`approved_by`。
- Prompt 变更必须人工确认后生效；旧版本保留，`llm_calls` 记录实际使用的 `prompt_version`。
- 模型切换记录在 `model_config` 表，含生效日期和回滚点。

---

## 16.10 LLM 调用与校验流程

```mermaid
flowchart TD
    A["Agent 触发 LLM 调用"] --> B["加载 prompt 版本 + 白名单输入"]
    B --> C{"缓存命中?"}
    C -- "是" --> D["返回缓存结果 cached=true"]
    C -- "否" --> E["调用模型 JSON mode"]
    E --> F{"超时/非法JSON?"}
    F -- "是" --> G["重试1次"]
    G --> H{"仍失败?"}
    H -- "是" --> I["fallback 规则模板 fallback_used=true"]
    H -- "否" --> J["校验"]
    F -- "否" --> J
    J --> K{"Schema/字段引用/禁止词/格式/一致性"}
    K -- "全通过" --> L["写入 llm_calls + 证据链"]
    K -- "失败" --> G
    D --> L
    I --> L
```

---

## 16.11 插入位置说明

- 将本章作为实施文档 **第 16 节**，放在第 15 节 Prompt 模板之后。
- 第 2 节技术选型表增加一行：`LLM SDK | openai/deepseek 官方 SDK | 最新稳定 | JSON mode、function calling`。
- 第 5.2 节 Agent 职责矩阵的“权限”列补充：`LLM 仅文本生成，不参与判定`。
- 第 7 节数据契约增加 `LLMCallRecord` Schema（即 16.6 的 JSON）。
- 第 9 节 Phase 2 DoD 增加：`LLM 调用全部经校验，fallback 可触发，llm_calls 记录完整`。
- 第 14 节总验收清单增加：`LLM 不输出交易指令；冲突时以规则为准；白盒记录完整`。

**一句话总结**：LLM 在本系统中是“文本生成器 + 归类器”，不是决策器；所有判定走规则，LLM 输出必须经 Schema、字段引用、禁止词、一致性四道校验，失败降级为规则模板，全过程写入证据链供核验。

---

**文档结束。实施 Agent 按第 0 节执行协议和第 9 节顺序实施；所有验收以第 9 节 DoD 和第 14 节总验收清单为准。**
