# 云端网关：机器码 · 充值码 · LLM Token 计费

前后端已经拆开：**桌面 `Kagent.exe` 只是 WebView 壳**，行情取数、LLM 调用、账户余额与
用量账本都在远程的 **cloud 网关**里跑。桌面壳负责生成 Windows 硬件机器码并把它带进
远程页面，用户按机器码充值，LLM 调用按服务商回传的 token 用量扣余额。

## 拓扑

```
Kagent.exe（pywebview 壳）
  ├─ 硬件指纹 → 机器码 KAG-XXXX-XXXX-XXXX-XXXX   （kagent/machine_code.py）
  └─ https://<云端>/?kagent_machine=<机器码>
         │  POST /cloud/v1/activate  → 换 HttpOnly 会话 cookie
         ▼
cloud gateway：python -m kagent.cloud（FastAPI = 原 Kagent API + 云网关）
  ├─ /api/v2/*、/sse          ← 必须有机器会话 cookie
  ├─ /cloud/v1/*              ← 账户 / 充值 / 用量 / 管理员
  ├─ /admin                   ← 管理台（连接 / 负载 / 充值 / 上游 LLM）
  ├─ frontend/dist            ← 前端 bundle（由网关托管）
  ├─ opentdx                  ← 行情在服务器侧取
  └─ LLM provider             ← API key 在服务器侧；按 usage 扣 token
```

> 一个网关实例 = **一个 Kagent 工作区**（后端 `data/`、`var/` 仍由 `kagent.paths` 解析）。
> 机器码账户 / 账本只记「这台机器用了多少 LLM Token、还有多少余额」，
> 不做多租户业务数据隔离。要一份 data 服务多套互不可见的用户，需要另做 per-machine 工作区。

## 启动云端网关

```powershell
# 前端由 gateway 托管：先生成 frontend/dist
cd frontend; npm run build; cd ..

$env:KAGENT_CLOUD_SECRET      = "换成一串随机长 secret"
$env:KAGENT_CLOUD_ADMIN_KEY   = "管理员密钥（充值 / 生码时用）"
python -m kagent.cloud --host 0.0.0.0 --port 8080
```

对外部署请放在 HTTPS 反向代理（Caddy / Nginx）后面；`/cloud/v1/activate` 下的
cookie 在 `https` 时自动带 `Secure`。

| 参数 / 环境变量 | 作用 |
|---|---|
| `--host` / `--port` | 监听地址 / 端口（默认 `127.0.0.1:8080`） |
| `--db` / `KAGENT_CLOUD_DB` | SQLite 账本路径；默认 `<var_dir>/cloud/cloud.db` |
| `--web-dist` / `KAGENT_WEB_DIST` | 前端 dist 目录；默认找仓库 `frontend/dist` |
| `KAGENT_CLOUD_SECRET` | 会话 cookie HMAC secret。不设则首启随机生成并存账本 `meta` |
| `KAGENT_CLOUD_ADMIN_KEY` | 管理员接口密钥。**不设则 `/cloud/v1/admin/*` 返回 503** |
| `KAGENT_DATA_ROOT` 等 | 原后端的数仓 / 缓存路径，照旧 |

探活：`GET /health`（不需要会话）；`GET /cloud/v1/pricing`（价格说明，不需要会话）。
启动后同一端口既托管前端页面，也提供 API。

## 管理后台 `/admin`

启动网关后打开 **`http://<host>:<port>/admin`**（启动日志也会打印本机 URL）。
页面本身只是登录壳（静态 HTML/CSS/JS，不泄露数据）；输入服务端
`KAGENT_CLOUD_ADMIN_KEY` 后，所有 `/cloud/v1/admin/*` 请求都带
`X-Kagent-Admin-Key` 头。密钥只存在当前标签页的 `sessionStorage`，不进 URL。
没设 `KAGENT_CLOUD_ADMIN_KEY` 时，管理员 API 全部返回 503。

页面每 5 秒自动刷新，包含：

- **核心指标**：在线机器（近 60 秒有请求或持有 SSE）、在途 HTTP 请求、SSE 长连接数、
  主机 CPU / 内存、进程内存、上游 LLM 在途、累计 Token 消耗。
- **最近 5 分钟流量**：30 个 10 秒桶的 HTTP 请求柱状图 + LLM Token 柱状图。
- **系统负载**：CPU / 系统内存 / 本进程内存进度条，运行时长、进程 CPU、load avg、
  线程数、Python / PID。
- **连接**：在线机器列表（带 SSE 连数）、按页面/静态/业务 API/SSE/账户/管理 API 等
  分类的请求数 / 在途数、最近请求明细。
- **上游 LLM 负载**：在途、累计调用、成功率、平均 / P95 延迟、本次启动 Token、
  按 `(provider, model)` 的分解表（在途、成功/失败、Token、延迟、最近错误）。
  可看当前 provider / model / base_url / 掩码 API key；**「配置上游」**改
  provider / base_url / model / API key（留空=保持原值）并与工作台「模型接入」一样落盘 +
  热切换；**「上游并发上限」**为 0 表示不限，超过上限的新 LLM 调用直接被拒（不排队）。
- **充值管理**：机器列表（机器码、主机、最近活动、余额、累计已用）、搜索、每行
  「充值」/「流水」；「按机器码充值」可给尚未激活的机器码先建档加额；顶部汇总
  机器数 / 余额 / 已用 / 已收 / 已扣。
- **充值码**：生成一次性充值码（每张 Token 数 + 张数 ≤ 200），复制、看已用 / 未用
  状态与使用者。

> 连接口径：`online_machines` = 最近 60 秒有认证请求的机器 ∪ 当前 SSE 有连接的机器；
> `active_sse` 由鉴权中间件在流打开/关闭时加减；`active_requests` 是当前在途 HTTP。
> 这些是**本次进程启动以来**的内存指标（重启归零）；机器数 / 余额 / 用量 / 账本这些
> 累计值来自 SQLite，重启不丢。
>
> 指标设计参照 CLIProxyAPI 的 `observability/requests/in-flight` 与
> `observability/usage/api-keys` 视角（in-flight 按 upstream 分组、usage 按模型/账号），
> 没搬它的 OAuth 多账号池。
>
> SSE 连接数依赖客户端断开能被服务端发现：`kagent/api/sse.py` 把单个 SSE 请求的
> ASGI spec 降到 2.3，让 Starlette 走 `listen_for_disconnect` 分支（uvicorn 0.29 的
> 2.4 路径不会把断连抛给 StreamingResponse）；否则断开的流会残留在计数里。

## 机器码

`kagent/machine_code.py::ensure_machine_code()`：

- 取 Windows 的 `MachineGuid`（`HKLM\SOFTWARE\Microsoft\Cryptography`）、系统盘卷序列号、
  CPU 型号、BIOS 厂商/整机型号（有则取）→ 拼起来做 SHA-256 → 取前 16 位十六进制
  格式化成 `KAG-XXXX-XXXX-XXXX-XXXX`（64 bit 指纹）。
- **不回传原始硬件标识**；不把主机名 / 用户名 / MAC 纳入指纹（这些会变）。
- 首次启动把 `{machine_code, source, first_seen}` 写进 `%LOCALAPPDATA%\Kagent\machine.json`。
- 极少数拿不到任何硬件标识的系统，退回本地随机 UUID（`source=random`）并沿用。
- 换 CPU / 主板 / 系统盘可能改变机器码；原机器码上的余额不会自动迁移（管理员可按新码加额）。

用户在哪里看机器码：页面右上「更多 → 账户与充值」，弹窗显示机器码与一键复制。
（源码开发态在仓库根生成 `machine.json`，已 `.gitignore`。）

## 激活与鉴权

1. 桌面壳把地址拼成 `https://<云端>/?kagent_machine=KAG-...`（保留原 query，见
   `kagent/desktop.py::build_shell_url`）。
2. 页面启动（`frontend/src/cloud.ts::cloudBootstrap`）读出机器码 → `POST /cloud/v1/activate`
   → 服务端首次自动建机器账户 → 下发 `kagent_cloud` **HttpOnly** cookie（30 天）→
   前端去掉地址栏里的机器码参数。
3. 之后 `fetch('/api/v2/...')` 与 `EventSource('/api/v2/stream')` 自动带同源 cookie；
   `kagent/cloud/middleware.py` 用 HMAC 校验 cookie，把机器码写进 `request.state.cloud_machine`
   与 ContextVar（后者给 LLM 计费读）。
4. 没有 / 无效会话访问 `/api/*` 一律 `401 {"detail":"未授权：缺少或无效的机器会话..."}`。
   `/health`、`/assets/*`、页面壳、`/cloud/v1/activate`、`/cloud/v1/pricing` 不需要会话。
   `/cloud/v1/admin/*` 不走机器会话，改校验 `X-Kagent-Admin-Key`。

`activate` 响应里还带一份 `token`，非浏览器客户端可改用 `Authorization: Bearer <token>`。

### 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/cloud/v1/activate` | `{machine_code, hostname?, app_version?}` → 建账户 / 刷新 last_seen / 下发 cookie |
| GET | `/cloud/v1/me` | 当前机器：`machine_code`、`balance_tokens`、`used_tokens`、时间 |
| GET | `/cloud/v1/pricing` | 计费单位说明（公开） |
| POST | `/cloud/v1/redeem` | `{code}`：兑换充值码，一次性，返回 `added_tokens` / 新余额 |
| GET | `/cloud/v1/usage?limit=50` | 当前机最近 LLM 用量（prompt / completion / total / model / ts） |
| GET | `/cloud/v1/ledger?limit=50` | 当前机 Token 流水（充值、兑换、LLM 扣费） |
| POST | `/cloud/v1/admin/recharge` | 管理员按机器码加额 `{machine_code, tokens, note?}`（机器不存在则建） |
| POST | `/cloud/v1/admin/codes` | 管理员生充值码 `{tokens, count<=200}` |
| GET | `/cloud/v1/admin/machines` | 列机器与余额 |
| GET | `/cloud/v1/admin/codes` | 列充值码与使用状态 |
| GET | `/admin`、`/admin/assets/*` | 管理台页面 / 静态资源（公开壳；数据仍要管理员 key） |
| GET | `/cloud/v1/admin/overview` | 管理台总览：`connections`、`requests`、`system`、`llm`、`series`、`summary`、`upstream`、`server` |
| GET | `/cloud/v1/admin/ledger?machine_code=&limit=100` | 充值 / 消费流水；`machine_code` 留空 = 全机器最近 N 条 |
| POST | `/cloud/v1/admin/llm/concurrency` | `{max_concurrency: 0..1000}` 上游 LLM 并发上限（0=不限） |
| PUT | `/cloud/v1/admin/llm/config` | 改上游 LLM 配置（provider / base_url / model / api_key / gateway_url…；成功落盘并热切换） |

管理员接口要带 `X-Kagent-Admin-Key: <KAGENT_CLOUD_ADMIN_KEY>`。

```powershell
# 按机器码充值 500,000 Token
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/cloud/v1/admin/recharge `
  -Headers @{ 'X-Kagent-Admin-Key' = $env:KAGENT_CLOUD_ADMIN_KEY } `
  -ContentType 'application/json' `
  -Body '{"machine_code":"KAG-XXXX-XXXX-XXXX-XXXX","tokens":500000,"note":"微信收款"}'

# 生成 5 张 100,000 Token 的充值码（也可以在服务器上直接用 CLI）
python -m kagent.cloud.admin codes 100000 --count 5
```

运维 CLI（直接读同一个 SQLite 账本）：

```powershell
python -m kagent.cloud.admin machines
python -m kagent.cloud.admin recharge KAG-XXXX-XXXX-XXXX-XXXX 500000 --note "微信收款"
python -m kagent.cloud.admin codes 100000 --count 5
python -m kagent.cloud.admin codes-list
```

## 充值 / 计费口径

- 余额单位就是 **token**（1 token 记 1 点，不做人民币换算 / 套餐）。账本在
  `machines.balance_tokens` 与 `ledger`（每次变更都追加一条流水）。
- 管理员加额：`POST /cloud/v1/admin/recharge`，按机器码，可直接给还没激活的机器码先加。
- 充值码：`RCH-XXXX-XXXX-XXXX-XXXX`，一次性兑换；兑换后写 `used_by` / `used_at`，
  重复兑换或不存在返回 400。
- 用户端入口：右上「更多 → 账户与充值」。里面能复制机器码、看可用余额 / 累计消耗、
  输入充值码兑换、看最近 LLM 消耗明细。

### LLM 计费怎么发生

`kagent/cloud/metering.py` + `kagent/llm/providers.py::build_provider()`：

1. 云端请求里，鉴权中间件把 `machine_code` 放进 ContextVar。
2. `build_provider()` 在该上下文里返回 `MeteredProvider(原 provider)`；本地开发没有上下文时
   仍返回原对象（类型不变，不影响测试）。
3. `complete()` 前：机器余额 `<= 0` → 直接抛 `ProviderError("云端 Token 余额不足…")`；
   若管理台设了上游并发上限且当前在途已达上限 → 抛
   `ProviderError("云端上游 LLM 并发已达上限…")`。两种情况都不调用底层模型。
4. `complete()` 后：读 `ProviderResult.prompt_tokens / completion_tokens`，按
   `prompt_tokens + completion_tokens` 扣 `balance_tokens`，同时写 `usage_events`
   和 `ledger`（`kind='llm'`，`delta=-total`）。
5. 扣到负数的那一次是事后才知道真实用量的（余额 1 但本次用了 100 → 余额 -99）；
   下一次调用因余额 `<= 0` 被拒。想知道准确余额请充值或查看 `/cloud/v1/usage`。
6. `offline`（规则模板）不扣；服务商没回传 usage（0 token）不扣。

**当前计费边界**（这是 MVP 的明确口径）：

- 只扣「有机器上下文（HTTP 请求）」内的 `providers.build_provider()` 调用——
  也就是主要 OpenAI 兼容 / 网关 provider 的 `ProviderResult` 路径。
- 调度器 / 自动定时任务在后台线程里跑，没有归属机器 → 不扣任何人的余额、照常运行。
- 旧 `LLMClient` 走 `llm/gateway.py::StreamProxyClient`（SSE 只回文本不回报 usage）不扣；
  单测 / 演示的离线 provider 不扣。
- 没有接真实支付：充值 = 管理员按机器码加额，或发充值码让用户自己兑换。
