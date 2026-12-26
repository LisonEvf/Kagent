# 数据层（2026-12-26 重构后）

这一版把「实时/批量取数」统一到 opentdxd 方法级 RPC，并把「canonical 历史查询」保留在本地
只读 catalog：

```text
实时 + 批量（canonical 入库 / 区间扫描 / 历史回补）
  LiveMarketService / FastTicker / IV / Adapter / canonical_ingest
        │  租借 SemanticClient（JSON-RPC over loopback Socket）
        ▼
  kagent/data/gateway.py  ──►  127.0.0.1:<随机 socket 端口>
                                    │
                              vendor/opentdx/bin/tdx_server.exe
                              （--no-http，全量语义缓存 TTL=1s，无 ephemeral）
                                    │
                              多上游端点池 / 节流 / 失败冷却 / 换点

历史
  ivchannel / scanner / minute_review / strategy / scripts
        ▼
  kagent/data/catalog.py  （DuckDB + canonical Parquet，进程内只读）
        ├─ v_bars       日线
        ├─ v_minutes    1 分钟点（手）
        ├─ v_instruments / v_trading_day / v_quotes
        └─ DataService  精简后的 OHLCV（1D/1W/1M，qfq/hfq/none）
```

## 实时与批量：opentdxd（全量语义缓存）

- 入口：`kagent/data/opentdxd.py::ensure_started()`，由 FastAPI lifespan 在行情预热和
  自动入库之前启动；`api.py` 暴露 `start_opentdxd/stop_opentdxd/opentdxd_status`。
- 默认参数：`--no-http`（只开 Socket 兼容口）、`--quiet`、state DB 放到可写的
  `data/cache/opentdxd/state.duckdb`、日志 `data/cache/opentdxd/opentdxd.log`；
  三层 TTL 都设 1 秒，不在 Kagent 自己的 30s/120s/300s 缓存下再藏旧数据。
- 协议：`kagent/data/semantic_client.py::SemanticClient` 把高层方法名和参数用
  `0x7FFD` 方法 RPC 发给同一个本地端口；`tdx_server.exe` 负责把参数装配成
  TDX 请求帧、识别 std/mac/ex 上游族、缓存与解析，返回 `TDXJ` JSON 应答。
  运行时不再依赖 Python `opentdx` / `opentdx_protocol` 包（两目录已删除）。
- 全量统一：`canonical-ingest` / `iv-scan` / `iv-backfill` 也走同一个 opentdxd；
  `gateway` 不再有直连旁路，opentdxd 不可用时 `new_tdx_client()` 直接抛
  `RuntimeError`。daemon 恒为 semantic 模式，不启用 `--forward-ephemeral`。
- 环境变量：
  - `KAGENT_OPENTDXD_HTTP=1`：额外开放 HTTP/SSE（动态回环端口）；默认关闭；
  - `KAGENT_OPENTDXD_STATE_DB` / `KAGENT_OPENTDXD_LOG` / `KAGENT_OPENTDXD_REALTIME_TTL`
    等覆盖默认运行参数。
- 状态可观测：`GET /api/v2/ingest/status` 的 `opentdxd` 字段（running / pid / mode /
  endpoint / stateDb / stateBytes / stateWalBytes / log）。HTTP 默认关闭，所以没有 `/healthz` 作为就绪信号；
  管理器用 TCP connect 判断 Socket 就绪。

### 守护进程相对旧直连的改动

- 多上游：std 16 / mac 3 / ex 16 个候选、每端点 4 个会话（可调）、每端点 100ms
  启动节流、失败冷却（30s 起、线性到 8×）、单次 fetch 最多换 2 个端点。
- 语义缓存：相同语义 key 的并发只回源一次；Live/Reference/History 分层 TTL。
  Kagent 默认把三层都压到 1 秒。批量请求同样写状态库；显式历史日期 finalized
  后不随 TTL 过期，state DB 会随着 `canonical-ingest`/`iv-backfill` 增长，这是
  全量语义缓存模式的明确代价（见“已知边界”）。
- 类型与字段：`kagent/data/enums.py`（MARKET/PERIOD/BOARD_TYPE/ADJUST…）和
  `kagent/data/fields.py`（FieldBit/PresetField）是本地协议常量；业务调用面
  和返回 dict 保持兼容。Python 侧不再有 TDX parser/bitmap 请求构造器，只有
  JSON → 旧返回形状的薄适配（`kagent/data/semantic_adapters.py`）。

### C++ 侧本地补丁

见 `vendor/opentdx/README.md`：`--no-http`、对 GBK 原始中文名做 JSON UTF-8 安全
序列化（保留 `*_hex` 供重编码），以及构建输出路径。没有这些补丁，0x122e/0x122d/
0x1218 的文档会因 DuckDB `Invalid unicode` 失败。

### 方法级语义 RPC（2026-12-26 彻底精简）

9 个运行时会话方法不再由 Python 构造协议帧：

```text
Python SemanticClient：只发 {"method":..., "params":...}
  └─ [0x7FFD] JSON  ── 回环 Socket ──► C++ build_method_reply()
        C++ 自行装配原始 TDX 请求（9 个 codec 的 body 布局）
        C++ SemanticService::handle_extra(..., structured_only=true)
          命中：直接返回已解析 document_json（跳过 codec.build）
          回源：parse → 存 DuckDB → 用内存中的 document 应答（跳过回读/重建）
  ◄── 结构化帧: b"TDXJ" + uint32 长度 + JSON envelope
Python json.loads（C 实现）→ 本地语义适配器还原旧返回结构
```

- 覆盖：`stock_kline`、`stock_tick_chart`（实时/历史）、`stock_auction`、
  `stock_board_list`、`stock_board_members`、`stock_belong_board`、
  `stock_capital_flow`、`stock_quotes_fields`、`stock_symbol_info`；分页/排序/
  股本单位换算等仍在 Python 侧按原逻辑处理。`gateway.new_tdx_client()` 返回
  `SemanticClient(endpoint)`；未覆盖方法不再有 Python 直连/解析 fallback。
- 协议入口在 `kagent/data/semantic_client.py`，适配器在
  `kagent/data/semantic_adapters.py`；C++ 侧在 `main.cpp` / `service.cpp`。
- 健康探活改用 `stock_symbol_info`（不再调用 `server_info`）；旧
  `scripts/probe_mcp_live*.py` 随协议栈删除，旧 `TdxClient` 版本适配测试删除。
- 实测 warm 命中对比（同一 temp daemon，median）：kline 0.66→0.68ms、
  tick 1.83→1.73ms、auction 0.69→0.71ms、boards 0.74→0.72ms、
  members 2.33→1.43ms、belong 0.62→0.62ms、capital 0.55→0.57ms、
  quotes 0.66→0.62ms、info 0.56→0.61ms。省掉了装配/解析步骤，但
  `json.loads` + 适配器成本接近原来，整体延迟基本持平；没有为速度做大改，
  目标是消除重复的协议转换。分页 `kline` 750 / 会员 100 / 列表 200 / 报价 81
  与旧路径逐项相等。
- 测试：`tests/test_structured_transport.py`（适配器单测 + live 方法 smoke），
  `python -m pytest -q tests/test_structured_transport.py -m live`。

## 历史：catalog.py

`kagent/data/catalog.py` 同时承担原 `tdxview_bridge.py` 的路径/单例/K 线形状适配
和精简后的 `DataService`：

- 只建 Kagent 实际消费的 6 个视图：`v_minutes`、`v_bars`、`v_bars_raw`、
  `v_instruments`、`v_trading_day`、`v_quotes`；
- 只保留 `health / refresh / ohlcv(1D,1W,1M) / _query / _one / close`；
  `search/universe/quote/quotes/factor_*/load_research_panel` 等未使用能力已删除；
- 原 `kagent/data/tdxview/` 整个目录、`tdxview_bridge.py`、`qlib_alpha158.py`
  移除，tdxview 的 MIT 许可保留在 `kagent/data/LICENSE.tdxview`；
- 列定义迁到 `kagent/data/warehouse_schema.py`；`schema/warehouse_tables.csv`
  修正为 57 表；`warehouse_fields.csv` 同步为 1,051 字段（含
  `md.intraday_minute_meta`）。计数按当前 730 天仓库重建；
- `canonical_ingest.ingest_daily` 现在同时推进 `ref.trading_day` 与
  `ref.trading_session`（之前只更新 trading_day，导致新日期的派生分钟 K 线
 在 `warehouse_views.sql` 里静默为空）；已补 2026-12-21..25 的 30 条时段。
  `runtime_ingest` 启动时还会调用幂等的 `sync_trading_sessions()`，让其他机器/
  旧仓库也能自动补齐。

历史层仍是 canonical Parquet 的唯一入口；不依赖 opentdxd 的 HTTP 或状态库。
外部仓库里的 `2026_12_catalog.duckdb` 不直接复制——它的视图写死外部仓库的
绝对路径，打开会静默读旧数据。

## 与旧版的模块对应

| 旧 | 新 |
|---|---|
| `opentdx` Python 客户端/协议包（约 4,190 行） | `SemanticClient` + 本地 enums/fields/adapters；C++ 管理请求装配与解析 |
| `kagent/data/tdxview/data_service.py`（1,257 行） | `kagent/data/catalog.py::DataService`（约 600 行，含历史桥接） |
| `kagent/data/tdxview_bridge.py`（323 行） | 合并进 `catalog.py` |
| `kagent/data/tdxview/qlib_alpha158.py`（690 行） | 删除（无消费者） |
| `kagent/data/tdxview/warehouse_schema.py` | `kagent/data/warehouse_schema.py` |
| `schema/warehouse_tables.csv` 56 表旧快照 | 57 表、当前行数 |
| `ref.trading_session` 停在 12-18 | 补到 12-25 |

## 验证

```powershell
python -m pytest -q tests/test_opentdxd.py tests/test_gateway_registry.py `
  tests/test_tdx_pool.py tests/test_structured_transport.py `
  tests/test_runtime_ingest.py tests/test_canonical_ingest.py `
  tests/test_catalog.py tests/test_intraday_store.py tests/test_editions.py
python -m pytest -q tests/test_opentdxd.py -m live   # 需要真实上游
python run_backend.py 8765
curl http://127.0.0.1:8765/api/v2/ingest/status
```

改造前基线实测：Kagent 实际使用的 10 个高层方法里，9 个数据方法的返回与直连逐项一致，
`server_info` 正常返回；统一 daemon 后
`/api/v2/bootstrap`、`/api/v2/tick`、`/api/v2/stock/600000` 正常返回。
全量后端回归（2026-12-26 清理后）：**2,676 passed / 1 skipped / 13 deselected**（`-q` 默认排除
slow/live/integration）。

## 已知边界

- opentdxd 的状态库是单个 DuckDB 连接 + 全局锁；全量语义缓存后，批量入库、
  全市场扫描、历史回补都会与实时请求争这把锁，且 finalized 历史不 prune，
  `state.duckdb` 会持续增长。需要监控磁盘/锁竞争，必要时在收盘窗口运行或
  做状态库维护/重建。SSE 在 `--no-http` 默认模式下不可用。
- 现在 Python 只保留 9 个运行时方法；新方法必须加到 C++ `build_method_reply`
  和 `SemanticClient`，并补 live smoke / 适配单测，不能再回退到 Python parser。
- 最近 60 天 Kagent 自己入库的分钟 meta 仍有 `pre_close/first_avg_increment_raw=NULL`；
  C++ 的 canonical `HistoryOrders` 离线快路径要求这两个字段非空，因此这些天会回退
  上游。数据修复是独立任务，不在本次层替换里伪装为已完成。
- 守护进程只开回环 Socket、状态库只写本地缓存目录；不要开启 `KAGENT_OPENTDXD_HTTP=1`
  后把端口暴露到非回环地址（C++ 服务本身没有鉴权）。
