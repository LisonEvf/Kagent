# 两个发行版：无后端桌面版 / 云端网关版

> 2026-12-24 收敛：只保留两个产品形态。功能、规则、界面与个人 workspace 结构一致，
> 差异只在「是否连接远端后端、LLM 由谁配置、行情由哪一层取数」。

## 一张表

| | `local` 无后端桌面版 | `cloud` 云端网关版 |
|---|---|---|
| 用户怎么拿到 | `dist/Kagent-local/Kagent-local.exe` | `dist/Kagent-cloud/Kagent-cloud.exe` |
| 启动要求 | 双击即用，不要求地址 | 首次 `--remote-url <网关>` / `KAGENT_REMOTE_URL` |
| LLM 接口 | 用户在「更多 → 模型接入」自己配置 OpenAI 兼容接口 | 本地配置入口隐藏且 `/api/v2/llm/*` 不挂载；模型 / key 由后端管控 |
| LLM 配置文件 | `data/settings/llm.json`（本地版独立） | `data/settings/llm.cloud.json`（启动时指向后端，不覆盖本地版） |
| 机器码 / 账户 / 遥测 | 不需要，不显示账户入口 | 沿用当前分支：机器码 + 远端账户 / 余额 / 兑换码 / 遥测 |
| tdxview 数据库 | 进程内 DuckDB 读取随包 canonical Parquet | 进程内 DuckDB 读取随包 canonical Parquet；云端网关也使用同一份数据层 |
| 实时行情 | 同进程 opentdx 会话池（无额外 HTTP/子进程服务） | 沿用当前分支的行情网关与缓存 |
| 个人状态 | `%LOCALAPPDATA%/Kagent/data`（本地） | `%LOCALAPPDATA%/Kagent/data`（本地；与后端账户分离） |

两个版本共享同一份源码、同一套前端 bundle、同一套规则与 tdxview 代码。没有第三套
「纯壳 + 云上个人状态」或「streamTDX 服务」形态。

## 版本解析

`kagent.edition.resolve_edition()` 是唯一入口：

1. 命令行 `--edition local|cloud`；
2. 环境变量 `KAGENT_EDITION`；
3. 打包目录名或 exe 旁的 `edition.txt`（`Kagent-local` / `Kagent-cloud`）；
4. 源码态 / 构建脚本按分支默认：`main` = `local`，`cloud` = `cloud`；仍可显式覆盖。

```powershell
# 源码态：本地版直接起（无需远端）
python -m kagent.desktop --edition local

# 源码态：云端版（首次会给地址；会记住）
python -m kagent.desktop --edition cloud --remote-url https://your-gateway.example
```

`kagent/desktop.py` 根据 edition 决定是否走远端会话、是否装 `/cloud/v1/*` 透视桥、
是否启用行情遥测；本地 agent 通过 `/api/v2/app/mode` 把 `edition / local_llm /
cloud_account` 告诉前端，前端据此显示「模型接入」或「账户与余额」。

## 数据源统一：tdxview 迁移代码 + canonical 数据库

- 两个版本都随仓库携带 `kagent/data/tdxview/` 与 `kagent/data/tdxview_bridge.py`，
  数据入口是同一个 `DataService`：进程内 `duckdb.connect(":memory:")` + `read_parquet`
  直接读 `data/warehouse/2026_12_parquet`，没有另启数据库/worker 服务。
- 本地版把 canonical 数据库（约 4.5GB）与 `schema/` 一起打进 `_internal/`，由
  `tdxview_bridge.warehouse_root()` 的 bundle 路径直接发现；不需要云端，也不需要
  用户另装 tdxview 或 DuckDB 服务。
- 云端版的云端网关同样读取 canonical 仓库与 `DataService`（当前分支的做法）；桌面
  本地 agent 也使用同一数据层，所以离线/降级时表现一致。
- 实时行情仍走 `kagent/data/gateway.py` 的 opentdx 会话池（同一 TDX 协议、进程内，
  不启 streamTDX 或第二套服务）；历史/分钟/复权/搜索读 tdxview canonical。
- 打包 spec 显式收 `duckdb`、`schema/`、canonical 仓库；构建脚本冒烟检查这些项，
  防止「源码能跑、exe 缺数据库」。

## 构建

```powershell
# main 分支（默认 Edition=local）：无后端桌面版
.\scripts\build_win.ps1 -Edition local -Clean -Zip

# cloud 分支（默认 Edition=cloud）：云端网关版
.\scripts\build_win.ps1 -Edition cloud -Clean -Zip
```

产物分别是 `dist\Kagent-local\Kagent-local.exe` 与 `dist\Kagent-cloud\Kagent-cloud.exe`；`-Zip`
各自生成 `dist\Kagent-<edition>-win64.zip`。默认把 `data\warehouse\2026_12_parquet`
与 `schema\` 随包；临时排查可用 `-NoWarehouse`（此时历史分钟/数据库功能不可用，
不应当作为发布包）。

## 本地版 LLM 配置

1. 打开「更多 → 模型接入」；
2. 选择预设（DeepSeek / OpenAI / 通义 / Kimi / GLM / SiliconFlow / Ollama / vLLM）
   或「自定义」；
3. 填 OpenAI 兼容的 Base URL（含 `/v1` 或服务根均可）、API Key、模型名；
4. 「测试连接」→「保存并应用」。

配置落在本地 `settings/llm.json`，热切换后叙述与个股分析立即使用新接口；结构、
证据分、规则命中与风控仍不经过 LLM。离线/未配置时照旧走规则模板。

## 云端版 LLM 与账户

云端版不开放本地 LLM 配置：`create_app(..., client_cloud=True)` 不挂载
`/api/v2/llm/*` 配置路由（404），`settings/llm.cloud.json` 在启动时由
`apply_session_llm_settings` 写成后端地址与机器码；前端不渲染「模型接入」。
账户 / 余额 / 兑换码仍通过本机同源 `/cloud/v1/*` 透视桥到远端（沿用当前分支）。

## 验证

```powershell
python -m pytest tests/test_editions.py tests/test_desktop_packaging.py tests/test_cloud_split.py -q
cd frontend
npm test
npm run typecheck
npm run build
```

测试覆盖：edition 解析优先级、打包目录/edition.txt 推断、本地版有
`/api/v2/llm/config` 与 `local_llm=true`、云端版隐藏 LLM 改写路由、
spec 收 `duckdb` / canonical 数据库 / `schema`。
