# Kagent 前端与纸面账户测试档案 · 2026-12-16

**最终状态：** 2026-12-16 发现的前端功能缺陷已修复；纸面买卖的重复触发、止损反手与平仓统计已修复；纸面账户前端在 1600 / 1366 / 390 下完成体验验收。

本档案合并了当天的四份轮次报告；旧中间报告、重复截图和失效数据基线的原始 JSON 已清理，只保留这一份说明与代表性证据。

## 1. 总览

| 阶段 | 范围 | 结果 |
|---|---|---:|
| 首轮全功能冒烟 | 70 条功能用例 + 8 视口 responsive/a11y | 62 / 70，8 失败归并 **6 个独立缺陷**（2 高 / 2 中 / 2 低）；另有 5 项可访问性/语义问题 |
| 修复验证 | 6 个功能缺陷 + 5 项可访问性 | **70 / 70**；8 视口顶栏无裁切；axe 0；焦点循环 22/22；typecheck / build / npm test 通过 |
| 第二轮 UI | 更多菜单被裁；模型接入弹窗旧皮肤 / 空白处不能关闭 | 2 项均修复；**70 / 70**；8/8 视口菜单在视口内且逐项可点；弹窗 axe 0 |
| 纸面买卖测试 | 纸面逻辑 + 历史记忆里的纸面账户体验 | `tests/test_paper.py` **48 passed**（新增 7 条）；UI 流程买入 → T1 减半 → 止损清仓全部通过，重复执行无副作用 |
| 最终工作树 | 纸面前端 UX 修改之后 | `npm run typecheck` ✓、`npm test` **26 / 26** ✓、`npm run build` ✓（CSS 228.54 kB / JS 395.63 kB） |

> **数据基线提醒：** 前两轮的 70 / 70 是在 `trade_date=2026-12-15` 的盘后数据上得到的。09:45 后数据切到 12-16 盘中；10:09 用同一套旧用例复跑得到 53 / 70，失败集中在告警、持仓、盘后按钮、区间日期等数据基线（纸面 H05 仍通过）。这 17 条需要按盘中数据重写，**不能当作当前版本的 UI 回归结论，也不能沿用早上的 70 / 70 作为当前证明**。本档案的最终验收以定向纸面流程、类型检查、前端单测和构建为准。

## 2. 测试环境

- 被测构建：Vite production build 预览 `http://127.0.0.1:5174/`；React 18 + TypeScript + Vite。
- 隔离后端：临时副本 `127.0.0.1:8001`；LLM 配置 offline；真实 5173 / 8000 未写入。
- 首轮基准数据：`trade_date=2026-12-15`；21 条题材线、5 条整体判断、8 条讨论、7 个时间轴节点、3 条告警。
- 功能冒烟：`frontend/scripts/frontend-smoke-all.mjs`（70 条）；响应式 / a11y：`frontend/scripts/frontend-smoke-responsive.mjs`（8 视口 + axe）。
- 纸面场景（仅临时沙箱）：601127 赛力斯，OPEN / 单票 10% / T1 11 / T2 12 / stop 9；走真实「立即执行一次」按钮、`/api/v2/paper/run` 和纸面引擎，只替换 `_paper_inputs`。

## 3. 首轮：全功能与响应式

### 3.1 六个功能缺陷

| ID | 缺陷 | 修复 | 验证 |
|---|---|---|---|
| F-01（高） | 回补状态加载后顶栏内容宽达 2041px；1280 / 1600 / 1920 的按钮被 `overflow:hidden` 截掉 | [TopBar.tsx](../../frontend/src/board/TopBar.tsx) 加来源短文案；[theme-v6.css](../../frontend/src/theme-v6.css) 加 1500–2299 宽度守卫；[BackfillChip.tsx](../../frontend/src/board/BackfillChip.tsx) 补 title | 8 视口无裁切；强制回补状态下 7 个宽度无裁切；S02 取数 HTTP 200 |
| F-02（高） | 分时分析页内层 `.backdrop` 盖住面板，鼠标点不到周期按钮 | [IvChartPage.tsx](../../frontend/src/components/IvChartPage.tsx) 删除内层 backdrop；`useDismiss` 的 ref 改为 overlay | M02 五周期可点、点外部可关；不再被 pointer 拦截 |
| F-03（中） | 告警「打开 K 线」实际打开分时 | [BoardApp.tsx](../../frontend/src/board/BoardApp.tsx) `openInStage` 消费 `StockTab` 参数 | 「打开 K 线」→ 日K；「打开分时」→ 分时 |
| F-04（中） | 历史记忆「再分析」只打开分时，不发分析请求 | [HistoryPage.tsx](../../frontend/src/components/HistoryPage.tsx) / [BoardApp.tsx](../../frontend/src/board/BoardApp.tsx) 传 `analysis` tab 并调用 `runStockAnalysis` | H04：stab 为「分析」，POST 分析 1 次 |
| F-05（低） | 时间轴回看显示 `premarket` / `t_window` / `plan` 内部键名 | [PhaseBar.tsx](../../frontend/src/board/PhaseBar.tsx) 加 `REVIEW_KEY_LABEL` 映射 | T01 / T05 / T07 中文阶段名通过 |
| F-06（低） | 搜索按钮 title 宣称 Ctrl+K，但该快捷键打开分时分析 | [TopBar.tsx](../../frontend/src/board/TopBar.tsx) title 改为「搜索标的（全市场）」 | S05：Ctrl+K 仍按约定打开分时分析；title 不再误导 |

代表截图：[主界面 1600](evidence/main-1600.png)。

### 3.2 可访问性 / 语义

| 项 | 修复 | 验证 |
|---|---|---|
| 证据抽屉焦点 | [EvidenceDrawer.tsx](../../frontend/src/components/EvidenceDrawer.tsx) 加 tabIndex / aria-modal / 焦点循环 / 关闭归还焦点 | 打开后焦点在抽屉；22 次 Tab 22/22 留在抽屉；关闭回触发按钮 |
| 讨论引用证据 | [DiscussionFlow.tsx](../../frontend/src/components/DiscussionFlow.tsx) `.ref` 从 span onClick 改为 button | R05、axe 通过 |
| 自选行键盘 | [WatchListCard.tsx](../../frontend/src/components/WatchListCard.tsx) 整行与「移出自选」拆成同级 button | `.watch-open` 可聚焦；axe nested-interactive 清零 |
| 时间轴语义 | [TimelineBar.tsx](../../frontend/src/board/TimelineBar.tsx) group + 原生 button + aria-current | T01–T07 通过，不再覆盖 button role |
| 更多菜单键盘 | [MoreMenu.tsx](../../frontend/src/board/MoreMenu.tsx) aria-expanded/controls + menu roles + ↑↓/Home/End + Esc 归还焦点 | S08、人工键盘检查通过 |

axe-core（WCAG 2 A/AA + 2.1 A/AA，1440 主界面与模型弹窗）0 violations；`prefers-reduced-motion` 下动效时长 0.00001s。

### 3.3 第二轮 UI

- **更多菜单被裁**：菜单原来在 `.topline { overflow:hidden }` 内绝对定位，1024px 时左边界到达 -146px。改为 `position: fixed` 按触发按钮定位、夹在视口 8px 边距内、resize 重算；打开时 `focus({preventScroll:true})`。8/8 视口 `insideViewport + hitAll`；1024 从 `left=-146` 修到 `left=8`。[菜单 1600](evidence/more-menu-1600.png)、[菜单 1024](evidence/more-menu-1024.png)。
- **模型接入弹窗**：去掉所有点击都会被 `.settings-wrap` 挡住的独立 backdrop；空白按下/松开判定、焦点陷阱、aria-labelledby/describedby、标题标识与 Night Ledger 皮肤。S09 通过；24 次 Tab 不离开弹窗；点击空白关闭且不误触底层。[弹窗 1600](evidence/settings-1600.png)、[弹窗 390](evidence/settings-390.png)。
- 这两项修复后功能冒烟仍 70 / 70；主界面 / 弹窗 axe 0。

## 4. 纸面买卖

### 4.1 受控流程实测

| 步骤 | 剧本输入 | 实际结果 |
|---|---|---:|
| 12-16 | OPEN，价格 10.00 | 买入 10,000 股 @10.002，费用 26，现金 899,953.99 |
| 12-17 | 价格 11.20，触达 T1 | 卖出 5,000 股 @11.198，已实现 5,924.45；剩 5,000 股 |
| 12-17 再点一次 | 价格仍 11.20 | 不再卖出；仍 2 笔成交 / 5,000 股 |
| 12-17 | 价格 9.00，跌破止损 | 卖出余下 5,000 股 @8.998；1 笔已平仓 / 3 笔成交；权益 1,000,857 |
| 12-17 再点一次 | 价格仍 9.00 | 不再反手买入；0 持仓；「今天已卖出 → 同日不反手买回」 |

聚合 ClosedTrade：`shares=10000, pnl=857.26, ret_pct=0.86%, win=true, win_rate=100%`。

修复前同路径：已实现 +466.35 但 closed `pnl=-516.44 / win=false / win_rate=0%`；同日多次减半会 10000→5000→2500→1200…

### 4.2 修复的纸面逻辑

| # | 现象 | 修复 |
|---|---|---|
| P1 | T1 / MA5 减半在每次重跑时重复；同日多次运行会把仓位折到清仓 | [paper.py](../../kagent/strategy/paper.py) Position 加 `t1_done / ma5_done`；[paper_engine.py](../../kagent/strategy/paper_engine.py) `_sell_pass` 只触发一次 |
| P2 | 止损卖出后同一轮低价反手买回同一只票（卖 10,000 后买 11,500） | `_day.sold_codes` + `_buy_pass` 跳过；`explain_idle` 返回 `SOLD_TODAY` |
| P3 | 部分止盈后清仓的 ClosedTrade 只算最后一段，胜率与 pnl 反向 | [paper.py](../../kagent/strategy/paper.py) `PaperAccount.sell` 累计整轮卖出股数 / 成本 / 盈亏 / 成交额；清仓聚合成一条，`close_price` 用加权平均 |
| P4 | 清仓后再建仓仍沿用第一笔买入的 reason / action / regime / kelly | `_entry_buy` 倒序取当前持仓最近一笔 BUY 的上下文 |
| P5 | 一手仓 T1 实际只能全卖，文案却写「减半」 | 不足两手时原因写「清仓（一手无法再拆半）」，同日反手由 P2 拦住 |
| 测试 | 卖出优先级无回归 | 新增 stop > T2 > T1 > MA5 的多条件测试（行为保持既有优先级） |

`python -m pytest tests/test_paper.py -q` → **48 passed**（原 41 + 新增 7）。

### 4.3 原生前端体验修复

- **纸面账户从 46vh 小抽屉变成完整视图**：`.hist-paper` 原 1600 下 `clientHeight=438 / scrollHeight=537`，1366 下 352 / 537；成交记录和已平仓被截。此后面板加 `show-paper`：隐藏 `hist-stats / stock-search / hist-body`，`hist-paper` 占满剩余高度。1600：887 / 887；1366：655 / 835；内容完整可读。
- **当前持仓表**：买入后显示标的、建仓日、股数、成本、现价、市值、浮动盈亏；T1 后显示 5000 股 / +5977（+11.95%）；清仓后自动消失。
- **历史层焦点与 Esc**：打开后焦点进入 `.hist-panel`；Tab 15/15 留在历史层，纸面视图 20/20；Paper 打开时 Esc 先返回历史（overlay 保留），再按才关整层；点遮罩同样先退出纸面。内部「关闭」改名「返回历史」。补 `aria-modal`、`aria-expanded`、`aria-controls`。
- **390px 窄屏**：历史和纸面头部可换行；统计卡 2 列；三张表用 `pa-table-wrap` 横滑（表格 760px，内容区 320px）；`docSW=390` 无页面级横向溢出。[前](evidence/before-390.png) / [后](evidence/after-390.png) / [底部](evidence/after-390-bottom.png)。
- **操作反馈**：`load` 改为 async；`runNow` / `reset` await 重载完成后再解除 busy；`ok:false` 显式报错；成功后清旧错误；区域 `aria-busy`、错误 `role=alert`、按钮 `type=button`。
- **主页面崩溃**：PhaseReport fallback TargetCard 在 action 尚未返回时缺 `entry/stop/target`，读取 `plan.entry.zone` 触发页面级错误。补可选读取后，用延迟 2.6s 的 `/api/v2/action` 复测：4 张 fallback 卡、`pageerror=0`。[截图](evidence/phase-fallback-diagnostic.png)。

纸面证据：[买入](evidence/after-buy-1600.png) · [T1 减半](evidence/after-t1-1600.png) · [清仓](evidence/after-closed-1600.png) · [1366](evidence/after-1366.png) · [旧版底部被裁](evidence/before-old-clip-1600.png)。

## 5. 最终验收与已知限制

| 检查 | 结果 |
|---|---:|
| `python -m pytest tests/test_paper.py -q` | 48 passed |
| `npm test`（Node test runner） | 26 / 26 |
| `npm run typecheck` | 通过 |
| `npm run build` | 通过（CSS 228.54 kB / JS 395.63 kB） |
| 纸面流程 pageerror | 0 |
| History Tab 焦点 | 15/15（纸面 20/20） |
| 390 页面级横向溢出 | 无（docSW=390） |
| 12-15 盘后基线下的 70 条功能冒烟（前两轮） | 70 / 70；10:09 数据切到 12-16 盘中后旧基线 53 / 70，需重写 |

仍存在 / 未改：

- 纸面引擎 `paper_engine._engine` 是进程内单例：后端重启会丢纸面持仓/成交；本轮只修正买卖逻辑与统计，没有改持久化。
- 旧的 70 条功能脚本固定在 12-15 盘后状态；在 12-16 盘中数据上未完成重写，因此 10:09 的 53 / 70 不能算通过，也不能算本轮 UI 回归。
- 本档案早两轮的 70 / 70 是当时工作树的实测结果；最终纸面 UX 改动之后没有在 12-15 旧数据上复跑全量 70 条。

## 6. 证据与原始结果

**截图**

- [主界面 1600](evidence/main-1600.png)
- [更多菜单 1600](evidence/more-menu-1600.png) · [更多菜单 1024](evidence/more-menu-1024.png)
- [模型接入 1600](evidence/settings-1600.png) · [模型接入 390](evidence/settings-390.png)
- [纸面 1600 修复前被裁](evidence/before-old-clip-1600.png)
- [纸面买入](evidence/after-buy-1600.png) · [纸面 T1](evidence/after-t1-1600.png) · [纸面清仓](evidence/after-closed-1600.png)
- [纸面 1366](evidence/after-1366.png) · [纸面 390](evidence/after-390.png) · [纸面 390 底部](evidence/after-390-bottom.png)
- [PhaseReport fallback 诊断](evidence/phase-fallback-diagnostic.png)

**JSON**

- 第二轮功能结果：[round2-functional.json](results/round2-functional.json)
- 第二轮响应式 / a11y：[round2-responsive-a11y.json](results/round2-responsive-a11y.json)
- 第二轮汇总：[round2-summary.json](results/round2-summary.json)
- 纸面 UX 汇总：[paper-ux-summary.json](results/paper-ux-summary.json)
- 纸面 UX 明细：[paper-ux-desktop.json](results/paper-ux-desktop.json) · [paper-ux-responsive.json](results/paper-ux-responsive.json)

**相关规范**：[DESIGN.md](../../DESIGN.md) · [PRODUCT.md](../../PRODUCT.md) · [前端 README](../../frontend/README.md)。

## 7. 用户复核追加修复（11:10）

- **专注模式主区塌成 1px**：`.board3.zen` 隐藏观察池 / 洞察栏后，剩余 `.stage3` 仍按三个网格轨自动落进宽 0 的 `--w-left` 第一轨。给 zen 只保留单条 `minmax(0,1fr)` 轨后，1600 下主界面主区 `992 → 1600px`，个股模式 `1336 → 1600px`；退出专注恢复原三栏。
- **搜索点空白不关闭**：`.searchwrap` 自身是全屏 fixed 层并 `stopPropagation`，点空白目标永远在它内部。去掉 `modal-backdrop` 包裹与冒泡阻断，改由顶层 `.searchwrap` 使用 `useDismiss`（target / mousedown 必须在空白本身，内部输入/结果不误关）。
- **搜索不到 ETF**：`/api/v2/search` 现在合并独立的 `LiveMarketService.etf_rows()`（`CATEGORY.ETF`，1,737 条有效、`kind="etf"`、缓存 120s；取数失败只降级为 A 股搜索）。实测 `ETF` 20 条带 ETF 徽标、`沪深300ETF` 25 条、`510300` 命中 1 条；点击 ETF 可打开个股页并完成加载。
- **关注弹窗点空白不关闭**：`useDismiss` 原来挂在 `.backdrop`（z-index 90），但全屏 `.modal-wrap`（z-index 110）盖在它之上，空白点击的 target 是 modal-wrap。改挂 `.modal-wrap`，点击弹窗外的空白 / Esc / 关闭按钮均可关闭，弹窗内输入区不误关。
- 回归：`tests/test_live_v2.py` **44 passed**（含 ETF 合并与 ETF 源失败降级 2 条）；`npm run typecheck` 通过；`npm run build` 通过（CSS 228.65 kB / JS 395.46 kB）；上述三项均用 1600×1000 真实页面复测，`pageerror=0`。全量 70 条 smoke 的 S07 / A07 / V07 已补强断言（ETF、空白关闭、专注主区宽度），但当前 12-16 盘中基线未复跑完整 70 条。
- **README 截图**：`frontend/scripts/readme-shots.mjs` 改为 Playwright 并适配 Night Ledger：`readme-shots.mjs ../docs/ui-shots` 六步全部通过，生成 1920×1080 新图；区间扫描取 2026-12-11「按规则看」全量数据（12-16 盘中只有 2 个降级区间），其余按当前真实盘中。清单见 `docs/ui-shots/readme-shots.json`。
