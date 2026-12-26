# Kagent 架构地图

> 2026-12-26（数据层 opentdxd 化、清理后）。数据层唯一口径见
> [`DATA_LAYER.md`](DATA_LAYER.md)；运行/构建见 [`DESKTOP.md`](DESKTOP.md)、
> [`EDITIONS.md`](EDITIONS.md)、[`TRANSPORT_BRIDGE.md`](TRANSPORT_BRIDGE.md)。

## 1. 运行链路

```text
Electron 45 (frontend/electron: main.cjs → preload.cjs)
  │  window.kagentDesktop JSON-RPC over stdio
  ▼
kagent/desktop.py → kagent/bridge_host.py (BridgeHost，进程内 ASGI route.call)
  │                         └─ 高频 operation → kagent/application (AppServices / registry)
  ▼
kagent/api/app.py (FastAPI create_app) ── 浏览器调试时由 run_backend.py + uvicorn 直接提供 /api/v2
  │  lifespan：预热 opentdxd、调度器、作业
  ▼
kagent/runtime/  scheduler · clock · driver · job_handlers · single_writer · faults
  ▼
kagent/live/     LiveMarketService / FastTicker / pulse / judgements / action / verify / review / api_*.py
  ├─ 实时 + 批量取数 → kagent/data/gateway.py → SemanticClient → 本机 opentdxd (vendor/opentdx/bin/tdx_server.exe, Socket 0x7FFD)
  ├─ 历史查询       → kagent/data/catalog.py → DuckDB 只读 data/warehouse/2026_12_parquet
  └─ 本地状态       → data/memory · data/settings · data/cache · data/calibration.json
```

- `kagent.data` 是叶子包（只能被上层 import，不得反向依赖 `kagent.live` 等）；AST 约束见
  `tests/test_data_layer_isolation.py`。
- 运行时**不再包含** Python `opentdx` / `opentdx_protocol`；C++ opentdxd 负责请求装配、缓存与
  解析，Python 侧只有薄适配（`semantic_client.py` / `semantic_adapters.py`）。
- cloud 版在 `kagent/cloud/` 另起网关（机器鉴权、计费、LLM 代理、可选 `opentdx_proxy`）。

## 2. 顶层目录

| 路径 | 职责 |
|---|---|
| `frontend/` | Electron 壳 + React 19 / Vite 7 renderer；`src/{board,components,store,transport}`，`scripts/` 启动/截图/冒烟/审计，`tests/` node:test |
| `kagent/` | Python 后端主包（见 §3） |
| `scripts/` | 门禁、构建、数据入库、回测/研究、文档生成（完整登记见 [`scripts/README.md`](../scripts/README.md)） |
| `tests/` | 后端 pytest：182 个 `test_*.py` + fixtures/probes；分层与隔离见 [`TESTING.md`](TESTING.md) |
| `shadow_run/` | 影子回放（`runner.py` `live_runner.py` `labeler.py` `scenarios.py`），测试用 |
| `tools/` | `scan_iv.py`（区间扫描产线入口）· `export_iv_sample.py`（导出样本） |
| `vendor/opentdx/` | vendored C++ opentdxd 源码与二进制（`bin/tdx_server.exe`）、补丁与重建说明 |
| `data/` | 本地运行数据：`warehouse/`（canonical 权威库）· `history/`（日线缓存/名称表）· `memory/` · `settings/` · `fixtures/` · `iv_sample/` |
| `schema/` | canonical 数仓表 / 字段 / 视图定义 |
| `docs/` | 文档（入口 [`INDEX.md`](INDEX.md)）；`contracts/` 为自动生成快照；`ui-shots/` 为 README 截图；`spec/` 为历史计划存档（非当前规范） |
| `assets/` | 图标与 Windows 版本资源 |
| root | `start.ps1` / `stop.ps1` / `run_backend.py`；`kagent.spec`（PyInstaller）；`pyproject.toml` |

`dist/` `build/` `var/` `logs/` 为本地构建/运行产物（gitignore），不属于源码。

## 3. 后端 `kagent/`

| 目录 | 职责与主要模块 |
|---|---|
| 根 | 进程入口与公共设施：`desktop.py` `bridge_host.py` `jobs.py` `client_cloud.py` `edition.py` `config.py` `paths.py` `machine_code.py` `market_telemetry.py` |
| `api/` | FastAPI 装配、SSE、事件总线（`app.py` `sse.py` `event_bus.py`） |
| `application/` | 传输无关服务层：`services.py` `registry.py` `errors.py` |
| `runtime/` | 交易时钟、调度、作业、单写者、故障记录：`clock.py` `scheduler.py` `driver.py` `job_handlers.py` `single_writer.py` `trigger_owners.py` `faults.py` |
| `live/` | 行情服务与全部 `/api/v2/*` 路由：`service.py` `fast.py` `pulse.py`；`judgements.py` + `judgements_parts/`；`action.py` `verify.py` `review.py` `regime_factors.py` `entry_gate.py`；`api*.py`；`focus_watch.py` `follow_watch.py` `candidate_radar.py` `minute_review.py` `theme_lines*.py` `stock_*.py` `decision_audit.py` `prediction_ledger.py` 等 |
| `data/` | 数据层：`gateway.py` `semantic_client.py` `semantic_adapters.py` `opentdxd.py` `catalog.py` `warehouse_schema.py` `canonical_ingest.py` `runtime_ingest.py` `intraday_store.py` `enums.py` `fields.py` `api.py` `health.py` `calendar.py` `limit_rules.py` `tdxview_history.py`；旧 `adapter.py` / `limit_up_pool.py` 仅余测试/审计引用 |
| `strategy/` | 市场状态、计划、剧本与账户：`regime.py` `plan_source.py` `playbook.py` `selection.py` `portfolio.py` `paper_engine.py` `paper_store.py` `backtest.py` `gating.py` `history_dataset.py` `history_data.py` `ledger.py` `lessons.py` `kelly.py` `attribution.py` `hypotheses/` |
| `scanner_core/` | 规则扫描、强弱基线、区间扫描核心与 `config/*.yaml` |
| `ivchannel/` | 区间扫描作业、快照、覆盖、回补、落库 |
| `agents/` | 阶段节点、顾问、认领/计划/风控/复盘子 Agent（legacy LangGraph 编排；`orchestrator` 不在 bootstrap/action/pulse 主链，但 `iv_scan` job 仍走其 StateGraph，顾问 API 与徽章校验也有引用） |
| `rules/` · `analysis/` · `metrics/` | 规则引擎、专题分析、行动摘要/校准/证据渲染 |
| `contracts/` | Pydantic 数据契约（生成 `docs/contracts/` 与 `frontend/src/types.gen.ts`） |
| `memory/` · `prompts/` · `llm/` | 本地记忆、Prompt 注册表、OpenAI 兼容接入与设置 |
| `cloud/` | cloud 版网关：`api.py` `gateway.py` `auth.py` `metering.py` `llm_proxy.py` `llm_sources.py` `cliproxy*.py` `opentdx_proxy.py` `admin*.py` `store.py` `middleware.py` `metrics.py` `static/` |

> 结构口径：当前主读是 `market_read` 四维（宽度 / 情绪 / 量能 / 主线+风格），不造综合分；
> `RuleEngine.evaluate_all` 产出结构标签作参考，`classify_structure` 只是 `legacy_breadth_label`
> 的兼容别名。唯一动作入口是 `regime → gating → playbook → entry_gate`，不是旧 `RiskAgent`。

## 4. 前端 `frontend/`

| 路径 | 职责 |
|---|---|
| `electron/` | `main.cjs`（窗口、CSP、单实例、sidecar 生命周期）、`preload.cjs`（`window.kagentDesktop` 白名单） |
| `src/board/` | 主看板：`BoardApp` `StageArea` `PhaseWorkspace` `PhaseReport` `ReviewReport` `JudgementLedger` 图表组件等 |
| `src/components/` | 面板/弹窗/控件：`ActionDesk` `JudgementCard` `EvidenceDrawer` `PaperAccount` `CloudAccount` `LlmSettings` `IvChartPage` `IvScanPage` `FollowWatchPanel` `StatusBar` 等 |
| `src/store/` · `src/transport/` | Zustand 状态与判断合并；`bridge.ts` / `http.ts` 统一传输抽象 |
| `scripts/` | 启动 `ensure-electron.cjs` `launch-electron.cjs`；截图 `shots.mjs` `readme-shots.mjs`；冒烟 `frontend-smoke-all.mjs` `frontend-smoke-responsive.mjs`；结构审计 `ui-hierarchy.mjs` `ui-review.mjs` |
| `tests/` | node:test 单测（`npm test`） |

## 5. 日常命令

```powershell
.\start.ps1                         # Electron 桌面开发（Vite + sidecar）
python run_backend.py 8000          # 浏览器调试后端
python -m scripts.test_gate          # 后端门禁（默认回归 + 契约/文档/前端断言）
cd frontend; npm test                # 前端单测
.\scripts\build_win.ps1 -Edition local -Clean -Zip   # 桌面打包
```

数据层与重构细节见 [`DATA_LAYER.md`](DATA_LAYER.md)；测试基线与分层见 [`TESTING.md`](TESTING.md)。
