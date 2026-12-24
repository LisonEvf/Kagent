<div align="center">

# Kagent

### 一个不会等你提问的 A 股复盘 Agent

**自己看时间 · 自己盯数据 · 自己把昨天的话拿出来对账**

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)]()
[![React](https://img.shields.io/badge/React-18-61dafb)]()
[![License](https://img.shields.io/badge/usage-仅供学习-orange)]()

</div>

> 仅供学习与研究。不接券商，不构成投资建议。

## 为什么是 Agent

大多数 AI 产品仍然是「更强的搜索框」：你不问，它就不动。

但交易日的节奏不等人。9:15 竞价开始，昨天还成立的主线，十分钟后就可能被溢价砸穿；10:47 盘中突然换线，每多犹豫一分钟，处置成本就更高；14:30 尾盘，是当天最后一次决定去留的机会。

**Kagent 不等你开口。** 每个交易日，它沿着交易时钟自己走完一圈：

`盘前归因 → 竞价验证 → 开盘 30 分钟 → 盘中监控 → 尾盘 → 收盘复盘 → 三档预案`

| | 对话式 Agent | Kagent |
|---|---|---|
| **谁发起** | 你提的问题 | **时间与数据** |
| **什么时候有反应** | 你开口之后 | **到点换工作区；越界才提醒** |
| **昨天说过的话** | 留在聊天记录里 | **次日按验证点对账** |
| **你不看它时** | 什么都不做 | **照常计算，把当天的账记完** |

它把「可靠」放在「会聊」前面：**规则引擎负责结构判断、风控和仓位，LLM 只负责把结论说清楚**。不接模型也能用——自动退回规则模板，工作台照常运行。

## 它能做什么

- **按时换工作台。** 盘前回看昨天、核对计划；竞价验证高开与溢价；盘中盯持仓和主线；尾盘处理仓位；收盘复盘，盘后给出明天的预案。
- **说出有条件的判断。** 不写「可能上涨」这种话。每条判断都带置信度、下一验证点、证伪条件和对立面。
- **盯住你手里的票。** 盘中持续扫描，触及止损或越过阈值才提醒；没有事先写进剧本的机会，不追。
- **收盘把账结掉。** 用竞价、开盘 30 分钟和盘中的结果验证昨天的话，把「采信 / 证伪」写回判断；复盘报告留下依据与执行偏差。
- **随时能查。** 全市场搜索（A 股 + ETF）、个股行情 / 分时 / 筹码 / 区间扫描、证据链、历史记忆，以及不同 Agent 角色的讨论。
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

脚本会拉起前后端并打开 http://localhost:5173，停止用 `.\stop.ps1`。需要 **Python ≥ 3.11**、**Node ≥ 18**。

手动启动：

```bash
pip install -e .
python run_backend.py 8000
cd frontend && npm install && npm run dev
```

Windows 桌面有两个版本，功能与界面一致。`main` 分支默认 **local**，`cloud` 分支默认
**cloud**（均可用 `--edition` 覆盖）：

- **无后端桌面版（local）**：双击即用，不连接远端。在「更多 → 模型接入」里自行填写
  OpenAI 兼容接口；历史行情由进程内 `tdxview DataService` 直接读 canonical 数据库，
  实时行情走同进程 opentdx 会话池，无需另起服务。
- **云端网关版（cloud）**：首次带 `--remote-url` 启动；LLM / 模型与账户由远端后端
  管控，本地不开放 LLM 配置入口。

两者共用同一份 tdxview 迁移代码与 `data/warehouse/2026_12_parquet` 数据库，也没有第三套
streamTDX 服务。构建命令与边界见 [`docs/EDITIONS.md`](docs/EDITIONS.md)。

## 边界

- **不接券商、不替你下单。** 它给判断、预案、提醒与风险否决；最后按不按、买多少，由你决定。
- **不是稳赚系统。** 规则回测的净期望目前为负，这套规则还没有被证明能赚钱。
- **没有离线推送。** 提醒只在页面里出现；不打开页面，就等于没收到。
- **置信度不是概率。** 它只是规则公式分；目前的可验证样本还很少，不足以谈胜率。
- **纸面账户只在当前进程里。** 重启后端会清空模拟持仓与成交。
- **数据不全会直说。** 宁可显示不可用，也不用过期数据硬撑。

## 继续读

- 文档地图（先看这里）：[`docs/INDEX.md`](docs/INDEX.md)
- 前端与启动：[`frontend/README.md`](frontend/README.md)
- 设计与产品边界：[`DESIGN.md`](DESIGN.md) · [`PRODUCT.md`](PRODUCT.md)
- 分钟复盘中间件：[`docs/MINUTE_REVIEW.md`](docs/MINUTE_REVIEW.md)
- 测试规程：[`docs/TESTING.md`](docs/TESTING.md)
- 桌面应用：[`docs/DESKTOP.md`](docs/DESKTOP.md)
- 云端网关（机器码 / 充值 / Token 计费）：[`docs/CLOUD.md`](docs/CLOUD.md)

> ## ⚠️ 重要声明
>
> **本项目仅供学习与研究用途。**
>
> - **不接任何券商下单 API**，只输出 `TradeIntent` 供人工确认后自行执行
> - 不构成任何投资建议
> - 历史回测表现不代表未来收益，市场有风险，决策需独立判断
> - 文中数据均为开发期实测记录，用于说明工程方法，**不构成收益承诺**

[![Star History Chart](https://api.star-history.com/chart?repos=lisonevf/kagent&type=date&legend=top-left)](https://www.star-history.com/?repos=lisonevf%2Fkagent&type=date&legend=top-left)
