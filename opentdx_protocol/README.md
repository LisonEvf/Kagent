# opentdx_protocol — 通达信 MAC 协议纯协议层

字节 ↔ 结构化记录的编解码；**只管协议**。

## 它是什么 / 不是什么

| 是 | 不是 |
|---|---|
| request 的 `parser.serialize()` → bytes | 不持有 socket / 连接池 |
| response bytes → `parser.deserialize()` → dict | 不重试、不选服、不心跳 |
| 字段位表（`FieldBit` / `PresetField`） | 不做缓存、不落盘、不判定新鲜度 |
| 常量枚举（`MARKET` / `PERIOD` / `ADJUST` / …） | 不含 HTTP / FastAPI |

一句话：它不 import `opentdx`，也不 import `tdx_gateway`——可单独安装、单独移植。

```
opentdx_protocol/
├── const.py            常量 / 枚举（MARKET PERIOD ADJUST BOARD_TYPE SORT_TYPE ...）
├── bitmap.py           字段位定义 FieldBit / PresetField / PresetField 组合
├── help.py             小工具（日期/枚举换算）
├── log.py
├── enums/              ChangeUpType / IndustryCode / RecentIndicator
├── parser/
│   ├── baseParser.py   BaseParser（serialize/deserialize） + register_parser
│   └── mac_quotation/  18 个行情命令 parser（SymbolQuotes/SymbolBar/...）
└── compliance/
    ├── __init__.py     build_vector_parsers() / jsonable()
    └── golden_frames.json  15 个真实抓包向量（请求/响应字节 + 期望解码结果）
```

## 用法

```python
from opentdx_protocol.parser.mac_quotation import SymbolQuotes
from opentdx_protocol.bitmap import PresetField
from opentdx_protocol.const import MARKET

p = SymbolQuotes([(MARKET.SZ, "000001")], PresetField.COMMON + PresetField.HANDICAP)
req_bytes = p.serialize()               # 发给服务器
rows      = p.deserialize(resp_bytes)   # 解析响应 body
```

## 一致性测试（golden frames）

`compliance/golden_frames.json` 由 `tools/capture_protocol_golden.py` 从真实
服务器抓取，每条向量：

```json
{"name": "quotes_handicap", "parser": "SymbolQuotes",
 "request_hex": "...", "response_hex": "...", "expected": {...}}
```

`tests/test_protocol.py` 逐个验证：
- `parser.serialize().hex() == request_hex`（逐字节）
- `jsonable(parser.deserialize(response)) == expected`

**这份向量是不依赖 Python 的契约**：以后用 Go/Rust 重写协议层，
只要对同一份字节向量跑过，就能确认实现正确。

重建向量（需要能连通达信服务器）：

```bash
python tools/capture_protocol_golden.py
```

## 兼容旧路径

迁移之前的所有 import 路径保留为 shim：

```python
from opentdx.parser.mac_quotation import SymbolQuotes   # → opentdx_protocol 里的同一个类
from opentdx.const import MARKET
```

`opentdx/const.py`、`opentdx/utils/{bitmap,help,log}.py`、`opentdx/enums/**`、
`opentdx/parser/**` 都只是 `from opentdx_protocol... import *`。
新代码请用 `opentdx_protocol.*` 路径。

## 边界（留给上层）

- 网络（transport、选服、心跳）→ `opentdx.client`
- 高层 API（`stock_kline` / `stock_quotes_fields` …）→ `opentdx.tdxClient`
- 采集/缓存/存储/HTTP → `tdx_gateway`
