<div align="center">

# Kagent

### 一个不会等你提问的 A 股复盘 Agent

**自己看时间 · 自己盯数据 · 自己把昨天的话拿出来对账**

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)]()
[![Electron](https://img.shields.io/badge/Electron-45-47848f)]()
[![React](https://img.shields.io/badge/React-19-61dafb)]()
[![License](https://img.shields.io/badge/usage-仅供学习-orange)]()

</div>

> 仅供学习与研究。不接券商，不构成投资建议。

## 为什么是 Agent

大多数 AI 产品仍然是「更强的搜索框」：你不问，它就不动。

但交易日的节奏不等人。9:15 竞价开始，昨天还成立的主线，十分钟后就可能被溢价砸穿；10:47 盘中突然换线，每多犹豫一分钟，处置成本就更高；14:30 尾盘，是当天最后一次决定去留的机会。

**Kagent 不等你开口。** 每个交易日，它沿着交易时钟自己走完一圈：

`盘前归因 → 竞价验证 → 等开盘 → 开盘 30 分钟 → 盘中监控 → 午间休市 → 午后重开 → 尾盘 → 收盘竞价 → 收盘复盘 → 三档预案`

| | 对话式 Agent | Kagent |
|---|---|---|
| **谁发起** | 你提的问题 | **时间与数据** |
| **什么时候有反应** | 你开口之后 | **到点换工作区；越界才提醒** |
| **昨天说过的话** | 留在聊天记录里 | **次日按验证点对账** |
| **你不看它时** | 什么都不做 | **照常计算，把当天的账记完** |

它把「可靠」放在「会聊」前面：**规则引擎与策略链负责结构读数、风控和仓位；页面主读 `market_read` 四维，不造综合分；顶层判断卡的 LLM 只改写措辞**。单票分析里的 LLM 结论明确标为“研究观点（非规则）”：`buy/加仓` 会被硬降级为 `watch`，自报仓位会被清空；开仓只能由规则链 `regime → gating → playbook → entry_gate` 产生，旧 `RiskAgent` 不在当前实时主链。不接模型也能用——自动退回规则模板，工作台照常运行。

**验证口径（本版）**：日终把最终判断卡冻结到 `data/memory/predictions.jsonl`，每张卡带原 checks/阈值/到期日；**次一交易日到期后**才按冻结表达式验证。每个检查时点后的首次刷新会把当时的快照冻结到 `data/memory/prediction_snapshots.jsonl`（宽限 10 分钟），求值只读这份时点快照、只用检查时点本身，晚些打开软件不能拿晚到的行情冒充当时盘面；检查时点没捕获到快照的，当日 15:05 记 `expired` 而不是补考。内容变化的同 ID nowcast 不再继承验证状态；新预测账本启用后，旧 `verdict_log` 只留作迁移审计（写入口返回 410，不再写新 seal）。预测账本至少 60 条有效已决预测才开始给出调权建议，且仍需人工确认；n<30 只显示计数，不显示“命中率/已提升”；`expired` 单独计数。

**运行边界**：live 主链是 `kagent.live.*` 的规则函数与 `decision_audit`/`prediction_ledger`；`kagent.agents` 的旧 orchestrator 不属于当前 bootstrap/action/pulse，但 `iv_scan` job 仍走它的 LangGraph StateGraph，顾问 API 与徽章校验也仍有引用，不能把整个包当作死代码。旧模板讨论 `discussion.py` 已删除；bootstrap 里的 `discussion: []` 只是给旧客户端的空字段兼容。

## 它能做什么

- **按时换工作台。** 盘前回看昨天、核对计划；竞价验证高开与溢价；盘中盯持仓和主线；尾盘处理仓位；收盘复盘，盘后给出明天的预案。
- **说出有条件的判断。** 不写「可能上涨」这种话。每条判断都带置信度、下一验证点、证伪条件和对立面。
- **盯住你手里的票。** 盘中持续扫描，触及止损或越过阈值才提醒；没有事先写进剧本的机会，不追。
- **收盘把账结掉。** 收盘先冻结当天的最终预测；次一交易日按冻结的检查条件先验昨日的账。盘中的 nowcast 只用于提示，不冒充“预报命中”。
- **随时能查。** 全市场搜索（A 股 + ETF）、个股行情 / 分时 / 筹码 / 区间扫描、证据链、历史记忆。右栏是**决策审计流**：只展示真实的规则判断、盘中验证、冻结预测、到期结果和人工留痕；LLM 反例在独立的 advisory 区，通过 `POST /api/v2/decision-audit/challenge` 手动请求，无投票权、不改 action/risk/仓位。旧模板讨论已退出 bootstrap 主接口。
- **在纸面账户里试策略。** 按当日剧本模拟买入、减半、止损，记录成交、已平仓和归因教训——全部是模拟，不接真实成交。

## 界面

> 真实行情与界面实拍（1920×1080）。视觉语言为 **Night Ledger / 夜航复盘账簿**，详见 [`DESIGN.md`](DESIGN.md)。

| 时段工作台：报告随阶段切换 | 整体判断：悬停看全文、指标与证伪 |
|---|---|
| ![工作台](docs/ui-shots/readme-board.png) | ![整体判断悬停](docs/ui-shots/readme-judge.png) |
| **证据链：每个结论都能回到原始输入** | **个股：行情、分时、筹码与竞价** |
| ![证据链](docs/ui-shots/readme-evidence.png) | ![个股](docs/ui-shots/readme-stock.png) |
| **区间扫描：按规则看全量分布** | **分时分析：多周期、历史日、规则标注** |
| ![区间扫描](docs/ui-shots/readme-ivscan.png) | ![分时分析](docs/ui-shots/readme-ivchart.png) |

## 60 秒用上

Windows：

```powershell
.\start.ps1
```

脚本默认拉起 Vite + Electron 桌面开发（Vite 只绑定本机回环地址）。需要 **Python ≥ 3.11**、**Node ≥ 22.12**。

手动启动：

```bash
pip install -e .
cd frontend && npm install && npm run dev:desktop
```

纯浏览器调试仍保留：`python run_backend.py 8000` + `cd frontend && npm run dev`。
桌面栈现在是 **Electron 45 + React 19 + Vite 7 + Lightweight Charts 5.4**；
桌面生产包不启动 uvicorn、不开放 HTTP 端口，Electron 经 preload IPC/JSON-RPC 拉起独立的
Python 后端进程；后端再拉起 vendor 的 `opentdxd` C++ 服务，只开 127.0.0.1 随机端口上的
TDX Socket 兼容口。详见 [`docs/DESKTOP.md`](docs/DESKTOP.md) 与
[`docs/DATA_LAYER.md`](docs/DATA_LAYER.md)。

Windows 桌面有两个版本，功能与界面一致。源码态默认 **local**；要用 **cloud** 可启动时加
`--edition cloud`，或构建时执行 `.\scripts\build_win.ps1 -Edition cloud`（打包目录名 /
`edition.txt` 会使其默认 cloud，仍可用 `--edition` 覆盖）：

- **本地桌面版（local）**：双击即用，不依赖 Kagent 远端后端。在「更多 → 模型接入」里自行填写
  OpenAI 兼容接口；历史行情由精简后的 `kagent.data.catalog` 直接读 canonical 数据库，
  实时行情走本机 `opentdxd` C++ 服务（多上游调度/失败切换；只开回环 Socket，
  `--no-http` 关掉 HTTP/SSE）；Python 侧只发方法级 JSON-RPC 与做薄结果适配，
  运行时不再包含 Python `opentdx` / `opentdx_protocol` 协议包。
  桌面版主链路走 **Electron preload IPC + JSON-RPC over stdio**；浏览器调试回退 HTTP + Vite。
  详见 [`docs/TRANSPORT_BRIDGE.md`](docs/TRANSPORT_BRIDGE.md)。
- **云端网关版（cloud）**：首次带 `--remote-url` 启动；LLM / 模型与账户由远端后端
  管控，本地不开放 LLM 配置入口。

两者共用同一份 `kagent.data` 数据层、`vendor/opentdx` 守护进程与
`data/warehouse/2026_12_parquet` 数据库。构建命令与边界见
[`docs/EDITIONS.md`](docs/EDITIONS.md)。

## 边界

- **不接券商、不替你下单。** 它给判断、预案、提醒与风险否决；最后按不按、买多少，由你决定。
- **分配建议默认开启，但不是自动下单。** `KAGENT_ALLOC_AUTOMATION` / `KAGENT_REGIME_TRUSTED` / `KAGENT_SETUP_ALLOC_ENABLED` 默认是 `1`（D16-19）。`KAGENT_ALLOC_AUTOMATION=0` 或 `KAGENT_REGIME_TRUSTED=0` 会回到纯研究观察态；`KAGENT_SETUP_ALLOC_ENABLED=0` 只关闭入场模板候选进入 plans/allocations，不关闭龙头计划。所有分配仍须经过 regime、判断门控、playbook 与建仓确认，且只进入纸面账户。
- **不是稳赚系统。** 规则回测的净期望目前为负，这套规则还没有被证明能赚钱。
- **没有离线推送。** 提醒只在页面里出现；但关闭窗口会**最小化到托盘而不是退出**，盘中 pulse 与收盘冻结/核验继续运行；打包版可在托盘菜单勾选“开机自启（最小化到托盘）”。进程完全退出后不会计算，也不会补发推送。
- **置信度不是概率。** 它只是规则公式分；目前的可验证样本还很少，不足以谈胜率。
- **纸面账户会持久化到本地 workspace。** 状态写入 `data/memory/paper_account.json`（可用
  `KAGENT_PAPER_STATE` 覆盖）；文件损坏会被隔离并在纸面账户页提示，不会静默归零。
- **数据不全会直说。** 缺数据时标记不可用；只有磁盘降级缓存可用时会明确标注 `stale / degraded`，不冒充实时数据。

## 继续读

- 文档地图（先看这里）：[`docs/INDEX.md`](docs/INDEX.md)
- 前端与启动：[`frontend/README.md`](frontend/README.md)
- 设计与产品边界：[`DESIGN.md`](DESIGN.md) · [`PRODUCT.md`](PRODUCT.md)
- 行情数据层口径：[`docs/DATA_LAYER.md`](docs/DATA_LAYER.md)
- 桌面应用：[`docs/DESKTOP.md`](docs/DESKTOP.md)
- 本地版传输层（JSON-RPC over bridge）：[`docs/TRANSPORT_BRIDGE.md`](docs/TRANSPORT_BRIDGE.md)
- 云端网关（机器码 / 充值 / Token 计费）：[`docs/CLOUD.md`](docs/CLOUD.md)
- 测试规程：[`docs/TESTING.md`](docs/TESTING.md)

> ## ⚠️ 重要声明
>
> **本项目仅供学习与研究用途。**
>
> - **不接任何券商下单 API**，只输出规则计划、仓位建议与纸面成交供人工确认；不产生真实委托
> - 不构成任何投资建议
> - 历史回测表现不代表未来收益，市场有风险，决策需独立判断
> - 文中数据均为开发期实测记录，用于说明工程方法，**不构成收益承诺**

[![Star History Chart](https://api.star-history.com/chart?repos=lisonevf/kagent&type=date&legend=top-left)](https://www.star-history.com/?repos=lisonevf%2Fkagent&type=date&legend=top-left)
