# Kagent Frontend — 交易复盘与盘中验证工作台（React）

`docs/plan.md` 第 8 节「UI 工作台」的落地实现（Phase 4/5）。纯前端无后端时通过演示 SSE 流（`demoSse.ts`）模拟「盘中实时监控」；真实后端 `/sse` 上线后由 `sseClient.ts` 切换。

> ⚠️ **仅学习用途**。本系统不接券商下单 API，只输出 `TradeIntent` 供人工确认。

---

## 快速开始

```bash
cd frontend
npm install          # 首次安装依赖
npm run dev          # 启动 Vite 开发服务器（http://localhost:5173）
npm run build        # 类型检查 + 生产构建（tsc -b && vite build）
npm run typecheck    # 仅类型检查（tsc -b --noEmit）
npm run preview      # 预览生产构建
```

构建产物在 `dist/`。无后端时页面自动跑演示 SSE 流，覆盖 S0–S9 全状态机。

---

## 技术栈

| 层 | 选型 | 说明 |
|---|---|---|
| 构建 | Vite 5 | 开发服务器 + 生产打包 |
| 语言 | TypeScript 5.6 | `strict` + `noUnusedLocals/Parameters` |
| UI | React 18 | 函数组件 + Hooks |
| 状态 | Zustand 4 | 单一根 store 广播状态机 + 讨论流 + 抽屉/面板 |
| 图表 | lightweight-charts 4 | 核验面板 K 线/分时/5 日/周 K |

---

## 目录结构

```
frontend/src/
├── main.tsx                    # 入口（StrictMode + createRoot）
├── App.tsx                     # 根组件：状态机 + SSE 数据源 + 顶层横幅
├── global.d.ts                 # 全局声明（演示模式已移入 store 的 demoMode 字段）
├── theme.ts                    # 主题：语义化配色 + 角色色 + 状态灯
├── styles.css                  # 工作站布局：状态条 48px + 三栏 + 时间轴 64px
├── types.ts                    # 共享类型（DiscussionMessage / PhaseState / ConclusionCard …）
├── components/
│   ├── StatusBar.tsx           # ① 状态条：时钟/阶段/市场基调灯/仓位/风控/折叠开关
│   ├── WatchPool.tsx           # 观察池：L1/L2/L3 三层标的芯片 + 角标
│   ├── MainStage.tsx           # 主舞台：当前态结论卡（PHASE_CARDS）
│   ├── SignalFeed.tsx          # 右栏：讨论流/风控裁决 Tab + 折叠
│   ├── RiskDesk.tsx            # 风控拦截面板（BLOCK/RISK_HALT 态）
│   ├── Timeline.tsx            # ⑥ 时间轴：盘后→盘前→竞价→开盘→盘中→做T→收盘
│   ├── ConclusionCard.tsx      # 结论卡：判定/置信度/徽章/证据摘要/证伪条件/按钮
│   ├── AcceptanceBadge.tsx     # 采信徽章：5 态 + 状态变更脉冲动画
│   ├── StockChip.tsx           # 标的芯片：名称/代码/层级/徽章/涨跌幅
│   ├── EvidenceDrawer.tsx      # 证据抽屉：四 TAB（输入/LLM/规则/验证）+ 原始 JSON
│   ├── DiscussionFlow.tsx      # 讨论流：过滤/@引用跳转/展开原始输入
│   └── VerificationPanel.tsx   # 核验面板：图表 + Canvas 标注（关键位/验证点）
└── store/
    ├── useStore.ts             # Zustand 根 store（状态机 + actions + 折叠规则）
    ├── demoData.ts             # 演示数据：DISCUSSION / PHASE_CARDS / EVIDENCE / EMPTY_PHASES
    ├── demoSse.ts              # 演示 SSE 流：按时间轴播发讨论流 + 阶段切换
    └── sseClient.ts            # SSE 客户端：EventSource 直连 /sse，兜底演示流
```

---

## 架构要点

### 状态机驱动 UI（PhaseState）

`useStore` 承载 S0–S9 全部状态：`IDLE / AFTER_HOURS_REVIEW / PLAN_READY / PREMARKET / AUCTION / OPEN_VERIFY / INTRADAY_MONITOR / T_WINDOW / BLOCK / RISK_HALT / CLOSE_JOURNAL`。

`setPhase()` 内置 §8.2 折叠规则：
- 进入盘中（`INTRADAY_MONITOR`）且无事件 → 折叠左栏、角标计数。
- 有 PASS/WARN 事件 → 展开右栏讨论流。
- `BLOCK` / `RISK_HALT` → 打开风控拦截面板。

### 数据源：演示 SSE → 真实后端

- 无后端：`App.tsx` 400ms 内未连上真实流则降级，`useStore` 置 `demoMode=true`，`demoSse.ts` 按时间轴播发 `discussion` / `phase` / `status` 消息。
- 真实后端：`sseClient.ts` 直连 `/sse`（Vite 代理到 `127.0.0.1:8000`），订阅后端自定义 `event:` 类型（`phase` / `status` / `discussion` / `verification`），消息形态对齐后端 `SignalEvent.to_envelope()`。

### 核验面板：Canvas 标注层

`VerificationPanel.tsx` 用 lightweight-charts 渲染 K 线，Canvas 叠加标注（不改图表库渲染）：
- 关键位（最高/最低，近似昨高/今开）水平虚线。
- 验证点（开盘验证 @09:31 附近）竖线。
- DoD：点击标的 500ms 内打开图表。

### 采信徽章（AcceptanceBadge）

5 态徽章：`confirmed / accepted / pending / falsified / recompute`，状态变更时脉冲动画一次。

---

## 与后端对接（未来）

真实后端上线后：
1. `vite.config.ts` 的 `server.proxy` 已配置 `/sse`、`/api` → `127.0.0.1:8000`。
2. `sseClient.ts` 的 `EventSource('/sse')` 直连；`demoSse.ts` 不再使用。
3. 消息形态对齐后端 `SignalEvent.to_envelope()`（`discussion` / `phase` / `status` 三种 type）。

---

## 已知约束

- `lightweight-charts` v4 类型：`ColorType` 是 enum（用 `ColorType.Solid`），`timeScale` 选项（非 `time`），`ISeriesApi<'Candlestick', Time>`。
- `tsconfig.node.json` 已移除（单 tsconfig + `noEmit`，无 project references）。
- `svelte` / `fastapi` 等未引入；本仓库为纯前端。
