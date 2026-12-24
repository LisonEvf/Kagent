# tdxview 迁入的 canonical Parquet 仓库（指针）

数据本体：`data/warehouse/2026_12_parquet/`（从
`C:\Users\Lison\Desktop\EvfWorkSpace\tdxview\data\warehouse\2026_12_parquet` 复制，
初版 1,578 文件 / 4.49GB；2026-12-24 17:32 经 `scripts/ingest_canonical.py` 补入
12-21..24，现 **729 个交易日 2023-12-21..2026-12-24**）。

**为什么 `git status` 看不到它**：4.49GB 的数据不能进 Git；本目录被 `.gitignore` 忽略
（只放行本 README）。本地目录是真实存在的，用资源管理器或下面命令可以确认：

```powershell
Get-ChildItem data\warehouse\2026_12_parquet
Get-ChildItem data\warehouse\2026_12_parquet -Recurse -File | Measure-Object Length -Sum
```

**这里没有 `.duckdb` 文件**：tdxview 的数据库不是持久化 DuckDB 文件，而是
`kagent/data/tdxview/data_service.py` 在进程内 `duckdb.connect(":memory:")` 后，用
`read_parquet(...)` 建视图直接读上面的 Parquet 仓库（`v_bars`、`v_minutes`、
`v_quotes`、`v_metrics`、`v_instruments`、`v_trading_day` 等）。`duckdb`（实测 1.5.6）
只是 Python 驱动依赖（`pyproject.toml` 已声明 `duckdb>=1.0`）；仓库根 `schema/`
（`warehouse_tables.csv`、`warehouse_fields.csv`、`warehouse_views.sql`）是表目录/视图定义。

读取入口：`kagent/data/tdxview_bridge.py`；历史分时 `api_iv_chart._load_history` 先走
`md.intraday_minute`（`tdxview:md.intraday_minute`）。迁移说明见
`kagent/data/tdxview/README.md`。

日常 ingestion：`python -m scripts.ingest_canonical --auto`（收盘后；写
`md.intraday_minute` / `md.intraday_minute_meta` / `md.bar` / `ref.trading_day`），
详见 `docs/MARKET_DATA_PATH.md` §5。
