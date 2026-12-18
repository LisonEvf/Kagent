# 桌面壳：Windows WebView2 客户端

Kagent 的 Windows 客户端现在**只是一个 WebView 壳**：生成机器码 → 打开远程云端网关 →
提供窗口控制 API。行情请求、LLM 请求、账户余额与业务数据全部在云端网关
（`python -m kagent.cloud`，见 [`CLOUD.md`](CLOUD.md)）。

> 2026-12-18 起：原先「进程内 uvicorn + 本地前端 + opentdx」的本地后端已从 exe/打包清单里移除。
> exe 体积从 88 MB 降到 36 MB；不再带 FastAPI / uvicorn / opentdx / 前端产物。

## 形态

```
┌─ Kagent.exe（纯壳）───────────────────────────────┐
│  pywebview 无边框窗口（Edge WebView2）              │
│      │ https://<云端>/?kagent_machine=KAG-...       │
│      │ 机器码 = Windows 硬件指纹（%LOCALAPPDATA%）   │
│      └─ js_api: kagent_window / kagent_drag / ...   │
└─────────────────────┬──────────────────────────────┘
                      ▼
  云端网关：FastAPI + 原 Kagent API + 账户 / Token 账本
            /api/v2/*、/sse  ←→  opentdx / LLM provider
```

| 决策 | 原因 |
|---|---|
| **前端只留壳** | 业务、行情、LLM key 只在服务器；客户端升级只需发壳，不用把后端打进 exe |
| **机器码 = Windows 硬件指纹哈希** | 重装系统仍基本稳定；`%LOCALAPPDATA%\Kagent\machine.json` 记 first_seen。见 `kagent/machine_code.py` |
| **无边框窗口** | 没有系统标题栏，状态条兼作标题栏（可拖动），右上角是自绘的最小化/最大化/关闭 |
| **one-folder 打包** | one-file 每次启动解压上百 MB；one-folder 的 `_internal` 可见、排查方便 |
| 壳内只存 `machine.json` / `remote_url.txt` / `logs` | 在 `%LOCALAPPDATA%\Kagent\`；可写，不随安装目录只读而失败 |

## 首次使用：配置远程地址

```powershell
# 第一次带地址启动（会被记住，下次直接双击）
& ".\dist\Kagent\Kagent.exe" --remote-url https://你的云端网关

# 或者用环境变量（优先级：--remote-url > KAGENT_REMOTE_URL > 保存文件）
$env:KAGENT_REMOTE_URL = "https://你的云端网关"
& ".\dist\Kagent\Kagent.exe"
```

地址保存在 `%LOCALAPPDATA%\Kagent\remote_url.txt`。没有配置任何地址时不会起本地服务，
只弹一个提示框说明该带什么参数，退出码 3。

## 构建

```powershell
# 一条命令：构建前端（云端部署用，不进 exe）→ 图标 → PyInstaller 壳 → 冒烟
.\scripts\build_win.ps1

# 清干净重打 + 压成可分发 zip
.\scripts\build_win.ps1 -Clean -Zip

# 桌面态顶栏 / 窗口按钮 / logo 链接回归（需 5173 vite dev + 8000 后端在跑）
cd frontend
npm run check:desktop
```

产物在 `dist\Kagent\`：

```
Kagent.exe          双击启动（需先配 remote-url）
_internal\          Python 运行时 + pywebview / WebView2（不含 web/、不含 opentdx）
```

脚本仍会先 `npm run build` 生成 `frontend/dist`——那是给**云端网关**托管的页面 bundle，
不会进桌面壳（冒烟会断言 `_internal/web`、`_internal/opentdx` 不存在）。

> 需要：Python 3.11+、Node 18+（仅构建期）、Windows 10/11。
> 运行期另外需要 **Edge WebView2 Runtime**——Win10/11 系统自带（随 Edge 下发）。

## 参数

| 参数 | 作用 |
|---|---|
| `--remote-url <url>` | 指定云端网关地址并保存（之后双击可省） |
| `--debug` | 打开 WebView DevTools（调试用） |
| `-SkipFrontend` | 跳过 `npm run build`（构建脚本参数） |
| `-SkipInstall` | 不检查/安装 PyInstaller、pywebview |
| `-Clean` | 先删 `build\` 与 `dist\Kagent` |
| `-Zip` | 额外产出 `dist\Kagent-win64.zip` |

> `build_win.ps1` 以 **UTF-8 with BOM** 保存（Windows PowerShell 5.1 需要）。

## 运行与日志

```powershell
& ".\dist\Kagent\Kagent.exe" --remote-url https://your-cloud.example
& ".\dist\Kagent\Kagent.exe" --debug          # 加 DevTools
```

日志：`%LOCALAPPDATA%\Kagent\logs\desktop.log`。

## 机器码与充值

- 每次启动调用 `kagent.machine_code.ensure_machine_code()`：MachineGuid + 系统盘卷序列号 +
  CPU / BIOS 标识 → SHA-256 → `KAG-XXXX-XXXX-XXXX-XXXX`。写
  `%LOCALAPPDATA%\Kagent\machine.json`；拿不到硬件标识则退回随机 UUID。
- 壳把机器码拼到地址上：`https://<云端>/?kagent_machine=KAG-...`。前端启动时
  `POST /cloud/v1/activate` 换 HttpOnly 会话 cookie，随后从地址栏抹掉该参数。
- 在页面「更多 → 账户与充值」里可以复制机器码、查看 Token 余额 / 最近消耗、用充值码兑换 Token。
- 管理员按机器码加额、生成充值码、计费口径与全部接口：见 [`CLOUD.md`](CLOUD.md)。

## 排查

| 现象 | 看这里 |
|---|---|
| 弹「未配置远程后端地址」 | 用 `--remote-url https://...` 启动一次，或设 `KAGENT_REMOTE_URL` |
| 页面显示「无法连接 Kagent 云端」 | 远程地址可达吗？`GET <远端>/health`；机器码格式是否为 `KAG-XXXX-...`；激活请求是否 4xx |
| 页面 401 / 一直空 | 从桌面壳启动（带 `kagent_machine` 参数）；cookie 丢了就重启壳重激活 |
| 窗口不响应、关不掉 | 日志有没有 `window attached hwnd=...`（`WindowApi` 上挂对象引用会让 pywebview 递归注入不完） |
| 窗口起不来 / 白屏 | 日志；WebView2 Runtime 是否安装；远端是否可达 |
| 打包报缺模块 | `build\Kagent\warn-Kagent.txt`：核对 `kagent.spec` 的 hiddenimports / excludes |

### 已经踩过并修掉的坑

| 坑 | 现象 | 修法 |
|---|---|---|
| `js_api` 对象里存了 `Window` 引用 | 窗口能开但不响应、关不掉。pywebview 会递归遍历 js_api 属性 → 无限递归 | `WindowApi` 保持空壳，句柄放模块级；`test_js_api_object_holds_no_object_refs` 钉死 |
| 窗口拖不动 | `-webkit-app-region: drag` 对 WinForms+WebView2 无效 | 自绘拖动：JS 算增量 → `kagent_drag` → `_move_window`（下方） |
| pywebview `easy_drag` / `draggable` 坐标算错 | 窗口跳到指针处 / 拖一半不跟手 | 不用内置拖动 |
| 关窗进程残留 | 旧本地后端的 APScheduler 线程拖住解释器 | `closed` 事件里 `os._exit(0)`（壳内也保留兜底） |
| Night Ledger v6 改版后窗控被挤出 / 折行 | 1024–1180 折到第二行被决策带盖住；1181–1311、1500–1638 被 `overflow:hidden` 裁掉 | 桌面样式收归 `desktop.css` 最后 import；顶栏 48px 单行；宽度守卫提前 146px 并逐级收起来源/风控/仓位；`npm run check:desktop` 量 10 档宽度 |
| 本地后端时代的 `opentdx_protocol` 缺包 / 18 处写 `_internal/data` | 旧打包版才有的坑 | **已随本地后端一起移出壳**；旧的 `data_root()` 修复仍在，供云端 / 源码运行使用 |
| 壳里误带前端或后端 | 88 MB 的旧包 | `kagent.spec` 只收 webview + 壳；excludes 掉 api/live/opentdx/uvicorn/前端；构建冒烟断言 `_internal/web`、`_internal/opentdx` 不存在 |

### 拖动窗口是怎么做的

```
pointerdown（指针在顶栏矩形内，非按钮/链接）
  → pointermove（捕获阶段，指针拖出窗口也不丢）
  → rAF 合帧，把每帧增量 (dx, dy) 以 CSS 像素发给 Python
  → kagent_drag → _move_window：GetWindowRect 取当前位置 + 增量 → SetWindowPos
      （不改大小、不动 z 序、不抢焦点）
```

用增量而不是绝对坐标，任何坐标系差异（标题栏偏移、DPI、拖动起点）都不会放大成「窗口跳到别处」。
DPI 换算在 Python 侧（`GetDpiForWindow`）。

细节：双击顶栏空白 = 最大化/还原；最大化状态下开始拖动会先还原；
`.win-ctl`、页面里的按钮/输入框/链接不触发拖动。

### 窗口按钮（最小化 / 最大化 / 关闭）与顶栏宽度

窗口按钮是自绘的 `WindowControls`（浏览器里 `window.pywebview` 不存在 → 不渲染）。
Night Ledger v6 把顶栏改成 48px 并重写 ≤1180 的换行；桌面顶栏多 3 枚按钮
（46×3 + 8 = 146px），不扣这笔预算 `overflow:hidden` 会把按钮裁掉或折到决策带下面。
**桌面样式全部收在 `frontend/src/desktop.css`，并在 main.tsx 最后 import**：

- 顶栏固定 48px、恒单行（`flex-wrap:nowrap`）、`overflow:hidden`（打开「更多」时
  `:has(.mm-pop)` 放开）；三枚按钮 46×47 占满标题栏高度，`flex:0 0 auto`。
- v6 的「≤1499 收起次要 chip / 只留图标 / 收紧间距」在桌面提前到 ≤1745
  （1499 + 146）；再窄按优先级退场：≤1366 收起「来源」/异常数字、≤1190「风控」、≤1083「仓位」。
- 1024（窗口最小宽度）→ 1920+ 全部量过：`cd frontend && npm run check:desktop`。
  假 pywebview 桥在 Chrome 里渲染桌面态，逐宽度断言 48px 单行不溢出、三枚按钮
  `elementFromPoint` 命中自己、点击依次发 `minimize / toggle_maximize / close`、
  双击空白 `toggle_maximize`、拖动触发 `kagent_drag`、更多菜单不裁切、logo 链接热区正确。
- 真 exe 也通过 WebView2 CDP 验证过：最小化 `IsIconic`、最大化/还原、双击、1024 宽度
  三按钮可点、关闭退出；远程页面加载、机器码激活也一并在真 exe 上走过。

## 构建记录（可核对）

> `dist/` 在 `.gitignore` 里（不进 git），用 sha256 + git 版本核对本地产物。

| 项 | 值 |
|---|---|
| 构建时间 | 2026-12-18 10:03 |
| 源码版本 | `fe49e4f`（`feat/win-desktop-package`；前后端拆分、纯 WebView 壳 + 云端网关） |
| `Kagent.exe` sha256 | `9DE357F7CC538B5C024530200961E956F8C5288C3735000D98C7E0E42ABFD4D9` |
| `Kagent.exe` 大小 | 7,851,133 bytes（整套 `dist/Kagent` 36 MB，旧版 88 MB） |
| `Kagent-win64.zip` | 18,588,421 bytes；sha256 `4131E27FF4AE503900654D99B621B0CEF28ED7A28808DC19BD32925E90ACF927` |
| 构建命令 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_win.ps1 -Clean -Zip -SkipInstall` |
| 冒烟 | 壳里没有 `_internal/web` / `_internal/opentdx`（断言通过）、WebView2 绑定在包；真 exe `--remote-url http://127.0.0.1:8081` 启动：硬件机器码 `KAG-0DF1-78B6-CBD0-1CD9` 落盘、页面激活成功（cookie 会话，`/cloud/v1/me` 同机器码）、`app--desktop` 与三窗控在、WM_CLOSE 退出；云端侧 Playwright：未激活 `/api` 401 → 带机器码激活 → 菜单「账户与充值」→ 管理员按机器码加 5,000 → 充值码兑换 1,500 → 余额 6,500 |

**上一版 exe 是 2026-12-18 09:11 的**（`b7d12cf`，sha256 `CA88…DD8E`，88 MB，还带本地后端）。本版是前后端拆分后的第一个纯壳包。
