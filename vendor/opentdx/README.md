# vendored opentdx C++ 行情服务

来源：`C:\Users\Lison\Desktop\EvfWorkSpace\opentdx`，分支 `unify/dual-server`，
commit `5812523`（2026-12-26 复制）。MIT License，见同目录 `LICENSE`。

只带运行所需部分：

- `cpp_server/src/`、`cpp_server/third_party/`、`cpp_server/build.ps1`
- `bin/tdx_server.exe` + `bin/duckdb.dll`（本机 LLVM-MinGW 构建）
- `doc/`、`schema/protocol_coverage.csv`、`schema/snapshot_policy.csv`（只读参考）

## 本仓库补丁

1. `--no-http`：只启动 TDX Socket 兼容口，不绑定 HTTP/SSE 端口，保留
   Kagent 本地桌面版的最小暴露面。`--no-socket` 与 `--no-http` 不能同时给。
2. `mini_json.hpp::json_quote` 做完整 UTF-8 校验：非法字节、overlong、代理区、
   >U+10FFFF 和 NUL/控制字节统一降级为 `?`；MAC 行情的中文名是 GBK 原始字节，
   原实现直接写 `serve.documents` 会让 DuckDB 以 `Invalid unicode` 拒绝整份
   文档（0x122e/0x122d 的 K 线、分时及 0x1218 所属板块）。原始字节仍在
   `*_hex` 字段里，协议重建优先使用 `*_hex`，Socket 响应不变。
3. `codecs_mac_series.cpp::parse_market_tail` 的 `name` 展示字段做同样的
   UTF-8 安全处理（双保险；`name_hex` 保留）。
4. `build.ps1` 默认输出到 `../bin`，与 Python 侧 `binary_path()` 对齐。
5. 原生结构化 Socket 应答（Kagent 侧）：Socket 请求 msg `0x7FFE` 包裹一条
   原始请求帧，服务端以 `TDXJ` + uint32 长度 + JSON envelope 返回已解析的
   `document_json`；`SemanticService::handle_extra(..., structured_only=true)`
   跳过 `codec.build`，回源后也用内存中的解析结果应答（不再次回读/重建）。
   该路径与旧 TDX 帧 Socket 共用同一端口，未覆盖的协议继续走旧帧。

## 重建

```powershell
.\vendor\opentdx\cpp_server\build.ps1
```

需要 PATH 中有支持 C++17 的 `g++`（当前使用 Martin Storsjö LLVM-MinGW），
`bin/duckdb.dll` 已随仓库提供。重建产物：`bin/tdx_server.exe`。

Kagent 默认以 `--no-http --quiet` 启动它（语义缓存模式，TTL 统一 1 秒），
由 `kagent/data/opentdxd.py` 管理生命周期；实时行情、canonical 批量入库、
区间扫描与历史回补现在都经它取数（D16-21 起不再有 Python 直连旁路）。
