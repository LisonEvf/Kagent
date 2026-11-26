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
# 136 passed（含 tests/test_phase6.py 36 例）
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
| 0（当前） | 工程基建与数据契约 | ✅ 41 例全绿 |
| 1 | 数据层与记忆层（涨停池、四层记忆读写、LangGraph 状态机骨架） | 待办 |
| 2 | 复盘与预案 Agent | 待办 |
| 3 | 竞价、开盘验证与风控 | 待办 |
| 4 | 盘中验证 Agent | 待办 |
| 5 | UI 工作台（React） | ✅ 构建/类型检查全绿，dev server 正常运行 |
| 6 | 影子运行与总验收 | 待办 |

完整规格见 [`docs/plan.md`](docs/plan.md)。
