# 桌面客户端：本地 agent + WebView2

第二轮拆分（2026-12-18）后，Windows `Kagent.exe` 是一个**自带完整 agent 的本地客户端**，
不再只是远程页面的壳：

- **本地**：原 Kagent FastAPI app、前端 bundle、opentdx、APScheduler、agent、记忆，
  以及**个人 workspace**（`%LOCALAPPDATA%\Kagent\data`）。每个 Windows 用户一份，
  多台机器 / 多个用户之间不会共享 holdings 等个人数据。
- **云端**：`python -m kagent.cloud` 只提供公共行情 API、LLM 转发与机器计费控制面。
  上游 LLM key 只在服务器；客户端以前端界面不提供模型配置，只凭机器码激活的 token
  调用云端多源中转（按优先级 failover），模型由服务器选。
  详见 [`CLOUD.md`](CLOUD.md)。

> 2026-12-18 中午的「纯 WebView 壳 + 云上全量后端」是短命的中间形态（36 MB 壳）。
> 当天第二轮拆分把 agent 收回客户端后，产物恢复为 ~88 MB 的完整本地 app 包。

## 形态

```
┌─ Kagent.exe（本地 agent + 前端 + WebView2）──────────────┐
│  python 进程内 uvicorn（127.0.0.1:<临时端口>）              │
│     ├─ 完整 Kagent app（/api/v2/*、本地 /cloud/v1 透视桥）  │
│     ├─ 前端 static：_internal/web（本地托管）               │
│     └─ 本地 workspace：%LOCALAPPDATA%\Kagent\data          │
│  ┌─ pywebview 无边框窗口（Edge WebView2）────────────────┐  │
│  │  http://127.0.0.1:<port>/?kagent_machine=KAG-...    │  │
│  │  js_api: kagent_window / kagent_drag / ...           │  │
│  └──────────────────────────────────────────────────────┘  │
└──────────┬───────────────────────────────────────────────┘
           │ 启动时 POST <gateway>/cloud/v1/activate → token + llm_model
           │ LLM 调用 → <gateway>/api/llm/v1/* 或 /api/stream
           │ /cloud/v1/* → 本地桥带 Bearer → <gateway>/cloud/v1/*
           ▼
  云网关（无个人状态）：/api/v2/ 公共行情 + /api/llm/v1/ LLM 转发 + /cloud/v1/ 账户/计费 + /admin
```

| 决策 | 原因 |
|---|---|
| **agent 回到客户端** | 个人数据不再放云上共享文件/全局缓存；持仓 / 回单 / 自选 / 决策 / 记忆天然按 Windows 用户隔离 |
| **LLM 仍由云端转发（多源中转）** | API key 不下发、前端没有模型配置入口；所有 agent LLM 调用（新旧两套协议）都走 `/api/llm/v1/*` 或 `/api/stream`。云端 `llm_sources` 可配多条上游，按 priority failover，按 usage 扣机器 Token |
| **本地前端 / 本地 app 仍单端口** | 传 `server_url=http://127.0.0.1:<port>`，前端相对路径 `/api/v2/*` 不变；`cloud.ts` 的同源 `/cloud/v1/*` 由本地透视桥转给云 |
| **机器码 = Windows 硬件指纹哈希** | 只用于机器计费 / 激活，不再做业务数据隔离；`machine.json` 记 first_seen（`kagent/machine_code.py`） |
| **无边框窗口** | 没有系统标题栏，状态条兼作标题栏，右上角是自绘最小化 / 最大化 / 关闭 |
| **one-folder 打包** | one-file 每次解压更慢；one-folder 的 `_internal` 可排查，zip 分发 |

## 首次使用：配置网关地址

```powershell
# 第一次带地址启动（会记住，下次直接双击）
& ".\dist\Kagent\Kagent.exe" --remote-url https://你的云端网关

# 环境变量（优先级：--remote-url > KAGENT_REMOTE_URL > remote_url.txt）
$env:KAGENT_REMOTE_URL = "https://你的云端网关"
& ".\dist\Kagent\Kagent.exe"
```

地址存 `%LOCALAPPDATA%\Kagent\remote_url.txt`。没有地址时不会起本地 agent，只弹提示框，
退出码 3。地址虽叫 `remote-url`，实际是**云网关**（行情/LLM/账户），不是整个工作台页面。

### 一次启动会发生什么

1. 生成 / 读取机器码 → `POST <gateway>/cloud/v1/activate`，拿机器会话 token 与 `llm_model`；
2. `client_cloud.apply_session_llm_settings()`：本地 `settings_store` 写：
   - `llm_provider=openai`，`llm_base_url=<gateway>/api/llm/v1`，`llm_api_key=<机器 token>`；
   - `llm_gateway_url=<gateway>`、`llm_gateway_auth_token=<机器 token>`（旧 `LLMClient` 的 `/api/stream` 也走云）；
3. `start_backend()` 起本地 agent（`create_app(..., serve_frontend=True, client_cloud=True)`）；
4. 等 `/health` 就绪，WebView 加载 `http://127.0.0.1:<port>/?kagent_machine=<机器码>`；
5. 前端 `cloud.ts` 调同源 `/cloud/v1/activate` → 本地透视桥转发到云；随后 `me` / `usage` /
   充值码等也走桥。窗口「更多 → 账户与充值」与拆分前一致。

**前端不再提供模型配置**：顶栏「模型」按钮、`Ctrl+,` 快捷键和 LLM 设置弹窗均已移除；
客户端发来的 model 不参与路由。模型 / provider / key 只在云 `/admin → 上游 LLM 负载`
的多源来源表里配置，改完即热生效。

激活失败（网关不可达 / 返回非 200）时弹窗并退出码 4，不会起本地服务。
本地 agent 首次启动含行情预热 / APScheduler 补算，窗口可能要等几十秒才出现。

## 本地 workspace 在哪里

- 冻结态：`%LOCALAPPDATA%\Kagent\data\`（`kagent/paths.py::data_root()`）；
  `data_root()` 按 Windows 用户隔离，**不再有云端 share**。`machine.json`、
  `remote_url.txt`、`logs\` 在 `%LOCALAPPDATA%\Kagent\` 上层。
- 源码态：仓库 `data/`。可用 `KAGENT_DATA_DIR` / `KAGENT_DATA_ROOT` 指到临时目录做 e2e。
- 个人状态：`settings/holdings.json`、`fills.json`、`watchlist.json`、
  `settings/pool*`、`settings/llm.json`、归档 / 复盘 / memory 等，全部只在本机。
- 本客户端首次启动的 LLM plumbing 配置由云激活写入 `settings/llm.json`（前端不暴露）；
  **上游 key 不在本地**。

## 构建

```powershell
# 一条命令：构建前端 → 图标 → PyInstaller（完整本地 app）→ 冒烟
.\scripts\build_win.ps1

# 清干净重打 + 压成可分发 zip
.\scripts\build_win.ps1 -Clean -Zip

# 桌面态顶栏 / 窗口按钮回归（需 5173 vite dev + 8000 后端在跑）
cd frontend
npm run check:desktop
```

产物 `dist\Kagent\`：

```
Kagent.exe           本地 agent 入口（同进程起 uvicorn + WebView2）
_internal\web\       本地前端 bundle（必须随包）
_internal\opentdx\   行情库 + opentdx_protocol（必须随包）
_internal\kagent\scanner_core\config\  scanner.yaml / thresholds.yaml
_internal\...        Python 运行时、uvicorn、pywebview/WebView2、agent 依赖
```

需要：Python 3.11+、Node 18+（构建期）、Windows 10/11 + Edge WebView2 Runtime。
`kagent.spec` 已恢复 pre-split 的完整包清单，并额外显式带 `kagent/client_cloud`、
`kagent/scanner_core/config`（区间扫描 job 缺 scanner.yaml 会注册失败）。

## 参数

| 参数 | 作用 |
|---|---|
| `--remote-url <url>` | 指定云网关地址并保存 |
| `--debug` | 打开 WebView DevTools（调试用） |
| `-SkipFrontend` | 跳过 `npm run build`（构建脚本参数） |
| `-SkipInstall` | 不检查/安装 PyInstaller、pywebview |
| `-Clean` | 先删 `build\` 与 `dist\Kagent` |
| `-Zip` | 额外产出 `dist\Kagent-win64.zip` |

`build_win.ps1` 以 **UTF-8 with BOM** 保存（Windows PowerShell 5.1 需要）。

## 运行与日志

```powershell
& ".\dist\Kagent\Kagent.exe" --remote-url https://your-cloud.example
& ".\dist\Kagent\Kagent.exe" --debug          # DevTools
```

- 日志：`%LOCALAPPDATA%\Kagent\logs\desktop.log`。启动后会有
  `desktop local agent → 127.0.0.1:<port>` 与 `window attached hwnd=...`。
- 本地健康：`GET http://127.0.0.1:<port>/health`；端口是临时随机，不占 8000。
- 账户接口：本地 `/cloud/v1/*`（由桥转云，需桌面进程里有 `client_cloud` 会话）。

## 机器码与账户

- `ensure_machine_code()`：MachineGuid + 系统盘卷序列号 + CPU/BIOS → SHA-256 →
  `KAG-XXXX-XXXX-XXXX-XXXX`，写 `%LOCALAPPDATA%\Kagent\machine.json`。
- 页面右上「更多 → 账户与充值」显示机器码 / Token 余额 / 累计消耗 / 充值码兑换。
- 管理员按机器码加额、生成充值码、计费口径与接口见 [`CLOUD.md`](CLOUD.md)。

## 排查

| 现象 | 看这里 |
|---|---|
| 弹「未配置远程后端地址」 / 退出码 3 | 用 `--remote-url https://...` 启动一次，或设 `KAGENT_REMOTE_URL` |
| 弹「无法连接云端网关」 / 退出码 4 | 地址可达？`GET <gateway>/health`；`/cloud/v1/activate` 是否 4xx；云网关是否已更新为精简版 |
| 页面显示「无法连接 Kagent 云端」且提示 `HTTP 422` | 本地 `/cloud/v1/activate` 桥接失败：确认 `client_cloud.install_client_cloud_bridge` 的 `request: Request` 注解能在模块 globals 解析（`from __future__ annotations` 要顶层 import `Request`） |
| 页面 401 / 账户一直 loading | 本地桥是否装（`create_app(client_cloud=True)`）；云 token 是否过期；`GET <gateway>/api/v2/market` 带 token 是否 200 |
| 窗口白屏 / 连不上 | 看 `desktop.log` 是否在等后端；`/health` 是否 200；`_internal/web/index.html` 是否随包 |
| LLM 回退成模板、日志出现 `localhost:8000/api/stream 404` | 本地 `settings_store` 没被激活写入 `llm_gateway_url` / `llm_gateway_auth_token`，旧 `LLMClient` 还在打本地 8000 |
| LLM 返回 402 / 429 | 机器 Token 余额不足 / 云端上游并发上限；去 `/admin` 充值或调并发 |
| 窗口不响应、关不掉 | 日志有没有 `window attached hwnd=...`；`WindowApi` 上挂对象引用会让 pywebview 递归注入不完 |
| 打包报缺模块 | `build\Kagent\warn-Kagent.txt`，核对 `kagent.spec` hiddenimports / excludes |
| 区间扫描 job 注册失败，缺 `scanner.yaml` | `kagent.spec` 的 datas 要带 `kagent/scanner_core/config` |
| `--distpath` 被占用 / 终端 cwd 在 dist\Kagent | 打包到 `dist\_Kagent_client_new` 再清空旧 `dist\Kagent` 的子项拷回（目录本身 cwd 占用时清不掉） |

### 已经踩过并修掉的坑

| 坑 | 现象 | 修法 |
|---|---|---|
| `js_api` 对象里存 `Window` 引用 | 窗口能开但不响应、关不掉。pywebview 递归遍历 js_api | `WindowApi` 保持空壳，句柄放模块级；`test_js_api_object_holds_no_object_refs` 钉死 |
| 窗口拖不动 / 用 pywebview 内置拖动乱飞 | `-webkit-app-region: drag` 无效 / 坐标被当绝对屏幕坐标 | 自绘拖动：JS 增量 → `kagent_drag` → `_move_window`（下方） |
| 关窗进程残留 | APScheduler 线程拖住解释器 | `closed` 事件 / `window closed` 后 `os._exit(0)` |
| 冻结态写进 `_internal/data`，升级丢数据 | 旧代码 `Path(__file__).../data` | 统一 `data_root()` → `%LOCALAPPDATA%/Kagent/data`；`test_no_data_paths_derived_from_dunder_file` |
| 本地后端 `opentdx_protocol` 缺包 | 打包后一取数就 ModuleNotFoundError | `collect_all("opentdx")` + `collect_all("opentdx_protocol")`；冒烟数 `_internal\opentdx` 文件 |
| 本地后端打包缺 uvicorn 子模块 / 前端 | 直接 500 / 白屏 | restored spec 的 hiddenimports + `datas=web`；冒烟断言 `_internal/web/index.html` |
| `client_cloud` 的桥收到 422 `missing query: request` | FastAPI 把 `request: Request` 当 query 参数 | 模块顶层 `from fastapi import Request`（`from __future__ annotations` 下局部 import 无法解析） |
| `LLMClient` 仍打 localhost:8000 | 云拆分后只有 `providers.build_provider` 接云；旧 streamProxy 没接 | 云端加 `/api/stream`（同一 `MeteredProvider` + 同一上游）；激活时写 `llm_gateway_url/auth_token` |
| 桌面 `timeout_s=300` 保存报错 | 默认 300 但 `merge_payload` 上限 120 | 放宽到 600（`settings_store.py`） |
| 顶栏按钮被挤掉 / 换行 / 被 `overflow:hidden` 裁掉 | v6 顶栏 48px 单行 + 桌面多 146px 窗控 | `frontend/src/desktop.css` 最后 import；宽度守卫提前 146px 按优先级收起；`npm run check:desktop` 10 档宽度 |

### 拖动窗口是怎么做的

```
pointerdown（指针在顶栏矩形内，非按钮/链接）
  → pointermove（捕获阶段，指针拖出窗口也不丢）
  → rAF 合帧，把每帧增量 (dx, dy) 以 CSS 像素发给 Python
  → kagent_drag → _move_window：GetWindowRect 取当前位置 + 增量 → SetWindowPos
      （不改大小、不动 z 序、不抢焦点）
```

用增量而非绝对坐标（标题栏偏移 / DPI / 起点都不会放大成「窗口跳到别处」）；DPI 换算
在 Python 侧（`GetDpiForWindow`）。双击顶栏空白 = 最大化/还原；最大化状态开始拖动会先
还原；`.win-ctl`、按钮 / 输入框 / 链接不触发拖动。

### 窗口按钮与顶栏宽度

窗口按钮是自绘 `WindowControls`（浏览器里没有 `window.pywebview` → 不渲染）。v6 把
顶栏改成 48px；桌面多 3 枚按钮（46×3 + 8 = 146px），所以宽度守卫提前 146px 逐级收起
来源 / 风控 / 仓位；`frontend/src/desktop.css` 最后 import，`npm run check:desktop`
逐宽度断言 48px 单行不溢出、三枚按钮可点、更多菜单不裁切等。
真 exe 也通过 WebView2 CDP 验证：窗口 / 按钮可点、最小化 / 最大化 / 关闭、本地 agent
加载、机器活账桥、LLM 转发（见下）。

## 构建记录（可核对）

> `dist/` 在 `.gitignore` 里，用 sha256 + git 版本核对本地产物。

| 项 | 值 |
|---|---|
| 构建时间 | 2026-12-18 15:12 |
| 源码版本 | `3bacf15`（`feat/win-desktop-package`；多源上游 LLM 中转 + 前端移除模型配置；构建后只改文档/冒烟脚本） |
| `Kagent.exe` sha256 | `0A04F9DBE80773277A54DD99038AB3E31BB7271570E138929834C20E76D5E80A` |
| `Kagent.exe` 大小 | 27,938,625 bytes |
| `dist/Kagent` 大小 | 88.24 MB（含 web + opentdx + 完整 agent） |
| `Kagent-win64.zip` | 60,006,615 bytes；sha256 `FFF146A310AC02F2275EE97E0B09502559277B700557C7DBE2867144E1ACB55F` |
| 构建命令 | `python -m PyInstaller --noconfirm --clean --distpath dist\_Kagent_client_new kagent.spec` → 清空旧 `dist\Kagent` 子项后拷回 → `Compress-Archive`（本次旧客户端正在运行，只有 `Kagent.exe` 被占用：把旧 exe 改名移到 `logs/` 后放入新 exe，其它文件与原新构建逐字节一致） |
| 冒烟 | 离线：`_internal/web/index.html`、`_internal/opentdx` 37 文件、`_internal/kagent/scanner_core/config/scanner.yaml`、WebView2 Core DLL 均在；真 exe 启动 → 本地窗口加载（`.topline` / 3 窗控）→ 前端无模型按钮、`Ctrl+,` 无设置弹窗 → 云 `/api/v2/llm/test` 经多源 failover 成功（先连死端口来源失败，切换 `好源-B`；`usage.source=好源-B`）→ `/cloud/v1/me` 本地桥显示余额并扣 22 tokens。`tests/test_cloud_split.py` 11 例、cloud suite 29 例、`npm test` 31 例通过；`npm run build` 通过 |
