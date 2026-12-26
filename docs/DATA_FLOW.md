# Kagent 行情数据完整流程（2026-12-24 详录；已由 DATA_LAYER 取代）

> **当前实现以 [`DATA_LAYER.md`](DATA_LAYER.md) 为准。** 现行实时链路增加本机
> `opentdxd` Socket 守护进程，历史层改名为 `kagent/data/catalog.py`；下文旧的
> `tdxview_bridge` / `DataService` 文件名与 Mermaid 节点仅作历史参考。
> **2026-12-26 更新：Python `opentdx` / `opentdx_protocol` 已删除，现行 Gateway 用
> `SemanticClient` 发 opentdxd 方法级 JSON-RPC；下文 `opentdx 0.2.4` 链路仅作历史参考。**

> 2026-12-25 清理与补齐：`data/history` 仅保留运行所需的 `names.json` + `kline/`（其余回测缓存与 `var/` 已移除）；canonical 仓库 `data/warehouse/` 保留。TDX 客户端源码已迁入仓库根 `opentdx/` + `opentdx_protocol/`，不再依赖外部 `opentdx` 安装或 tdxview 目录；下文相关数字为生成时记录。
>
> 更新：2026-12-24 晚。文字口径/细节见 [`MARKET_DATA_PATH.md`](MARKET_DATA_PATH.md)。
> 核心：**一种协议（通达信二进制 TCP）→ 一个客户端入口（gateway / opentdx）→
> 两个面（实时内存缓存；历史 canonical Parquet + DuckDB）**。

## 1. 总览流程

```mermaid
flowchart TB
  subgraph UP["上游：唯一通信协议（通达信二进制 TCP）"]
    TDX["通达信行情主站<br/>MAC / Std 协议"]
  end

  subgraph GW["kagent/data/gateway.py（唯一创建 TdxClient 的入口）"]
    POOL["TdxSessionPool<br/>按调用租借独立会话"]
  end
  TDX -->|"仓库内 vendor opentdx 0.2.4"| POOL

  subgraph LIVE["实时层（只在内存/磁盘缓存，不是历史库）"]
    SVC["LiveMarketService<br/>全 A 快照 / 个股 / 竞价"]
    FAST["FastTicker<br/>1s 交易 / 5s 非交易"]
    SCAN["ivchannel.intraday<br/>scanner_core 区间扫描"]
  end

  POOL -->|"make_session_pool"| SVC
  POOL -->|"make_session_pool"| FAST
  POOL -->|"get_pool('iv-scan')"| SCAN

  SVC --> FC["内存/磁盘缓存<br/>TTL + freshness meta"]
  FAST --> FC
  FC --> API["FastAPI /api/v2/*<br/>bootstrap / market / tick / stock / auction / iv-chart"]
  API -->|"REST + SSE<br/>tick.snapshot / market.snapshot"| WEB["浏览器 BoardApp"]

  subgraph HIST["历史层（只读、不联网，不发 TDX 请求）"]
    WH["data/warehouse/2026_12_parquet<br/>md.bar / md.intraday_minute / meta<br/>ref.* / schema"]
    DS["kagent/data/tdxview/data_service.py<br/>DataService（DuckDB 内存视图）"]
    STORE["kagent/data/intraday_store.py<br/>统一分钟日读入口"]
    BRIDGE["kagent/data/tdxview_bridge.py<br/>单例 / 路径 / 符号 / daily_bars"]
    READERS["api_iv_chart / ivchannel.snapshot / coverage<br/>scanner_core.iv_backend / same_time<br/>volume_structure / minute_review / follow_watch"]
    WH --> DS
    DS --> STORE
    DS --> BRIDGE
    STORE --> READERS
    READERS --> API
  end

  subgraph INGEST["每日 ingestion（自动：runtime_ingest；手动：CLI）"]
AUTO["kagent/data/runtime_ingest.py<br/>空库首启 60 日（A+ETF）· 15:30 后/启动 catch-up"]
    CLI["scripts/ingest_canonical.py --auto"]
    ING["kagent/data/canonical_ingest.py<br/>幂等 / 原子写"]
    AUTO --> ING
    CLI --> ING
    ING -->|"分钟：旧文件回填 或 gateway stock_tick_chart"| POOL
    ING -->|"日线：gateway stock_kline NONE+QFQ<br/>反推 pre_close"| POOL
    ING -->|"写新日分区 + meta + ref.trading_day + ops.ingest_run"| WH
  end

  subgraph BACKTEST["离线回测数据集（materialized，由 canonical 派生）"]
    BH["kagent/data/tdxview_history.py<br/>scripts/build_history_dataset.py --source tdxview"]
    HJ["data/history/kline/*.jsonl<br/>729 天 / 5,584 只"]
    HD["kagent/strategy/history_dataset.py<br/>Dataset.load → build_days"]
    BT["回测 / regime / 扫描脚本"]
    WH -->|"md.bar qfq + 原始成交量"| BH --> HJ --> HD --> BT
  end

  subgraph RETIRED["已退役 / 不启用（不在主流程）"]
    ST["streamTDX 服务、C++ 源码与仓库<br/>已删除"]
    OLD["旧 data/intraday<br/>已删除"]
    TL["tdxview live_service / 自带旧 opentdx 快照<br/>未迁，不启用"]
    TQ["tdxview quote_snapshot / quotes()<br/>历史静态快照，不是实时"]
  end
```

## 2. 每日收盘后 ingestion 时序

```mermaid
sequenceDiagram
  participant Cron as runtime_ingest（≥15:30）/ 手动 CLI
  participant CLI as scripts/ingest_canonical.py
  participant ING as canonical_ingest
  participant GW as gateway（opentdx 会话池）
  participant TDX as 通达信行情主站
  participant WH as canonical Parquet

  Cron->>CLI: --auto（可 --date / --days）
  CLI->>ING: 查 canonical 是否已有当天分钟/日线

  alt 分钟缺失且旧 data/intraday 文件存在（仅历史回填）
    ING->>ING: ingest_minutes_legacy → 旧列映射
    ING->>WH: md/intraday_minute/trade_date=YYYY-MM-DD/data_0.parquet + _meta
  else 分钟缺失（当天）
    ING->>GW: stock_tick_chart(market, code, query_date=day)
    GW->>TDX: TDX TCP
    TDX-->>GW: 240 points
    GW-->>ING: time / price / avg / vol
    ING->>WH: md/intraday_minute/... + _meta
  end

  CLI->>ING: 查日线是否存在（不存在才拉）
  ING->>GW: stock_kline(ADJUST.NONE) + stock_kline(ADJUST.QFQ)
  GW->>TDX: TDX TCP
  TDX-->>GW: OHLCV bars
  GW-->>ING: 30 根日线窗口
  ING->>ING: qfq 因子 f = qfq_close / raw_close<br/>pre_close = (f_prev / f_cur) × prev_close
  ING->>WH: md/bar/year=YYYY/data_ingest_YYYYMMDD.parquet（unadjusted）
  ING->>WH: ref/trading_day + ops/ingest_run
  ING-->>CLI: {day, rows, symbols, path}
```

## 3. 历史分时读取时序（前端 / 扫描 / 复盘共用）

```mermaid
sequenceDiagram
  participant B as 浏览器 / API 调用方
  participant API as api_iv_chart._load_history
  participant ST as intraday_store
  participant TV as tdxview DataService
  participant WH as canonical Parquet

  B->>API: GET /api/v2/iv-chart?code=600000&day=2026-12-24
  API->>TV: load_day_minutes(code, day)（bridge）
  TV->>WH: DuckDB v_minutes（md.intraday_minute 视图）
  WH-->>TV: 240 rows（avg_price 原始值，volume 手）
  TV-->>API: [{t, price, avg, vol}]
  API-->>B: bars + meta（source=tdxview:md.intraday_minute，finalized）
  Note over ST,WH: scanner/volume_structure/same_time/minute_review<br/>都经 intraday_store → 同一 v_minutes
```

## 4. 模块职责（简洁版）

| 模块 | 唯一职责 |
|---|---|
| `kagent/data/gateway.py` | 唯一创建 `TdxClient`；会话池；命名连接车道（`get_pool` / `release_pool`） |
| `kagent/live/service.py` + `fast.py` | 实时：慢层全 A 快照、快层逐笔；只写内存/缓存 |
| `kagent/live/api.py` / `api_iv_chart.py` | REST + SSE；历史分时统一经 tdxview |
| `kagent/data/tdxview/data_service.py` | 迁入的只读 DuckDB 查询层（原样保留） |
| `kagent/data/tdxview_bridge.py` | DataService 单例 + 路径/符号适配 + `load_day_minutes` / `daily_bars` |
| `kagent/data/intraday_store.py` | 分钟日数据唯一读入口（canonical 优先；legacy 仅显式/测试回退） |
| `kagent/data/canonical_ingest.py` | canonical 写入口：分钟/日线/交易日/审计日志；幂等原子写 |
| `kagent/data/tdxview_history.py` | 从 canonical `md.bar` 重建 `data/history`（纯 Python qfq） |
| `scripts/ingest_canonical.py` | 每日 ingestion CLI（收盘后运行） |
| `scripts/build_history_dataset.py` | 回测数据集 CLI（默认 tdxview；`--source opentdx` 仅回退） |
| `kagent/ivchannel/backfill.py` + `datasource.py` | **legacy 回退**：仅 canonical coverage 不足时才写旧 `data/intraday`；正常不触发 |

## 5. 唯一事实 / 已清理

- 协议：只有 **仓库内 vendor 的 opentdx → 通达信 TCP** 一种；`streamTDX` C++ 服务与
  `tdxview` 自带旧 `opentdx` 快照都不运行、不参与。
- 实时：`LiveMarketService` / `FastTicker` / `ivchannel.intraday` 共用 gateway 的
  `TdxSessionPool`（不同用途分池只为连接隔离，不是多套协议）。
- 历史：`data/warehouse/2026_12_parquet`（**729 天 / asOf 2026-12-24 / 4.52GB**）是唯一
  权威历史库；`data/history` 是 canonical 的物化回测缓存。
- 已删除：`vendor/streamtdx`、`data/streamtdx`、`streamtdx_service/client`、
  `history_source`、旧 `data/intraday`（66 天/774.8MB）、`var/history_pre_tdxview`。
- 已移除的旧代码：`build_history_dataset` 的 pandas 旧实现、`api_iv_chart._load_history`
  的旧 `data/intraday` 文件回退、`minute_review._intraday_path`、`eval_volstructure.INTRADAY`。

## 6. 验收命令

```powershell
# 实时/历史入口
python -c "from kagent.live import api_iv_chart as c; r=c._load_history('600000','2026-12-24'); print(len(r[0]), r[1], r[2])"
python -c "from kagent.data import tdxview_bridge as t; print(t.get_data_service().health()['asOf'])"

# canonical 健康（应为 2026-12-24 / 729 天 / 5584 只）
python -c "from kagent.data import tdxview_bridge as t; h=t.get_data_service().health(); print(h['asOf'], h['minuteDays'], h['dailySymbols'], h['dailyBars'])"

# 每日收盘后补数（幂等；已存在则 already_present）
python -m scripts.ingest_canonical --auto
```

全量回归：`pytest -q` → **2,561 passed, 2 deselected**（`var/pytest_canonical_final.log`）。
