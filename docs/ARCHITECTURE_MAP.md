# Kagent 架构地图（2026-12-25 版；数据层已按 2026-12-26 重构调整）

> **数据层最新口径见 [`DATA_LAYER.md`](DATA_LAYER.md)。** 下文的 `kagent/data/tdxview/`、
> `tdxview_bridge.py` 与“实时同进程会话池”已被 `opentdxd` C++ Socket 守护进程 +
> `kagent/data/catalog.py` 取代；其余目录/业务模块/传输链路仍适用。
> **2026-12-26 更新：Python `opentdx` / `opentdx_protocol` 目录已删除，Gateway 改为
> `SemanticClient` 向 opentdxd 发方法级 JSON-RPC；下文的 `opentdx/` 节点仅作历史参考。**

> 口径：本文按清理与数据源迁移后的实际目录写；箭头是主要调用方向。当前数据源方案是
> **仓库内 vendor 的 TDX 客户端 + 迁入的 tdxview DataService/canonical Parquet**，运行时不依赖
> tdxview 目录或外部 `opentdx` 安装。细节见 [MARKET_DATA_PATH.md](MARKET_DATA_PATH.md) 与
> [DATA_FLOW.md](DATA_FLOW.md)。
>
> 渲染图（Mermaid 导出）：[系统全景](architecture/overview.png) ·
> [数据源专线](architecture/data-source.png)。

## 1. 系统全景

```mermaid
flowchart TB
  subgraph CLIENT["客户端 · frontend（Electron 45 / React 19 / Vite 7）"]
    EL["electron/main.cjs · preload.cjs<br/>窗口 · 安全边界 · 子进程生命周期"]
    UI["src/main.tsx · board/ · components/<br/>看板 · 判断/复盘 · 图表 · 观察与账户"]
    STATE["store/useStore.ts · store/judgements.ts<br/>api.ts · types.ts · types.gen.ts"]
    TRANS["transport/bridge.ts · http.ts<br/>统一路由语义 request / invoke / stream"]
    EL --> UI --> STATE --> TRANS
  end

  subgraph PROCESS["启动与进程边界"]
    PS["start.ps1 / stop.ps1"]
    RB["run_backend.py<br/>仅浏览器调试：uvicorn :8000 + Vite :5173"]
    DESK["kagent/desktop.py<br/>Python sidecar（stdio，无端口）"]
    BRIDGE["kagent/bridge_host.py<br/>BridgeHost · JSON-RPC 2.0"]
    API["kagent/api/app.py（create_app）<br/>FastAPI /api/v2/* · SSE"]
    APPS["kagent/application/<br/>services.py · registry.py · errors.py"]
  end

  TRANS -->|"Electron preload IPC → stdin/stdout JSON-RPC"| DESK --> BRIDGE
  TRANS -->|"HTTP /api/v2（浏览器回退）"| API
  PS --> DESK
  PS --> RB --> API
  BRIDGE -->|"高频 operation"| APPS
  BRIDGE -->|"route.call：进程内 ASGI（不走 socket）"| API
  DESK --> API
  API -->|"lifespan：预热 + 调度器 + 作业"| RUNTIME

  subgraph RUNTIME["业务运行时"]
    RUN["runtime/<br/>clock · scheduler · driver · job_handlers<br/>single_writer · event_bus · trigger_owners"]
    PULSE["live/pulse.py<br/>分时段数据脉冲"]
    MKT["live/service.py · fast.py<br/>LiveMarketService · FastTicker"]
    JUDGE["live/judgements.py + judgements_parts/<br/>判断卡 → action · verify · review"]
    WATCH["live/<br/>slot_conclusion · watch_archive · focus_watch<br/>follow_watch · candidate_radar · minute_review"]
    STRAT["strategy/<br/>regime · plan_source · playbook · selection<br/>portfolio · paper_engine · backtest · gating"]
    SCAN["scanner_core/ · ivchannel/<br/>规则 · 区间扫描 · 快照 · 回补"]
    AGENT["agents/ · prompts/ · llm/<br/>阶段节点 · 风控/复盘子 Agent · LLM 接入"]
    SUPPORT["rules/ · analysis/ · metrics/<br/>规则引擎 · 题材/情绪分析 · 证据与校准"]
  end

  RUN --> PULSE --> MKT
  PULSE --> JUDGE --> STRAT
  PULSE --> WATCH
  STRAT --> SCAN
  JUDGE --> AGENT
  SUPPORT --- JUDGE
  MKT --> DATA
  SCAN --> DATA
  STRAT --> DATA
  JUDGE --> STORE[(data/memory/ · data/settings/)]
  WATCH --> STORE
  WATCH --> CAL[(data/calibration.json)]

  subgraph DATA["数据层 · kagent/data（叶子包）"]
    DAPI["api.py · _paths.py · calendar.py · limit_rules.py · normalize.py"]
    GW["gateway.py<br/>唯一 TdxClient 入口 · TdxSessionPool"]
    VEND["仓库根 opentdx/ + opentdx_protocol/<br/>vendor TDX 客户端 0.2.4"]
    TVB["tdxview_bridge.py · intraday_store.py<br/>tdxview_history.py"]
    DS["tdxview/data_service.py<br/>DuckDB DataService"]
    ING["canonical_ingest.py · runtime_ingest.py<br/>+ scripts/ingest_canonical.py"]
    LIVEADP["service.py · fast.py · ivchannel/intraday.py<br/>adapter.py · health.py"]
    HIST2["data/history/kline · names.json<br/>运行必需的日线缓存/名称表"]
  end

  GW --> VEND --> TDX["通达信行情主站<br/>TCP 二进制协议"]
  TVB --> DS --> DUCK["DuckDB 内存视图"] --> WARE[(data/warehouse/2026_12_parquet<br/>md · ref · fund · ops)]
  ING --> WARE
  ING --> GW
  LIVEADP --> GW
  LIVEADP --> TVB
  HIST2 --> MKT

  subgraph AUX["外围"]
    CLOUD["kagent/cloud/<br/>公共行情 · LLM 代理 · 计费 · 管理台"]
    DOCS["docs/ · 说明与契约"]
    SCRIPTS["scripts/ · 入口/离线/门禁/打包"]
    TESTS["tests/ · pytest"]
    PACK["kagent.spec · scripts/build_win.ps1 · dist/"]
  end

  CLOUD -.->|"cloud 版才启用"| API
  SCRIPTS --> ING
  PACK --> VEND
  PACK --> WARE
```

## 2. 数据源专线

```mermaid
flowchart LR
  subgraph RT["实时 · 只在内存/缓存"]
    C1["live/service.py · live/fast.py<br/>ivchannel/intraday.py · data/adapter.py"]
    GW["data/gateway.py<br/>TdxSessionPool（独立会话，按调用租借）"]
    OD["opentdx/ · opentdx_protocol/<br/>仓库内 vendor（唯一 Python TDX 客户端）"]
    UP["通达信 TCP 主站"]
  end

  subgraph HIST["历史 · 只读权威库"]
    C2["live/api_iv_chart.py · ivchannel/*<br/>scanner_core/iv_backend.py · strategy/history_dataset.py"]
    IS["data/intraday_store.py"]
    TB["data/tdxview_bridge.py"]
    DSA["data/tdxview/data_service.py"]
    DD["DuckDB 内存视图"]
    WH[("data/warehouse/2026_12_parquet")]
  end

  ING["data/canonical_ingest.py · data/runtime_ingest.py<br/>scripts/ingest_canonical.py"]
  CACHE[("data/history/kline/*.jsonl<br/>data/history/names.json")]

  C1 --> GW --> OD --> UP
  C2 --> IS --> TB --> DSA --> DD --> WH
  ING -->|"日线/分钟追加 + ref.trading_day"| WH
  ING -->|"gateway.stock_kline / stock_tick_chart"| GW
  CACHE -->|"stock_kline_page · volume_structure 兜底"| C2
```

- `kagent.data` 是叶子包：不得反向 import `kagent.live` / `api` / `runtime` 等上层；上层通过
  `kagent.data.api` 使用数据能力（AST 约束见 `tests/test_data_layer_isolation.py`）。
- 实时只有一个协议、一个客户端入口：`kagent/data/gateway.py`；所有会话池都用仓库内的
  `opentdx`，不经过 tdxview 的 `live_service.py` 或旧 `opentdx` 快照。
- 历史权威库是 `data/warehouse/2026_12_parquet/`（`md/bar`、`md/intraday_minute`、
  `md/quote_snapshot`、`md/quote_metric`、`ref/*`、`fund/`、`ops/`）；`data/history/kline`
  与 `names.json` 是运行必需的日线缓存/名称表（不是回测专用）。

## 3. 目录 → 模块对应

### 3.1 顶层

| 路径 | 职责 / 对应模块 |
|---|---|
| root | `start.ps1` `stop.ps1` 启动/停止；`run_backend.py` 浏览器调试后端；`pyproject.toml` 依赖与包配置；`kagent.spec` PyInstaller 规格 |
| root docs | `README.md` `PRODUCT.md` `DESIGN.md` `DECISIONS.md`；`docs/` 见 3.4 |
| `frontend/` | Electron 壳 + React renderer + Vite 构建 + 前端测试（见 3.3） |
| `kagent/` | Python 后端主包（见 3.2） |
| `opentdx/` `opentdx_protocol/` | vendor 的 TDX Python 客户端与纯协议层；`opentdx/VENDORED.md` 记录来源/许可 |
| `data/` | 本地行情数据、记忆、设置、fixture（见 3.4） |
| `schema/` | tdxview canonical 表结构：`warehouse_tables.csv` `warehouse_fields.csv` `warehouse_views.sql` |
| `scripts/` | 启动/回补/回测/校准/文档生成/测试门禁/Windows 打包 |
| `tests/` | 174 个 `test_*.py` + `fixtures/` + `probes/`；pytest 分层与隔离见 `docs/TESTING.md` |
| `shadow_run/` | 影子回放：`runner.py` `live_runner.py` `labeler.py` `scenarios.py` |
| `tools/` | 区间样本导出/扫描/补数与影子模拟（`export_iv_sample.py` `scan_iv.py` `backfill_iv.py` `simulate_shadow.py`） |
| `assets/` | 图标 `kagent.ico` `kagent.png` 与 Windows 版本资源 `kagent_version_info.txt` |
| `dist/Kagent-local/` | 当前运行中的本地桌面打包产物；Electron 资源 + PyInstaller 后端 + 数据库 |
| `logs/` `var/` | 运行时日志与可再生产物（当前为空；gitignore） |
| `.dsh/` | 本地 Agent 工具状态（不属于产品运行） |

### 3.2 后端 `kagent/`

| 目录 | 职责 | 主要模块 |
|---|---|---|
| `kagent/` 根 | 进程入口、配置、路径、版本、任务 | `config.py` `paths.py` `edition.py` `desktop.py` `bridge_host.py` `jobs.py` `client_cloud.py` `machine_code.py` `market_telemetry.py` |
| `api/` | FastAPI 装配、SSE、事件总线 | `app.py`（`create_app`）、`sse.py`、`event_bus.py` |
| `application/` | 传输无关的服务层（HTTP 与 bridge 共用） | `services.py`（AppServices）、`registry.py`（operation 注册/校验）、`errors.py` |
| `runtime/` | 交易时钟、调度、交易日闭环、作业与单写者 | `clock.py` `scheduler.py` `driver.py` `job_handlers.py` `event_bus.py` `single_writer.py` `trigger_owners.py` `faults.py` `ids.py` |
| `live/` | 行情服务、脉冲、判断/计划/验证/复盘、观察板、个股分析、全部 `/api/v2/*` live 路由 | `service.py` `fast.py` `pulse.py` `judgements.py` + `judgements_parts/`、`action.py` `verify.py` `review.py`、`slot_conclusion.py` `watch_archive.py` `focus_watch.py` `follow_watch.py` `candidate_radar.py`、`api*.py`、`theme_lines*.py`、`stock_*.py`、`decision_store`/`fills_store`/`holdings_store` 等 |
| `strategy/` | 市场状态、剧本、选股、仓位、纸面账户、回测与校准 | `regime.py` `plan_source.py` `playbook.py` `selection.py` `portfolio.py` `paper_engine.py` `paper_store.py` `backtest.py` `gating.py` `history_dataset.py` `history_data.py` `history_stats.py` `ledger.py` `lessons.py` `kelly.py` `attribution.py` |
| `scanner_core/` | 规则扫描、强弱基线、区间扫描核心与配置 | `rules.py` `bars.py` `baseline.py` `iv_backend.py`；`config/scanner.yaml` `config/thresholds.yaml` |
| `ivchannel/` | 区间扫描作业、快照、覆盖、回补、落库 | `scan.py` `snapshot.py` `coverage.py` `intraday.py` `datasource.py` `backfill.py` `store.py` `clock.py` `infer.py` |
| `data/` | 数据访问门面与唯一数据层 | `api.py` `gateway.py` `canonical_ingest.py` `runtime_ingest.py` `intraday_store.py` `tdxview_bridge.py` `tdxview_history.py` `adapter.py` `health.py` `_paths.py` `calendar.py` `limit_rules.py` `normalize.py` `enums.py` `limit_up_pool.py`；`data/tdxview/` = `data_service.py` `warehouse_schema.py` `qlib_alpha158.py`；`data/jobs/` |
| `contracts/` | Pydantic 数据契约（与 `docs/contracts/` 的生成快照对应） | `base.py` `action.py` `plan.py` `review.py` `verification.py` `market.py` `action.py` 等 20 个 |
| `agents/` | 盘前/竞价/开盘 30 分/盘中/复盘/风控/计划/交易时段节点与编排 | `orchestrator.py` `premarket.py` `auction.py` `open30.py` `intraday_tick.py` `review.py` `review_gate.py` `risk.py` `plan.py` `journal.py` `state.py` `registry.py` `advisors.py` `conflict.py` `badge.py` `event_dedup.py` |
| `rules/` | 规则引擎、质量门禁、阈值 | `engine.py` `quality_gate.py` `thresholds.py` |
| `analysis/` | 专题分析器 | `oversold_rebound.py` `sector_rotation.py` `sentiment_cycle.py` |
| `metrics/` | 行动摘要、校准、置信度转译、证据渲染 | `action_builder.py` `calibration.py` `confidence_translate.py` `evidence_render.py` |
| `memory/` | 记忆读写与历史：判断/复盘/模式 | `store.py` `history.py` |
| `llm/` | OpenAI 兼容客户端、网关、模型清单、配置与校验 | `client.py` `gateway.py` `providers.py` `settings_store.py` `validation.py` |
| `prompts/` | Prompt 注册表与个股分析模板 | `registry.py` `stock_analysis.py` |
| `cloud/` | cloud 版网关：公共行情、LLM 代理、机器计费、管理台、opentdx 代理 | `api.py` `gateway.py` `auth.py` `metering.py` `llm_proxy.py` `llm_sources.py` `market_api.py` `opentdx_proxy.py` `admin.py` `cliproxy.py` `cliproxy_admin.py` `store.py` `middleware.py` `metrics.py` `static/` |

### 3.3 前端 `frontend/`

| 路径 | 职责 / 模块 |
|---|---|
| `electron/` | `main.cjs`（窗口、CSP、单实例、spawn 后端）、`preload.cjs`（`window.kagentDesktop` 白名单）、`loading.html` |
| `src/` 根 | `main.tsx` 启动/加载；`BoardApp.tsx` 在 `board/`；`api.ts` 路由调用；`cloud.ts` `desktop.ts` `format.ts` `theme.ts` `types.ts` `types.gen.ts` |
| `src/board/` | 主看板与图表：`BoardApp` `StageArea` `PhaseWorkspace` `PhaseReport` `ReviewReport` `JudgementLedger` `JudgeRail` `EvidenceLayer` `SlotConclusion` `CandleChart` `IntradayChart` `CompareChart` `FocusChartDeck` `TopBar` `TimelineBar` `StanceBar` 等 |
| `src/components/` | 功能面板/弹窗/控件：`ActionDesk` `JudgementCard` `DiscussionFlow` `EvidenceDrawer` `PaperAccount` `CloudAccount` `LlmSettings` `IvChartPage` `IvScanPage` `FollowWatchPanel` `WatchArchivePanel` `VolumeStructurePanel` `StatusBar` 等 |
| `src/store/` | Zustand 状态；`useStore.ts`、`judgements.ts`（判断合并/规则） |
| `src/transport/` | 统一传输抽象：`bridge.ts`（JSON-RPC over preload）、`http.ts`、`index.ts`、`types.ts` |
| `scripts/` | Electron 安装/启动：`ensure-electron.cjs` `launch-electron.cjs`；截图、UI/响应式审计与冒烟：`shots.mjs` `ui-hierarchy.mjs` `ui-review.mjs` `frontend-smoke-*.mjs` |
| `tests/` | node:test 单测：`cloud` `desktop` `focus-segment` `format` `judgement-merge` `quick-fill` `transport` |

### 3.4 数据、文档与工具

| 路径 | 内容 |
|---|---|
| `data/warehouse/2026_12_parquet/` | canonical 权威历史库：`md/`（bar、intraday_minute、quote_snapshot、quote_metric）、`ref/`、`fund/`、`ops/`、`_schema/`、`_staging/` |
| `data/history/` | `kline/*.jsonl`（5584 只）与 `names.json`；日 K 页、量能结构兜底、公司全称搜索必需 |
| `data/memory/` | 每日状态：`analysis_trace.jsonl` `judgement_history.jsonl` `signal_ledger.jsonl` `paper_account.json` `watch_archive/` `slot_conclusion/` `daily/` 等 |
| `data/settings/` | 用户设置：`llm.json` `holdings.json` `fills.json` `watchlist.json` 与审计 JSONL |
| `data/fixtures/` `data/iv_sample/` | 离线 fixture 与区间扫描样本（测试/降级用） |
| `data/calibration*.json` | 置信度校准样本（`calibration.json` 是入库数据资产） |
| `docs/` | 核心：`INDEX.md` `MARKET_DATA_PATH.md` `DATA_FLOW.md` `DESKTOP.md` `TRANSPORT_BRIDGE.md` `EDITIONS.md` `CLOUD.md` `TESTING.md` `STRENGTH_ROLE_ONTOLOGY.md` `ARCHITECTURE_MAP.md`；记录：`DECISIONS.md` `CAUSAL_LINKS.md` `STRATEGY_LIBRARY.md` `HOLDOUT.md`；生成契约 `contracts/`；历史存档 `spec/`；截图 `ui-shots/` |
| root `scripts/` | 入口/工具：`ingest_canonical.py` `build_history_dataset.py` `run_backtest.py` `run_holdout.py` `verify_e2e.py` `test_gate.py` `build_win.ps1` `verify.ps1`；生成器：`gen_types.py` `causal_links.py` `strategy_library.py` `plan_refs.py` `docs_metrics.py`；`_check_mermaid.py` / `check_mermaid.mjs` / `render_mermaid.mjs` |
| `docs/generate_contract_schemas.py` | 从 `kagent/contracts` 生成 `docs/contracts/` 与 `frontend/src/types.gen.ts` 的上游 |

## 4. 当前完整目录树（目录级）

```text
Kagent/
├─ start.ps1  stop.ps1  run_backend.py
├─ pyproject.toml  kagent.spec  README.md  PRODUCT.md  DESIGN.md  DECISIONS.md
├─ frontend/
│  ├─ electron/                  main.cjs · preload.cjs · loading.html
│  ├─ src/
│  │  ├─ board/                  看板/图表/判断/复盘（50）
│  │  ├─ components/             功能面板/弹窗/控件（43）
│  │  ├─ store/                  useStore.ts · judgements.ts
│  │  ├─ transport/              bridge.ts · http.ts · index.ts · types.ts
│  │  └─ *.ts *.tsx *.css        入口与主题/类型/API
│  ├─ scripts/                   截图/UI 审计/冒烟/Electron 启动
│  ├─ tests/                     7 个 node:test
│  ├─ package.json · vite.config.ts · tsconfig.json
│  └─ node_modules/              运行依赖（已安装）
├─ kagent/
│  ├─ __init__.py config.py paths.py edition.py desktop.py bridge_host.py
│  ├─ jobs.py client_cloud.py machine_code.py market_telemetry.py
│  ├─ api/                       app.py · sse.py · event_bus.py
│  ├─ application/               services.py · registry.py · errors.py
│  ├─ runtime/                   clock · scheduler · driver · job_handlers · ...
│  ├─ live/                      行情/脉冲/判断/行动/复盘/观察/个股/API 路由（89）
│  │  └─ judgements_parts/
│  ├─ strategy/                  状态/剧本/选股/纸面/回测/校准（24）
│  ├─ scanner_core/              rules.py · bars.py · baseline.py · iv_backend.py · config/
│  ├─ ivchannel/                 scan.py · snapshot.py · coverage.py · backfill.py · ...
│  ├─ data/                      gateway.py · canonical_ingest.py · intraday_store.py · ...
│  │  ├─ tdxview/                data_service.py · qlib_alpha158.py
│  │  └─ jobs/
│  ├─ contracts/                 Pydantic 契约（20）
│  ├─ agents/                    阶段节点与编排（20）
│  ├─ rules/ · analysis/ · metrics/ · memory/ · llm/ · prompts/
│  └─ cloud/                     公共行情/LLM 代理/计费/管理台（16 + static）
├─ opentdx/                      vendor TDX 客户端（TdxClient + MAC 协议）
├─ opentdx_protocol/             vendor 纯协议层（parser/enums/compliance）
├─ data/
│  ├─ warehouse/2026_12_parquet/ md/ · ref/ · fund/ · ops/ · _schema/ · _staging/
│  ├─ history/                   kline/ · names.json
│  ├─ memory/                    daily/ · watch_archive/ · slot_conclusion/ · *.jsonl
│  ├─ settings/                  llm.json · holdings.json · fills.json · watchlist.json · pool/
│  ├─ fixtures/  iv_sample/
│  └─ calibration.json  calibration.pre_d1525.json
├─ schema/                       warehouse_tables.csv · warehouse_fields.csv · warehouse_views.sql
├─ docs/                         core docs + contracts/ + spec/ + ui-shots/
├─ scripts/                      入口/回补/回测/门禁/打包/生成器
├─ tests/                        pytest（test_*.py 174 + fixtures/ + probes/）
├─ shadow_run/                   runner · live_runner · labeler · scenarios
├─ tools/                        scan_iv · export_iv_sample · backfill_iv · simulate_shadow
├─ assets/                       kagent.ico · kagent.png · kagent_version_info.txt
├─ dist/Kagent-local/            运行中的本地桌面打包产物
├─ logs/                         运行时日志（当前空）
├─ var/                          运行时产物（当前空）
└─ .dsh/                         本地 Agent 工具状态（非产品）
```

## 5. 关键运行链

1. **桌面启动**：`start.ps1` → `npm run dev:desktop` → Vite + `frontend/electron/main.cjs` → spawn
   `python -m kagent.desktop --edition local|cloud` → `BridgeHost` 启动 FastAPI app（ASGI，无端口）
   → preload `window.kagentDesktop.rpc` → `frontend/src/transport/bridge.ts`。
2. **浏览器调试**：`run_backend.py 8000` + `npm run dev` → `HttpTransport` → `kagent/api/app.py`。
3. **数据脉冲**：`runtime/scheduler.py` / `live/pulse.py` → `live/service.py`（全 A 快照）
   → `live/judgements.py`（判断卡）→ `live/action.py`（计划/仓位）→ `live/verify.py` / `review.py`（验证/复盘）
   → `data/memory/` + SSE。
4. **历史读取**：`live/api_iv_chart.py` / `ivchannel/*` / `scanner_core/*` → `data/intraday_store.py`
   → `data/tdxview_bridge.py` → `data/tdxview/data_service.py` → DuckDB → `data/warehouse/2026_12_parquet`。
5. **每日落库**：`runtime_ingest.py`（启动空库 / 15:30 后 / 启动 catch-up）或
   `scripts/ingest_canonical.py` → `data/canonical_ingest.py` → `gateway.py` → `opentdx` →
   上游 TDX；写入 canonical 分区并更新 `ref/trading_day` / `ops/ingest_run`。空库先由
   `warehouse_schema` 建零行视图与 `ref/trading_day`。
6. **区间扫描**：`ivchannel/scan.py` → `ivchannel/snapshot.py` + `scanner_core/iv_backend.py`
   → `data/intraday_store.py`（历史）/ `gateway.py`（实时）→ `var/iv/`。
7. **打包**：`scripts/build_win.ps1 -Edition local|cloud` → `frontend npm run build:electron`
   + `python -m PyInstaller kagent.spec` → `dist/Kagent-<edition>/`（Electron app.asar +
   `resources/backend/_internal`：kagent、opentdx、opentdx_protocol、duckdb、schema、warehouse、data/history）。

> 模块的详细依赖规则、数据口径与验收命令在 [MARKET_DATA_PATH.md](MARKET_DATA_PATH.md)、
> [DATA_FLOW.md](DATA_FLOW.md)、[TESTING.md](TESTING.md)；本文只负责「目录 ↔ 模块 ↔ 运行链」总图。
