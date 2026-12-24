# 桌面客户端：本地 agent + WebView2

> **2026-12-24 两版本收敛**：现在只打两个包——`local`（无后端、可自行配置 LLM）与
> `cloud`（当前分支的云端网关版，LLM 由后端管控）。两者共用本地 agent / 前端 /
> tdxview 数据库；构建用 `scripts\build_win.ps1 -Edition local|cloud`，产物分别在
> `dist\Kagent-local` / `dist\Kagent-cloud`。以下描述中的「桌面客户端」默认指
> `cloud` 版；`local` 版没有远端地址、机器码与账户入口，LLM 入口在「更多 → 模型接入」。
> 完整对照见 [`EDITIONS.md`](EDITIONS.md)。

第二轮拆分（2026-12-18）后，Windows `Kagent.exe` 是一个**自带完整 agent 的本地客户端**，
不再只是远程页面的壳：

- **本地**：原 Kagent FastAPI app、前端 bundle、opentdx、APScheduler、agent、记忆，
  以及**个人 workspace**（`%LOCALAPPDATA%\Kagent\data`）。每个 Windows 用户一份，
  多台机器 / 多个用户之间不会共享 holdings 等个人数据。
- **Sub2API 直连（当前）**：桌面端把硬件机器码直接作为 `Authorization: Bearer` 调
  Sub2API 的 OpenAI 兼容 `/v1/chat/completions`。不交换激活 token；Sub2API 第一次
  见到合法机器码自动建一个 0 元账户。客户端不获取、不配置模型：请求里的占位
  `model=kagent-auto` 由 Sub2API 的 `kagent_machine.model` 后端覆盖。
  `python -m kagent.cloud` 保留为可选的旧云网关 / 公共行情 API（见 [`CLOUD.md`](CLOUD.md)）。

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
           │ 机器码直连 → Authorization: Bearer KAG-...（无激活交换）
           │ LLM → <sub2api>/v1/chat/completions（客户端 model=占位，后端覆盖）
           │ /cloud/v1/me → 本地桥带机器码 Bearer → <sub2api>/v1/usage
           ▼
  Sub2API：用户/API Key 自动开户 + 余额/用量 + /v1 LLM 分发（机器账户 model 后端分配）
```

| 决策 | 原因 |
|---|---|
| **agent 回到客户端** | 个人数据不再放云上共享文件/全局缓存；持仓 / 回单 / 自选 / 决策 / 记忆天然按 Windows 用户隔离 |
| **LLM 走 Sub2API（直连）** | 机器码就是 `Authorization: Bearer` API Key；Sub2API 首次见码自动建 0 元账户。客户端没有模型配置入口，占位 model 由 `kagent_machine.model` 后端覆盖；旧 `LLMClient` 也改走同一个 OpenAI 兼容 provider（不再用 `/api/stream`） |
| **本地前端 / 本地 app 仍单端口** | 传 `server_url=http://127.0.0.1:<port>`，前端相对路径 `/api/v2/*` 不变；`cloud.ts` 的同源 `/cloud/v1/*` 由本地透视桥转给云 |
| **机器码 = Windows 硬件指纹哈希** | Sub2API 的机器账户 API Key / 身份（不交换激活 token）；不再做业务数据隔离；`machine.json` 记 first_seen（`kagent/machine_code.py`） |
| **无边框窗口** | 没有系统标题栏，状态条兼作标题栏，右上角是自绘最小化 / 最大化 / 关闭 |
| **one-folder 打包** | one-file 每次解压更慢；one-folder 的 `_internal` 可排查，zip 分发 |

## 首次使用：配置网关地址

```powershell
# 第一次带地址启动（会记住，下次直接双击）
& ".\dist\Kagent-cloud\Kagent-cloud.exe" --remote-url https://你的云端网关

# 环境变量（优先级：--remote-url > KAGENT_REMOTE_URL > remote_url.txt）
$env:KAGENT_REMOTE_URL = "https://你的云端网关"
& ".\dist\Kagent-cloud\Kagent-cloud.exe"
```

地址存 `%LOCALAPPDATA%\Kagent\remote_url.txt`。没有地址时不会起本地 agent，只弹提示框，
退出码 3。地址虽叫 `remote-url`，实际是 **Sub2API 地址**（LLM / 账户）；本地 agent 与
个人 workspace 仍在本机。

### 一次启动会发生什么

1. 生成 / 读取机器码，`client_cloud.begin_session(remote, machine_code)` **只建本地会话**，
   不请求 `/cloud/v1/activate`、不带 cookie；
2. `apply_session_llm_settings()`：本地 `settings_store` 写：
   - `llm_provider=openai`，`llm_base_url=<sub2api>/v1`，`llm_api_key=<机器码>`；
   - `llm_model=kagent-auto`（内部占位，客户端不需要真实模型）；
   - 清空旧 `llm_gateway_url/token`；
3. `start_backend()` 起本地 agent（`create_app(..., serve_frontend=True, client_cloud=True)`）；
4. 等 `/health` 就绪，WebView 加载 `http://127.0.0.1:<port>/?kagent_machine=<机器码>`；
5. 前端 `cloud.ts` 只把机器码记进 `sessionStorage` 并移除参数，**不发激活请求**；账户弹窗
   的 `/cloud/v1/me` 由本地桥用机器码 Bearer 调 Sub2API `/v1/usage`（显示 USD 余额 +
   累计 tokens）。「更多 → 账户与余额」。

**前端不再提供模型配置**：顶栏「模型」按钮、`Ctrl+,` 快捷键和 LLM 设置弹窗均已移除；
客户端发来的占位 model 由 Sub2API 对机器账户统一覆盖为后端配置的
`kagent_machine.model`。模型 / provider / key 只在 Sub2API 后端配置。

启动阶段不做网络激活；机器码非法或本地 LLM plumbing 写入失败会弹窗并退出码 4。
Sub2API 不可达时窗口照常起，LLM 调用会失败、账户弹窗报无法连接。
本地 agent 首次启动含行情预热 / APScheduler 补算，窗口可能要等几十秒才出现。

## 本地 workspace 在哪里

- 冻结态：`%LOCALAPPDATA%\Kagent\data\`（`kagent/paths.py::data_root()`）；
  `data_root()` 按 Windows 用户隔离，**不再有云端 share**。`machine.json`、
  `remote_url.txt`、`logs\`、`webview\`、`backend_port.txt` 在 `%LOCALAPPDATA%\Kagent\` 上层。
  `webview\EBWebView\` 是持久 WebView profile（localStorage 告警已读/折叠偏好落这里）；
  `backend_port.txt` 记住首启选到的本地后端端口，让下次启动仍是同一 origin。
- 源码态：仓库 `data/`。可用 `KAGENT_DATA_DIR` / `KAGENT_DATA_ROOT` 指到临时目录做 e2e。
- 个人状态：`settings/holdings.json`、`fills.json`、`watchlist.json`、
  `settings/pool*`、`settings/llm.json`、归档 / 复盘 / memory 等，全部只在本机。
- 本客户端启动的 LLM plumbing 配置由直连会话写入 `settings/llm.json`（api_key 为本机
  机器码；真实模型由 Sub2API 分配）；**上游 key 不在本地**。

## 构建

```powershell
# 一条命令：构建前端 → 图标 → PyInstaller → 冒烟（main 默认 local；cloud 分支默认 cloud）
.\scripts\build_win.ps1 -Edition local

# 云端网关版
.\scripts\build_win.ps1 -Edition cloud -Clean -Zip

# 桌面态顶栏 / 窗口按钮回归（需 5173 vite dev + 8000 后端在跑）
cd frontend
npm run check:desktop
```

产物 `dist\Kagent-<edition>\`（local / cloud）：

```
Kagent-<edition>.exe 本地 agent 入口（同进程起 uvicorn + WebView2）
edition.txt          版本标记（local / cloud），重命名目录后仍能识别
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
| `-Edition local|cloud` | 选择打包版本（main 默认 local，cloud 分支默认 cloud） |
| `-SkipFrontend` | 跳过 `npm run build`（构建脚本参数） |
| `-SkipInstall` | 不检查/安装 PyInstaller、pywebview |
| `-Clean` | 先删 `build\Kagent-<edition>` 与 `dist\Kagent-<edition>` |
| `-Zip` | 额外产出 `dist\Kagent-<edition>-win64.zip` |
| `-NoWarehouse` | 不随包 canonical 数据库（仅临时排查，不是发布包） |

`build_win.ps1` 以 **UTF-8 with BOM** 保存（Windows PowerShell 5.1 需要）。

## 运行与日志

```powershell
& ".\dist\Kagent-cloud\Kagent-cloud.exe" --remote-url https://your-cloud.example
& ".\dist\Kagent-cloud\Kagent-cloud.exe" --debug          # DevTools
```

- 日志：`%LOCALAPPDATA%\Kagent\logs\desktop.log`。启动后会有
  `desktop local agent → 127.0.0.1:<port>` 与 `window attached hwnd=...`。
- 本地健康：`GET http://127.0.0.1:<port>/health`；端口是临时随机，不占 8000。
- 账户接口：本地 `/cloud/v1/*`（由桥转云，需桌面进程里有 `client_cloud` 会话）。

## 机器码与账户

- `ensure_machine_code()`：MachineGuid + 系统盘卷序列号 + CPU/BIOS → SHA-256 →
  `KAG-XXXX-XXXX-XXXX-XXXX`，写 `%LOCALAPPDATA%\Kagent\machine.json`。
- 页面右上「更多 → 账户与余额」显示机器码 / Sub2API USD 余额 / 累计 tokens。
- 机器码直连 Sub2API；首次出现时自动建 0 元用户 + API Key。管理员在 Sub2API 后台按该
  账户（用户名即机器码）充值，或在 Sub2API 管理端「兑换码」生成余额码，在
  「更多 → 账户与余额 → 兑换码」兑换（本地桥 → `/v1/kagent/redeem`）。
- Kagent 启动后每 20s 向 Sub2API 发 `/v1/kagent/heartbeat`；本地 `/api/v2/*` 的 GET
  行情数据请求每 5s 批量上报 `/v1/kagent/telemetry`。Sub2API 管理端「行情监控」页
  （`/admin/kagent-monitor`）显示在线设备、请求次数/报错/成功率/平均与 P95 响应时间、
  接口排行、最近错误和 30 分钟趋势（内存保留 24h，重启清零）。
- 不再使用旧 Kagent `/cloud/v1/activate` 或旧云网关充值码。

## 排查

| 现象 | 看这里 |
|---|---|
| 弹「未配置远程后端地址」 / 退出码 3 | 用 `--remote-url https://...` 启动一次，或设 `KAGENT_REMOTE_URL` |
| 弹「无法初始化 Sub2API 机器码会话」 / 退出码 4 | 机器码格式是否 `KAG-XXXX-...`；`settings_store` 写入是否失败；此步不访问网络 |
| 页面显示「无法连接 Kagent 云端」 | `cloudBootstrap` 只做机器码格式校验；检查 URL 的 `kagent_machine` 参数是否合法 |
| 账户一直 loading / 401 | 本地桥调 `<sub2api>/v1/usage` 是否可达；机器码是否被 Sub2API 自动开户（应见 0 元用户）；看 `desktop.log` |
| 窗口白屏 / 连不上 | 看 `desktop.log` 是否在等后端；`/health` 是否 200；`_internal/web/index.html` 是否随包 |
| LLM 回退模板 / 404 | 看 `desktop.log` 的请求 host：应为 `<sub2api>/v1/chat/completions`，`Authorization: Bearer <机器码>`，model=`kagent-auto`；旧 `LLMClient` 已走 OpenAI adapter，不应再有 `/api/stream` |
| LLM 返回余额不足 / 429 | Sub2API 用户（机器账户）余额不足 / 被限流；去 Sub2API 后台给该机器码账户充值或调查询量 |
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
| `LLMClient` 仍打 localhost:8000 | 云拆分后只有 `providers.build_provider` 接云；旧 streamProxy 没接 | 直连 Sub2API 后 `LLMClient()` 走 `OpenAICompatibleLLMAdapter`（同一 `/v1/chat/completions`）；旧云网关的 `/api/stream` 仅历史保留 |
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
| 构建时间 | 2026-12-18 21:49 |
| 源码版本 | `6355faa`（`feat/win-desktop-package`；行情请求遥测 + 设备心跳 + 兑换码兑换） |
| `Kagent.exe` sha256 | `667102E1E66B60F9F5C1936BFE87D818FC82CD01069790234E034A6289F94CAC` |
| `Kagent.exe` 大小 | 27,970,121 bytes |
| `dist/Kagent` 大小 | 88.27 MB（含 web + opentdx + 完整 agent） |
| `Kagent-win64.zip` | 60,038,377 bytes；sha256 `EDDAA5B0E16E57D71066F330C1D52CD314697885D04EBB04CCFBF2DBFAB2F2CB` |
| 构建命令 | `python -m PyInstaller --noconfirm --clean --distpath dist\_Kagent_client_new kagent.spec` → 清空旧 `dist\Kagent` 子项后拷回 → `Compress-Archive` |
| 冒烟 | 真 Sub2API + 真 exe：心跳 200、`/v1/kagent/telemetry` 上报后管理端「行情监控」显示在线设备 1 / 请求 58 / 成功率 100% / 平均 1370ms / P95 10049ms；`/v1/kagent/redeem` 用管理员生成的 10 USD 兑换码，账户 50→60；Kagent「账户与余额→兑换码」再兑 10 USD，60→70 并显示「已到账 $10.00」。`vue-tsc` / `vite build`、Kagent `npm test` 32、相关 pytest 21、Go `go build ./...` 与 kagentmonitor/handler/middleware 单测通过 |

### 2026-12-19 发布前遍历修补

- **打包运行期依赖**：不再把 `numpy / pandas / pyarrow` 列入 `kagent.spec` 的 excludes，
  并补进 `pyproject` 运行期依赖；`build_win.ps1` 在 PyInstaller 后检查三者在
  `_internal` 里确实存在。此前冻结 exe 的区间扫描 / 分钟复盘 / 量能结构 /
  多日推演全部 `No module named 'pandas'`。
- **冷启动建议加载态**：`action` 未回来时 `StanceBar` 显示「加载中…」/失败可重试，
  不再用 `deriveStance(undefined)` 冒充「只确认不开新仓 / 上限 60%」。action 请求
  改用 60s 预算（首算实测 ~20–28s，默认 20s 正好会被 abort）。
- **WebView 存储与端口**：`private_mode=False` + 固定 `storage_path`，本地端口首次
  随机、之后复用（`backend_port.txt`），localStorage（告警已读/历史、折叠偏好）
  跨重启保留；不再在 `%TEMP%` 每次泄漏一个 `tmp*/EBWebView` profile。
- **单实例**：`Local\Kagent.Desktop.SingleInstance` 命名 Mutex，二次启动唤起已有
  窗口并退出，不再出现两个本地后端共用同一数据目录。
- **Esc / 键盘可达性**：个股页按 Esc 只关顶层弹窗/菜单，不再连带退出个股；
  更多菜单弹层关闭后焦点回到触发按钮；使用 `useDismiss` 的浮层统一加
  `aria-modal`、打开时送焦点、Tab 焦点圈定在浮层内。
- **其它**：区间扫描默认按 `meta.trade_date`（不再周末默认今天）；搜索支持
  `XD/XR/DR` 简称与全称表（`names.json` 随包），`贵州茅台` 可命中 600519；
  16:30 三档预案节点展示 `playbook.next_day_plan` / 明日观察位 / 验证要点，
  并如实标注结构化三档尚未产出；回补提示等后台状态而非直接说「已启动」；
  `iv_scan` 补进 trigger owners；exe 写版本资源；成功构建（未签名）。

| 项 | 值 |
|---|---|
| 构建时间 | 2026-12-19 02:10（工作区基于 `9ff9b9d` + 发布前修复） |
| `Kagent.exe` 大小 / sha256 | 34,446,802 bytes / `578887c36e5a2c721198a6cecfdc3b7d826912262473338743138c1939942fac` |
| `dist/Kagent` 大小 | 221.08 MB（新增 numpy/pandas/pyarrow ~133MB） |
| `Kagent-win64.zip` | 112,766,857 bytes；sha256 `90893bdc56f6c2cca56c5c5bdf9dd3426b7e2b81324b5b8bcaa9038cf5215278` |
| 文件版本 | 0.1.0；FileDescription / ProductName / CompanyName 已写入；**Authenticode 仍未签名** |
