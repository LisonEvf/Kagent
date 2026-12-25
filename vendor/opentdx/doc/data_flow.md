# TDX 语义数据服务：上游 → 数据库 → 下游全流程

这份说明对应 `cpp_server/src`、`tools/*.py` 和 `schema/*` 的当前实现。核心原则只有一条：

> **下游响应不再来自历史原始报文缓存。一次成功回源必须经过“协议解析 → 结构化落库 → 按下游请求读取 → 重新编码响应”。**

实时请求和历史请求使用不同的有效期规则；80 个旧客户端消息号中，58 个数据协议已有语义 codec（4 个数值时序 + 54 个通用文档），22 个登录/心跳/公告/文件等控制或流式通道保持新鲜透传、不缓存。

## 1. 总览

```text
                            [上游 TDX TCP]
                     std / mac / ex，按 msg_id 路由
                                  │
                                  ▼
                         UpstreamGateway
             连接池 + 登录 + 解压 16B 响应头 + 重试
                                  │
                                  ▼  原始业务 body（只在内存）
                            协议解析器
     核心时序 4 个（KLine/TickChart/History*Orders/History*Chart）
     通用协议 54 个（quotation / mac / ex 的报价、列表、逐笔、资料等）
                                  │
                    ┌─────────────┴─────────────┐
                    ▼                           ▼
          serve.snapshots + points         serve.documents
          数值点阵（core 4）              命名字段 JSON（extra 54）
                                  │
                                  ▼  重新读取相应结构
                           协议响应编码器
                                  │
                                  ▼
                     16B 响应头 + 新 body → 下游
```

另外还有一条**不经过服务状态库的离线批量回填链路**：

```text
backfill_3y.py ──socket──▶ tdx_server(--forward-ephemeral) ──▶ 上游
       ▲                                                   │
       └──────────── 解压后的 body ◀───────────────────────┘
       │
       ├─ parse_kline() ─────────────▶ md.bar（year=YYYY）
       └─ parse_history_orders() ───▶ md.intraday_minute + md.intraday_minute_meta
                                                     │
                                                     ▼
                                      finalize_backfill_3y.py 校验并切换
```

服务默认的在线状态库与离线 Parquet 仓库是两个不同的持久层：

| 层 | 位置 | 写入者 | 用途 |
|---|---|---|---|
| Canonical Parquet 仓库 | `data/warehouse/2026_12_parquet/` | 离线回填/迁移工具 | 历史研究、DuckDB 查询、历史 `HistoryOrders` 的数据源 |
| 语义状态库 | `data/warehouse/2026_12_semantic.duckdb`（默认，可配置） | `tdx_server` | 在线解析后的协议快照、TTL/冻结状态、响应组装 |
| 历史原始帧 | `data/warehouse/2026_12_parquet/ops/raw_payload/` | 旧版本历史遗留 | 只作原始抓取记录；**当前服务不读取它来返回响应** |

`serve` schema 只存在于语义状态库，不存在于 Parquet 仓库中。

## 2. 上游：谁、怎么连接、收到什么

上游访问集中在 `cpp_server/src/upstream.cpp`。

### 2.1 按消息号选择上游

| 消息号范围 | 目标族 | 默认候选 |
|---|---|---|
| `0x23f0–0x25ff` | 扩展行情 ex | 旧 `ex_hosts` 中 2026-12-21 TCP 实测可达的 16 个 `*:7727` |
| `0x1200–0x12ff` | Mac 行情 mac | 旧 `mac_hosts` 的 3 个 `*:7709` |
| 其他 | 标准行情 std | 旧 `main_hosts` 中 2026-12-21 TCP 实测可达的 16 个 `*:7709` |

默认候选表在 `UpstreamGateway::UpstreamGateway()`（`upstream.cpp`）里；默认不再只打单台主机。
每个族都可用 `--upstream-std`、`--upstream-mac`、`--upstream-ex` **替换/追加多点**：
同一参数可以重复，值也可以是逗号分隔的 `host:port` 列表；**该族第一次出现时清空默认列表，
后续重复/逗号项追加**。例如 `--upstream-std h1:7709,h2:7709 --upstream-std h3:7709`。

#### 2.1.1 多端点调度、负载与节流

每个端点有自己的会话池（`--upstream-pool-size`，默认 **4**，现在是“每个端点”而不是
“每族一个池”）：只有第一次被某个请求选中时才建立 TCP，先发登录包并读登录响应，再做业务请求。
因此总容量是 `pool_size × 该族端点数`，但连接仍是懒建立。

`UpstreamGateway::fetch` 的动态调度逻辑（都在 `upstream.cpp`）：

- **最小负载优先**：只在未处于失败冷却、且通过本端点节流窗口的端点里，选当前 `busy`
  会话数最少的；同负载按 `cursor` 轮转打破平手，避免永远打第一台。
- **每端点节流** `--upstream-min-interval-ms`（默认 **100**，0 关闭）：给每个端点记录
  “下一次允许发起时间”，启动间隔至少该值；所有端点都在节流窗口时等待最早的那个。
  这是对同一上游主机的请求频率上限；TTL 命中/单飞命中仍根本不访问上游。
- **失败冷却/换点**：连接、读写或响应 msg_id 不符会释放该槽位并把该端点置入冷却：
  `--upstream-failure-cooldown-ms`（默认 **30000**）× 连续失败次数（最多 8 倍）；
  成功一次清零。单次 `fetch` 最多尝试 `--upstream-max-attempts`（默认 **2**）个不同端点；
  每个端点内部的 `exchange` 仍最多 2 次连接尝试。`retry_count` 现在按失败端点尝试次数计。
- 若同族端点全部在冷却，`fetch` 立即失败（不阻塞等待冷却结束）；若只是并发槽满或
  节流窗口未到，则用条件变量等待槽位释放/最早时间到达。下游仍按原 fail-closed 语义：
  过期快照回源失败返回空 body，不把旧数据当新响应。

本节的参数和默认候选已进入 `main.cpp --help` 与 README 参数表。

下游请求转发给上游之前，会把请求头第 1～4 字节的 `customize` 清零。这是每客户端调用的关联号，不属于业务查询。

### 2.2 上游响应如何变成 body

上游响应 header 固定 16 字节：

```text
offset 0   uint32  prefix = 0x0074CBB1
offset 4   uint8   flag   （通常 0x0C）
offset 5   uint32  customize
offset 9   uint8   reserved
offset 10  uint16  msg_id
offset 12  uint16  zipsz   （后续线体字节数）
offset 14  uint16  unzsz   （解压后业务 body 字节数）
```

接下来读取 `zipsz` 字节：

- `zipsz == unzsz`：line body 本身就是业务 body；
- `zipsz != unzsz`：用 miniz 解压成 `unzsz` 字节业务 body。

`UpstreamReply` 同时拿着 `body` 和完整 wire，但业务路径只使用 `body` 做解析；原始 wire 不进入服务读取缓存。`--forward-ephemeral` 的批量回填模式才会把未解析的 `body` 直接交给回填客户端。

### 2.3 核心数值时序 codecs（4 个）

定义在 `protocol.hpp` / `protocol.cpp`：

| msg_id | QueryKind | 请求里携带的语义 | 响应 body |
|---|---|---|---|
| `0x0523` | `KLine` | market、code、period、times、start、count、adjust | count + N 条 K 线 |
| `0x0537` | `TickChart` | market、code、start、count | count/header2 + N 个分时点 |
| `0x0feb` | `HistoryTickChart` | 负日期、market、code | count/m/n + N 个分时点 |
| `0x0fb4` | `HistoryOrders` | 日期、market、code | count、pre_close + N 组分笔/分钟增量 |

K 线响应每条包含：日期编号、open/close/high/low（TDX 变长整数）、float32 成交量/成交额，以及可选的 up_count/down_count。分时类响应每个点保存 price_delta、avg_delta、volume_delta；解析器同时计算展示值 price/avg_price/volume。

`protocol_tests.cpp` 对这些字段、变长整数和可选尾字段有往返测试。

### 2.4 通用数据协议 codecs（54 个）

另外 54 个数据查询协议使用 `extra_codecs.hpp` 的统一注册接口，源码位于 `cpp_server/src/codecs_*.cpp`：

```cpp
struct ExtraCodec {
    uint16_t msg_id;
    const char* name;
    bool (*parse)(const Bytes& raw_request, const Bytes& body, Json&, std::string&);
    bool (*build)(const Bytes& raw_request, const Json&, Bytes&, std::string&);
    bool (*date_policy)(const Bytes& raw_request, std::string& trade_date);
};
register_extra_codec(...);
```

覆盖 58 个数据协议的完整边界见 `schema/protocol_coverage.csv`：

- 标准行情：交易/历史交易、竞价、盘口、成交量分布、指数动量、图表采样、涨幅榜、异动、报价列表、批量报价、五档/加密报价、股票列表、计数、IndexInfo、公司行动、财务、F10 分类/内容等 23 个新增协议；
- Mac 行情：SymbolBar、SymbolTickChart(s)、SymbolTransaction、竞价、异动、SymbolQuotes、板块成员报价、SymbolInfo、BoardList、0x1218 板块/资金流、KlineOffset 等 12 个；
- 扩展行情：EX KLine/KLine2/Tick/HistoryTick/HistoryTransaction/ChartSampling、分类/计数/商品列表、Quotes/QuotesList/QuotesSingle/Quotes2、Table/TableDetail 等 19 个。

每个 `parse(raw_request, body, Json&)` 读取完整的下游请求和上游业务 body，产出**命名字段的 JSON**（例如 `count`、`quotes[]`、`transactions[]`、`category`、原始二进制字段的 `*_hex`、float 的 `*_bits`），然后写入 `serve.documents`。响应时 `build(raw_request, Json&, body)` 只根据 JSON 中的字段重新编码，不读取原始 body，也不拿历史 wire 作为回放结果。`0x1218` 和 `0x2562` 这两个在旧客户端中存在多实现的重号，在各自单一 codec 内根据请求判别；其中 0x2562 的 legacy ex 与 mac 实现 body/layout 相同，直接共用同一 wire codec。

带显式日期参数的协议（标准 0xfb5/0xfc6、Mac 0x122d/0x123e/0x122f、EX 0x248c/0x2412）通过 `date_policy` 返回 `YYYY-MM-DD`，服务据此沿用同一历史/TTL 规则。未实现 `date_policy` 的通用数据协议按 TTL 快照处理。

旧客户端中 22 个登录、心跳、公告、服务器信息、文件列表/下载/升级提示等消息不归于“数据查询协议”，不注册语义 codec，直接新鲜透传；它们在 `protocol_coverage.csv` 中标记为 `control_or_stream_passthrough`。

## 3. 下游请求进入后：解码成语义查询

入口在 `cpp_server/src/main.cpp` 的 `handle_client`。

```text
10B 请求头 + body
  └─ body 前 2 字节 = msg_id
       ├─ 核心数值时序 4 协议 → decode_query() → QuerySpec
       ├─ 注册了 ExtraCodec 的 54 个协议 → handle_extra() → serve.documents
       └─ 22 个控制/流式通道 → 不缓存，直接向 UpstreamGateway 新鲜转发
```

请求头的 10 字节结构是 `<BIBHH>`：head、customize、version、body_len 两个字段。body 读到非零的长度字段。`msg_id` 在请求 body 的前两个字节；各种协议的字段偏移由 `decode_query_raw` 解析。

### 3.1 语义查询身份

`QuerySpec` 规范化后包含：

- `kind`：KLine / TickChart / HistoryTickChart / HistoryOrders；
- `market_key`：`CN.SZ`、`CN.SH`、`CN.BJ`；
- `code`；
- `trade_date`；
- `historical`；
- K 线参数 `period`、`times`、`start`、`count`、`adjust`。

`identity()` 把上述查询维度串成一个 key；同一查询的并发只允许一个 leader 回源。它不再用**完整原始请求字节**作为缓存 key：request 报文里其他不参与语义的差异不会制造新的逻辑快照。

### 3.2 实时/历史分类

分类在 `apply_time_policy` 中，使用上海时区当天日期，与请求中的交易日比较：

| 协议/日期 | 分类 | 依据 |
|---|---|---|
| `HistoryOrders` / `HistoryTickChart`，`trade_date < 上海今天` | 历史 | 显式指定已经过去的交易日，数据已冻结 |
| 上述协议，`trade_date >= 上海今天` | 时效 | 当日/未来数据仍可能变化，使用 TTL |
| `TickChart` | 时效 | 请求没有日期，总是指当前交易时段；用上海今天作为快照日期 |
| `KLine` | 时效 | `start` 是相对最新 K 线的偏移；新 K 线加入会改变窗口成员，不能冻结 |
| 通用文档协议，request 中 date_policy 返回过去日期 | 历史 | 首次成功后 `finalized`，无 TTL |
| 通用文档协议，无显式过去日期 | 时效 | 进入 `serve.documents`，TTL 与核心时效快照相同 |
| 22 个控制/流式通道 | 不缓存 | 每次新鲜回源；绝不复用旧响应 |

## 4. 查询/回源决策：什么时候读库，什么时候找上游

主逻辑在 `service.cpp` 和 `store.cpp`。

### 4.1 先查本地

核心数值时序请求执行 `try_ready`：

1. **历史 `HistoryOrders` 优先读 canonical 仓库**：若
   `md/intraday_minute/trade_date=<D>/data_0.parquet` 和对应 meta 分区存在，读取该证券当天的结构化分钟行与 `first_avg_increment_raw`，在内存中还原协议增量字段并直接编码响应。这是离线回填数据的读取路径。
   - 只有 `point_index` 连续且正好 240 点、meta 行有 `first_avg_increment_raw` 与 `pre_close` 时才视为完整历史日；否则拒绝 canonical 并继续走语义快照/回源（上游可用时仍能返回，不丢请求）；
   - `pre_close` 使用 `md.intraday_minute_meta.pre_close` 保存的**上游响应原值**，不再由 `md.bar` 前日收盘推算（除权除息日两者会不同）；`pre_close_source` 标记 `CAPTURE` / `UPSTREAM_FETCH` / `PREV_CLOSE`；
   - 这条路径不写语义状态库，也不会请求上游。
2. 否则查 `serve.snapshots` + `serve.points` 的语义快照：
   - **历史请求**：`finalized=true` 才可读，`expires_ms=0`，没有 TTL；
   - **时效请求**：必须满足 `now_ms < expires_ms`；
   - 元数据行数与实际点数必须相等，否则视为 Stale；
   - 读 rows 时按 `point_index` 排序。
3. 读取成功后由 `build_body` 从 `serve.points` 重建协议 body。

54 个通用数据协议走 `handle_extra`：先按 `(msg_id, 归一化请求)` 查 `serve.documents`。历史请求必须 `finalized=true`，时效请求必须 `now < expires_ms`；命中后 `json_parse` 文档并调用该协议的 `build` 重新编码。`date_policy` 从请求中提取的过去日期使用与核心时序完全相同的历史冻结规则。

### 4.2 不满足本地条件时回源

核心时序请求未命中、历史未 finalize、TTL 过期或快照不一致，都会走 `refresh`：

```text
UpstreamGateway.fetch(当前请求)
        ↓
parse_*() 验证并解析完整业务 body
        ↓
组装 SnapshotData：
  meta.row_count / headers / pre_close
  每个 point 的日期、价格、增量、成交量、观测时间
        ↓
save_snapshot() DuckDB 事务：
  删除同一语义 key 的旧 snapshots/points
  INSERT 新的 snapshot + points
        ↓
从库里重新 lookup 读取
        ↓
build_*() 重新编码响应 body
```

`save_snapshot` 使用 `BEGIN → DELETE → INSERT → COMMIT`，因此刷新不是把新点和旧点拼起来，而是**整份最新快照覆盖**。这保证 11:05 的响应不会在 11:00 的旧点上追加乱序数据。

通用数据协议走对应的 `refresh_extra`：

```text
UpstreamGateway.fetch(当前请求)
        ↓
codec.parse(raw_request, body) → Json（命名字段/数组）
        ↓
json_dump → save_document()：
  删除同一 (kind, identity) 的旧文档
  INSERT 新的 document_json / observed_ms / expires_ms / finalized
        ↓
再从 serve.documents 读回并 json_parse
        ↓
codec.build(raw_request, Json) → 新业务 body
```

`serve.documents` 不使用整段 body hex 作为文档内容，而是保存每个协议解析出的命名字段；`build` 只读取这些字段重建二进制。

### 4.3 TTL 与失效语义

默认 `--realtime-ttl-sec 3`：

- 时效快照：`observed_ms = 成功抓取后的系统时间`，`expires_ms = observed_ms + ttl`，`finalized=false`；
- TTL 内相同语义查询：只读本地快照，不访问上游；
- TTL 到期后：`lookup` 返回 Stale，必须重新抓上游并覆盖；
- 历史快照：`finalized=true`，`expires_ms=0`，跨 TTL、跨进程重启都继续可读；
- **fail-closed**：时效快照过期而回源失败时返回空 body，不把过期数据当新数据返回；
- 快照持久化在 DuckDB，服务重启后仍然存在，但过期判断仍用 `expires_ms` 与当前时间比较。

通用文档协议按**消息内容分多层 TTL**（`extra_codecs.cpp::extra_ttl_class`，完整映射见
`schema/snapshot_policy.csv`）：

- `live`：实时行情/实时序列；默认 `--realtime-ttl-sec 3`；
- `reference`：列表/计数/板块/商品/表格等准静态数据；默认 `--reference-ttl-sec 300`；
- `reference_long`：XDXR / Finance / F10 Category / Content；默认 `--reference-long-ttl-sec 3600`；
- `history_final`：显式过去日期、成功后 finalized（无 TTL）；`live_ttl_or_history_final`
  协议的过去日期走这一层，今天/未来走 live 层；
- `no_cache`：`0x124a` 不写快照，每次新鲜回源后仍走 codec parse+build；
- `0x1218` 同号两变体按请求 tag/head 分流：`SymbolBelongBoard`=reference，
  `SymbolCapitalFlow`=live；
- 22 个控制/流式通道仍每次新鲜透传，不缓存。

### 4.4 同一语义查询只回源一次

`SemanticService` 维护的 single-flight key：

- 核心时序：`QuerySpec::identity()`；
- 通用数据协议：`doc|<codec.name>|<归一化请求 hex>`（忽略每调用 customize 的完整请求身份）。

- 第一个未命中的线程成为 leader，执行回源、解析、落库；
- 相同语义查询的其他并发线程等待 leader；
- leader 成功后等待者重新检查 `try_ready`，从刚落库的快照读取；
- leader 失败，等待者失败，不自行重复打上游。

## 5. 结构化落库的数据模型

`store.cpp` 在语义状态库中创建：

### 5.1 `serve.snapshots`

一行描述一个语义快照：

```text
kind, market_key, code, series_key, trade_date,
window_start, window_count, row_count,
header1, header2, header3, pre_close,
observed_ms, expires_ms, finalized
```

`kind` 为 `kline`、`tick_live`、`tick_hist`、`hist_orders`。键字段用于区分市场/代码/日期/窗口，TTL 字段区分实时与历史。

### 5.2 `serve.points`

一行描述一个解码后的行情点：

```text
kind, market_key, code, series_key, trade_date,
window_start, window_count, point_index,
date_num, open_raw, high_raw, low_raw, close_raw,
volume_raw, amount, up_count, down_count, has_counts,
price_delta, avg_delta, volume_delta,
last_raw, avg_scaled, price, avg_price, volume,
observed_ms
```

不同协议使用其中不同的列：

- **KLine**：`date_num`、OHLC 原始整数、float 量额、可选涨跌家数；
- **TickChart / HistoryTickChart**：三个增量、展示价格、均价、成交量；
- **HistoryOrders**：累计价格、缩放均价、三个增量；用于下游还原分笔/分钟 body。

这里存的是字段/点，不是原始 body。离线 Parquet 中的 `md.intraday_minute` 与在线状态库的 `serve.points` 是两套结构化表示：前者用于离线研究，后者用于按协议重建响应。

### 5.3 `serve.documents`

54 个通用数据协议每个语义请求一行：

```text
kind, identity, msg_id, document_json,
observed_ms, expires_ms, finalized
```

- `kind` 是注册表中的稳定 codec 名（如 `quotation.QuotesList`、`mac.symbol_bar`）；
- `identity` 是该请求去除 `customize` 后的 request hex；
- `document_json` 是该协议解析出来的命名字段文档，例如 `count`、`quotes[]`、`transactions[]`、`bars[]`、`categories[]`、`*_hex`、`*_bits`；
- `observed_ms` / `expires_ms` / `finalized` 与数值快照使用同一 TTL/冻结规则。

`document_json` 同时是可读的结构化结果；`tools/semantic_state_admin.py verify` 会校验它可被 JSON 解析。它不是 raw body 的 base64，也不是历史 wire frame；线上响应只能由 codec 的 `build` 从这些字段重新编码读取。

## 6. 从数据库回到下游响应

成功读取快照后，`build_body` 按协议重建业务 body：

- `HistoryOrders`：`count + pre_close(float32) + N*(price_delta, avg_delta, volume_delta)`；
- `TickChart`：`count + header2 + N*三增量`；
- `HistoryTickChart`：`count + header2 + header3 + N*三增量`；
- `KLine`：`count + N*(date_num + open/close/high/low + float 量额 + 可选涨跌家数)`。

随后 `build_wire_response` 用当前请求的 `customize` 重新封装 16 字节响应头：

- prefix = `0x0074CBB1`；
- flag = `0x0C`（未压缩，zipsz == unzsz）；
- customize = 当前请求头里的值（不再保留历史响应里的旧 customize）；
- msg_id = 当前请求的 msg_id；
- 长度 = 新 body 长度。

所以输出是**按当前快照重新编码的合法 TDX 响应**，不是把上游或旧缓存的整条 wire 原样塞回去。

54 个通用数据协议由各自的 `codec.build(raw_request, Json)` 重建 body。`raw_request` 只在重号协议（0x1218、0x2562）等需要结合请求形状判别的场景参与选择分支，响应字段值全部来自 `document_json`。然后同样经 `build_wire_response` 用当前 customize 和 msg_id 封成 16B 响应头。

## 7. 离线批量回填链路（`--forward-ephemeral`）

批量回填和在线语义服务共用同一 socket 入口，但走单独开关：

```text
backfill_3y.py
  → 本机 tdx_server (--forward-ephemeral)
  → UpstreamGateway.fetch
  → 直接把上游 body 返回给 Python 客户端
```

这个模式**不解析、不写 serve 状态库、不组装语义快照**——因为回填客户端自己解析并写 canonical Parquet。否则数百万个历史分钟响应会在 DuckDB 中留下大量逐请求快照，也会放大重复写入。

回填步骤（`tools/backfill_3y.py`）：

1. `dates`：通过本地服务向 SH 000001 取 K 线，得到区间内 725 个交易日；
2. `bar`：对 `md.quote_snapshot` 中的证券池发 `0x0523`，用 `parse_kline` 得到 OHLC/量额，写 `_backfill_3y_build/md/bar/year=YYYY`；
3. `minute`：对每个交易日、每个证券发 `0x0fb4`，用 `parse_history_orders` 拆成 240 个分钟点，写 `_backfill_3y_build/md/intraday_minute/trade_date=YYYY-MM-DD` 和对应 meta；meta 的 `pre_close` 直接取响应头 `<f pre_close>` 原值并置 `pre_close_source='UPSTREAM'`；
4. `finalize_backfill_3y.py`：校验日期、文件数、行数、证券数后，将 staging 目录与线上目录交换并保留备份。

回填的物理产出：

- `md.bar`：`1d`、`adjust_type=none`、日线 OHLC + 量额，按年分区；
- `md.intraday_minute`：240 点/交易日，`time_inferred=true`、`quality='PARTIAL'`，按交易日分区；
- `md.intraday_minute_meta`：每证券每交易日一行，保存 `first_avg_increment_raw`、`pre_close`（上游值）、`pre_close_source`、`raw_id`、`run_id`、`batch_id`、时间模板等常量。

`md.intraday_minute` 的 storage v3 物理列经过瘦身，DuckDB 视图 `schema/warehouse_views.sql` 根据 `volume * volume_multiplier` 和 meta 重算 `volume_shares`、`extra` 等逻辑列；按需加载视图后即可按原始 18 列查询。

## 8. Canonical Parquet 仓库的当前内容和边界

数据根：`data/warehouse/2026_12_parquet/`。

当前非空数据（实际文件/元数据统计）：

| 数据集 | 行数 | 形态 |
|---|---:|---|
| `md.bar` | 3,899,555 | 年分区 4 个文件，1d，725 个交易日 |
| `md.intraday_minute` | 936,452,880 | 725 个 `trade_date` 分区 |
| `md.intraday_minute_meta` | 3,901,887 | 725 个 `trade_date` 分区 |
| `md.quote_snapshot` | 5,587 | 2026-12-18 快照 |
| `md.quote_metric` | 44,696 | 2026-12-18 快照 |
| `fund.company_finance` / `fund.corporate_action` | 5,587 / 188,519 | 公司资料与公司行动 |
| `ref.instrument` / `ref.market` / `ref.trading_day` / `ref.trading_session` | 参考数据 | 证券与日历 |
| `ops.raw_payload` | 95,093 | 旧版本原始抓帧留存，非当前服务的缓存读取路径 |
| `ops.ingest_run` / `ops.dataset_manifest` / `ops.schema_version` | 治理表 | 批次、文件清单、schema 版本 |

`schema/warehouse_fields.csv` 和 `schema/warehouse_tables.csv` 是机器可读的数据字典/主键来源（`tools/warehouse_admin.py` 会读取）；`_schema/*.parquet` 是类型契约。很多 schema 表当前没有数据，空数据集目录已清理，不意味着删除了 schema。

`md.intraday_minute_meta` 现有 12 列：新增 `pre_close DOUBLE` 与 `pre_close_source VARCHAR`，3,901,887 行均非 NULL。按来源：`CAPTURE` 78,123 行（`ops.raw_payload` 的 0x0fb4 抓包）、`UPSTREAM_FETCH` 47,255 行（除权除息日或无前日 bar 的候选 `(instrument, trade_date)` 定向回源取上游响应头 `pre_close`）、`PREV_CLOSE` 3,776,509 行（前日收盘；对 78,123 条抓包核对一致）。canonical HistoryOrders 服务路径要求 `point_index` 连续正好 240 点、`first_avg_increment_raw` 与 `pre_close` 均非空，否则不采信 canonical 而回退语义快照/上游。`md.bar.pre_close` 的 3,899,555 行也已用对应 `(instrument_id, trade_date)` 的 meta `pre_close` 回填（全部匹配、0 条 NULL），并已刷新 `ops.dataset_manifest`/`ops.schema_version` 的字节数、内容 SHA256 与列定义。再用 `tools/verify_preclose_upstream.py --sample 2000` 从未抓包的 `PREV_CLOSE` 行随机抽 1,956 条直连真实上游核对，`mismatch=0, errors=0`。

**范围声明**：本轮不以离线运行为目标。除历史 `quotation.HistoryOrders`（0x0fb4）走 canonical `md.intraday_minute` 外，其余历史数据类型（KLine、TickChart、HistoryTickChart、MAC/EX 历史交易/分时、标准历史成交等）没有接入 canonical 源，**明确接受上游依赖**：首次命中或 TTL 过期时回源，成功后按历史 finalized / 时效 TTL 快照供后续请求。这条边界不影响旧客户端在线使用，但不可据此关闭上游。

## 9. 运维与验证入口

### 服务

```powershell
.\cpp_server\build\tdx_server.exe `
  --parquet-root data\warehouse\2026_12_parquet `
  --state-db data\warehouse\2026_12_semantic.duckdb `
  --host 127.0.0.1 --http-port 8080 --socket-port 17777 `
  --realtime-ttl-sec 3
```

统一后的 `tdx_server.exe` 同进程提供两个入口：`--http-port`（别名 `--port`，默认 8080）是 HTTP/JSON + SSE 主入口，`--socket-port`（默认 17777）是旧客户端的 TDX 二进制 Socket 兼容入口（`--no-socket` 可关）；二者共享同一 SemanticService、状态库与 canonical 仓库。HTTP 契约见 [http_api.md](http_api.md)。

其他相关参数：

- `--upstream-std` / `--upstream-mac` / `--upstream-ex`：用 `h:p[,h:p...]` 或重复参数替换/追加该族端点（首次出现清空该族默认候选）；
- `--upstream-pool-size`（默认 4，**每个端点**的并发会话数）、`--upstream-timeout-ms`（默认 5000ms）；
- `--upstream-min-interval-ms`（默认 100，0 关闭）：每个端点两次上游请求启动的最小间隔；
- `--upstream-failure-cooldown-ms`（默认 30000）：失败端点冷却；连续失败按倍数线性增加，最高 8 倍；
- `--upstream-max-attempts`（默认 2）：一次 fetch 最多尝试几个不同端点（端点内部仍最多两次连接尝试）；
- `--no-upstream`：离线；未命中的时效请求返回空 body；
- `--forward-ephemeral`：仅用于批量回填，绕过 serve 状态库；
- `--realtime-ttl-sec` / `--reference-ttl-sec` / `--reference-long-ttl-sec`：三层 TTL（默认 3/300/3600 秒）；
- `--max-connections`（默认 256）：下游连接槽上限，满了 accept 端等待，不再无限建线程；
- `--state-prune-interval-sec`（默认 60，0 关闭）：后台清理过期非 finalized 的 points/snapshots/documents；
- `--duckdb-memory-limit`（默认 `1GB`；空串表示不设置）：状态库 DuckDB memory_limit；
- `--quiet`、`--stats-interval-sec N`、`--duckdb-dll`。

### 构建与测试

```powershell
.\cpp_server\build.ps1
.\cpp_server\tests\run_tests.ps1
```

`run_tests.ps1` 会编译并运行协议单元测试、检查 54 个通用 codec 全部注册，并以 11,279 条历史抓帧 + `tests/fixtures/live_capture_20261221.txt` 里的真实抓包验证全部 54 个文档 codec 的 parse→JSON→build 字节一致；同一 fixture 加 `ops.raw_payload` 的 5,590 条 KLine / 78,123 条 HistoryOrders 还会覆盖 4 个核心时序（TickChart、HistoryTickChart 也来自该 fixture），其中 KLine 断言逐字节一致，HistoryOrders/TickChart/HistoryTickChart 断言结构等价（上游的负零 varint 会被规范化）。随后启动 mock 上游和真实服务做端到端验证：TTL 内命中、TTL 过期刷新后看到新增分钟、历史跨重启不重新回源、canonical 分钟组装与上游 `pre_close`、截断 canonical 日必须回源、K 线刷新、通用文档协议 0x044e 的落库与 TTL 刷新、带日期通用协议的冻结、控制协议无缓存透传、批量回填不写状态库。

`run_tests.ps1` 末尾还会执行 `python tools\verify_history_orders_canonical.py --sample 1000`：逐日核对全部 725 个 canonical 日每组 240 点连续（和/平方和校验避免全库 `count(DISTINCT)` 爆内存），`pre_close`/来源全表非空，再抽 1,000 条 `ops.raw_payload` 0x0fb4 抓包重建 delta 和 `pre_close` 做对照。另有一个需要网络、不放进默认测试的
`python tools\verify_preclose_upstream.py --sample 5000`：从 `PREV_CLOSE` 行随机抽 4,858 条直连真实上游核对 `pre_close`（2026-12-21 执行结果 mismatch=0；初跑 2 条瞬态超时，单独重试后值也一致）。

集成测试覆盖：三层 TTL 实际生效（0.2s live < 1.0s reference < 2.0s reference_long）、
0x124a no-cache 每次回源且不写 serve.documents、`--state-prune-interval-sec` 到期自动
清理过期快照/文档；mock 上游现在用 `--upstream-std/mac/ex` 全量重定向，避免 MAC/EX
消息在测试中误打真实上游。

上游多端点集成测试：三端点时第一端点 handler 被阻塞，后续三次不同 Count 请求分别落到
B、C、再 B（最小 busy 优先，不回到 busy A）；两端点 `--upstream-min-interval-ms 350`
下第三个新请求耗时 >= 0.28s（节流生效）；死的第一端点在 `--upstream-max-attempts 2`
下自动换到第二端点成功返回。

本轮还依据 `doc/legacy_client_issues.md` 的子会话排查结果补了 3 个 C++ 修复，并新增
一条真实 0x0523 `PERIOD.SECONDS(13)` 482 字节响应到 `live_capture_20261221.txt` 作回归：
`protocol.cpp` 按 2003-12-31 零点起的秒数解码 13 的 `date_num`（此前报 `K-line float
tail truncated`）；`parse_volume_profile` 对负 `price_delta` 做 int32 二补码还原
（回包 hex 不变，`vol_profile.price` 不再变成 40 多亿）；`transaction_action(5)` 改为
`AFTER_HOURS`。0x2562 路由调查见 `doc/0x2562_routing_issue.md`：结论是当前 ex 路由正确，
mac 主机对 0x2562 不应答、旧客户端高层路径本来也走 ex/mac_ex，保持不改。

### 状态库运维

```powershell
python tools\semantic_state_admin.py list
python tools\semantic_state_admin.py verify
python tools\semantic_state_admin.py prune-expired --apply
python tools\semantic_state_admin.py clear-live --apply
```

- `verify`：核对 snapshot 行数与 points 行数、finalized 约束、孤立 points、document JSON 合法性；
- `prune-expired`：清理过期且未 finalize 的时效快照与通用文档；
- `clear-live`：清理所有未 finalize 的时效快照与通用文档；
- 历史 finalized 快照不会被清理命令删除。

### Canonical 仓库维护

```powershell
python tools\warehouse_admin.py check
python tools\warehouse_admin.py compact            # dry-run
python tools\warehouse_admin.py compact --apply
```

迁移命令（`migrate-layout`、`slim-minute`、`backfill-manifest`）是早期数据布局迁移/治理使用的开发工具，按需执行，不参与在线请求主链路。DuckDB 查询需要先按仓库根目录加载视图：

```powershell
duckdb -c ".read schema/warehouse_views.sql"
```

## 10. 11:00 与 11:05 的完整例子

假设 `TickChart` 的某个语义查询在 11:00 首次出现，TTL=3 秒：

1. `handle_client` 读到 `msg_id=0x0537`，`decode_query` 得到 `market=CN.SZ, code=000001, start, count`，`historical=false`，`trade_date=上海今天`；
2. `try_ready` 没有快照 → `UpstreamGateway.fetch`；
3. 上游 body 经 `parse_tick_chart` 解码成 N 个点；
4. `save_snapshot` 写入 `serve.snapshots(expires_ms=11:00:03, finalized=false)` 和 `serve.points`；
5. 服务从库读回并 `build_tick_chart` 编码，返回 11:00 的响应；
6. 11:00:01 的相同查询命中状态库且 `now < expires_ms`，直接组装返回；
7. 11:00:04 查询时 `now >= expires_ms`，返回 Stale → 重新抓上游 → 解析并整体覆盖快照 → 从包含新点的新快照编码响应；
8. 如果回源失败，返回空 body，不返回过期快照。

如果请求是某个过去日期的 `HistoryTickChart` 或 `HistoryOrders`：

- `historical=true`；
- 首次成功抓取后 `finalized=true`、`expires_ms=0`；
- 11:05 甚至明天、重启后都读本地快照，不因 TTL 访问上游；
- `HistoryOrders` 历史日若已有 `md.intraday_minute`，第一步就直接读 canonical Parquet，无需回源。

## 11. 代码地图

| 文件 | 责任 |
|---|---|
| `cpp_server/src/main.cpp` | socket 监听、请求帧读取、协议分流、响应发送、统计、参数 |
| `cpp_server/src/protocol.cpp/.hpp` | 4 个核心数值时序协议的请求解码、历史/时效分类、响应解析与组装 |
| `cpp_server/src/extra_codecs.cpp/.hpp` | 54 个数据协议的 codec 注册表、日期策略和请求归一化 |
| `cpp_server/src/codecs_standard_*.cpp` | 标准行情 23 个新增数据协议（交易、列表、报价、公司资料等） |
| `cpp_server/src/codecs_mac_*.cpp` | Mac 行情 12 个数据协议 |
| `cpp_server/src/codecs_ex_*.cpp` | 扩展行情 19 个数据协议 |
| `cpp_server/src/mini_json.hpp` | 通用协议结构化文档的 JSON 解析/序列化 |
| `cpp_server/src/upstream.cpp/.hpp` | 上游路由、会话池、登录、压缩解压、失败重试 |
| `cpp_server/src/store.cpp/.hpp` | DuckDB 状态库 DDL、snapshot/points 与 documents 读写、canonical 历史分钟读取 |
| `cpp_server/src/service.cpp/.hpp` | 数值时序/通用文档的查询、回源决策、TTL、single-flight、落库后读回组装 |
| `cpp_server/tests/*` | 协议单测与带 mock 上游的端到端测试 |
| `tools/backfill_3y.py` | 批量抓 K 线/历史分笔并按协议结构写入 staging |
| `tools/finalize_backfill_3y.py` | staging 校验、备份、切换 |
| `tools/warehouse_admin.py` | Parquet 仓库检查、迁移、manifest、压缩 |
| `tools/semantic_state_admin.py` | 语义状态库查看、校验、清理 |
| `tools/replay_loadtest.py` | 从 `ops.raw_payload` 取样请求，校验新响应的 framing/结构 |
| `schema/warehouse_fields.csv`、`schema/warehouse_tables.csv` | 机器可读 schema 字典（维护工具依赖） |
| `schema/warehouse_views.sql` | canonical Parquet 的 DuckDB 视图（storage v3 重算列） |
| `schema/protocol_coverage.csv` | 旧客户端 80 个唯一消息号的语义化/透传覆盖矩阵 |

## 12. 清理后保留的边界

- 老 `ops.raw_payload` 是历史原始记录，**不是**当前缓存；服务不再加载 `extra.upstream_response_frame_hex` 来命中。
- 80 个旧客户端唯一消息号中，58 个数据协议已有语义 codec（4 个数值时序 + 54 个通用文档）；其余 22 个登录/心跳/公告/服务器信息/文件通道不做“旧正文重放”，而是每次新鲜透传，不进入状态库。
- 通用文档协议的 `document_json` 是命名字段结构（例如 `count`、`quotes[]`、`transactions[]`），不是整段 body hex；每个 `build` 只从结构字段重新编码协议 body。
- 语义状态库中的时效快照可以过期；历史快照 finalize 后没有 TTL。
- TTL 只表示“允许的陈旧上限”，不是保证每分钟一定刷新；三层分别由 `--realtime-ttl-sec`、`--reference-ttl-sec`、`--reference-long-ttl-sec` 调整；`0x1218` 按变体复用 reference/live，`0x124a` 为 no-cache。
- 内存防护：`--max-connections` 默认 256；`--state-prune-interval-sec` 默认 60 秒自动删过期非 finalized 状态；`--duckdb-memory-limit` 默认 1GB。
- K 线没有显式区间终点，窗口相对最新柱，所以本实现将其视为时效请求，不冻结为历史。
