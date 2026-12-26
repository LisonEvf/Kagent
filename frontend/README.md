# Kagent Frontend v2 — 判断挂起台 / 盯盘作战室

截图见 [`../docs/ui-shots/`](../docs/ui-shots/)。

> ⚠️ 仅学习用途。不接券商下单 API；UI 唯一的写操作是「人工二次确认留痕」，不产生交易指令。

---

## 快速开始

> 桌面栈（2026-12-25）：**Electron 45 + React 19 + Vite 7 + Lightweight Charts 5.4**。
> Electron 通过 preload IPC/JSON-RPC 拉起独立 Python 后端（stdio，无端口）。

```powershell
# Electron 桌面开发：Vite 热更新 + Electron 壳 + Python sidecar
cd frontend
npm install
npm run dev:desktop
```

浏览器调试仍保留：

```bash
# 1) 后端（真实行情，本机 vendor 的 opentdxd 守护进程）
python run_backend.py 8000

# 2) 前端
cd frontend
npm install
npm run dev        # http://localhost:5173（/api 代理到 127.0.0.1:8000，仅浏览器）
```

无后端时页面会显示明确错误与「重试」，**不再注入演示数据**（v1 的 `demoSse` 已删除）。

| 命令 | 说明 |
|---|---|
| `npm run dev:desktop` | Electron 桌面开发（Vite 5173 + Electron + Python sidecar） |
| `npm run dev` | 浏览器 Vite 开发服务器（/api 代理到 127.0.0.1:8000） |
| `npm run build:electron` | 带 Electron CSP 的生产构建（桌面打包前必须用它） |
| `npm run build` | 普通浏览器构建（`tsc -b && vite build`，不带 CSP） |
| `npm start` | 用已构建的 dist 启动 Electron（系统 Python 拉 sidecar） |
| `npm run dist:win` | electron-builder `--win dir`（需先有 `dist/backend`） |
| `npm run typecheck` | 类型检查 |
| `npm test` | Node test runner 前端单测（`tests/*.test.mjs`，59 条） |
| `npm run smoke` | Playwright 冒烟（需先 `build` + `preview`） |
| `npm run perf` | 首屏 / 图表打开耗时 |
| `node scripts/frontend-smoke-all.mjs` | 70 条功能冒烟（需隔离后端 / 预览服务） |
| `node scripts/frontend-smoke-responsive.mjs` | 8 视口响应式 + axe / 焦点回归 |
| `node scripts/shots.mjs` | 抓 8 张关键视图到 `docs/ui-shots/` |
| `npm run shots:readme` | 用 Playwright 重拍 README 的 6 张主图（需 vite 5173 + 后端 8000） |
| `node scripts/ui-review.mjs final` | 抓 1920/1440/1366 截图 + 量字号/溢出/壳层高度（写 `var/ui-review/`） |

---

## 信息架构

```
顶栏 48px：阶段·数据日 │ 涨停/涨占/跌停 │ 量能·中位 │ 仓位纪律 │ 风控 │ 数据源 │ 告警/搜索/设置/取数
决策带 44px：今日建议 + 仓位纪律 + 持仓
时间轴 36px：11 节点时段轴（08:30 → 16:30）+ 下一验证节点倒计时
工作区（三栏）：
  左 244–288px：L1 大盘 / L2 题材线（可折叠、可点个股）/ 自选观察
  中 1fr：盘后=复盘报告；盘中=时段报告；底部=当前时段具体判断
  右 320–372px：整体判断 / 决策审计（同一栏的标签切换）+ 风控裁决
浮层：关注弹窗（自动，点空白可关）· 证据链抽屉 · 个股原位视图 · 告警历史 · 搜索（A 股 + ETF，点空白 / Esc 关）· 历史记忆 / 纸面账户
```

## 组件

| 组件 | 职责 |
|---|---|
| `board/SlotConclusion.tsx` | 时段结论：当下市场+判断的「现在做什么/不做」结论卡 + 依据（回看显示该时段冻结的那份）；旧规则清单折叠为底稿 |
| `StatusBar.tsx` | 阶段、规则结构、基调、仓位、风控、数据质量与取数时间、挂起计数 |
| `WatchPool.tsx` | L1/L2/L3 观察池；标的点击 → 核验面板 |
| `ActionDesk.tsx` | 行动台：时段清单（看什么/做什么/不做什么/缺什么）+ 标的计划（买点/止损/目标/仓位/盈亏比）+ 持仓卖出侧与录入 |
| `JudgementCard.tsx` | 判断卡：挂起状态条 + 结论 + 指标 + WHEN/WHY/HOW + 证伪 + 置信度曲线 + 证据/验证/采纳/存疑 |
| `MarketPulse.tsx` | 指数（20 日迷你走势）、涨跌宽度、涨停、量能倍数、大小盘价差、概念热度 |
| `VerificationPlanCard.tsx` | 下一交易日三段验证点（竞价 / 开盘 30 分钟 / 盘中），全部 pending |
| `DecisionAuditFlow.tsx` | 决策审计：真实规则判断、盘中验证、冻结预测、到期结果与人工留痕；旧 `DiscussionFlow.tsx` 只保留类型兼容，不再挂到主看板 |
| `EvidenceDrawer.tsx` | 四 TAB：自动输入 / 推理链 / 规则命中 / 验证记录 + 原始 JSON |
| `AttentionModal.tsx` | 关注弹窗：为什么弹 + Agent 判断 + 二次确认 + K 线/分时（SVG）+ 筹码概览 |
| `HistoryPage.tsx` | 历史记忆：日期时间线、单日档案；打开「纸面账户与教训」时切成完整纸面视图 |
| `PaperAccount.tsx` | 纸面账户：立即执行一次、当前持仓、成交 / 已平仓、教训与提案；仅模拟，不接券商 |
| `ReviewReport.tsx` / `JudgeRail.tsx` | 盘后复盘报告（连续纸面、判断账本、结算）与右栏“整体判断 / 决策审计”的标签切换 |
| `VerificationPanel.tsx` | 核验面板：分时 / 日 K（lightweight-charts，关键位）+ 筹码分布（SVG） |
| `ChipProfile.tsx` | 筹码分布：对数价格轴、60 日收盘路径、价格分箱筹码柱、现价/成本/峰/90% 区间 |
| `MiniChart.tsx` / `Sparkline.tsx` | 纯 SVG 迷你图（弹窗与卡片用，避免图表库初始化开销） |
| `AuctionPanel.tsx` | 竞价面板：结论、三看打勾、板块高开、龙头竞价序列、做 T 偏离 |
| LLM 配置边界 | `local` 无后端桌面版：「更多 → 模型接入」自行配置 OpenAI 兼容接口；`cloud` 云端网关版：不渲染/不挂载本地 LLM 配置，模型由后端分配 |
| `store/useStore.ts` | 数据加载、25s 判断轮询、浮层状态、标的行情缓存、人工留痕 |
| `api.ts` | `/api/v2` 客户端（通过 ApiTransport：Electron IPC bridge 或 HTTP） |
| `electron/main.cjs` / `preload.cjs` | Electron 壳：沙箱窗口、白名单桥、Python sidecar 生命周期 |
| `transport/` | `ApiTransport` 的 HTTP / Electron bridge 实现与启动期选择 |

## 数据流

```
kagent/live/service.py（全 A + 指数 + 板块 + 个股 + 筹码，45s TTL / 磁盘降级）
        │  经 kagent/data/gateway.py → SemanticClient → 本机 opentdxd (vendor/opentdx/bin)
        │  历史查询 → kagent/data/catalog.py（DuckDB 只读 canonical 仓库）
        ├─ judgements.py（挂起判断 + 置信度演化 + WHEN/WHY/HOW）
        ├─ decision_audit.py（决策审计流；旧 discussion.py 已删除）
        └─ api.py  /api/v2/*  ──►  frontend（bootstrap 一次 + judgements 轮询 + stock 按需）
```

关键约束：

- 结构类型由 `RuleEngine.evaluate_all` 判定，页面主读 `market_read` 四维读数；`classify_structure` 仅是旧宽度标签的兼容别名。UI 以「规则判定」标签与 LLM 判断卡并列展示，两者不混为一谈。
- 资金流字段在证据与讨论中均标注「仅交叉验证，不进入触发条件」。
- 徽章只由验证 Agent 写入；挂起判断上限置信度 0.90。

### 纸面账户（模拟，不接券商）

入口：历史记忆 →「纸面账户与教训」→「立即执行一次」。它按当日剧本 / 计划做模拟买卖，用于积累复盘样本；不写真实成交。

- T1 / MA5 减半只触发一次；当日已卖出的代码当日不买回（止损日不反手）。
- 部分止盈后清仓的 ClosedTrade 聚合整轮持仓（股数 / 成本 / 盈亏 / 加权卖价），不再只算最后一段。
- 清仓后再建仓的归因取最近一笔 BUY 的剧本 / 凯利上下文；一手仓 T1 直接写「清仓」。
- 页面有当前持仓表（成本 / 现价 / 市值 / 浮动盈亏）；1600 下纸面视图占满历史层剩余高度，390 下成交表横向滚动。
- 引擎状态持久化到 `data/memory/paper_account.json`：重启后恢复持仓 / 成交 / 日运行状态；
  文件损坏会被改名为 `.corrupt-*` 隔离，并在纸面账户里显示告警。
- 回归：`python -m pytest tests/test_paper.py -q` → 48 passed。

## 设计令牌

`src/theme-v6.css`（最后加载，只覆盖视觉）+ `src/theme.ts`（图表同步）；完整规范见根目录 `DESIGN.md`。
墨蓝底 `#071118`、纸面 `#0d1a22` / 抬升 `#12222b` / `#182b36`；文字 `#edf3ef` / `#b8c7c5` / `#91a6a8`；
涨 `#f26d78` / 跌 `#36c7a0`（A 股惯例）；强调 `#7ab9ff`、挂起 `#dfae5c`、采信 `#39c8a7`、证伪 `#f47a7a`、修正 `#d491b6`。
字体：`Noto Serif SC` 记日期与小节标题，`Noto Sans SC` 记界面，`Bahnschrift` 记数字；主看板可见文字最小 12px。

壳层：顶栏 48px + 决策带 44px（今日建议 + 仓位纪律 + 持仓）+ 时间轴 36px = 128px。
1440 下三栏为 252 / 1fr / 332（1600+ 为 264 / 1fr / 344）；≤1180 自动改为纵向堆叠。复盘结论默认只展开第一条，历史结算默认三条、可展开到六条。

## 验收（DoD）

| 项 | 结果 |
|---|---|
| 类型检查 / 构建 | ✅ `tsc -b && vite build` |
| 前端单测 | ✅ `npm test` 59 / 59 |
| 冒烟 | ✅ 70 条功能冒烟（2026-12-16，`trade_date=2026-12-15` 盘后基线） |
| 纸面回归 | ✅ `tests/test_paper.py` 48 passed（同一档案第 4 节） |
| 首屏 | 见 `perf-firstscreen.mjs`（FCP 口径） |
| 图表 | 700ms 内打开面板（含首次 `/stock` 取数；缓存命中后 <500ms） |
| 无聊天输入 / 无下单 | ✅ 讨论流底部明示；`/api/v2` 无 order 路由（后端测试断言） |
