# Kagent Frontend v2 — 判断挂起台 / 盯盘作战室

`docs/plan.md` 第 8 节 UI 规范的重新梳理版，规格与设计取舍见 [`../docs/ui-v2-spec.md`](../docs/ui-v2-spec.md)，截图见 [`../docs/ui-shots/`](../docs/ui-shots/)。

> ⚠️ 仅学习用途。不接券商下单 API；UI 唯一的写操作是「人工二次确认留痕」，不产生交易指令。

---

## 快速开始

```bash
# 1) 后端（真实行情，opentdx 0.2.4）
python run_backend.py 8000

# 2) 前端
cd frontend
npm install
npm run dev        # http://localhost:5173（/api 已代理到 127.0.0.1:8000）
```

无后端时页面会显示明确错误与「重试」，**不再注入演示数据**（v1 的 `demoSse` 已删除）。

| 命令 | 说明 |
|---|---|
| `npm run dev` | Vite 开发服务器 |
| `npm run build` | `tsc -b && vite build` |
| `npm run typecheck` | 类型检查 |
| `npm run smoke` | Playwright 冒烟（需先 `build` + `preview`） |
| `npm run perf` | 首屏 / 图表打开耗时 |
| `node scripts/shots.mjs` | 抓 8 张关键视图到 `docs/ui-shots/` |

---

## 信息架构

```
状态条：阶段·数据日 │ 规则结构 │ 基调 │ 仓位 │ 风控 │ 数据质量 │ 挂起 n/N │ 时钟 │ 重取
左栏   ：L1 大盘情绪 / L2 主线核心（可点开核验）/ L3 持仓（空仓显式说明）
主舞台 ：① 判断挂起台（2×2） ② 市场脉冲 ③ 下一交易日验证清单
右栏   ：团队讨论（角色/@责任链/证据 chip/分歧过滤）+ 风控裁决
时间轴 ：8 节点闭环 + 下一验证节点倒计时
浮层   ：关注弹窗（自动）· 证据链抽屉 · 核验面板（分时/日K/筹码分布）
```

## 组件

| 组件 | 职责 |
|---|---|
| `StatusBar.tsx` | 阶段、规则结构、基调、仓位、风控、数据质量与取数时间、挂起计数 |
| `WatchPool.tsx` | L1/L2/L3 观察池；标的点击 → 核验面板 |
| `ActionDesk.tsx` | 行动台：时段清单（看什么/做什么/不做什么/缺什么）+ 标的计划（买点/止损/目标/仓位/盈亏比）+ 持仓卖出侧与录入 |
| `JudgementCard.tsx` | 判断卡：挂起状态条 + 结论 + 指标 + WHEN/WHY/HOW + 证伪 + 置信度曲线 + 证据/验证/采纳/存疑 |
| `MarketPulse.tsx` | 指数（20 日迷你走势）、涨跌宽度、涨停、量能倍数、大小盘价差、概念热度 |
| `VerificationPlanCard.tsx` | 下一交易日三段验证点（竞价 / 开盘 30 分钟 / 盘中），全部 pending |
| `DiscussionFlow.tsx` | 团队讨论：角色配色、@ 责任链、event_id、证据 chip、过滤器；风控裁决卡 |
| `EvidenceDrawer.tsx` | 四 TAB：自动输入 / 推理链 / 规则命中 / 验证记录 + 原始 JSON |
| `AttentionModal.tsx` | 关注弹窗：为什么弹 + Agent 判断 + 二次确认 + K 线/分时（SVG）+ 筹码概览 |
| `VerificationPanel.tsx` | 核验面板：分时 / 日 K（lightweight-charts，关键位）+ 筹码分布（SVG） |
| `ChipProfile.tsx` | 筹码分布：对数价格轴、60 日收盘路径、价格分箱筹码柱、现价/成本/峰/90% 区间 |
| `MiniChart.tsx` / `Sparkline.tsx` | 纯 SVG 迷你图（弹窗与卡片用，避免图表库初始化开销） |
| `AuctionPanel.tsx` | 竞价面板：结论、三看打勾、板块高开、龙头竞价序列、做 T 偏离 |
| `LlmSettings.tsx` | 模型接入弹窗：服务商预设 / base_url+key / 模型 / 测试连接 / 保存即热切换（`Ctrl+,`） |
| `store/useStore.ts` | 数据加载、25s 判断轮询、浮层状态、标的行情缓存、人工留痕 |
| `api.ts` | `/api/v2` 客户端（bootstrap / judgements / stock / decision / action / holdings / llm-*） |

## 数据流

```
opentdx 0.2.4 ──► kagent/live/service.py（全 A + 指数 + 板块 + 个股 + 筹码，45s TTL / 磁盘降级）
                     │
                     ├─ judgements.py（挂起判断 + 置信度演化 + WHEN/WHY/HOW）
                     ├─ discussion.py（讨论流）
                     └─ api.py  /api/v2/*  ──►  frontend（bootstrap 一次 + judgements 轮询 + stock 按需）
```

关键约束：

- 结构类型由规则引擎判定（`classify_structure`），UI 以「规则判定」标签与 LLM 判断卡并列展示，两者不混为一谈。
- 资金流字段在证据与讨论中均标注「仅交叉验证，不进入触发条件」。
- 徽章只由验证 Agent 写入；挂起判断上限置信度 0.90。

## 设计令牌

`src/theme.ts` + `src/styles.css`：深色底 `#080b11`、面板 `#0e131b`；涨 `#f6465d` / 跌 `#0ecb81`（A 股惯例）；
挂起 `#f5b53d`、采信 `#22c9a0`、证伪 `#ff5c5c`、修正 `#b57bff`。

## 验收（DoD）

| 项 | 结果 |
|---|---|
| 类型检查 / 构建 | ✅ `tsc -b && vite build` |
| 冒烟 | ✅ 4 张判断卡全挂起、8 节点时间轴、8 条讨论、证据 4 TAB、核验 3 TAB、0 控制台错误 |
| 首屏 | 见 `perf-firstscreen.mjs`（FCP 口径） |
| 图表 | 700ms 内打开面板（含首次 `/stock` 取数；缓存命中后 <500ms） |
| 无聊天输入 / 无下单 | ✅ 讨论流底部明示；`/api/v2` 无 order 路由（后端测试断言） |
