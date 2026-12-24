# 行情数据完整路径（唯一口径，2026-12-24）

> 一句话：**只有一种上游协议（通达信二进制 TCP），只有一个客户端入口
> `kagent/data/gateway.py`；实时走 opentdx 会话池，历史走迁入的 tdxview canonical
> Parquet + DuckDB。** streamTDX 服务已删除，tdxview 的旧 opentdx/live_service 不启用；
> tdxview 的 DataService 只读历史，不参与实时。
>
> **Mermaid 完整流程图**：[`DATA_FLOW.md`](DATA_FLOW.md)（总览、每日 ingestion、历史查询时序）。

## 1. 一张图

```text
                        ┌──────────────────────────────────────────┐
                        │ 通达信行情主站（TCP，同一套二进制协议）       │
                        └───────────────┬──────────────────────────┘
                                        │ opentdx（唯一 Python 客户端实现，未改）
                                        ▼
                  ┌─────────────────────────────────────────────┐
                  │ kagent/data/gateway.py  ← 唯一创建 TdxClient │
                  │  TdxSessionPool：独立会话，按调用租借/归还      │
                  └───┬──────────────┬───────────────┬──────────┘
                      │              │               │
        慢层（默认 4 条）│   快层（默认 4 条）│   区间/旧任务专用池
        LiveMarketService │ FastTicker   │ iv-scan(8) / iv-backfill(1)
        全A快照/个股/竞价 │ 指数/龙头/持仓 │ DataAdapter(1)/health(临时1)
                      │              │               │
                      └───────┬──────┴───────────────┘
                              │ 实时结果（只在内存/磁盘缓存）
                              ▼
              FastAPI /api/v2/*（REST + SSE）
                /api/v2/tick、/api/v2/market、/api/v2/bootstrap
                /api/v2/stock/{code}、/api/v2/auction、/api/v2/iv-chart ...
                              │
                              ▼
                           浏览器（React / BoardApp）

历史查询（不联网、不发 TDX 请求）：
  FastAPI /api/v2/iv-chart（历史 day）
        └─ api_iv_chart._load_history / intraday_store
               └─ tdxview DataService ── DuckDB 内存视图
                        └─ data/warehouse/2026_12_parquet/md/intraday_minute
                           （2023-12-21 ~ 2026-12-24，729 天；旧 data/intraday 已退役）

每日收盘后（同一套 TDX 协议，gateway）：
  scripts/ingest_canonical.py ──► canonical_ingest
       ├─ 分钟：旧文件（回填）或 gateway stock_tick_chart → md.intraday_minute
       └─ 日线：gateway stock_kline(NONE+QFQ) → md.bar（unadjusted + pre_close）
```

## 2. 实时：谁在拉数、从哪来、到哪去

| 层 | 代码 | 上游调用（opentdx） | 产物/入口 | 刷新 |
|---|---|---|---|---|
| 慢层全市场快照 | `kagent/live/service.py` `LiveMarketService` | `stock_board_members(CATEGORY.A)`、`stock_board_members(ETF)`、`stock_quotes_fields`、`stock_kline` 等 | `/api/v2/bootstrap`、`/api/v2/market`、`/api/v2/stock`、`/api/v2/auction` 等 | TTL 30s（盘中）/120s（盘后）/300s（休市），后台线程刷新 |
| 快层逐笔/报价 | `kagent/live/fast.py` `FastTicker` | `stock_symbol_info`（指数、龙头、持仓）；竞价窗口 `stock_auction` | `/api/v2/tick` 的 payload；SSE `tick.snapshot` | 盘中 1s、非盘中 5s |
| SSE 行情快照 | `kagent/live/api.py` `stream` | 不直接拉上游：`_tick_payload()` 读 `FastTicker.latest()`；`_sse_market_payload()` 只读内存快照/缓存 | `/api/v2/stream?topics=tick,market` | 有变化才推；重连先发完整 snapshot |
| 个股详情/盘中分时 | `LiveMarketService._build_stock`；`api_iv_chart._fetch_live_intraday` | `stock_kline(DAILY, QFQ)`、`stock_tick_chart`、`stock_symbol_info`、`stock_capital_flow`、`stock_belong_board` | `/api/v2/stock`、`/api/v2/iv-chart`（今天） | 随 `stock` / `tick` / chart 缓存 |
| 区间扫描实时分时 | `kagent/ivchannel/intraday.py` | `stock_tick_chart`（逐只，受控并发） | 区间扫描 job 输入 | 每个评估边界 |
| 历史回补分时 | `kagent/ivchannel/datasource.py` | `stock_tick_chart(query_date=...)` | 写 `data/intraday/*.parquet`（旧本地回退集） | 回补 job |
| 旧适配器/健康探活 | `kagent/data/adapter.py`、`kagent/data/health.py` | `server_info` / 旧契约所需方法 | 旧 `data/jobs/limit_up_pool.py`、fixture 测试 | 任务/按需 |

- **所有实时调用都经 `gateway.py` 的 `new_tdx_client` / `TdxSessionPool` / `make_session_pool` / `get_pool`**。
  代码内不再有任何 `opentdx.TdxClient()` 直接创建（`rg 'TdxClient\(' kagent` 只剩 `gateway.py` 两行）。
- 命名池只是**连接隔离**：
  - `LiveMarketService` 与 `FastTicker` 各自 `make_session_pool()`（默认 4 条，防止慢层全 A 构建堵住快层）；
  - `iv-scan`（默认 `IV_LIVE_WORKERS=8`）、`iv-backfill`（1 条）、`DataAdapter`（1 条/实例）、`health_check`（临时 1 条）经 `gateway.get_pool` / `make_session_pool`。
  它们共用同一个协议客户端实现，不是不同数据源方案。
- **不经过**：streamTDX C++ 服务（已删除）、tdxview `live_service.py`（未迁）、tdxview 自带的旧 `opentdx`（未迁）、本机 HTTP 行情服务（没有）。

## 3. 历史：唯一权威数据库 + 一段旧回退

| 存储 | 位置 | 内容 / 口径 | 谁在用 | 状态 |
|---|---|---|---|---|
| **canonical 仓库（权威）** | `data/warehouse/2026_12_parquet/`（4.49GB；`md/bar` 3,921,863 行 / 5,584 只；`md/intraday_minute` 941,812,320 行） | **729 个交易日 2023-12-21..2026-12-24**（原 725 天 + 2026-12-21..24 4 天，2026-12-24 17:32 ingestion）；分钟每天 240 点，含原始 `avg_price`；`ref.trading_day` 已补 12 行 | tdxview `DataService`（DuckDB 内存视图）→ `intraday_store` / `tdxview_bridge` | **唯一权威历史库**；`asOf=2026-12-24`；非实时；`data/warehouse/` gitignore（只留 README 指针） |
| 旧本地分时（**已退役/已清理**） | 原 `data/intraday/*.parquet`（66 天，774.8MB）已删除；canonical 729 天已完全覆盖这 66 天 | 旧回补的 `symbol_key/time/price/avg/vol` 格式；历史分钟改由 `intraday_store` 提供 | **默认生产路径不再读**（仅 `IV_INTRADAY_DIR` 显式指定时作为 legacy 测试入口） | 2026-12-24 晚在完整回归通过后删除；`var/history_pre_tdxview`（170.4MB）也一并删除 |
| 回测日线集（materialized） | `data/history/kline/*.jsonl` 等（**729 天 / 5,584 只**） | **已由 `scripts/build_history_dataset.py --source tdxview --days 729` 从 canonical `md.bar` 重建**（qfq 价格、原始成交量；2023-12-21..2026-12-24，无旧尾部）；`meta.source_as_of=2026-12-24` | `history_dataset.load()` → 回测/regime/扫描脚本 | 由 canonical 生成；`data/history` 为物化缓存 |
| 缓存 | `data/cache/live`、`data/cache/history` | 实时响应磁盘回退/历史日 K 缓存 | `LiveMarketService.cached()`、`history_data` | 可清；磁盘回退标 `stale=true` |
| 离线 fixture | `data/fixtures` | 手工/录制 fixture | `DataAdapter` 降级、测试 | 仅离线 |

### 历史读取路由（当前）

1. **历史分时（某只票某个历史日）**：`api_iv_chart._load_history(code, day)`
   - ① `tdxview_bridge.load_day_minutes(code, day)` → `DataService._query("... FROM v_minutes WHERE instrument_id=? AND trade_date=? ORDER BY minute_at")`；
   - ② 未覆盖/异常 → `intraday_store` 的 legacy 回退（默认旧目录已退役；可按 `IV_INTRADAY_DIR` 临时指定）；
   - ③ 都没有 → 空 + `quality=missing`。
2. **今天分时**：`_load_today` → `_fetch_live_intraday` → opentdx `stock_tick_chart`（实时）；失败 → 前一个交易日的历史（走上面的 ①/②），UI 标 `prev:YYYY-MM-DD`。
3. **历史日 K**：`LiveMarketService._build_stock` 的 250 根 QFQ 仍用 opentdx 实时接口；`tdxview_bridge.daily_bars()`（`DataService.ohlcv(1D, qfq)`）已可用，但**尚未**接为它的回退/历史源。**回测日线**已切到 canonical（见上表）。
4. **tdxview `quote`/`quotes`/`universe`**：读的是 `md.quote_snapshot`（仓库最后交易日 **2026-12-24** 的静态快照；新 ingestion 未重写 quote_snapshot，所以盘后快照不一定含 12-24 收盘全量），**不是实时行情**；不要拿它当盘中报价。实时快照只来自 opentdx + `LiveMarketService`。

## 4. 数据口径（跨源对齐）

- 代码：全库统一 `CN.SH.600000`（tdxview）；Kagent 旧接口用 `SH600000`/`600000`，由 `tdxview_bridge.symbol_of()` 转换（`6/90→SH`，`4/8/92→BJ`，其余 SZ；先判 BJ 再判 SH）。
- 分钟量：`md.intraday_minute.volume` 是 **手**（`volume_multiplier=100` 才是股）；`tdxview_bridge` 返回 `vol`=手，与 Kagent 旧 `data/intraday` 同口径；**不要乘 100**。
- 日线量：`md.bar.volume` 与 opentdx `stock_kline` 都是股；`tdxview_bridge.daily_bars` 直接使用。
- `md.intraday_minute` 有原始 `avg_price`，直接作为 Kagent 的 `avg`（不需要累计估算）；实测 600000/2026-12-18 的 240 点与旧本地 parquet 对齐：price 最大差 4.6e-7、avg 最大差 0.0022、vol 最大差 1 手。
- 实时快照 TTL / 新鲜度：`kagent/live/cache_policy.py` + `kagent/live/freshness.py`；响应 meta（`request_id/observed_at/expires_at/finalized/stale/source/quality`）是唯一可观测口径。

## 5. 仍未收口 / 建议下一步（按优先级）

1. **canonical 日常 ingestion 已加入（2026-12-24 完成）**：
   - `kagent/data/canonical_ingest.py` + `scripts/ingest_canonical.py`：
     `python -m scripts.ingest_canonical --auto`（收盘后运行；可 `--date` / `--days` / `--minutes-from legacy|gateway|none` / `--no-daily`）；
   - 已实际把 **12-21..24** 补进 canonical：分钟 12-21..23 从旧 `data/intraday` 转写（各 1,339,680/1,339,920 行），12-24 从 gateway 拉（1,340,160 行 / 5,584 只）；日线 12-21..24 从 gateway NONE+QFQ 反推 pre_close（5575/5575/5574/5584 行）；`ref.trading_day` +12 行；
   - canonical 现在 `asOf=2026-12-24`、`minuteDays=729`、`dailyBars=3,921,863`、`tradingDays=729`；12-21..23 qfq 与旧数据集一致；000166 的 12-21 除权 pre_close=4.23 已正确（原来会误用前收 4.28）；
   - 尚未接定时调度器（当前为收盘后手动/脚本；可后续挂 15:30 job），`quote_snapshot` 不随日线 ingestion 重写（历史快照，不应冒充实时）。
2. **全部运行时消费者已切到 `intraday_store`（2026-12-24）**：`api_iv_chart`（days/prev-day/vol-structure/bars）、`ivchannel`（coverage/snapshot/scan fallback；backfill 仅保留 legacy 兼容）、`scanner_core/iv_backend`、`same_time`、`volume_structure`、`minute_review`、`follow_watch`、`scripts/eval_volstructure`。默认读 canonical；仅 `IV_INTRADAY_DIR` 显式设置或传 `base` 的测试走旧 parquet。`data/intraday` 已移至 `var/intraday_pre_canonical`（774.8MB 备份），默认不再使用，确认后删。
3. **回测日线已切到 canonical**：`data/history` 729 天 / 5,584 只 / 2023-12-21..2026-12-24；`build_history_dataset.py` 默认 `--source auto` 走 tdxview；pandas 版偶发原生 access violation，已改用纯 Python 的 `kagent/data/tdxview_history.py`（303.6s 重建成功，`tail_rows=0`、`zero_volume_bars_dropped=16`）。`Dataset.load()` 读 437MB JSONL 约 16–60s（仅离线脚本）。
4. **仍保留的 legacy / 后续**：
   - `ivchannel/backfill.py` 仍可写旧 `data/intraday`（仅当 canonical coverage 不足且被启动触发；当前 canonical 20/20 覆盖、不会触发）；后续可彻底退役；
   - 离线脚本 `build_shares_snapshot.py`、`backfill_dataset_names.py`、`probe_mcp_live*.py` 仍直接 `TdxClient()`（非运行时）；
   - opentdx 侧多端点/节流/冷却未做（gateway 只有会话池）。
- **验证（2026-12-24 晚）**：`data/intraday` 移走后完整 `pytest -q` → **2,561 passed,
  2 deselected**（0:39:26，`var/pytest_canonical_final.log`）；canonical `asOf=2026-12-24`、
  `minuteDays=729`、`dailyBars=3,921,863`；coverage 20/20；`history_dataset.load()` 729 天 /
  5,584 只。

## 6. 排查/验收命令

```powershell
# ① 运行时是否还有绕过 gateway 的客户端（应只剩 gateway.py）
rg 'TdxClient\(' kagent

# ② 实时快照/逐笔入口
curl http://127.0.0.1:8000/api/v2/tick
curl http://127.0.0.1:8000/api/v2/market
curl -N "http://127.0.0.1:8000/api/v2/stream?topics=tick,market" --max-time 3

# ③ 历史分时是否走 tdxview
python -c "from kagent.live import api_iv_chart as c; rows,q,src=c._load_history('600000','2026-12-18'); print(len(rows), q, src)"

# ④ canonical 仓库/数据库是否存在
Get-ChildItem data\warehouse\2026_12_parquet
```

相关文件：`kagent/data/gateway.py`、`kagent/data/tdxview_bridge.py`、`kagent/data/tdxview/`、
`kagent/live/service.py`、`kagent/live/fast.py`、`kagent/live/api.py`、`kagent/live/api_iv_chart.py`、
`kagent/ivchannel/intraday.py`、`kagent/ivchannel/datasource.py`。
