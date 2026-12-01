# Kagent — 交易复盘与盘中验证 Agent 系统

非对话式交易工作台的后端实现：盘后复盘输出**可证伪的结构假设卡**与**三档预案**；次日竞价、开盘 30 分钟、盘中**三段验证**；验证结果以“采信/证伪”徽章回写；风控 Agent 有**否决权**；所有阈值变更需**人工确认**。

本仓库是 `docs/plan.md`（实施规格书 v1.0）的落地实现。规格书自包含、可直接交付实施；遇到未定义项按“最小可行实现”处理并记录到 [`DECISIONS.md`](DECISIONS.md)，不自行扩大范围。

> ⚠️ **仅学习用途**。`opentdx` 锁版本 `0.2.4`；本系统**不接券商下单 API**，只输出 `TradeIntent` 供人工确认后执行。

---

## Phase 0 交付（当前）

| 领域 | 交付物 |
|---|---|
| 依赖锁 | `opentdx==0.2.4`（`pyproject.toml`） |
| 数据契约 | 第 7 节 + §16.6 全部 JSON Schema（`kagent/contracts/`，pydantic v2 实现） |
| 记忆层 | 18 表 DDL（`kagent/memory/ddl.sql`）、四层记忆接口 + `InMemoryMemoryStore` |
| 数据层 | `DataAdapter` 骨架 + `health_check()` 健康检查降级 |
| 离线数据 | 3 只个股 + 2 个板块离线 fixture（`data/fixtures/`） |
| CLI | `kagent-record` 控制台命令（录制 fixture） |
| 测试 | 40 例全绿（`python -m pytest tests/ -q`） |

Phase 0 DoD（plan §9）：健康检查成功且失败可降级；Schema 校验缺字段失败；表创建且情景表只追加；fixture 可离线回放。

---

## Phase 6 交付（盘中验证闭环）

| 领域 | 交付物 |
|---|---|
| 盘中监控 | `IntradaySentinel`（双维度风格变换 / 诱多诱空 / 加速退潮，纯规则） |
| 做 T 建议 | `TTradingAgent`（仅持仓股，经 `RiskAgent` R4 / R7 否决制） |
| 收盘日志 | `JournalAgent`（偏差记录 + 假设准确率，不生成阈值建议） |
| 影子运行 | `shadow_run/`（5 日 INTRADAY→T_WINDOW→CLOSE 闭环，§9 DoD 自检） |
| 测试 | `tests/test_phase6.py` 36 例（含影子运行端到端 DoD） |

Phase 6 DoD（plan §9）：风格变换仅双维度触发；做 T 100% 经风控（R4/R7）；5 日无未捕获异常；偏差记录完整率 100%；阈值变更待人工确认。影子运行输出 `deviation_complete_rate: 1.0`、`style_shift_days: ["2026-11-22"]`（仅 Day3 双维度）、`all_t_trade_through_risk: true`。

---

## Phase 5 交付（UI 工作台）

前端在 [`frontend/`](frontend/)，React 18 + TypeScript + Vite 5 + Zustand 4，轻量图表用 lightweight-charts 4。

| 领域 | 交付物 |
|---|---|
| 布局 | 工作站三栏 + 状态条 48px + 时间轴 64px（`styles.css`，`App.tsx` 状态机驱动） |
| 状态机 | S0–S9 全状态（`useStore.ts`），内置 §8.2 折叠规则（盘中折叠左栏、PASS/WARN 展开右栏、BLOCK 开风控面板） |
| 结论卡 | `ConclusionCard` + `AcceptanceBadge`（5 态徽章 + 状态变更脉冲） |
| 证据抽屉 | `EvidenceDrawer` 四 TAB（自动输入 / LLM 推理 / 规则命中 / 验证记录）+ 原始 JSON |
| 讨论流 | `DiscussionFlow`（Agent 过滤、@引用跳转、展开原始输入）+ `SignalFeed` 右栏 |
| 核验面板 | `VerificationPanel`（lightweight-charts + Canvas 标注：关键位水平虚线、验证点竖线，DoD 500ms） |
| 数据源 | `sseClient.ts`（EventSource 直连 `/sse`）+ `demoSse.ts`（无后端演示流） |

运行：`cd frontend && npm install && npm run dev`（http://localhost:5173）。构建：`npm run build`（`tsc -b && vite build`，全绿）。详见 [`frontend/README.md`](frontend/README.md)。

---

## Phase 7 交付（UI v2：判断挂起台 + 真实数据）

> 设计规格：[`docs/ui-v2-spec.md`](docs/ui-v2-spec.md) · 截图：[`docs/ui-shots/`](docs/ui-shots/) · 真实数据探针：[`scripts/probe_mcp_live.py`](scripts/probe_mcp_live.py)

v1 的九态演示 UI 已被 v2 取代：删掉 `demoData` / `demoSse` / `contract.ts` 与演示 Stage，全部数据来自 opentdx 实盘（与 MCP local server 同源）。

| 领域 | 交付物 |
|---|---|
| 数据服务 | `kagent/live/service.py`：全 A 快照（5,580 只）/ 指数 40 日 / 397 板块 / 龙头概念归属 / 个股 K 线·分时·资金·筹码；45s TTL + 磁盘缓存降级 |
| 判断引擎 | `kagent/live/judgements.py`：5 条**挂起判断**（主线方向 / 情绪位置 / 流动性 / 大小盘风格 / **板块轮动**），**方向敏感打分**（有符号归一，暴跌会真扣分）+ 立场由方向推导 + 置信度衡量确定性 + 每卡挂**对立面** `counterpart` |
| 团队讨论 | `kagent/live/discussion.py`：8 条带 `event_id` / `@责任链` / 证据 chip 的消息，含 PlanAgent ↔ RiskAgent 分歧线程 |
| 板块轮动 | `kagent/live/service.py` 的 `_build_rotation`：按 `belong_board` 聚合板块涨跌停家数与**板块级**主力资金（A4：单票资金仍不进触发条件），输出强弱两极 + 轮动判定 |
| 矛盾发现 | `kagent/live/rotation.py`：`RotationAnalyst` 让 LLM 指出规则未覆盖的矛盾，但 `pattern` 只能取枚举、`evidence_refs` 必须命中真实字段路径、数字过白名单（三道防线），**不产出结论** |
| 筹码分布 | `kagent/live/chips.py`：换手衰减 + 三角核，派生口径白盒（`derived=true` + `method`） |
| API | `kagent/live/api.py`：`/api/v2/bootstrap`、`/judgements`、`/stock/{code}`、`/decision`（人工留痕）、`/decisions`、`/pulse`（脉冲状态）、`/stream`（SSE：告警 + 脉冲通知） |
| UI | **行动台**（时段清单 / 标的计划：买点·止损·目标·仓位·盈亏比 / 持仓卖出侧）· 判断挂起台（2×2）· 市场脉冲 · 验证清单 · 团队讨论 · 证据抽屉四 TAB · **关注弹窗** · 核验面板（分时 / 日 K / 筹码分布） |
| 交易计划 | `kagent/live/action.py`：5 个时段「看什么/做什么/不做什么/缺什么」+ 标的计划（次日竞价 0~+3% 买点、1.5×ATR 止损、2R/3R 目标、风险 1% 定仓）+ 持仓止损/减仓 |
| 竞价面板 | `kagent/live/auction.py`（本地模型 ornith 生成 + 人工复核）：板块高开家数 / 龙头竞价序列 / 全市场高开 / 做 T 偏离 + `auction_verdict` 四档结论（含**高开超分板溢价被吃线 → 停止追高**档） |
| 成交回单 | `kagent/live/fills.py`（ornith 生成解析器）+ `deviation.py`：预案外/追高/买在止损下/无持仓卖出/计划未执行 → 汇总与逐笔偏差 |
| 计划演进 | `action.py` 的 `execution` + `t1/t2`：**按建仓状态四分支**（未建仓/当日建仓/T-1 建仓/日期未录，见 T+1 门控）；已执行→止损上移/MA5 减半；未执行→两日作废 |
| 逐笔层 | `kagent/live/fast.py`：交易时段 1s（6 指数 + 龙头 + 持仓 + 竞价 9:15 序列），午休/盘后 5s；独立连接 + 只读快照，不阻塞慢层 |
| 阶段分析 | `kagent/live/analyst.py`：竞价 45s / 开盘 90s / 盘中·尾盘 180s / 收盘 600s / 盘后 3600s，按职责分 Agent；LLM 不可用走模板 |
| 数据脉冲 | `kagent/live/pulse.py`：竞价 20s / 开盘 30s / 盘中 30s / 午休 180s 自动刷新快照；SSE `pulse` 驱动前端刷新 `market/judgements/action/auction`，附 15s 兜底与 `visibilitychange` 补帧 |
| 实时告警 | `kagent/live/monitor.py`：持仓破止损/破 MA20、做 T 偏离、宽度崩塌、指数回撤 + **计划侧卖出信号**（高开超溢价被吃线/跌破计划止损 → `PLAN_CHASE_OFF`/`PLAN_STOP`）→ `AlertHub` 去重 → SSE → 前端弹窗/铃铛 |
| 逐笔层 | `kagent/live/fast.py`：交易时段 1s（6 指数 + 龙头 + 持仓 + 竞价 9:15 序列），午休/盘后 5s；独立连接 + 只读快照，不阻塞慢层 |
| 阶段分析 | `kagent/live/analyst.py`：竞价 45s / 开盘 90s / 盘中·尾盘 180s / 收盘 600s / 盘后 3600s，按职责分 Agent；LLM 不可用走模板 |
| 数据脉冲 | `kagent/live/pulse.py`（D7-15）：后台分时段自动刷新（竞价 20s / 开盘 30s / 盘中 45s / 盘后 600s），脉冲只跑纯规则**不调 LLM**；SSE `type=pulse` 通知前端节流跟刷；LLM 叙述每交易日一次 + 失败指数退避 + 限流器（最小间隔 60s、日预算 40 次） |
| 分板阈值 | `kagent/data/limit_rules.py`（D7-16）：溢价被吃线（主板 5% / 创业·科创 8% / 北交 12% / ST 2.5%）、成本止损地板、止损封顶、做 T 偏离、浮盈上移线全部分板，不再一刀切 |
| T+1 门控 | `kagent/live/t1.py`（D7-17）：卖出信号先判建仓状态——未建仓→**停止建仓**；当日建仓→**被骗**（T+1 今日卖不掉，规划次日出场）；T-1 建仓→可卖/**做 T**；持仓支持 `bought_at` 建仓日期 |
| 持仓 | `kagent/live/holdings_store.py` + `/api/v2/holdings`：本地手工录入（含建仓日期），只算卖出侧，不同步券商 |
| 测试 | `tests/test_live_v2.py` 18 例 + `test_t1_pulse.py` 等（判断卡/证据白盒/置信度历史/讨论/验证清单/筹码/结构判定/T+1 门控/脉冲限流/API 红线） |

实测（2026-11-27 收盘，opentdx 0.2.4）：涨停 534 家、上涨占比 96.5%、中位 +6.91%、两市成交 20,173 亿（1.36x 五日均）、科创50 +15.07%、创业板 +11.61%；判断 J1「主线抱团 芯片/数据中心/5G概念」置信度 0.87（11-26 为 0.30，因缩量）。

---

## LLM 接入：换模型只改环境变量

判断卡的「叙述文本」（title/claim/when/why/how）由可插拔 provider 生成，**结构、置信度、规则命中、证伪条件不经过 LLM**。

```bash
# DeepSeek / OpenAI / 通义 / Kimi / vLLM / Ollama 都走同一个 OpenAI 兼容适配器
export LLM_PROVIDER=openai
export LLM_BASE_URL=https://api.deepseek.com/v1
export LLM_API_KEY=sk-xxxx
export LLM_MODEL=deepseek-chat
python run_backend.py 8000
```

| LLM_PROVIDER | 协议 | 关键变量 |
|---|---|---|
| `openai` | `POST {base}/chat/completions` | `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` |
| `gateway` | pi-ai streamProxy（SSE） | `LLM_GATEWAY_URL` / `LLM_GATEWAY_AUTH_TOKEN` |
| `offline`（默认） | 不调用模型，纯规则模板 | — |
| `auto` | 有 key → openai，否则有网关 → gateway | 同上 |

也可以在 **UI 里直接换**：状态条点「叙述 … ⚙」（或 `Ctrl+,`）→ 选服务商 / 填 base_url+key → **测试连接** → **保存并应用**（热切换，不重启后端）。
保存的配置落在 `data/settings/llm.json`（已 gitignore），优先级：UI 运行时配置 > 环境变量 > 默认。

验证生效：状态条出现蓝色 `叙述 <model>`、判断卡出现 `LLM` 徽章、`GET /api/v2/narrative` 返回 provider 与失败原因。
没有真实 key 也能自测：`python scripts/mock_llm_server.py 8899` 起一个假 OpenAI 服务。

完整说明（含各家 base_url、校验规则、降级表现、常见报错）：[`docs/llm-switch.md`](docs/llm-switch.md)。

---

## 仓库结构

```
kagent/
├── cli.py                 # kagent-record 入口（封装 data/fixtures/_record.py）
├── config.py              # Settings：环境变量覆盖，固化 §0 硬边界
├── contracts/             # 数据契约（pydantic v2，对应 plan §7 + §16.6）
│   ├── base.py            #   UnifiedEnvelope / 徽章 / 结构类型
│   ├── market.py          #   MarketSnapshot / SectorMember / KlinePoint …
│   ├── review.py          #   ReviewCard / StructureHypothesis
│   ├── plan.py            #   ScenarioPlan（三档预案）
│   ├── verification.py    #   VerificationVerdict（三段验证）
│   ├── risk.py            #   RiskVerdict（否决权）/ TradeIntent
│   ├── signal.py          #   SignalEvent（盘中信号）
│   ├── journal.py         #   JournalEntry / DeviationRecord
│   ├── divergence.py      #   DivergenceFlag（阈值偏差告解）
│   └── llm.py             #   LLMCallRecord / LLMValidation（§16.6 白盒）
├── data/
│   ├── adapter.py         #   DataAdapter：live opentdx + fixture 降级 + 归一化
│   ├── health.py          #   health_check()：一次 server_info() 探活
│   └── enums.py           #   opentdx 枚举封装
├── live/                  #   UI v2 真实数据 + 判断引擎
│   ├── service.py         #     opentdx 快照/板块/个股/筹码源（TTL + 磁盘降级）
│   ├── judgements.py      #     挂起判断卡（置信度可复算 + WHEN/WHY/HOW）
│   ├── discussion.py      #     团队讨论流（event_id / @责任链 / 证据 chip）
│   ├── chips.py           #     筹码分布（换手衰减 + 三角核，derived）
│   └── api.py             #     /api/v2/*（bootstrap / judgements / stock / decision）
├── llm/
│   ├── client.py          #   LLMClient：缓存 + 六道校验 + fallback + 白盒记录
│   ├── gateway.py         #   pi-ai HTTP 网关客户端（不可用即回退离线）
│   └── validation.py      #   §16.5 六道校验 + 禁止词检测
└── memory/
    ├── store.py           #   四层记忆接口 + InMemoryMemoryStore
    ├── postgres_store.py  #   PostgresMemoryStore（Phase 1）
    ├── redis_store.py     #   RedisMemoryStore（Phase 1）
    └── ddl.sql            #   18 表 DDL（情景表只追加）

data/fixtures/
├── _record.py             #   opentdx 录制器（持久连接 + 退避重试）
├── synth.py               #   合成数据生成器（live 限流降级）
├── stocks/                #   SH600519 / SZ000001 / SZ300750
└── sectors/               #   881319（半导体）/ 880912（机器人）

tests/                     #   pytest 套件
frontend/                  #   React 18 + Vite 5 UI 工作台（Phase 5），见 frontend/README.md
docs/
├── plan.md                #   实施规格书 v1.0（自包含）
├── generate_contract_schemas.py
└── contracts/             #   导出 JSON Schema 参考
```

---

## 快速开始

### 环境

- Python 3.11+（开发环境 3.12）
- 依赖：`opentdx==0.2.4`、`langgraph`、`psycopg2-binary`、`redis-py`、`fastapi`、`pydantic>=2`

### 安装

```bash
pip install -e .            # 安装 kagent 包与依赖
pip install -e ".[dev]"     # + pytest / pytest-asyncio
```

### 运行测试

```bash
python -m pytest tests/ -q
# 795 passed（含 tests/test_live_v2.py 33 例 + tests/test_rotation.py 17 例）
```

测试**完全离线**：数据层走 fixture 回放，LLM 走离线 fallback provider，不依赖实时服务器。

### 录制离线 fixture

```bash
kagent-record                 # 录制全部默认标的/板块
kagent-record SH600519        # 只录单只个股
kagent-record --recorded-on 2026-11-25
```

录制器以持久连接运行 opentdx，调用间退避重试（服务器窗口限流），每字段独立容错；失败降级为 `synth.py` 合成数据（确定性种子随机，可复现）。

### 数据归一化示例

```python
from kagent.data.adapter import DataAdapter

with DataAdapter(fixture_dir="data/fixtures") as da:
    kl = da.get_kline("SH600519")          # -> list[KlinePoint]（60 根，QFQ）
    cf = da.get_capital_flow("SH600519")   # -> CapitalFlow（main_net 等非 None）
    snap = da.build_snapshot()             # -> MarketSnapshot（涨跌/涨停家数）
```

---

## 架构要点

### 数据层：live 优先 + fixture 降级

`DataAdapter` 默认走 live opentdx；`health_check()` 探活失败时自动降级到离线 fixture。探活只做一次 `server_info()`（避免触发窗口限流）。

### 记忆层：四层 + 只追加

- **情景记忆**（episodic）：`review_cards` 等，DDL 只追加，`InMemoryMemoryStore` 代码层只追加。
- **工作记忆**（working）：Redis，当日状态 + 事件流，TTL 到次日 8:30。
- **语义记忆**（semantic）：阈值/龙头档案，版本化（`(key, version)` 复合主键）。
- **程序记忆**（procedural）：Prompt / 规则版本表。

### LLM 层：白盒化 + 六道校验

`LLMClient` 封装：缓存（`prompt_hash + model + temperature`，1h）→ 构造请求 → 调用模型（网关或离线 fallback）→ 六道校验（schema / field_refs / forbidden_words / format / consistency / length）→ 校验失败重试一次 → 再失败走 fallback → 记录 `LLMCallRecord`（§16.6）。

LLM 仅文本生成 + 归类，**不决定**结构类型、阈值比较、风控拦截（plan §0 硬边界）。

---

## Phase 0 已修复的 Bug

详见 [`DECISIONS.md`](DECISIONS.md)（D0-05 ~ D0-10）。本轮关键项：

| 编号 | 问题 | 修复 |
|---|---|---|
| D0-05 | `capital_flow` `main_net` 被 pydantic 静默丢弃为 `None` | 显式映射 `*_net_amount → *_net` |
| D0-06 | 记忆 store ID 靠 `datetime.now()` 微秒段生成，紧循环碰撞丢数据 | 追加 `uuid4` 后缀 |
| D0-07 | `get_cached` 直接改缓存原记录 `cached=True`，污染首次返回 | 返回 `model_copy()` 副本 |
| D0-08 | SH600519 fixture 竞价明细为空 | `synth.gen_auction` 回填 11 条 |
| D0-10 | `json.dumps` 默认转义中文，禁止词检测漏报 | 统一 `ensure_ascii=False` |

---

## 硬边界（plan §0 协议）

1. 不接券商下单 API，只输出 `TradeIntent`。
2. 资金流只做交叉验证，不进入任何 `SignalEvent` 触发条件。
3. `opentdx` 锁版本 `0.2.4`，仅学习用途。
4. LLM 只做文本归类与推理链摘要，不决定结构类型、阈值比较、风控拦截。
5. 情景记忆只追加；徽章只能由验证 Agent 写入；阈值变更必须人工确认。

---

## 后续 Phase

| Phase | 目标 | 状态 |
|---|---|---|
| 0 | 工程基建与数据契约 | ✅ |
| 1 | 数据层与记忆层（涨停池、四层记忆、状态机骨架） | ✅ |
| 2 | 复盘与预案 Agent | ✅ |
| 3 | 竞价、开盘验证与风控（R1–R9） | ✅ |
| 4 | 盘中验证 Agent（Sentinel） | ✅ |
| 5 | UI 工作台（React） | ✅ 已被 v2 取代 |
| 6 | 做 T / 日志 / 影子运行 | ✅ |
| 7 | **UI v2：判断挂起台 + 真实数据** | ✅ 340 例全绿，构建全绿 |

完整规格见 [`docs/plan.md`](docs/plan.md)。
