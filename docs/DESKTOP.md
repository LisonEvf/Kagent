# Electron 桌面客户端：主进程 + Python agent sidecar

> 2026-12-25 起，桌面外壳从 pywebview 切换为 Electron 45。Web 栈同步升级到
> React 19 + Vite 7 + Lightweight Charts 5.4。旧的 pywebview / `WindowApi` /
> `bridge.html` / JS 自绘拖窗代码已删除，不再作为回退路径。

## 形态

```text
┌─ Kagent-local.exe / Kagent-cloud.exe（Electron 45）──────────────────────────┐
│ Electron main（frontend/electron/main.cjs）                                   │
│  · BrowserWindow: frame:false, contextIsolation, sandbox, no nodeIntegration  │
│  · preload: window.kagentDesktop = rpc / windowCmd / info / maximize 事件     │
│  · 生命周期、单实例、CSP、DevTools、后端子进程管理                            │
└──────────────┬────────────────────────────────────────────────────────────────┘
               │ ipcRenderer.invoke('kagent:rpc') → stdin/stdout JSON Lines
               ▼
┌─ Kagent-backend.exe（PyInstaller one-folder，独立 Python 3.11+ 进程）─────────┐
│ kagent/desktop.py → StdioBridge → BridgeHost（后台事件循环，进入 app lifespan）│
│   ├─ OperationRegistry → AppServices（高频读取 / 纸面账户）                    │
│   ├─ route.call → httpx.ASGITransport → 旧 FastAPI /api/v2/*（进程内，无端口） │
│   ├─ stream.poll → stream_events（tick / market / message，环形缓冲）          │
│   ├─ 数据网关（SemanticClient → 本机 opentdxd 方法级 RPC）+ catalog（DuckDB/Parquet）  │
│   └─ opentdxd 子进程：C++ 多上游调度，--no-http，仅回环随机 Socket 端口       │
└──────────────────────────────────────────────────────────────────────────────┘
```

Electron main 不承载业务规则，也不监听端口；Python 后端进程内不再启动 uvicorn。
Python 后端会随 lifespan 启动/回收 vendor 的 `opentdxd` C++ 子进程，它只绑定
`127.0.0.1` 的随机 TDX Socket 兼容端口（HTTP/SSE 关闭；见 `docs/DATA_LAYER.md`）。
两个版本（local / cloud）都使用同一个 Electron 壳与同一个 Python 入口，差别只在
启动参数与是否建立 Sub2API 机器码会话。

## 为什么改用 Electron

- 桌面窗口和浏览器版本由应用锁定，视觉、Canvas 图表和调试行为稳定；
- renderer 有 Electron 的 `sandbox` + `contextIsolation` + CSP 硬边界，preload
  只暴露白名单方法，与 tdxview 的安全模型对齐；
- 原生拖窗区（`-webkit-app-region: drag`）、最大化状态事件、单实例、菜单与后续
  自动更新都有成熟能力；
- React 19 / Vite 7 / Lightweight Charts 5.4 与 tdxview 同步，前端依赖和图表
  API 不再落后一代。

## 启动流程

1. Electron `app.requestSingleInstanceLock()` 保证只跑一个壳；第二实例唤起已有窗口。
2. main 解析 edition：`--edition` > `KAGENT_EDITION` > exe 名 / `edition.txt` > local。
3. main 先创建无边框窗口并加载 `electron/loading.html`，同时 spawn Python 后端：
   - 开发态：`python -u -m kagent.desktop --edition <edition>`（cwd 仓库根）；
   - 打包态：`resources/backend/Kagent-backend.exe --edition <edition>`。
4. 后端起完后输出 `{"type":"ready",...}`；main 才把 `frontend/dist/index.html`
   （或 `KAGENT_DEV_URL`）载入窗口。cloud 版把 ready 里的机器码以
   `?kagent_machine=...` 加到页面 URL，前端启动后记入 sessionStorage 并从地址栏移除。
5. 页面首次调用 `initTransport()` 时检测到 `window.kagentDesktop.rpc`，选
   `BridgeTransport`（JSON-RPC 2.0）；浏览器里没有 preload 时回退 `HttpTransport`。
6. 关闭窗口触发 `before-quit` → 关闭后端 stdin → 等待退出（**15s** 超时后
   用 `taskkill /T /F` 结束整个后端进程树，连同 opentdxd）→ `app.exit(0)`。
   后端在 stdin EOF 后关闭 BridgeHost / lifespan；给足收尾时间是为了避免
   提前 kill Python 后留下孤儿 `tdx_server.exe` 锁住 `state.duckdb`。

后端启动预热（live warm、调度器追赶、复盘补算）可能耗时数十秒：main 的等待上限
是 300 秒；`kagent.desktop` 调 `BridgeHost.start(timeout=180)`，超过就给 fatal，不会
静默白屏。

## 窗口与安全

- `BrowserWindow`：1480×920，最小 1024×640，`frame: false`；无系统标题栏，顶栏兼作
  标题栏，右侧保留自绘最小化/最大化/关闭按钮。
- renderer 拖窗区域：`.app--desktop .topline { -webkit-app-region: drag; }`；按钮、
  链接、输入、菜单及其子节点都标 `no-drag`。最大化/还原由 main 的
  `maximize` / `unmaximize` 事件发给 preload，`WindowControls` 据此换图标。
- `webPreferences`：`preload` + `contextIsolation: true` + `nodeIntegration: false`
  + `sandbox: true`；`setWindowOpenHandler` 拒绝新窗口；`will-attach-webview` 被拦截；
  `will-navigate` 仅允许当前页 / 本地开发地址。
- 生产构建的 `index.html` 注入与 tdxview 相同的 CSP：
  `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; ...;
  connect-src 'none'; object-src 'none'; form-action 'none'`。构建命令是
  `npm run build:electron`（设置 `KAGENT_ELECTRON_BUILD=1`）；普通 `npm run build`
  不注入，留给浏览器预览 / Playwright。
- preload 只暴露 `window.kagentDesktop`：
  `rpc(payload)`、`windowCmd(cmd)`、`info()`、`onMaximizeChange(cb)`。
  renderer 不能 require、读写文件或 spawn；所有业务调用经 JSON-RPC 白名单。
- 本地版页面不允许发起网络请求（CSP），唯一出站由 Python 后端完成：opentdx TCP、
  用户配置的 OpenAI 兼容 LLM，以及显式开启的云会话。cloud 版的账户 / 兑换请求
  走 `ApiTransport`（bridge 或 HTTP），不再由页面直接 fetch。

## 数据与日志目录

| 内容 | 位置 |
|---|---|
| Python 个人 workspace / 历史 / 设置 | `%LOCALAPPDATA%\Kagent\data`（沿用 `kagent.paths`） |
| Electron profile（localStorage / 缓存） | `%LOCALAPPDATA%\Kagent\electron` |
| Electron 主进程日志 | `%LOCALAPPDATA%\Kagent\logs\desktop.log` |
| Python 后端 stderr | `%LOCALAPPDATA%\Kagent\logs\backend.log` |
| 随包只读资源 | `dist\Kagent-<edition>\resources\app.asar`、`resources\backend\` |

旧 pywebview 的 `%LOCALAPPDATA%\Kagent\webview` 不再使用，无法直接复用其 localStorage；
数据目录里的业务状态（持仓、记忆、设置等）不受影响。

## 开发

```powershell
# 默认：Vite 热更新 + Electron 壳 + Python sidecar（不需要 8000 端口）
.\start.ps1

# 等价的手动命令
cd frontend
npm install
npm run dev:desktop

# 只跑浏览器调试（旧路径，保留）
python run_backend.py 8000
cd frontend && npm run dev
```

`npm start` 会启动 Electron 加载已构建的 `frontend/dist`，并用系统 Python 拉起后端；
适合不开 Vite 的本地桌面调试。`--debug` 或 `KAGENT_DESKTOP_DEBUG=1` 打开 DevTools。

要求：**Python ≥ 3.11**、**Node ≥ 22.12**（Vite 7 / Electron 45 的硬要求）。首次
`npm install` 后，`scripts/ensure-electron.cjs` 会检查并下载 Electron 运行时（npmmirror
优先，GitHub 兜底），缓存位于 `frontend/.cache/electron`。

## 构建

```powershell
.\scripts\build_win.ps1 -Edition local -Clean
.\scripts\build_win.ps1 -Edition cloud -Clean -Zip
```

流程：

1. `frontend`：`npm run build:electron` → React 19/Vite 7 产物（带 CSP，资源相对路径）；
2. `scripts/make_icon.py`：256px 母图生成 16–256 多尺寸 `assets/kagent.ico`；
3. PyInstaller：入口 `kagent/desktop.py` → `dist/backend/Kagent-backend/Kagent-backend.exe`
（one-folder；含 Python、DuckDB、schema、canonical Parquet、`vendor/opentdx/bin`）；
4. electron-builder：`--win dir` → `dist/electron/win-unpacked`（`Kagent-<edition>.exe`，
   `resources/app.asar`，`resources/backend`）；
5. 脚本移动到 `dist/Kagent-<edition>/`，写 `edition.txt`，再做结构冒烟。

最终目录示例：

```text
dist/Kagent-local/
  Kagent-local.exe                    Electron 主程序
  edition.txt
  resources/
    app.asar                          dist + electron/main/preload + package.json
    backend/
      Kagent-backend.exe              Python sidecar
_internal/                      Python / duckdb / vendor/opentdx/bin / data / schema ...
```

不再有 `_internal/web` 和 `bridge.html`：前端只从 `app.asar` 的 `dist/` 加载，Python
后端的 `serve_frontend` 在桌面态恒为 `False`。

## 两个发行版

- **local**：不连远端；`--edition local`。用户在「更多 → 模型接入」维护本地 LLM 配置，
  写入 `data/settings/llm.json`。
- **cloud**：首次用 `Kagent-cloud.exe --remote-url https://...`（或
  `KAGENT_REMOTE_URL`）；Electron 把地址转发给 sidecar，sidecar 建立机器码会话并写入
  `data/settings/llm.cloud.json`，不覆盖本地版配置。agent 与个人数据仍在本地。

## 故障排查

| 现象 | 检查 |
|---|---|
| 窗口停在“正在启动”随后报错 | `logs\backend.log` 是否 Python 启动失败 / 缺依赖；main 的超时是 300s |
| 找不到 `Kagent-backend.exe` | 构建是否执行到 PyInstaller + electron-builder；`resources/backend` 是否被 extraResources 带上 |
| cloud 弹“未配置远程后端地址” | 传 `--remote-url`，或设 `KAGENT_REMOTE_URL` / `remote_url.txt` |
| 页面白屏 / CSP 报错 | 必须用 `npm run build:electron` 构建；普通 `npm run build` 无 CSP 但用于浏览器预览 |
| 窗口拖不动 | `.topline` 是否仍是 `-webkit-app-region: drag`；交互控件是否被误标 drag |
| 关闭后仍有 `Kagent-backend.exe` | 看 `desktop.log` 的 before-quit / child exit；超时由 main 强杀兜底 |
| `ELECTRON_RUN_AS_NODE` 让 exe 退化成 Node | 用 `frontend/scripts/launch-electron.cjs` 启动（会删除该环境变量） |

## 验证

```powershell
python -m pytest tests/test_desktop_backend.py tests/test_bridge_host.py `
  tests/test_editions.py tests/test_desktop_packaging.py -q
cd frontend
npm run typecheck
npm run build:electron
npm test
```

Electron 冒烟（真实壳 + 真实 Python sidecar + 构建产物）：

```powershell
cd frontend
npm run build:electron
$env:KAGENT_ELECTRON_SMOKE_SCREENSHOT = "..\var\electron-smoke.png"
$env:KAGENT_ELECTRON_SMOKE_RESULT = "..\var\electron-smoke.json"
node scripts/launch-electron.cjs .
```

smoke 结果里的 `page.transport` 必须是 `"bridge"`、`page.desktop` 为 `true`；同时可
从截图确认顶栏窗口按钮、三栏布局和 CSS 在沙箱 renderer 中正常。
