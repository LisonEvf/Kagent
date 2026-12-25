# opentdx HTTP/SSE API（v1）

HTTP 入口默认监听 `http://127.0.0.1:8080`（`--http-port`，别名 `--port`）。本文件只描述 HTTP/SSE 入口。统一后的 `tdx_server.exe` 同一进程还提供 **TDX 兼容二进制 Socket 入口**（`--socket-port`，默认 17777，`--no-socket` 关闭）：它保留 10 字节请求头 / 16 字节响应帧、`customize` 关联号和 22 个控制/透传通道；详见 README 与 `doc/data_flow.md`。HTTP 入口自身只有 HTTP/1.1 JSON 与 SSE；上游 TDX 客户端仍是内部实现细节（`UpstreamGateway`）。`/api/v1/meta` 的 `service` 字段为兼容保留 `streamTDX`。

> 完整需求依据见 [requirements_research.md](requirements_research.md)，架构和迁移对照见 [http_sse_design.md](http_sse_design.md)。

## 1. 约定

- 所有 `/api/v1/*` 成功响应是 `{"data": ..., "meta": {...}}`；错误响应是
  `{"error": {"code": "...", "message": "...", "field": "..."}, "meta": {...}}`（`field` 仅在参数错误时出现）。
  `/healthz` 是不带 envelope 的探活对象。
- 时间统一用 `Asia/Shanghai` 的 ISO-8601 字符串，例如 `2026-12-21T14:03:21.123+08:00`；
  毫秒时间戳字段名以 `_ms` 结尾。`server_time` 是响应生成时间，`observed_at` 是行情被抓取/落库的时间，
  两者不要混用。
- 所有 JSON 是 UTF-8，中文不会被转义成乱码。响应带 `Access-Control-Allow-Origin: *`；
  `OPTIONS` 返回 204（CORS 预检）；GET 路由也接受 `HEAD`（无 body）。
- 服务端默认每连接 keep-alive；`Content-Length` 总是有值（SSE 例外，见第 6 节）。
  请求 body 最大 2 MiB；请求头最大 64 KiB；chunked 请求体不支持（用 `Content-Length`）。
- HTTP 层限制并发连接 `--max-connections`（默认 256）；SSE 另有 `--sse-max-clients`（默认 64）。
- **安全**：默认只绑定回环地址，且没有认证。若绑定 `0.0.0.0` 或转发到公网，必须自己加 TLS、鉴权与限流。

### 1.1 标的代码（symbol）

规范写法是 `CN.SH.600000`、`CN.SZ.000001`、`CN.BJ.899050`。为方便迁移还接受
`SH600000`、`sh600000`、`600000.SH`、`SH.600000`（大小写不敏感，内部统一大写）。

**不接受裸 6 位码**（例如 `600000`），因为深沪代码命名空间重叠（`CN.SH.000001` 是上证指数，
`CN.SZ.000001` 是平安银行），静默猜市场会给出错误数据。

### 1.2 新鲜度元数据（`meta` / SSE `freshness`）

数值序列响应的 `meta` 形如：

```json
{
  "request_id": "req-000042",
  "server_time": "2026-12-21T14:03:21.123+08:00",
  "from_store": true,
  "refreshed": false,
  "finalized": false,
  "observed_ms": 1797833000123,
  "observed_at": "2026-12-21T14:03:20.123+08:00",
  "expires_ms": 1797833003123,
  "expires_at": "2026-12-21T14:03:23.123+08:00",
  "source": "store",
  "note": "assembled from fresh TTL snapshot"
}
```

| 字段 | 含义 |
|---|---|
| `from_store` | 响应是否从已解析的结构化快照重新组装（回源成功也会先落库再读回，因而通常为 `true`） |
| `refreshed` | 本次请求是否触发了上游抓取/重新解析 |
| `finalized` | 历史冻结快照：`true` 时 `expires_at` 为 `null`，跨 TTL/重启稳定 |
| `observed_at` / `expires_at` | 数据被抓取的时间 / 时效快照过期时间；canonical 历史没有观测时间，为 `null` |
| `source` | `"store"`（TTL 内命中）、`"upstream"`（本次回源）、`"canonical"`（离线 Parquet 历史分钟） |
| `note` | 人类可读的组装说明（例如是否来自 canonical `md.intraday_minute`） |

普通文档协议（`/api/v1/documents/...`）的 meta 同样有这些字段，但使用 `document_json` 的观测时间。  
SSE 事件里的 `freshness` 字段与这里的 meta 同构，只是 `request_id` 使用流 ID。

### 1.3 价格缩放、时间与单位

- **K 线**的 `price_divisor` 固定是 **1000**（毫元编码；canonical `md.bar` 的全部 3,899,555 行
  `extra.price_divisor` 都是 1000，3 年回填也按 `/1000` 转换）。K 线
  `open/high/low/close` 已除以它；同一响应保留原始整数 `date_num` 方便对账。
- **分时 / 历史分时 / 历史分钟**的 `price_divisor = 10 ^ decimal_point`，`decimal_point` 来自 canonical
  `ref.instrument.attributes`（没有该标的或没有目录时退回 100）。当前 canonical 分时覆盖的 5,583 只
  股票均为 `decimal_point=2`，故通常为 100。分时 `price` 与历史分钟 `price` 已除以它。
- 分时 `avg_price` 按原标准协议的已知 ×100 量纲还原：
  `avg_price = avg_raw / (price_divisor * 100)`。
  历史 `HistoryOrders` 的 `avg_price = avg_scaled / (price_divisor * 100)`。
- `volume` / `volume_delta` / `amount` **不做自动换算**：K 线 `volume` 与 canonical `md.bar.volume`
  同口径（标准 A 股为股，`amount` 为元；实测 000001：日线 volume 144,276,736 股 = 当日分时
  volume 合计 1,442,767 手 × 100）；分时/历史分钟的 `volume`/`volume_delta` 为**手 (LOT)**。
  扩展/海外源口径不同，因此 API 不承诺把它们统一成“股”；跨源混用前请看 `volume_unit` 与数据字典。
- `time_inferred: true` 表示分时逐点时间不是源数据自带的：按 240 点模板把索引推断为
  `09:30..11:29, 13:00..14:59`（`index=0` → 09:30）。当时接口没有日期字段，`trade_date` 是服务的
  上海日期键，**不等于上游确认的交易日**；凌晨/周末/节假日上游可能仍返回最近交易日数据。
- K 线 `time`：日/周/月/季/年为 `YYYY-MM-DD`；分钟周期为 `YYYY-MM-DDTHH:MM:00`；
  `Ns`（period=13，多秒线）为 `YYYY-MM-DDTHH:MM:SS`。无法解码时为 `null`。
- 显式过去日期的历史请求是 `finalized`；当日/未来日期与无日期请求按时效 TTL（见 README 的三层 TTL）。
- K 线窗口相对最新柱，不冻结为历史（与原语义服务一致）；`period=1d` 的 `time` 是 bar 日期。

## 2. 能力发现和健康检查

### `GET /healthz`

```json
{"status":"ok","service":"streamTDX","time":"2026-12-21T22:22:19.319+08:00"}
```

### `GET /api/v1/meta`（等价：`GET /api/v1`、`GET /`）

自描述能力清单，字段包括 `service`、`api_version`、`timezone`、`upstream_enabled`、`ttl_ms`、
`symbol`（规范格式/别名/市场）、`endpoints`（方法/路径/摘要）、`klines.periods`（名字→period code）、
`sse`（topics、interval 默认/范围、heartbeat、retry、max symbols、max clients、events）、
`documents.semantic_document_codecs`（54）和 `documentation` 链接。

`GET /api/v1/status` 返回运行计数：`http`、`semantic`（hits/misses/refresh_ok/refresh_fail/parse_fail）、
`upstream`（enabled/retry_count）、`sse`（connections_active/total/events_sent/bytes_sent）、`store`。

## 3. 标的检索

### `GET /api/v1/instruments?q=浦发&market=CN.SH&limit=20&offset=0`

- `q`/`query`：在 `code`、`name`、`instrument_id` 做大小写不敏感子串搜索（可空）。
- `market`：`SH|SZ|BJ|CN.SH|CN.SZ|CN.BJ`（可空）。
- `limit` 1..200，默认 20；`offset` ≥ 0。
- 返回 `data[]`：`instrument_id`、`market`、`code`、`name`、`kind`、`status`、`currency`、
  `volume_unit`、`decimal_point`、`price_divisor`（分时用 `10^decimal_point`）、
  `kline_price_divisor`（固定 1000）；`meta` 带 `total/limit/offset/returned`。
- 目录来自 canonical `ref/instrument/market_key=*/data_0.parquet`；目录不存在时返回
  `503 instrument_catalog_unavailable`。

### `GET /api/v1/instruments/{symbol}`

单个标的元数据；不在目录中返回 404 `instrument_not_found`。

## 4. 数值时序资源

### 4.1 `GET /api/v1/klines/{symbol}`

查询：`period`（默认 `1d`）、`times`（默认 1，范围 1..1000）、`start`（默认 0，0..65535）、
`count`（默认 100，1..800）、`adjust`（默认 0，0..2；0 不复权，1 前复权，2 后复权，按原协议透传）。
`start`/`count` 原样传给上游；上游可能夹取或忽略它们，**返回条数以 `data.count`/`bars` 为准**。

`period` 可以是可读名字或数字 period code：

| 名字 | code | 名字 | code |
|---|---:|---|---:|
| `1m` | 7 | `5m` | 0 |
| `3m` | 8 | `15m` | 1 |
| `30m` | 2 | `60m` / `1h` | 3 |
| `1d` | 4 | `1w` | 5 |
| `1mo` | 6 | `1q` | 10 |
| `1y` | 9 | `5s` / `Ns` | 13 |

`Ns` 是 period=13 多秒线的可读别名：`times` 在这里是**采样间隔秒数**。`period=5s` 等价于 `period=13&times=5`
（`period=15s` → times=15 等）；直接写 `period=13` 默认 times=5，显式 `times` 可覆盖（按旧审计，
times=1 时上游实际粒度约 3 秒）。其他分钟/日线周期的 `times` 仍是原协议 times 参数（默认 1）。
在线秒线来自 `0x0523` 的 seconds 分支，**不是** `md.intraday_minute` 那种分钟分时点，也不能由 1m/5m/1d 聚合出来；
离线仓库中它由 `md.bar_5s` 从 `md.trade_tick`（MAC 秒级逐笔）按 5 秒桶聚合，见下。

> **离线仓库聚合（与在线 K 线接口分开）**：canonical 仓库只保存 base（`md.intraday_minute` 分钟分时、`md.trade_tick` 秒精度逐笔、`md.bar` 5m/1d），`schema/warehouse_views.sql` 的 `md.bar_all` 可按需聚合出 1m/3m/5s/10m/15m/30m/60m/1w/1mo/1q/1y（1m/3m 为 CLOSE_ONLY；5s 来自秒级逐笔的半开 5 秒桶；5m→分钟的桶按 `ref.trading_session` 对齐，不跨午休）。当前 `md.trade_tick` 只有 `CN.SH.600000 / 2026-12-21` 的 4,283 行秒级示例（产出 2,746 根 5s bar），其他范围为空；`md.bar` 没有 5m 行，所以 10m 以上分钟派生视图暂为空；详见 `doc/database_schema.md` 与 README。**本 HTTP 端点目前仍是向上游请求对应 `period` 并做 TTL 快照，不直接读 `md.bar_all`。**

```bash
curl 'http://127.0.0.1:8080/api/v1/klines/CN.SH.600000?period=1d&count=5&adjust=0'
```

`data` 结构：

```json
{
  "symbol": "CN.SH.600000", "market": "CN.SH", "code": "600000",
  "period": "1d", "period_code": 4, "times": 1, "start": 0, "adjust": 0,
  "price_divisor": 1000, "count": 5,
  "bars": [
    {"time":"2026-12-18","date_num":20261218,
     "open":10.5,"high":10.8,"low":10.4,"close":10.7,
     "volume":123456.0,"amount":9876543.0,
     "up_count":null,"down_count":null}
  ]
}
```

`up_count`/`down_count` 只有在协议尾部带涨跌家数时才非 `null`。

### 4.2 `GET /api/v1/intraday/{symbol}`

当日分时（0x0537 语义）。查询：`start`（默认 0，0..65535）、`count`（默认 0，0..1000；**0 表示让上游
返回其默认/完整序列**）。`start`/`count` 是原协议参数，上游可能忽略（实测请求 `count=5` 仍返回 240 点），
因此请以 `data.count` 与 `points` 实际长度为准。`data` 结构：

```json
{
  "symbol":"CN.SZ.000001","market":"CN.SZ","code":"000001",
  "trade_date":"2026-12-21","time_inferred":true,"price_divisor":100,
  "count":240,"start":0,
  "points":[
    {"index":0,"time":"09:30","price":10.0,"avg_price":10.0,"volume":100,
     "price_delta":1000,"avg_delta":10000,"volume_delta":10}
  ]
}
```

`index` 是 `start + i`；超过 239 的点 `time` 为 `null`。`price_delta/avg_delta/volume_delta` 为上游原始增量，
便于与协议/历史数据对账。

### 4.3 `GET /api/v1/history/intraday/{symbol}?date=YYYY-MM-DD`

历史分时（0x0feb 语义）。`date` 必填；过去日期 finalized，不随 TTL 重新回源。`data` 与当日分时同构
（`trade_date` 为请求日期，不输出 `start`）。`start`/`count` 对该资源不生效。

### 4.4 `GET /api/v1/history/minutes/{symbol}?date=YYYY-MM-DD`

历史分钟分时（0x0fb4 语义）。`date` 必填。历史日若 canonical `md.intraday_minute` +
`md.intraday_minute_meta` 完整（连续 240 点、有 `first_avg_increment_raw` 与 `pre_close`），直接离线组装，
`meta.source=="canonical"`、`observed_at/expires_at` 为 `null`；否则回退语义快照/上游并 finalize。
不完整的 canonical 日会被拒绝并回源，绝不返回半日。

```json
{
  "symbol":"CN.SH.600000","market":"CN.SH","code":"600000",
  "trade_date":"2026-12-18","pre_close":9.25,
  "time_inferred":true,"price_divisor":100,"count":240,
  "points":[{"index":0,"time":"09:30","price":10.0,"avg_price":10.0,
             "volume":100,"price_delta":1000,"avg_delta":0,"volume_delta":100}]
}
```

`pre_close` 是上游响应的原始 float32 值（不是由前收推算；除权日可能不同于前日收盘）。

## 5. 通用协议文档

<a id="generic-protocol-documents"></a>

### `POST /api/v1/documents/{codec-or-msg-id}`

覆盖注册表中的 **54 个通用数据协议**（`quotation.*`、`mac.*`、`ex.*`）。`{key}` 可以是 codec 名
（如 `quotation.Count`、`quotation.Finance`）或消息号（`0x044e`、`1102`，也接受十六进制 `44e`）。
仍复用原 `ExtraCodec` 的 parse→结构化文档→build 校验与 TTL；返回的是**命名字段 JSON**，不是原始 body hex。

请求体选一种 hex（可带空白，但必须偶数位）：

| 字段 | 含义 |
|---|---|
| `request_body_hex` | 完整的 TDX 业务 body，**包含**开头 2 字节 msg_id |
| `payload_hex` | msg_id 之后的业务字节（服务端补 msg_id 与 10 字节请求头） |
| `request_hex` | 旧抓包里的完整 `10B 请求头 + body`，会自动核对 body 长度与 msg_id |

```bash
# 0x044e quotation.Count：body = msg_id + <H>0 + <I>20261221
curl -s -X POST 'http://127.0.0.1:8080/api/v1/documents/0x044e' \
  -H 'Content-Type: application/json' \
  -d '{"request_body_hex":"4e04000065293501"}'
```

响应：

```json
{
  "data": {"protocol":"quotation.Count","msg_id":"0x044e","msg_id_numeric":1102,
           "document":{"count":5001}},
  "meta": {"request_id":"req-000012","server_time":"...","from_store":false,
           "refreshed":true,"finalized":false,"observed_at":"...","expires_at":"...",
           "source":"upstream","note":"..."}
}
```

`0x124a` 是 no-cache：每次都新鲜回源、不写 `serve.documents`；历史日期协议（如 `0x0fb5`）按
`date_policy` finalize；`0x1218` 的板块/资金流按原 tag 分流 TTL。完整消息覆盖见
[`schema/protocol_coverage.csv`](../schema/protocol_coverage.csv)。

**HTTP 入口不暴露的控制/流式通道**：旧的 `0x000d` 登录、`0x0004` 心跳、公告、文件列表/下载、服务器信息等
22 个控制/流式通道不映射为 HTTP 资源；它们仍属于兼容 Socket 入口与上游会话的一部分（Socket 入口按原协议
透传、不缓存；HTTP 入口只提供上面的 JSON / SSE API）。详见 `doc/data_flow.md` 与 README 的双入口说明。

## 6. SSE：`GET /api/v1/stream`

### 6.1 订阅参数

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `topic` | 是 | — | `intraday` 或 `klines` |
| `symbols` | 是 | — | 逗号分隔的标的，如 `CN.SH.600000,CN.SZ.000001`；也接受重复 `symbol=`；重复项去重。每连接最多 `--sse-max-symbols`（默认 20） |
| `interval_ms` | 否 | `--sse-interval-ms`（1000） | 服务端刷新/轮询节拍；须在 `--sse-min-interval-ms`..`--sse-max-interval-ms`（默认 250..60000） |
| `period` | 否 | `1d` | 仅 `klines`：同 K 线周期名 |
| `times`/`start`/`count`/`adjust` | 否 | 1/0/60/0 | 仅 `klines`：`count` 1..800；`adjust` 0..2 |
| `start`/`count` | 否 | 0/0 | 仅 `intraday`：`start` 0..65535；`count` 0..1000，0=完整序列 |
| `last_event_id` | 否 | — | 非浏览器客户端的备用；EventSource 会用 `Last-Event-ID` 请求头 |

```bash
curl -N 'http://127.0.0.1:8080/api/v1/stream?topic=intraday&symbols=CN.SH.600000,CN.SZ.000001&interval_ms=1000'
```

```javascript
const es = new EventSource(
  "http://127.0.0.1:8080/api/v1/stream?topic=intraday&symbols=CN.SH.600000&interval_ms=1000"
);
es.addEventListener("snapshot", e => {
  const m = JSON.parse(e.data);           // 完整状态：用 m.data 整体替换本地缓存
  render(m.symbol, m.data);
});
es.addEventListener("update", e => {
  const m = JSON.parse(e.data);           // m.mode === "append"
  appendPoints(m.symbol, m.data.points);  // m.data.count 是追加后的总点数
});
es.addEventListener("stream.error", e => showStale(JSON.parse(e.data)));
```

HTTP 响应头（200 后连接保持打开）：

```text
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache, no-transform
Connection: close
X-Accel-Buffering: no
X-Stream-Id: st-000001
```

无 `Content-Length`，由连接关闭定界；连接建立后先写 `retry: <ms>`（默认 3000），随后是业务事件。
每 `--sse-heartbeat-ms`（默认 15000）写一行**注释** `: heartbeat <server-time>`（不触发 EventSource
的业务事件）。Nginx 等反代必须保留 `X-Accel-Buffering: no` 且不要对 SSE 开 gzip，否则会积累不吐。
关闭或断开后，服务端在该连接的写失败时退出线程并停止轮询。

### 6.2 事件与载荷

所有业务事件有：

```text
event: <type>
id: <全局单调递增整数>
data: <单行 JSON>

```
`id` 用于排序/去重/观测，是进程内单调值；`retry:` 与注释没有 `id`。

**`stream.ready`**（连接第一个事件）：

```json
{"type":"stream.ready","stream_id":"st-000001","topic":"intraday",
 "symbols":["CN.SH.600000","CN.SZ.000001"],"interval_ms":1000,"heartbeat_ms":15000,
 "retry_ms":3000,"initial_state":"snapshot","last_event_id_received":null,
 "reconnect_policy":"full-snapshot on every reconnect; intraday update events are append-only point deltas; klines sends snapshots when the bar window changes",
 "server_time":"..."}
```
若请求带了 `Last-Event-ID`，`last_event_id_received` 回显该值；**不重放旧 delta**，随后仍先发完整 snapshot。

**`snapshot`**（每个标的初始一份；或数据无法用严格前缀扩展时）：

```json
{"type":"snapshot","topic":"intraday","symbol":"CN.SZ.000001",
 "data": { /* 与 REST 的 data 相同，见第 4 节 */ },
 "freshness": { /* 与 REST meta 同构；request_id 为流 ID */ }}
```

**`update`** 只在 `intraday` 且本次点数组是上一次的**严格前缀扩展**（追加新点、旧点完全没变）时发送：

```json
{"type":"update","topic":"intraday","symbol":"CN.SZ.000001","mode":"append",
 "data":{"count":243,"points":[/* 仅新增点 */]},
 "freshness":{...}}
```
客户端把 `points` 追加到本地数组，总长度以 `data.count` 为准。若前缀内任何已有点变了（改价、修订）、
点数变少或窗口滑动，则发送完整 `snapshot`，客户端整体替换即可。

**K 线的更新策略不同**：K 线响应是从旧到新排列的窗口，窗口成员相对最新柱（`start` 偏移）而变化；
新 bar 到来会把最旧 bar 从头部挤出，因此这不是尾部 append。`klines` 主题在 data 改变时直接发
新的 `snapshot`（不会发 `update`）。数量相同但 bar 值变化时也是 `snapshot`。

**`stream.error`**（连接内的可重试错误，不关闭流）：

```json
{"type":"stream.error","topic":"intraday","symbol":"CN.SZ.000001",
 "code":"upstream_disabled","message":"...","retryable":true,"server_time":"..."}
```
同一标的错误连续相同则去重，下一轮成功后会重新发一份 snapshot；流保持打开继续重试。
HTTP 层的参数/鉴权错误在 SSE 响应头之前以普通 JSON 4xx 返回，绝不建立流。

### 6.3 重连与容量

- EventSource 按 `retry` 自动重连；**每次(重)连接都先发 `stream.ready` + 每个标的一份完整 `snapshot`**。
  这使断线重连最终状态完整，不需要 delta replay。这是“快照优先”的明确设计，不是遗漏了 `Last-Event-ID`。
- 单连接最多 20 个标的（`--sse-max-symbols`），默认最多 64 条 SSE 流（`--sse-max-clients`）。满时在
  建立流之前返回 `503 {"error":{"code":"sse_capacity_exhausted",...}}` 并带 `Retry-After: 5`。
- 服务端没有针对每个客户端的无界事件队列：每个 SSE 连接是一个线程，按自己的 `interval_ms` 刷新
  并直接写 socket，写失败/超时（12s send timeout）即退出并计数归零。慢客户端拖住的是自己的线程，
  不会把上游请求堆积在共享队列里。
- `interval_ms` 的下限 250ms 是配置默认值，不是硬编码常量；它和 TTL 决定对上游的真实压力。
  TTL 内多次轮询只读状态库，过期后同一语义 key 的并发通过 `SemanticService` single-flight 最多回源一次。

## 7. 需求反馈

### `POST /api/v1/feedback`

把一条需求/痛点追加到 `--feedback-file`（默认 `data/feedback/requirements.jsonl`，每行一个 JSON）。

```json
{
  "role": "quant",
  "use_case": "浏览器里同时看 20 只自选股分时，断网恢复不能丢状态",
  "must_have": ["一连接多标的", "自动重连", "历史分钟可追溯"],
  "pain_points": "轮询慢，旧 TCP 协议不能直接用于浏览器",
  "contact": "",
  "consent_to_contact": false
}
```

`use_case` 必填（≤4000 字符）；`role` ≤64；`must_have` ≤20 条、每条 ≤200；`pain_points` ≤4000；
`contact` ≤200；`consent_to_contact` 默认 `false`。成功返回 `201` 和 `{data:{id:"fb-000001",received_at}}`；
存储失败返回 500 `feedback_storage_error`。**不要提交未经同意的个人信息**。

## 8. 错误码速查

| HTTP | `error.code` | 何时 |
|---:|---|---|
| 400 | `invalid_symbol` / `invalid_parameter` / `missing_parameter` / `invalid_date` | 参数或标的格式错误；`field` 指明字段 |
| 400 | `invalid_json` / `invalid_hex` / `missing_request_body` / `codec_mismatch` / `invalid_field` | 文档/反馈请求错误 |
| 404 | `not_found` / `codec_not_found` / `instrument_not_found` | 路由、codec、标的目录 |
| 405 | `method_not_allowed` | 路径存在但方法不对，带 `Allow` 头 |
| 413 | `request_body_too_large` | body > 2 MiB |
| 500 | `internal_error` / `invalid_document` / `feedback_storage_error` | 服务端/存储错误 |
| 502 | `data_unavailable` / `invalid_upstream_payload` | 上游回源/解析失败（fail closed，不返回过期数据） |
| 503 | `upstream_disabled` / `instrument_catalog_unavailable` / `sse_capacity_exhausted` | 离线缺数、缺目录、SSE 满 |

错误/成功都带 `meta.request_id`，把它连同 `server_time` 一起记录即可定位日志。

## 9. 最短可用流程

```bash
BASE=http://127.0.0.1:8080
curl -s "$BASE/healthz"
curl -s "$BASE/api/v1/meta" | python -m json.tool
curl -s "$BASE/api/v1/instruments?q=%E6%B5%A6%E5%8F%91&limit=5"
curl -s "$BASE/api/v1/klines/CN.SH.600000?period=1d&count=5"
curl -s "$BASE/api/v1/intraday/CN.SZ.000001"
curl -s "$BASE/api/v1/history/intraday/CN.SZ.000001?date=2026-12-18"
curl -s "$BASE/api/v1/history/minutes/CN.SH.600000?date=2026-12-18"
curl -N "$BASE/api/v1/stream?topic=intraday&symbols=CN.SH.600000,CN.SZ.000001&interval_ms=1000"
```

离线只读模式（`--no-upstream`）下，canonical 历史分钟与 finalized 快照仍可查；过期 live 返回 503
`upstream_disabled`，而不是拿旧快照冒充最新。
