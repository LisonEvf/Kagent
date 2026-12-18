# 桌面应用：把 Kagent 打包成 Windows 程序

双击一个 `Kagent.exe` 就能用，不需要装 Python、Node，也不需要开浏览器点两个服务。

## 形态

```
┌─ Kagent.exe（一个进程）─────────────────────────────┐
│  pywebview 无边框窗口（Edge WebView2）              │
│      │ 加载 http://127.0.0.1:<自动端口>/            │
│  ┌───▼───────────────────────────────────────────┐  │
│  │  uvicorn（守护线程，进程内）                   │  │
│  │  后端 API + 托管前端静态产物                   │  │
│  └───────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────┘
```

几个刻意的取舍：

| 决策 | 原因 |
|---|---|
| 后端跑在**进程内线程** | 双进程在 PyInstaller 下容易出现孤儿进程、`sys.executable` 指向 exe 自身；同进程后「关窗 = 退进程 = 后端停」 |
| 端口**自动分配** | 不和已在跑的开发后端（8000）抢端口 |
| **无边框**窗口 | 没有系统标题栏，状态条兼作标题栏（可拖动），右上角是自绘的最小化/最大化/关闭 |
| **one-folder** 打包 | one-file 每次启动解压上百 MB（8~15 秒），而且 `__file__` 指向临时目录——写进去的数据下次启动就没了 |
| 数据写 `%LOCALAPPDATA%\Kagent` | 安装目录只读也能用；升级换 exe 不丢历史 |

## 构建

```powershell
# 一条命令：构建前端 → 生成图标 → PyInstaller → 冒烟检查
.\scripts\build_win.ps1

# 清干净重打 + 压成可分发 zip
.\scripts\build_win.ps1 -Clean -Zip

# 桌面态顶栏 / 窗口按钮回归（需 5173 的 vite dev + 8000 后端在跑）
cd frontend
npm run check:desktop
```

产物在 `dist\Kagent\`：

```
Kagent.exe          双击启动
_internal\          依赖（Python 运行时、opentdx、web/ 前端产物…）
```

首次构建会自动 `pip install pyinstaller pywebview`，并做一次 `npm run build`。

> 需要：Python 3.11+、Node 18+（仅构建期）、Windows 10/11。
> 运行期另外需要 **Edge WebView2 Runtime**——Win10/11 系统自带（随 Edge 下发）。
> 万一没有，装一下微软的 Evergreen Runtime 即可。

## 参数

| 参数 | 作用 |
|---|---|
| `-SkipFrontend` | 跳过 `npm run build`（前端已构建时用） |
| `-SkipInstall` | 不检查/安装 PyInstaller、pywebview |
| `-Clean` | 先删 `build\` 与 `dist\Kagent` |
| `-Zip` | 额外产出 `dist\Kagent-win64.zip` |

> 脚本以 **UTF-8 with BOM** 保存。Windows PowerShell 5.1 会按系统 ANSI 码页读无 BOM
> 脚本，中文注释会被解成乱码并破坏语法；BOM 是让它在 5.1 和 7 下都能跑的代价最小的做法。

## 运行

```powershell
& ".\dist\Kagent\Kagent.exe"

# 想看控制台输出 / 加 DevTools（调试用）
& ".\dist\Kagent\Kagent.exe" --debug
```

日志在 `%LOCALAPPDATA%\Kagent\logs\desktop.log`。

## 数据放在哪

| 内容 | 位置 |
|---|---|
| 行情缓存、每日快照、判断历史、自选、持仓、回单、LLM 配置 | `%LOCALAPPDATA%\Kagent\data\` |
| 程序本体（只读） | 安装目录 `_internal\` |
| 日志 | `%LOCALAPPDATA%\Kagent\logs\` |

想把数据放到别处（比如同步盘），设环境变量 `KAGENT_DATA_DIR` 即可：

```powershell
$env:KAGENT_DATA_DIR = "D:\KagentData"
& ".\dist\Kagent\Kagent.exe"
```

源码运行时这些路径**不变**，仍是仓库下的 `data/`——桌面化改造没有改变开发体验
（见 `kagent/paths.py`）。

## 排查

| 现象 | 看这里 |
|---|---|
| 窗口起不来 / 白屏 | `_internal\web\index.html` 是否存在；`%LOCALAPPDATA%\Kagent\logs\desktop.log` 里的 traceback |
| 窗口不响应、关不掉 | 看日志有没有 `window attached hwnd=...`：**没有**说明 JS 桥接没注入完（`WindowApi` 上挂了对象引用会被 pywebview 无限递归，见下） |
| 打不开页面但进程在 | 端口被挡（公司防火墙）、WebView2 Runtime 缺失 |
| 打包报缺模块 | `build\Kagent\warn-Kagent.txt`：把缺的名字加进 `kagent.spec` 的 `hiddenimports` |
| 按字符串加载的 agent 模块漏了 | 不用手改 spec——`kagent/agents/registry.py:modules()` 会自动被 spec 读取 |

### 几个已经踩过并修掉的坑

打包和桌面化过程中遇到的、值得记下来的问题（都已修复并有测试兜住）：

| 坑 | 现象 | 修法 |
|---|---|---|
| `js_api` 对象里存了 `Window` 引用 | 窗口能开，但**不响应、关不掉**，进程残留。pywebview 会递归遍历 js_api 的属性生成 JS 桥接，`Window` 又指回 API 对象 → 无限递归 | `WindowApi` 保持空壳，句柄/关闭标记全放模块级；`tests/test_desktop_packaging.py::test_js_api_object_holds_no_object_refs` 钉死 |
| 窗口**拖不动** | 状态条标了 `-webkit-app-region: drag` 却毫无反应 | 该属性只对 Chromium 自己的应用窗口生效，WinForms+WebView2 直接忽略；改为自绘拖动（见下） |
| pywebview `easy_drag` 拖动乱飞 | 手指在标题栏中间按下，窗口左上角跳到指针处 | 它把指针的页面坐标当窗口绝对坐标；不用它 |
| pywebview `draggable` 拖动不跟手 | 拖到一半就不动了 | 实测它给 Python 的 x/y **减掉了指针在元素内的偏移**（拖 80px 请求只走 64px），且把物理像素又乘了一次 DPI；不用它 |
| 产物 5.5 GB | 开发机上的 torch / transformers / sklearn 等被 PyInstaller 钩子间接拖进来 | `kagent.spec` 里显式排除整条科学计算/AI 链路 → **85.9 MB** |
| 关窗后进程残留 | 后端线程里的 APScheduler 拖住解释器退出 | `closed` 事件里 `os._exit(0)` |
| 脚本在 Windows PowerShell 5.1 下乱码报错 | 无 BOM 的 UTF-8 被按 GBK 读，中文注释把语法吃掉 | `build_win.ps1` 存成 **UTF-8 with BOM** |
| Night Ledger v6 改版后窗口按钮被挤出 / 折行 | 1024–1180 顶栏折行，三枚按钮掉到第二行被决策带盖住；1181–1311、1500–1638 右侧被裁，最小化/关闭点不到 | 桌面样式收归 `desktop.css` 且最后 import：顶栏恒 48px 单行；宽度守卫提前 146px 并逐级收起来源/风控/仓位；`npm run check:desktop` 量 10 档宽度 |
| 打包版后端起不来：`ModuleNotFoundError: opentdx_protocol` | 窗口能开，日志里只有一条 import traceback。opentdx 12-15 把协议实现拆成了独立包，`opentdx.*` 兼容层是 `import *`，PyInstaller 不跟 | `kagent.spec` 里 `collect_all("opentdx_protocol")`（旧 opentdx 没有此包时 try/except 跳过） |
| 首启后 `_internal\data` 多出 10 MB | 冻结态把 cache/live、cache/history、settings、holdings 等写进安装目录（升级换 exe 即丢）；`data_root()` 没覆盖到 | 18 个模块的 `Path(__file__).parents[2] / "data"` → `data_root()`；`calibration_store_path` / `JUDGEMENT_PATH` / `CALENDAR_FILE` 三个 CWD 相对默认值也改绝对；`test_desktop_packaging.py` 钉死 |

### 拖动窗口是怎么做的

标题栏（= 顶部状态条）拖动由自己实现，链路是：

```
pointerdown（指针在状态条矩形内）
  → 监听 pointermove（捕获阶段，指针拖出窗口也不丢）
  → rAF 合帧，把每帧增量 (dx, dy) 以 CSS 像素发给 Python
  → kagent_drag → _move_window：GetWindowRect 取当前位置 + 增量 → SetWindowPos
      （不改大小、不动 z 序、不抢焦点）
```

为什么要"量当前位置再加增量"而不是"直接设到某个坐标"：那样任何坐标系差异
（标题栏偏移、DPI、拖动起点）都会被放大成"窗口跳到别处"。增量法只会让窗口
走和手指一样的距离，不会错位。DPI 换算放在 Python 侧（`GetDpiForWindow`），
因为那里拿得到窗口所在显示器的真实缩放。

细节：双击状态条空白处 = 最大化/还原；最大化状态下开始拖动会先还原；
`.win-ctl`（窗口按钮）与页面里的按钮/输入框不触发拖动。

### 窗口按钮（最小化 / 最大化 / 关闭）与顶栏宽度

窗口按钮是自绘的 `WindowControls`（浏览器里 `window.pywebview` 不存在 → 不渲染）。
Night Ledger v6 把顶栏改成 48px 并重写了窄屏换行；桌面顶栏多 3 枚按钮
（46×3 + 8 = 146px），若不扣这笔预算，`overflow:hidden` 会把按钮裁掉或把它折到
决策带下面。**桌面样式全部收在 `frontend/src/desktop.css`，并在 main.tsx 最后 import**：

- 顶栏固定 48px、恒单行（`flex-wrap:nowrap`）、`overflow:hidden`（打开「更多」时
  `:has(.mm-pop)` 放开）；三枚按钮 46×47 占满标题栏高度，`flex:0 0 auto`。
- v6 的「≤1499 收起次要 chip / 只留图标 / 收紧间距」在桌面提前到 ≤1745
  （1499 + 146）；再窄按优先级退场：≤1366 收起「来源」（及异常数字）、
  ≤1190 收起「风控」、≤1083 收起「仓位」。**任何一档都不许挤掉窗口按钮。**
- 1024（窗口最小宽度）→ 1920+ 全部量过：`cd frontend && npm run check:desktop`。
  该脚本用假 pywebview 桥在 Chrome 里渲染桌面态，逐个宽度断言 48px 单行不溢出、
  三枚按钮的 `elementFromPoint` 命中自己、点击依次发出
  `minimize / toggle_maximize / close`、双击空白 `toggle_maximize`、拖动有
  `kagent_drag`、更多菜单不被裁切。

## 和技术细节相关的改动

打包不只是加一个 spec 文件，因为源码里有几处默认假设「我在源码树里跑」：

1. **数据路径统一走 `kagent/paths.py::data_root()`**：源码态指仓库 `data/`，
   冻结态指 `%LOCALAPPDATA%/Kagent/data`，且返回值保证是绝对路径。
   2026-12-18 打包实测又补掉两类漏网：`settings.calibration_store_path`、
   `memory.history.JUDGEMENT_PATH`、`data.calendar.CALENDAR_FILE` 三个相对 CWD 的默认值，
   以及 18 个模块仍在用的 `Path(__file__).parents[2] / "data"`（冻结后写 `_internal/data`，
   升级即丢）。`tests/test_desktop_packaging.py` 的冻结态默认路径断言 + 静态扫描钉死。
2. **后端学会托管前端**（`kagent/api/app.py` 的 `frontend_dist()` / `_mount_frontend()`）。
   以前前端只能靠 Vite 提供；桌面版只有一个端口，必须由后端把 `web/` 发出去。
   源码开发时**不启用**（避免读到陈旧的 `frontend/dist`）。
3. **`kagent/desktop.py`**：进程内启动 uvicorn（自动选端口 + 轮询 `/health` 就绪）、
   建无边框窗口、关窗兜底硬退出、拖动用的窗口平移。无边框窗口没有拖动区，
   拖动由前端 JS 驱动（`frontend/src/useWindowDrag.ts`），后端只负责按增量平移；
   最大化仍可用，缩放能力默认关闭（原因见上面的坑表）。
4. **前端自绘窗口按钮**（`frontend/src/components/WindowControls.tsx`）：
   只在 `window.pywebview` 存在时渲染，浏览器开发时完全不受影响。桌面态顶栏
   宽度适配与按钮样式在 `frontend/src/desktop.css`（最后 import，见上文）。

## 构建记录（可核对）

> `dist/` 在 `.gitignore` 里（exe 86MB 不进 git），所以用 sha256 + git 版本核对本地产物。

| 项 | 值 |
|---|---|
| 构建时间 | 2026-12-18 09:11 |
| 源码版本 | `b7d12cf`（`feat/win-desktop-package`，基于 main `0c7c913`；在 341e927 的 v6 窗控/打包修复之上，加左上角 logo → GitHub 链接） |
| `Kagent.exe` sha256 | `CA888473CDEBA943C2650A2EF87E5522B163D3C206573C3C3C74783C943CDD8E` |
| `Kagent.exe` 大小 | 27,857,861 bytes（整套 `dist/Kagent` 88.2 MB） |
| `Kagent-win64.zip` | 59,308,438 bytes；sha256 `7D04B3B212F7EBF8B923CA13A6A4224D4CD384A94201D75AD072F4878618BB9E` |
| 构建命令 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_win.ps1 -Clean -Zip -SkipInstall` |
| 冒烟 | 前端产物 `_internal/web` 在包、opentdx 37 文件、WebView2 绑定在包；真 exe 启动后动态端口 `/health` 200、`window attached hwnd=...`、数据写 `%LOCALAPPDATA%\Kagent\data`（`_internal\data` 只剩 fixtures）；WebView2 CDP 实测左上角 logo 链接（href/target/热区）、最小化(`IsIconic`)、最大化/还原、双击顶栏、1024 宽度三按钮命中、关闭退出 |

**上一版 exe 是 2026-12-18 01:04 的**（`341e927`，sha256 `576F…3EB5`）。本版只加了 logo 链接并重建。
