# tdxview 数据源 & DuckDB 数据库（迁入 Kagent，2026-12-24）

来源：`C:\Users\Lison\Desktop\EvfWorkSpace\tdxview`
（只读复制；Kagent 没有修改 tdxview 原仓库，也没有修改 `opentdx`。）

## 迁入内容

| 迁入物 | Kagent 位置 | 来源 |
|---|---|---|
| `DataService`（只读 canonical Parquet + DuckDB，725 交易日/分钟/快照/复权/universe/search） | `kagent/data/tdxview/data_service.py` | `tdxview/app/worker/data_service.py`（原样；仅 `qlib_alpha158` 改包内相对导入、`close()` 静默异常接入 faults） |
| Alpha158 元信息常量（`DataService.health()` 需要） | `kagent/data/tdxview/qlib_alpha158.py` | `tdxview/app/worker/qlib_alpha158.py`（原样） |
| canonical 仓库 | `data/warehouse/2026_12_parquet/`（1,578 文件 / 4.49GB，gitignore） | `tdxview/data/warehouse/2026_12_parquet/` |
| schema 目录 | `schema/warehouse_tables.csv` 等 3 个文件 | `tdxview/schema/` |
| 许可/第三方声明 | `LICENSE`、`THIRD_PARTY_NOTICES.md` | tdxview 根目录 |

**没有迁移**：`tdxview/app/worker/live_service.py` 与 `app/worker/opentdx/`（tdxview 自带的旧版
opentdx 快照）——Kagent 的实时层仍用现有的 `opentdx`（未改），迁移的是 tdxview 的**本地
数据源（DataService）和数据库（canonical Parquet + schema）**。

## Kagent 怎么用

- `kagent/data/tdxview_bridge.py`：懒加载单例 `get_data_service()`、仓库路径解析
  （默认 `<repo>/data/warehouse/2026_12_parquet`，可 `KAGENT_TDXVIEW_WAREHOUSE` /
  `TDXVIEW_WAREHOUSE_ROOT` 覆盖）、Kagent 口径适配：
  - `load_day_minutes("600000", "2026-12-18")` → `{t, price, avg, vol}`（`md.intraday_minute`，
    volume 仍为「手」，avg 用原始 `avg_price`）；
  - `latest_minutes(code)` → 该票最后有分钟数据的交易日；
  - `daily_bars(code, limit, adjust)` → `ohlcv(1D)` 映射为 Kagent 日 K dict；
  - `symbols`：`600000`/`SH600000`/`600000.SH`/`CN.SH.600000` → `CN.SH.600000`。
- `api_iv_chart._load_history(code, day)`：**先读 tdxview 的 `md.intraday_minute`**（`source =
  tdxview:md.intraday_minute`），未覆盖/失败回退 Kagent 原有 `data/intraday/{day}.parquet`。
  实测 `600000 / 2026-12-18`：240 点，首点 `{t:"09:30",price:10.54,avg:10.5135,vol:15672}`，
  末点 `{t:"14:59",price:10.41,avg:10.4449,vol:66084}`。
- `api.warm()`（后台线程）调 `tdxview_bridge.warm()` 预热 DuckDB 视图，`app.py` 关闭时
  `close_data_service()`。
- **日常 ingestion（2026-12-24 加）**：`kagent/data/canonical_ingest.py` +
  `scripts/ingest_canonical.py --auto`，收盘后补分钟/日线进 canonical；详见
  `docs/MARKET_DATA_PATH.md` §5。canonical 已由 725 天补到 729 天（2023-12-21..2026-12-24）。
- 依赖：`duckdb>=1.0`（已加入 `pyproject.toml`；`numpy/pandas/pyarrow` 原已有）。
- 桌面双版本（`docs/EDITIONS.md`）：local 无后端版与 cloud 云网关版都把 canonical
  仓库与 `schema/` 打进 `_internal/`，在同一进程内用 DuckDB 读取，不再另启 worker 服务；
  `build_win.ps1 -Edition local|cloud` 默认带数据库，`-NoWarehouse` 仅用于临时排查。

## 数据口径（来自 tdxview DATA.md / data_service.py）

- `md.bar` 只含 `freq='1d'` 未复权日线；周/月/季/年线由日线聚合；qfq/hfq 由 `pre_close`
  链式换算（不是 opentdx 的 QFQ 接口；两者对照见测试/记录）。
- `md.intraday_minute` 的 `volume` 是手（`volume_multiplier=100` 才是股）；
  `avg_price` 是原始均价，Kagent 直接使用（旧回补 parquet 同口径，差异 ≤0.0022）。
- `md.quote_snapshot` / `md.quote_metric` 是仓库内最新快照（截至 2026-12-18），不是实时行情；
  实时行情仍走 opentdx。
