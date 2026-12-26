# 行情数据完整路径（2026-12-24 详录；已由 DATA_LAYER 取代）

> **2026-12-26 重构后请先读 [`DATA_LAYER.md`](DATA_LAYER.md)。** 现行链路是：
> `opentdxd` C++ 守护进程（只开回环 Socket，多上游调度、全量语义缓存、自身装配
> TDX 请求并解析）→ Python `SemanticClient` 方法级 JSON-RPC 与薄结果适配；实时与
> 批量统一走它，无直连旁路；Python `opentdx` / `opentdx_protocol` 已从仓库删除；
> 历史统一走精简后的
> `kagent/data/catalog.py`。
> 下文关于 `kagent/data/tdxview`、`tdxview_bridge.py`、同进程会话池和“不监听端口”
> 的描述属于上一版，保留为数据口径/迁移背景，不再是当前实现说明。

> 2026-12-25 清理与补齐：`data/history` 仅保留运行所需的 `names.json` + `kline/`（其余回测缓存与 `var/` 已移除）；canonical 仓库 `data/warehouse/` 保留。TDX 客户端源码曾迁入仓库根 `opentdx/` + `opentdx_protocol/`，实时层不再依赖外部 `opentdx` 安装或 tdxview 目录；**2026-12-26 进一步改为 C++ 方法级 RPC 后，两个 Python 协议包已删除**。同日补上**运行时自动落库**：空 canonical 仓库可用零行视图启动，`runtime_ingest` 自动回补最近 60 个交易日（`KAGENT_BACKFILL_DAYS`，含 A 股 + ETF）并在 15:30 后/启动时 catch-up（状态 `/api/v2/ingest/status`）。下文涉及已移除目录的条数/体积是生成时记录，需要时按下文命令重建。
>
> 一句话：**只有一种上游协议（通达信二进制 TCP），只有一个客户端入口
> `kagent/data/gateway.py`；实时走 opentdx 会话池，历史走迁入的 tdxview canonical
> Parquet + DuckDB。** streamTDX 服务已删除，tdxview 的旧 opentdx/live_service 不启用；
> tdxview 的 DataService 只读历史，不参与实时。
>
> **Mermaid 完整流程图**：[`DATA_FLOW.md`](DATA_FLOW.md)（总览、每日 ingestion、历史查询时序）。

## 0. 数据源模块边界（2026-12-24）

- `kagent.data` 是独立叶子包：只能依赖标准库、第三方行情库和纯 DTO；不得 import
  `kagent.config` / `kagent.paths` / `kagent.runtime` / `kagent.live` / `kagent.api` /
  `kagent.ivchannel` / `kagent.scanner_core` / `kagent.strategy`。
- 可写数据根/分时目录等路径由 `kagent/data/_paths.py` 自己解析，口径与 `kagent.paths` 同步；
  实时会话池大小由上层传入或读数据层环境变量 `KAGENT_OPENTDX_POOL_SIZE`。
  数据层关闭失败只写自己的 logger，不再回调应用级 `runtime.faults`。
- 上层统一通过 `kagent.data.api` 使用分钟读取、`tdxview` 适配与实时会话池；
  `calendar`、`limit_rules` 作为无状态规则模块例外保留公开。
- 约束由 `tests/test_data_layer_isolation.py` 用 AST 检查：数据包反向依赖或上层绕过门面
  直接 import 具体适配器，测试直接失败。

## 1. 一张图

```text
                        ┌──────────────────────────────────────────┐
                        │ 通达信行情主站（TCP，同一套二进制协议）       │
                        └───────────────┬──────────────────────────┘
                                        │ opentdx（仓库内 vendor 的唯一 Python 客户端实现）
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
- **不经过**：streamTDX C++ 服务（已删除）、tdxview `live_service.py`（未迁，Kagent 已有自己的实时层）、tdxview 自带的旧 `opentdx`（未迁；Kagent 使用仓库内 vendor 的当前 0.2.4 源码）、本机 HTTP 行情服务（没有）。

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
   - **2026-12-25：运行时自动落库已接入**（`kagent/data/runtime_ingest.py`）。空库启动时
     `tdxview_bridge.ensure_warehouse_root()` + `warehouse_schema` 建零行视图，后台按
     “最近已收盘交易日”自动拉分钟/日线；每 30s 轮询，15:30 后才把当日作为目标；应用启动
     catch-up；失败重试 10 分钟；状态 `/api/v2/ingest/status`、手动重试
     `POST /api/v2/ingest/run`。`KAGENT_AUTO_INGEST=0` 可关。**只逐日累积，不能自动生成
     过去 729 天**；`quote_snapshot` 仍不随日线 ingestion 重写（历史快照，不应冒充实时）。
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

## 7. 2026-12-25 晚：空库 60 日回补 + ETF 分钟全链路

- **空库首启不再只补一天**：`runtime_ingest` 在 `hasHistory=false` 时回补最近
  `KAGENT_BACKFILL_DAYS` 个交易日（默认 **60**；`0` 退回只补最新）。已有库只补
  `asOf` 之后缺的交易日（同样最多 60 天）。中途失败/关进程后重跑会跳过已有分钟
  分区（`canonical_ingest.has_minutes_day`），可断点续传；日线统一在分钟完成后批量拉。
- **连接池原地扩容**：`gateway.get_pool(name, size=N)` 遇到已存在的池会
  `ensure_size(N)` 补连接，不再出现 `_discover_universe` 先建 size=1、后续
  `KAGENT_INGEST_WORKERS=8` 实际仍是单连接的假并发。默认 ingestion workers 8。
- **ETF 纳入全市场**：`canonical_ingest.discover_etf_codes()` 从
  `CATEGORY.ETF` 取代码表；空库首启发现 A+ETF；已有仓库 catch-up 也会并入。
  补历史用 `--etf-backfill N`：`fetch_minutes_day(..., merge=True)` 把 ETF 分钟合并
  进当天的 A 股分区（**不会覆盖已有 A 股行**）；`ingest_daily(..., merge=True)` 按
  `instrument_id` 合并 `data_ingest_*` 日线文件（A 股、ETF 都保留；整日全量仍用
  默认 `merge=False`）。曾因 ETF 回填把 12-21..25 的 A 股日线覆盖掉，已用全市场
  重新回补 12-21..25 并验证通过。
  例：`python -m scripts.ingest_canonical --date 2026-12-25 --etf-backfill 60 --workers 8`。
- **分时筹码切回 canonical**：`kagent/live/chip_intraday.py` 不再读已退役的
  `data/intraday/*.parquet`，改经 `kagent.data.api.load_symbol_day_frame` 读
  `v_minutes`；多日分时筹码按旧→新计算，`last_close` 取最新一天收盘。此前所有
  标的的当日/5 日分时筹码都是 `None`，不只 ETF。`volume_structure` 早已读 canonical，
  现在有 ETF 的 20 日同时点基线即可计算。
- **状态**：`/api/v2/ingest/status` 新增 `backfillDays`、`daysTotal`、`daysDone`、
  `currentDay`；`IngestBanner` 显示 `x/N 日` 进度。
- **测试**：`test_intraday_chip.py`（canonical 读、旧→新、无数据）；`test_gateway_registry.py`
  增加池扩容用例；`test_runtime_ingest.py` 增加 3 日回补 / 已有库只补缺口 / 交易日历；
  `test_canonical_ingest.py` 增加分钟/日线合并保留 A 股行、60 日窗口 count=65、
  ArrowStringArray 和坏 Decimal 的回归。
- **顺带修复的真实坑**：pandas 3 的 ArrowStringArray 在 `str.match` + 布尔切片
  会触发 `UnicodeDecodeError`；旧分区的 `datetime64.dt.strftime` 会触发
  OverflowError/SystemError；上游坏 Decimal 会让整日写入失败。现在 symbol 校验
  全程走 Python list，旧时间列走 Arrow `to_pylist()` 格式化，坏数值写 NULL。
  另外发现 canonical 原来 `2026-12-03` 仅 2 行、`12-21..24` 的 A 股日线只在
  `data_ingest_*` 里：已补 12-03 全市场分钟并恢复 12-21..25 的全市场日线。
- **2026-12-25 晚实测结果**：生产库 `asOf=2026-12-25`、`minuteDays/tradingDays=730`、
  `minuteRows=968,002,080`、`dailyBars=4,030,810`；最近 60 个交易日每日分钟均
  ≥ 1,737,600 行、每日 `v_bars` 均 ≥ 7,000 只。510300 有 60 根日线、分时筹码
  1日 / 5日可用（`bars_used=239/1194`），量能结构基线 `n_days=20` 可用。
