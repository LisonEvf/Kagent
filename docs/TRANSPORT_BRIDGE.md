# 桌面传输层：Electron IPC + JSON-RPC over Python stdio

> 2026-12-25。旧 pywebview `js_api` 通道已移除；本文档描述 Electron 桌面与
> 浏览器回退共用的传输层。**RPC 是接口约定，bridge 是通道。**

## 一句话

前端仍只依赖 `ApiTransport`：`invoke()` 走语义 operation，`request()` 是迁移期的
HTTP 形状，`subscribe()` 收事件。Electron 里由 preload 用 IPC 调
`window.kagentDesktop.rpc(payload)`；main 把**同一份 JSON-RPC 请求**写到 Python
sidecar 的 stdin，再从 stdout 读回响应。Python 侧 `StdioBridge` 调
`BridgeHost → OperationRegistry → AppServices / 同进程 ASGI FastAPI`。

## 分层

```text
React UI
  └─ api.ts → ApiTransport
       ├─ HttpTransport   ← 浏览器开发 / pytest / curl：fetch + EventSource
       └─ BridgeTransport ← Electron 桌面：window.kagentDesktop.rpc
              │ JSON-RPC 2.0（ipcRenderer.invoke('kagent:rpc')）
              ▼
        Electron main（frontend/electron/main.cjs）
              │ stdin/stdout JSON Lines（一请求一行、一响应一行）
              ▼
        kagent/desktop.py（Python sidecar）
          StdioBridge → BridgeHost（后台事件循环 / 线程）
              ├─ OperationRegistry → AppServices（正式应用服务）
              ├─ route.call → httpx.ASGITransport → 旧 FastAPI 端点（无 socket）
              └─ stream.poll → stream_events（与 HTTP SSE 共用生成器）
```

## 文件

| 文件 | 作用 |
|---|---|
| `frontend/electron/main.cjs` | BrowserWindow、preload、单实例、CSP、spawn Python sidecar、补齐 pending 请求 |
| `frontend/electron/preload.cjs` | contextBridge 暴露 `window.kagentDesktop`（rpc / windowCmd / info / onMaximizeChange） |
| `frontend/src/transport/*` | `ApiTransport` 接口、HTTP/EIPC 两个实现、启动期选择 |
| `frontend/src/desktop.ts` | 对 preload 的薄封装；浏览器里安静退化 |
| `kagent/desktop.py` | Python sidecar 入口：ready 握手、stdio JSON-RPC、BridgeHost 生命周期 |
| `kagent/bridge_host.py` | JSON-RPC 分发、同进程 ASGI 路由、事件轮询缓冲 |
| `kagent/application/*` | 与传输无关的 AppServices / operation 校验 / 稳定错误 |

## JSON-RPC 协议

请求 / 响应仍是 JSON-RPC 2.0（和旧 WebView bridge 保持不变）：

```json
{"jsonrpc":"2.0","id":"rpc-1","method":"stock.get","params":{"code":"600000","chip_window":60}}
{"jsonrpc":"2.0","id":"rpc-1","result":{}}
{"jsonrpc":"2.0","id":"rpc-1","error":{"code":-32000,"message":"...",
 "data":{"code":"invalid_argument","status":400,"retryable":false}}}
```

除了 JSON-RPC，sidecar 在 stdout 还会发两种控制消息：

```json
{"type":"ready","protocolVersion":1,"edition":"local","machine_code":null,"version":"0.1.0","pid":123}
{"type":"fatal","message":"...","exitCode":2}
```

**stdout 只属于协议**：`desktop.run_backend()` 入口处把 `sys.stdout` 指向 stderr，
协议写原 stdout；第三方库/print 不会破坏按行分帧。Electron main 会忽略非 JSON
行并写入日志，但不会把它当响应。

### 并发

- main 每写一行就按 `id` 记 pending，响应按 `id` 回填 `ipcRenderer.invoke` 的 Promise；
  JSON-RPC 不保证返回顺序。
- Python `StdioBridge` 用 `ThreadPoolExecutor(max_workers=8)` 接行，`BridgeHost.rpc`
  自己把 ASGI 调用提交到后台事件循环；一个慢 LLM/慢路由不会堵住后续查询。
  注意这只是**传输层并发**，单条重计算仍受 Python/DuckDB 自身限制。
- 前端每个 RPC 自带超时（默认 30s，长调用更高）；main 额外保留 610s 兜底。
  前端超时后旧响应按 id 丢弃，不污染后续请求。

### 事件流

`BridgeTransport.subscribe()` 每 250ms 调一次 `stream.poll`：

```json
{"jsonrpc":"2.0","id":"...","method":"stream.poll","params":{"after":null}}
→ {"result":{"seq":0,"events":[]}}
```

- `after:null` 从当前进度开始，不回放旧告警；之后用返回的 `seq` 续传。
- 事件环形缓冲 1000 条；落后过多时旧帧丢失，客户端仍以最大 `seq` 续传。
- `stream_events` 与 HTTP `/api/v2/stream` **共用同一个生成器**；默认事件
  （alert/message/analysis/pulse）在 bridge 里映射为 `event:"message"`，
  命名事件保持 `tick.snapshot` / `market.snapshot`。
- 这是轮询桥，不是 WebSocket；1s tick 的频率足够，但高频逐笔推送不是它的强项。

## 启动与生命周期

1. `frontend/electron/main.cjs` 创建 `BrowserWindow`（先显示 `loading.html`），同时
   spawn `Kagent-backend.exe --edition <local|cloud>`，或开发态的
   `python -u -m kagent.desktop ...`；
2. Python `create_desktop_app()` 建 FastAPI app（local 可配本地 LLM；cloud 建机器码
   会话并关闭本地 LLM 配置路由）；
3. `BridgeHost(app, start_runtime=True).start(timeout=180)` 在后台线程进入 app
   lifespan（调度器、行情预热、监控照常启动）并建立 ASGI client；
4. 输出 ready → main 才载入 `dist/index.html`（或 `KAGENT_DEV_URL`）；
5. 前端 `initTransport()`：有 `window.kagentDesktop.rpc + windowCmd` 选 bridge，
   否则 HTTP；`window.__kagentTransportKind` 记录结果；
6. 页面关闭 → main `before-quit` 关闭 stdin → Python 读到 EOF 后
   `host.close()` / `stdout` 收尾（其中 lifespan 要停 scheduler / FastTicker / opentdxd）→
   main 最多等 15s；超时用 `taskkill /pid <后端> /T /F` 结束整个进程树，避免
   `tdx_server.exe` 成为孤儿继续锁住 `state.duckdb` → `app.exit(0)`。

源码态的浏览器开发仍然是 HTTP（`npm run dev` + `python run_backend.py 8000`）。
桌面开发（`npm run dev:desktop`）和打包版永远走 Electron bridge；不再有
`KAGENT_TRANSPORT` 开关。

## 迁移期 `route.call`

正式 `OperationRegistry` 现在只覆盖高频读取与纸面账户：

`app.get_mode`、`bootstrap.get`、`judgements.list`、`market.get`、`tick.get`、`stock.get`、
`action.get`、`paper.get`、`paper.run`、`paper.reset`、`ping`。

其余旧 `/api/v2/*` 端点继续走 `route.call`：

```json
{"jsonrpc":"2.0","id":"r2","method":"route.call",
 "params":{"method":"GET","path":"/api/v2/history","query":{"limit":"60"},"timeout_ms":20000}}
```

`BridgeHost` 用 `httpx.ASGITransport` 在**同进程**调用同一个 FastAPI app，只允许
`/api/`、`/health`、`/status`、`/cloud/` 前缀；不建 socket。云版的 `/cloud/v1/*`
账户/兑换也走这条；`ApiTransport.request()` 不再被前端直接 `fetch`。

## CSP 与浏览器回退

- `npm run build:electron` 设置 `KAGENT_ELECTRON_BUILD=1`，Vite 在构建时把
  `connect-src 'none'` 等 CSP meta 注入 `dist/index.html`；Electron 的加载路径是
  `file://.../dist/index.html`，资源 `base: './'`。
- 普通 `npm run build` **不**注入 CSP，供浏览器预览、Playwright、pytest 使用。
- 浏览器里没有 preload → `HttpTransport`，用 fetch + EventSource；Electron 里
  renderer 不能发起网络请求，所有出站由 Python 后端或 main 完成。

## 验证

```powershell
python -m pytest tests/test_desktop_backend.py tests/test_bridge_host.py `
  tests/test_application_registry.py tests/test_desktop_packaging.py -q
cd frontend
npm test
npm run typecheck
npm run build:electron
```

`tests/test_desktop_backend.py` 覆盖 stdio 分帧、无效 JSON、ready 握手与 cloud 缺地址
exitCode；`frontend/tests/transport.test.mjs` 覆盖 JSON-RPC 信封、错误、超时、
`stream.poll` 和 bridge/HTTP 选择；`tests/test_desktop_packaging.py` 钉住 Electron
安全配置、版本和资源布局。
