# LLM 接入：换模型只改环境变量

> 目标：**不动代码**就能把「判断卡叙述」背后的模型从 DeepSeek 换成 OpenAI / 通义 / Kimi / 本地 vLLM / Ollama，或者干脆关掉。
> 相关实现：[`kagent/llm/providers.py`](../kagent/llm/providers.py)、[`kagent/live/narrator.py`](../kagent/live/narrator.py)、[`kagent/config.py`](../kagent/config.py)。

---

## 1. 请求链（LLM 只出现在最后一环）

```
opentdx 快照 ──► judgements.py（规则+公式算出：结构/置信度/规则命中/证伪条件）
                        │  （这些字段永远不经过 LLM）
                        ▼
                 narrator.enrich()
                        │  事实表 facts + 模板卡 skeleton
                        ▼
                 LLMProvider.complete()  ← 只换这一层
                        │
                        ▼
        校验：JSON 结构 → id 对齐 → 字段长度 → 禁止词 → 数字白名单
                        │
            通过 ──► 覆盖 5 个文本字段（title/claim/when_trigger/why/how）
            失败 ──► 保留规则模板，fallback_used=true，reason 写进卡片
```

**LLM 不参与**：结构类型、置信度、规则命中、证伪条件、仓位、买卖方向。

---

## 1.5 最简单：在 UI 里换（推荐）

状态条点「叙述 模板 ⚙」（或按 `Ctrl+,`）打开「模型接入」：

![模型接入](ui-shots/13-llm-settings.png)

1. 左侧选服务商（DeepSeek / OpenAI / 通义 / Kimi / GLM / SiliconFlow / Ollama / vLLM / pi-ai 网关 / 自定义 / 关闭）；
2. 填 Base URL、API Key（已保存的 key 只显示掩码，留空表示不改）、模型；
3. 点「测试连接」——会发一条 16 token 的极短请求，回显 `连接成功 · 396ms · mock-llm`：  

   ![测试连接](ui-shots/14-llm-test.png)

4. 点「保存并应用」——**热切换，无需重启后端**：清空叙述缓存 → 重建 provider → 后台重算今天的判断卡 → 状态条变成 `叙述 <model>`、卡片出现 `LLM` 徽章：

   ![应用后](ui-shots/15-llm-applied.png)

保存的配置写在 `data/settings/llm.json`（已 gitignore），优先级 **运行时 UI 配置 > 环境变量/.env > 代码默认**；
「恢复默认」按钮会删掉这个文件并回到环境变量。

---

## 2. 三种 provider

| `LLM_PROVIDER` | 走什么协议 | 需要配置 | 适用 |
|---|---|---|---|
| `openai` | `POST {LLM_BASE_URL}/chat/completions`（OpenAI 兼容，JSON mode） | `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` | DeepSeek、OpenAI、通义、Kimi、SiliconFlow、自建 vLLM/Ollama |
| `gateway` | pi-ai streamProxy SSE（`/api/stream`） | `LLM_GATEWAY_URL`、`LLM_GATEWAY_AUTH_TOKEN` | 已有统一网关 |
| `offline`（默认） | 不调用模型 | — | 只想跑规则、或还没配 key |
| `auto` | 有 key → openai；否则有网关 → gateway；都没有 → offline | 同上 | 想「配了就用」 |

配置文件是环境变量（也支持 `.env`，见 `kagent/config.py`）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | `offline` | `openai` / `gateway` / `offline` / `auto` |
| `LLM_BASE_URL` | 空 | 例 `https://api.deepseek.com/v1`（可写完整 `/chat/completions`） |
| `LLM_API_KEY` | 空 | 不要把真实 key 提交进仓库 |
| `LLM_MODEL` | `deepseek-chat` | 模型 id |
| `LLM_REQUEST_TIMEOUT_S` | `20` | 单次超时 |
| `LLM_MAX_OUTPUT_TOKENS` | `900` | 四张卡一次生成 |
| `LLM_TEMPERATURE` | `0.2` | 确定性优先 |
| `LLM_CACHE_TTL_SECONDS` | `3600` | `as_of + model + prompt_hash` 缓存 |

---

## 3. 常见接法（复制即用）

### 3.1 DeepSeek

```bash
# bash
export LLM_PROVIDER=openai
export LLM_BASE_URL=https://api.deepseek.com/v1
export LLM_API_KEY=sk-xxxx
export LLM_MODEL=deepseek-chat
python run_backend.py 8000
```

```powershell
# PowerShell
$env:LLM_PROVIDER="openai"
$env:LLM_BASE_URL="https://api.deepseek.com/v1"
$env:LLM_API_KEY="sk-xxxx"
$env:LLM_MODEL="deepseek-chat"
python run_backend.py 8000
```

### 3.2 OpenAI

```bash
LLM_PROVIDER=openai LLM_BASE_URL=https://api.openai.com/v1 LLM_API_KEY=sk-... LLM_MODEL=gpt-4o-mini python run_backend.py 8000
```

### 3.3 通义 / Kimi / SiliconFlow / 任何 OpenAI 兼容

只换 `BASE_URL` 和 `MODEL`：

| 服务 | BASE_URL | MODEL 示例 |
|---|---|---|
| 阿里通义（DashScope 兼容模式） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| Moonshot Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| SiliconFlow | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` |
| 本地 vLLM | `http://127.0.0.1:8000/v1` | 你部署的模型名 |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` |

> Ollama/vLLM 一般不需要 key，但本实现允许 `LLM_API_KEY` 为空（不带 Authorization 头）。

### 3.4 走既有 pi-ai 网关

```bash
LLM_PROVIDER=gateway LLM_GATEWAY_URL=http://127.0.0.1:8080 LLM_GATEWAY_AUTH_TOKEN=... LLM_MODEL=deepseek-chat python run_backend.py 8000
```

### 3.5 关掉 LLM（纯规则模板）

```bash
LLM_PROVIDER=offline python run_backend.py 8000
```

UI 上状态条显示「叙述 模板」，判断卡角落显示灰色「模板」徽章，鼠标悬停可看原因。

---

## 4. 怎么确认换成功了

1. **状态条**：出现蓝色 `叙述 <model>`（例：`叙述 deepseek-chat`）。
2. **判断卡**：状态条右侧出现蓝色 `LLM` 徽章（悬停显示 provider/model/耗时）；原灰色 `模板` 消失。
3. **接口自检**：

```bash
curl -s http://127.0.0.1:8000/api/v2/narrative | python -m json.tool
# {
#   "provider": {"provider": "openai", "model": "deepseek-chat", "base_url": "...", "configured": true},
#   "enabled": true,
#   "cache": {"2026-11-27": {"source": "llm", "model": "deepseek-chat"}},
#   "failures": {},
#   "env": {"LLM_PROVIDER": "openai", "LLM_BASE_URL": "...", "LLM_MODEL": "...", "LLM_API_KEY_set": true}
# }
```

4. **证据抽屉 → 推理链 TAB**：底部显示 `叙述来源 / provider / prompt 版本 / 耗时 / 降级原因`。

首次 `/bootstrap` 会先返回规则模板（保证首屏 <2s），叙述在后台线程生成；下一次 25s 轮询或手动「重新取数」就能看到 LLM 文本。这是**故意的**：模型慢不能拖累盯盘。

---

## 5. 不用真实 key 也能验证链路（自带 mock）

```bash
# 终端 A：假的 OpenAI 兼容服务（返回只含事实表数字的文本）
python scripts/mock_llm_server.py 8899

# 终端 B：让后端指向它
LLM_PROVIDER=openai LLM_BASE_URL=http://127.0.0.1:8899/v1 LLM_API_KEY=sk-mock LLM_MODEL=mock-llm python run_backend.py 8001
```

实测输出：

```
1st narrative: {"provider":"openai","model":"mock-llm","reason":"pending","source":"template"}
final source : llm
final title  : 主线抱团：芯片、数据中心（mock-llm）
card llm     : {"provider":"openai","model":"mock-llm","latency_ms":709}
```

把 `LLM_BASE_URL` 指向一个不存在的端口，验证降级：

```
source: template
reason: provider_error: openai 网络错误: [WinError 10061] 目标计算机积极拒绝
```

UI 截图：`docs/ui-shots/11-llm-narrative.png`（LLM 徽章）与 `12-llm-evidence.png`（抽屉里的 provider 元信息）。

---

## 6. 校验规则（换任何模型都适用）

| 校验 | 失败后果 |
|---|---|
| JSON 可解析、含 `judgements` 数组 | 模板 + `schema:` 原因 |
| 4 张卡的 id 与模板完全一致 | 模板 + `schema: 未知 id / 缺判断卡` |
| 字段齐全（5 个文本字段）与长度上限（title 40 / claim 220 / when 110 / why 220 / how 190） | 模板 + `length:` |
| 禁止词（买入/卖出/加仓/减仓/满仓/清仓/建议仓位/追高/抄底） | 模板 + `禁止词` |
| **数字白名单**：文本里每个数字都必须出现在「事实表」 | 模板 + `numbers: 事实表里没有这些数字 [...]` |
| 与规则结论一致性（结构/置信度不来自 LLM，天然一致） | — |

数字白名单是这一层的核心防幻觉手段：模型可以换措辞，但**不能编数字**。日期（`2026-11-30`）和时刻（`09:45`）不参与白名单。

想调阈值/改字段，改 [`kagent/live/narrator.py`](../kagent/live/narrator.py) 里的 `FIELD_LIMITS` / `USER_TEMPLATE` / `build_facts`。

---

## 7. 成本与频率

- 每个交易日只生成一次（缓存 key 含 `as_of`），行情 45s 刷新不会重复计费；
- 四张卡一次调用（约 900 输出 token），失败后 5 分钟内不重试（避免坏 key 打爆额度）；
- `LLM_TEMPERATURE` 建议 0.1–0.3；
- 换模型后想强制重算：重启后端，或把 `LLM_CACHE_TTL_SECONDS` 设小。

---

## 8. 常见问题

| 现象 | 排查 |
|---|---|
| 一直是「模板」 | `curl /api/v2/narrative` 看 `provider.configured` 和 `failures.reason` |
| `401` | key 错/过期；注意不要带 `Bearer` 前缀（代码里自己加） |
| `400 response_format` | 已自动去掉 `response_format` 重试一次；仍失败说明该服务不支持 JSON mode，换模型或加代理 |
| 超时 | 调大 `LLM_REQUEST_TIMEOUT_S`；或换更快的模型 |
| 文本被拒（`numbers:`） | 模型爱编数字；换指令遵循更好的模型，或在 `build_facts` 里补上它需要的字段 |
| 中文乱码 | 确保 `python -X utf8` 启动；HTTP body 已是 UTF-8 |
| 想换提示词 | 改 `narrator.PROMPT_ID/PROMPT_VERSION` 与模板，版本号会进白盒记录 |

---

## 9. 边界提醒（plan §16）

- LLM 输出**不是**判断，只是判断卡的措辞；结构/置信度/证伪条件/风控全部来自规则与公式；
- LLM 失败不影响任何判断卡、徽章、风控裁决；
- 每次调用都会在卡片 `llm` 字段里留下 `provider/model/prompt_version/latency_ms/fallback_used`，证据抽屉可查。
