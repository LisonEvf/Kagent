# 云网关：公共行情 · LLM 转发 · 机器计费

> **2026-12-24 两版本收敛**：只保留 `local`（本地桌面版）与 `cloud`（云端网关版）。
> `cloud` 版沿用下面当前分支的远程链路（Sub2API 直连 / 云网关），并在本地关闭
> `/api/v2/llm/*`，LLM 只由后端分配；`local` 版不连远端，使用自己的「模型接入」。
> 两版都使用 `kagent.data`（opentdxd + catalog）与 canonical 数据库（本地进程内 DuckDB，不另启服务）。
> 构建与对照见 [`EDITIONS.md`](EDITIONS.md)。

> **2026-12-18 晚更新（当前桌面端）**：`Kagent.exe` 已改为 **Sub2API 直连** ——
> 机器码直接作 `Authorization: Bearer KAG-...` 调 Sub2API `/v1/chat/completions`
> （不交换 `/cloud/v1/activate`，首次见码自动建 0 元账户）；客户端不获取/配置模型，
> 占位 `model=kagent-auto` 由 Sub2API `kagent_machine.model` 后台覆盖；账户桥改读
> Sub2API `/v1/usage`。本文以下关于 `python -m kagent.cloud` 的 `/api/llm/v1`、
> `/api/stream`、机器 token 账本与 `/admin` 是**保留的可选云网关/行情服务**，不再是
> 桌面端的 LLM/激活链路。Sub2API 侧说明见
> [KAGENT_MACHINE_AUTH.md](<C:/Users/Lison/Desktop/EvfWorkSpace/GITHUB/sub2api/docs/KAGENT_MACHINE_AUTH.md>)。

第二轮拆分后（2026-12-18）：

- **桌面客户端 `Kagent.exe`**：完整 agent + 前端 + **本地 workspace**。持仓 / 回单 /
  自选 / 观察池 / 决策 / 复盘归档 / 权重 / 顾问 / 记忆 / 定时任务全部在本地
  `data_root()`，与别的 Windows 用户 / 机器互不可见。
- **云网关 `python -m kagent.cloud`**：只保留
  1. **公共行情 API**（共享只读行情 / 快照 / 图表 / 区间扫描）
  2. **LLM 转发 API**（`/api/llm/v1/*`；上游 key 只在服务器，按 usage 扣 Token）
  3. **机器计费控制面**（`/cloud/v1/*`）与 `/admin` 管理台

> 之前「一个网关实例 = 一个 Kagent 工作区、所有人共享 `holdings.json`」的形态已经结束；
> 云网关不再挂载 `bootstrap` / `action` / `holdings` / `watch` / `review` / `narrative` /
> `stream` 等个人业务路由。它们只存在于桌面端的本地 agent app。

## 拓扑

先分清两条链路：**当前桌面的 `cloud` 版不依赖 `python -m kagent.cloud`**。桌面
`local` / `cloud` 都是 Electron → Python sidecar（stdio JSON-RPC，不开放业务 HTTP
端口），差异只在是否建立 Sub2API 会话；`kagent.cloud` 是独立的可选云网关。

```
当前桌面端（local / cloud 共用；cloud 只多一个远端账户/LLM 会话）

Kagent-local.exe / Kagent-cloud.exe（Electron 45）
  └─ preload IPC → Python sidecar（JSON-RPC over stdio，无业务端口）
       ├─ create_desktop_app(edition)：本地 opentdxd + catalog + 个人 workspace
       └─ cloud 额外：
            ├─ 机器码 = Bearer → <sub2api>/v1/chat/completions
            └─ /cloud/v1/me、/cloud/v1/redeem 透视到 /v1/usage、/v1/kagent/redeem
```

**可选云网关 `python -m kagent.cloud`**（FastAPI + SQLite `var/cloud/cloud.db`）：

```
  ├─ /cloud/v1/*        机器账户 / 余额 / 充值码 / 用量 / 管理员
  ├─ /api/llm/v1/*      OpenAI 兼容转发（上游 key 只在服务器，按 usage 计费）
  ├─ /api/stream        旧 LLMClient / pi-ai SSE 契约
  ├─ /api/v2/*          公共行情白名单（只读共享数据）
  ├─ /api/opentdx/*     可选行情代理
  └─ /admin             管理台
```

**行情来源说明**：桌面 `local` / `cloud` 的 `LiveMarketService` 都直接经
`SemanticClient` 读本机 opentdxd，并读本地 canonical；**不把行情读取统一到云 API**。
`kagent.cloud` 的 `/api/v2/*` 只是独立可选服务，不能被当作当前桌面客户端的行情依赖。

## 启动云端网关

```powershell
$env:KAGENT_CLOUD_SECRET      = "换成一串随机长 secret"
$env:KAGENT_CLOUD_ADMIN_KEY   = "管理员密钥（充值 / 生码 / 配置上游时用）"
python -m kagent.cloud --host 0.0.0.0 --port 8080
```

- 不需要再把 `frontend/dist` 部署到服务器：主前端和 agent 由客户端本地托管。
- 对外部署放在 HTTPS 反向代理后面即可（`/cloud/v1/activate` 下发的 cookie 在 https 时自动带 Secure）。
- 启动日志会打印 `http://127.0.0.1:<port>/admin`。
- **未设 `KAGENT_CLOUD_ADMIN_KEY` 时**，`python -m kagent.cloud` 会在启动时自动生成一个
  随机管理员密钥（仅当前进程有效、不落盘），并在日志打印 `[cloud] 管理员密钥: ...`；
  直接用这行登录 `/admin`。重启前仍未设置会生成新的；生产建议显式设固定值。

| 参数 / 环境变量 | 作用 |
|---|---|
| `--host` / `--port` | 监听地址 / 端口（默认 `127.0.0.1:8080`） |
| `--db` / `KAGENT_CLOUD_DB` | SQLite 账本路径；默认 `<var_dir>/cloud/cloud.db` |
| `KAGENT_CLOUD_SECRET` | 会话 token / cookie 的 HMAC secret（不设则首启随机生成并存 meta） |
| `KAGENT_CLOUD_ADMIN_KEY` | 管理员接口密钥。不设时 `python -m kagent.cloud` 自动生成本次运行的随机密钥并打印到日志（不落盘）；不经 `__main__` 直接装配 app 且不设时，管理员接口仍返回 503 |
| `KAGENT_LLM_SETTINGS` | 旧单源 LLM 配置（默认 `<data_root>/settings/llm.json`）；`llm_sources` 表为空且旧配置有效时首启自动迁移成一条来源 |
| `--web-dist` | 已弃用（兼容保留；主前端不再从云端加载） |

探活：`GET /health`（不需要会话）；`GET /cloud/v1/pricing`（公开）。

## 云端 API

### 公共行情（需要机器会话；只读共享数据）

| 路径 | 说明 |
|---|---|
| `GET /api/v2/market` | 公共市场 slice / 指数 / 宽度 |
| `GET /api/v2/stock/{code}` | 个股行情详情 |
| `GET /api/v2/search?q=` | 全 A / ETF 搜索 |
| `GET /api/v2/flow/themes` / `/regime` / `/index-tick` / `/tick` | 资金流 / 市场状态 / 分时 |
| `/api/v2/iv/*`、`/api/v2/iv/chart/*` | 区间扫描、K 线、筹码、竞价（`api_iv*` 路由） |
| `/api/v2/minute-review*` | 分钟复盘（公共产物） |
| `GET /api/v2/context/brief` | 市场语境摘要 |

这些 handler 不读 holdings / fills / watchlist / decisions / conversations。个人状态
接口在云网关上是 **404**（必须登录机器会话后验证）。

### LLM 转发（`/api/llm/v1/*`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/llm/v1/chat/completions` | OpenAI 兼容 chat/completions；**上游 model / 来源以服务端多源路由为准**，请求里的 model 被忽略。返回 `choices[0].message`、`usage` 与 `x_kagent_source`。余额不足 402 / 并发已满 429 / 全部来源失败 502 / 无启用来源 503 |
| GET | `/api/llm/v1/models` | 合并所有启用来源的可用模型 |
| GET | `/api/llm/v1/info` | 返回 provider / model / max_tokens（无 key） |
| POST | `/api/stream` | 兼容旧 `LLMClient` / `StreamProxyClient` 的 pi-ai SSE：`{model, context, options}` → 单块 `assistant` 事件；同一上游、同一计费 |

鉴权：`Authorization: Bearer <机器会话 token>`，或激活时下发的 `kagent_cloud` cookie。
客户端永远拿不到上游 LLM API key——真 key 只存在云服务器（`llm_sources` 表 / 旧
`settings_store`，或下面 CLIProxyAPI 模式的配置文件）；native 模式下管理员在
`/admin → 上游 LLM 负载` 管理多源上游。

### 多源上游 LLM（中转站）

管理台可配置任意多条上游来源（`llm_sources` 表，SQLite 持久化）：

- 字段：`name`、`provider`（`openai` OpenAI 兼容 / `gateway` pi-ai SSE）、`base_url` + `api_key`（openai）
  或 `gateway_url` + `gateway_token`（gateway）、`model`、`timeout_s`、`enabled`、`priority`
- **优先级 failover**：按 `priority` 升序（数字小先试）逐条尝试；某条构建失败、网络错误、
  HTTP 4xx/5xx、超时或返回异常 → 自动换下一条；只有**成功那一次**的 usage 扣机器 Token。
- 余额不足 (402) / 网关并发上限 (429) 是机器/网关级配额，立即返回，不会到别的来源重试。
- 全部启用来源都失败 → **502**，detail 带每一条来源的名称与错误；没有启用来源 → **503**。
- `/api/llm/v1/models` 会把多条来源的模型 id 合并去重（单条不支持 /models 不影响其他）。
- metrics 的 LLM 行与 `usage_events.source` 记来源名；管理台「上游 LLM 负载」表中
  Provider 列显示 `provider · 来源名`，可区分同名 provider 的不同上游。
- 旧 `settings_store` 单源配置只在 `llm_sources` 表为空时兜底；首启 `create_cloud_app()`
  会把有效旧配置自动迁移成 priority=100 的一条「默认上游（旧配置迁移）」。

来源 CRUD（管理员，`X-Kagent-Admin-Key`）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/cloud/v1/admin/llm/sources` | 列表（按 priority；key 掩码） |
| POST | `/cloud/v1/admin/llm/sources` | 新增来源；`priority` 缺省 = 当前最大值+10 |
| PUT | `/cloud/v1/admin/llm/sources/{id}` | 编辑；`api_key` / `gateway_token` 留空 = 保持旧值；`clear_*` 清空 |
| DELETE | `/cloud/v1/admin/llm/sources/{id}` | 删除来源 |

### CLIProxyAPI 适配模式（可选，面向高并发）

设置 `KAGENT_CLIPROXY_URL` 后，云网关把 **LLM 上游路由**整个交给
[CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI)（Go；建议 v8.x）；Kagent
仍然保留机器码鉴权、Token 余额、扣费流水、**并发上限**与管理台。不设该变量时完全走上面
的 `llm_sources` native 路径（回滚只需删环境变量重启）。

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `KAGENT_CLIPROXY_URL` | 空 | CLIProxyAPI 地址，如 `http://127.0.0.1:8317`；不带 `/v1` 会自动补，带 `/v1` 也可 |
| `KAGENT_CLIPROXY_KEY` | 空 | 调 CLIProxyAPI 用的内部 client key（要出现在对方的 `access.api-keys`） |
| `KAGENT_CLIPROXY_MANAGEMENT_KEY` | 空 | CLIProxyAPI 的 `management.secret-key`；设置后可在 `/admin` 直接 CRUD / 导入导出 CLIProxyAPI 上游 |
| `KAGENT_CLIPROXY_MODEL` | 空 | CLIProxyAPI 的模型别名（如 `kagent-chat`）；不填则取 CLIProxyAPI `/v1/models` 的第一个 id |
| `KAGENT_CLIPROXY_TIMEOUT_S` | `300` | 适配→CLIProxyAPI 的读超时 |
| `KAGENT_CLIPROXY_MAX_CONNECTIONS` | `300` | 共享 `httpx.Client` 连接池上限 |
| `KAGENT_CLIPROXY_KEEPALIVE_CONNECTIONS` | `0` | 共享 client 保留的 keep-alive 连接数；本地边车默认每次新建回环连接（压测中连续突变更稳） |
| `KAGENT_CLOUD_SYNC_THREADS` | `200` | 仅 CLIProxy 模式：把 AnyIO 默认 40 的同步线程池上限调大（范围 40–2000） |

启用后的行为：

- `/api/llm/v1/chat/completions`、`/api/stream`、`/api/llm/v1/models`、`/api/llm/v1/info`
  都走 CLIProxyAPI；请求 JSON 里的 `model` 仍被忽略，实际使用 `KAGENT_CLIPROXY_MODEL`。
- 仍经过 `MeteredProvider`：余额不足 **402**、Kagent 上游并发上限满 **429**，完成后按
  CLIProxyAPI 回传的 usage 扣机器 Token；`usage_events.source` 与管理台 LLM 行记
  `CLIProxyAPI`。
- CLIProxyAPI 负责它自己的多源/多 key pool、轮换、重试、冷却与流式；Kagent 不再读
  `llm_sources` 表，`/admin → 上游 LLM 负载` 会隐藏来源表并显示提示（其中
  `relay_mode` / `cliproxy` 可在 `/cloud/v1/admin/overview` 读到，key 不外泄）。
- 适配器复用**一个共享 `httpx.Client` 连接池**（避免每请求新建 Client 的 ~0.24s 开销），
  并在 lifespan 中上调 AnyIO 同步线程池（默认 40 → 200）；这两项是上一轮压测的修正。
- CLIProxyAPI 只监听内网/回环；对外只开 Kagent 的 8080。`/v8/management` 不要暴露公网。

CLIProxyAPI 最小配置示例（保存为它的 `config.yaml`；`access.api-keys` 必须包含
`KAGENT_CLIPROXY_KEY`）：

```yaml
config-version: 8
server:
  host: "127.0.0.1"
  port: 8317
access:
  api-keys:
    - "kagent-internal-key"
api-keys:
  openai-compatibility:
    - name: "deepseek-a"
      base-url: "https://api.deepseek.com/v1"
      connection-pool: {enabled: true, idle-conn-timeout: 60s, max-idle-conns-per-host: 100}
      keys:
        - api-key: "sk-..."
      models:
        - name: "deepseek-chat"
          alias: "kagent-chat"
```

同一别名在多个 provider / 多个 key 上重复配置，CLIProxyAPI 自己会组成内部模型池并
轮换/失败切换（上游多源路由不再由 Kagent 的 `llm_sources` 负责）。Kagent 侧只需
`KAGENT_CLIPROXY_URL=http://127.0.0.1:8317`、`KAGENT_CLIPROXY_KEY=kagent-internal-key`、
`KAGENT_CLIPROXY_MODEL=kagent-chat`。

#### 在 `/admin` 直接管理 CLIProxyAPI 上游

再设 `KAGENT_CLIPROXY_MANAGEMENT_KEY`（填 CLIProxyAPI 的 `management.secret-key`）后，
「上游 LLM 负载」不再只是只读：它直接读写 CLIProxyAPI 的
`api-keys.openai-compatibility`（通过 v8 Management API，带 ETag / If-Match
乐观锁与冲突重试）。**不保存本地副本**，CLIProxyAPI 是唯一 source of truth：在它自己的
`/management.html` 或 `config.yaml` 直接改的内容，下次刷新也在管理台可见。

- 管理台可以 **新增 / 编辑 / 停用或启用 / 删除** 单条来源（原始 JSON 编辑器：支持多
  key、多 model、alias、prefix、priority、connection-pool 等 CLIProxyAPI 全部字段）。
- **导入 JSON**：文件或粘贴；支持裸数组或本管理台导出的
  `{"version":1,"sources":[…],"secrets_included":true}` 封套。
  - `mode=merge`（默认）：按 `name` 合并，同名覆盖，其余保留
  - `mode=replace`：全量替换列表
- **导出 JSON**：管理台导出的文件包含上游 key 明文，仅应保存在管理员本机；接口的
  `?include_secrets=false` 默认返回掩码视图（用于检查，不可直接再导入）。
- 管理端 API（都要 `X-Kagent-Admin-Key`）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/cloud/v1/admin/cliproxy/upstreams` | CLIProxyAPI 上游列表（key 掩码） |
| GET | `/cloud/v1/admin/cliproxy/upstreams/{index}` | 单个原始条目（含 key，供编辑） |
| POST | `/cloud/v1/admin/cliproxy/upstreams` | 新增（body 为 CLIProxyAPI 条目 JSON） |
| PUT | `/cloud/v1/admin/cliproxy/upstreams/{index}` | 整体替换该条目 |
| DELETE | `/cloud/v1/admin/cliproxy/upstreams/{index}` | 删除 |
| GET | `/cloud/v1/admin/cliproxy/upstreams/export?include_secrets=` | 导出 JSON |
| POST | `/cloud/v1/admin/cliproxy/upstreams/import?mode=merge\|replace` | 导入 JSON 数组或导出封套 |

CLIProxyAPI 配置需有管理密钥并允许本机访问（管理台与它同机时 `allow-remote: false` 即可：
管理请求由 Kagent 服务端发往 127.0.0.1，不暴露给浏览器/公网）：

```yaml
management:
  allow-remote: false
  secret-key: "换成与 KAGENT_CLIPROXY_MANAGEMENT_KEY 相同的值"
```

同一 `alias` 配多个来源（或一个来源多个 key）仍由 CLIProxyAPI 用自己的 priority /
round-robin / failover 选路；Kagent 的并发上限与 Token 扣费照旧先于这次调用执行。
其他 CLIProxyAPI 原生功能（OAuth 账号文件、凭据导入导出、日志、插件）可继续用它的
`/management.html`；本管理台目前集成的是 LLM 上游的完整 CRUD / 导入导出。

### opentdx-server 行情接口（可选，代理到云网关）

设置 `KAGENT_OPENTDX_URL` 后，Kagent 云网关把 opentdx-server 的行情 API 原样挂在
`/api/opentdx/*`，沿用机器会话鉴权（所以桌面端只需要一个网关地址，不直接暴露
opentdx 端口）。原来 Kagent 自己的 `/api/v2/*` 行情路由完全保留不动。

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `KAGENT_OPENTDX_URL` | 空 | opentdx-server 地址，如 `http://127.0.0.1:8709`；不设则 `/api/opentdx/*` 返回 503 |
| `KAGENT_OPENTDX_KEY` | 空 | 可选；发给 opentdx-server 的 `X-API-Key`（对应 `TDX_GATEWAY_API_KEY`） |
| `KAGENT_OPENTDX_MAX_CONNECTIONS` | `100` | 到 opentdx-server 的异步连接池上限 |
| `KAGENT_OPENTDX_ALLOW_SQL` | `0` | 默认屏蔽 `/api/opentdx/sql`；设 1 才转发只读 SQL（不建议对普通机器 token 开放） |

```powershell
# opentdx-server 仓库内：先起行情网关（单进程模式，或 API+Collector 拆分模式）
python -m tdx_gateway --host 127.0.0.1 --port 8709

# Kagent 云网关进程
$env:KAGENT_OPENTDX_URL = "http://127.0.0.1:8709"
$env:KAGENT_OPENTDX_KEY = "如果 opentdx-server 启用了 TDX_GATEWAY_API_KEY"
python -m kagent.cloud --host 0.0.0.0 --port 8080
```

示例（机器会话 token 与 LLM 接口相同）：

```powershell
$h = @{ Authorization = "Bearer $token" }
Invoke-RestMethod "http://127.0.0.1:8080/api/opentdx/quotes?code=SZ%20000001&fields=HANDICAP" -Headers $h
Invoke-RestMethod "http://127.0.0.1:8080/api/opentdx/kline?market=SZ&code=000001&period=DAILY&adjust=QFQ&count=20" -Headers $h
```

支持的路径就是 opentdx-server 的 `GET /{kind}`：`quotes / kline / tick / trade /
auction / board / members / unusual / symbol / flow / belong / health / stats / tenant`
等；SSE/NDJSON 流式接口（`*/stream`）也按原 content-type 流式转发。`/collect`
不开放；未知路径交给 opentdx-server 自己返回 404。

充值/账户接口不变（同一个云网关）：机器端是 `POST /cloud/v1/redeem`（充值码），
管理员是 `POST /cloud/v1/admin/recharge`（按机器码充值）和
`POST /cloud/v1/admin/codes`（生码），管理台「充值管理 / 充值码」仍可使用。
`/cloud/v1/admin/overview` 会多一个 `opentdx: {enabled,url,key_set}` 字段。

### 机器 / 充值控制面

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/cloud/v1/activate` | `{machine_code, hostname?, app_version?}` → 建账户 / 刷新 last_seen / 返回 token、余额、`llm_model`、`llm_provider`；同时尝试下 cookie |
| GET | `/cloud/v1/me`、`/usage`、`/ledger` | 当前机器概况 / 最近 LLM 用量 / Token 流水 |
| POST | `/cloud/v1/redeem` | 用充值码兑换 Token（一次性） |
| GET | `/cloud/v1/pricing` | 价格 / 计费说明（公开） |
| POST | `/cloud/v1/admin/recharge` | 管理员按机器码加额（机器不存在自动建档） |
| POST/GET | `/cloud/v1/admin/codes` | 生成 / 列一次性充值码 |
| GET | `/cloud/v1/admin/machines` | 机器、余额、最近活动 |
| GET | `/cloud/v1/admin/overview` | 管理台总览：`connections` / `requests` / `system` / `llm`（含 `sources`、`relay_mode`、`cliproxy`）/ `series` / `summary` / `upstream`（旧单源）/ `server` |
| GET | `/cloud/v1/admin/ledger?machine_code=&limit=100` | 充值 / 消费流水（留空 = 全机器） |
| POST | `/cloud/v1/admin/llm/concurrency` | `{max_concurrency: 0..1000}` 上游并发上限；0 = 不限 |
| PUT | `/cloud/v1/admin/llm/config` | **旧单源兼容**：改 `settings_store`（仅在 `llm_sources` 为空时生效；新界面不再使用） |

管理员接口要带 `X-Kagent-Admin-Key: <KAGENT_CLOUD_ADMIN_KEY>`。

## 管理台 `/admin`

打开 **`http://<host>:<port>/admin`**，用环境变量值或启动日志里自动打印的密钥登录（只存当前标签页
`sessionStorage`，不进 URL）；每 5 秒自动刷新。含：

- **核心指标**：在线机器（近 60 秒有请求）、在途 HTTP、累计请求、主机 CPU / 内存、
  进程内存、上游 LLM 在途、累计 Token 消耗。
- **近 5 分钟流量**：30 个 10 秒桶的 HTTP 请求 / LLM Token 柱状图。
- **系统负载**：CPU / 系统内存 / 进程内存条，运行时长、进程 CPU、load avg、线程 / PID。
- **连接**：在线机器列表、按请求分类（页面 / 静态 / API / 账户 / 管理…），最近请求明细。
  （精简云网关不再托管个人 SSE，`active_sse` 通常为 0。）
- **上游 LLM 负载**：在途、调用 / 成功率、平均 / P95 延迟、Token，按 `(provider, model, source)`
  分组；**「添加上游来源」**可增 / 改 / 停用 / 删除多条 OpenAI 兼容或 gateway 上游（key 掩码、
  留空保持、可清空）；可设**并发上限**（0 不限，超限的新 LLM 调用直接拒绝、不排队）。
  CLIProxyAPI 模式下来源表隐藏并显示接管提示，来源改由 CLIProxyAPI 的配置管理。
- **充值管理**：机器列表 + 搜索、按机器码充值、流水、汇总。
- **充值码**：按 Token 数 / 张数生成一次性充值码（≤200 张）、复制、使用状态。
- **最近请求** 明细（折叠）。

指标为**本次网关进程**的内存值（重启归零）；机器 / 余额 / 用量 / 账本累计值走 SQLite，
重启不丢。指标设计参照 CLIProxyAPI 的 in-flight / usage 视角，没有搬 OAuth 多账号池。

## 机器码与桌面激活

`kagent/machine_code.py::ensure_machine_code()`：Windows `MachineGuid` + 系统盘卷序列号 +
CPU/BIOS → SHA-256 → `KAG-XXXX-XXXX-XXXX-XXXX`；写 `%LOCALAPPDATA%/Kagent/machine.json`；
拿不到硬件标识时退回随机 UUID。换 CPU/主板/系统盘可能变码，旧码余额需管理员转。

桌面启动（`kagent/desktop.py::main`）：

1. 读 `--remote-url` / `KAGENT_REMOTE_URL` / `remote_url.txt` 得到网关；
2. `client_cloud.activate_session()` → `POST /cloud/v1/activate`，拿机器 token + `llm_model`；
3. `apply_session_llm_settings()`：把本地 `settings_store` 指向
   `<gateway>/api/llm/v1`（provider=openai，api_key=机器 token，gateway_url/token 也指向网关，
   所以旧 `LLMClient` 的 `/api/stream` 同样走云）；上游 key 仍在云服务器；
4. 起本地 agent（临时端口，`create_app(..., client_cloud=True)`）并加载本地前端；
5. URL 带 `?kagent_machine=<机器码>`：前端的 `cloud.ts` 调本地 `/cloud/v1/activate`，
   本地 **client_cloud 透视桥**把 `/cloud/v1/*` 带 Bearer token 转发到云 —— 用户看到的
   「更多 → 账户与充值」照常工作（显示机器码、Token 余额、充值码兑换、最近用量）。

本地 workspace 在 `data_root()`：冻结态 `%LOCALAPPDATA%/Kagent/data`（Windows 用户隔离），
源码态仓库 `data/`；可用 `KAGENT_DATA_DIR` 覆盖。**多用户各自的持仓不会互相干扰**，因为
云端已没有任何 holdings / action / memory 数据。

## 计费口径

- 余额单位就是 **token**；`machines.balance_tokens` + `ledger`（每次变动追加流水）。
- 管理员加额 / 充值码不变：按机器码加额、`RCH-XXXX-...` 一次性兑换。
- **LLM 转发计费**：`/api/llm/v1/chat/completions` 与 `/api/stream` 都在机器会话请求内
  调用 `build_provider(settings_store.effective())` → `MeteredProvider`：
  1. 机器余额 `<= 0` → `ProviderError`（→ 402）；
  2. 在途数达到管理台的并发上限 → `ProviderError`（→ 429）；
  3. 完成之后按服务商回传的 `prompt_tokens + completion_tokens` 扣余额、写
     `usage_events` / `ledger`，并更新管理台的 LLM 指标。
  一次调用可能把余额扣成负的（事后才知道真实 usage）；下一次会因余额 `<=0` 被拒。
- 上游没回传 usage（0 token）不扣；`offline` 不扣。
- 云端不再跑 agent 定时任务，所以没有「匿名后台 LLM」；所有 LLM 请求都来自某个机器的
  转发调用，能归属到账户。

## 本地运行（开发）

- 前端 + agent 本地开发仍用 `python run_backend.py 8000` + `cd frontend && npm run dev`。
- 桌面构建：`scripts/build_win.ps1`（恢复本地完整 app 包：前端 `web/`、`vendor/opentdx/bin` opentdxd、agent 依赖）。
- 本机 `KAGENT_DATA_DIR` 可指向临时目录做端到端测试，不污染真实持仓。
