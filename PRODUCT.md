# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

个人 A 股投资者。主要场景是收盘后的复盘与次日计划，也会在竞价、开盘 30 分钟、盘中、尾盘回到同一张工作台核对验证。

## Product Purpose

Kagent 把行情、规则判定、LLM 判断、证据、讨论与验证结果放在同一张工作台上，让用户看见「今天市场发生了什么、哪些判断仍成立、明天什么条件会证明它错了」。成功标准是用户能更快看懂结构、找到证据、留下可回查的确认记录，而不是多聊几轮。

## Positioning

一个不等用户提问、由时间和数据触发的主动式复盘工作台：规则引擎给出可解释的市场结构，判断卡提前写明验证点与证伪条件；时间轴推动内容随交易阶段切换。

## Operating Context

桌面浏览器或 Web 封装窗口中使用，默认连接本机 `python run_backend.py 8000` 提供的 `/api/v2` 接口。A 股交易时段与盘后是主要使用节奏；页面默认展示盘后复盘报告，点击时间轴可回看各时段报告，点击观察池中的个股可原位切到个股研究视图。

## Capabilities and Constraints

- 真实数据来自本机 `opentdxd` 链路（`SemanticClient` 方法级 RPC）与 canonical 历史库；后端不可用时明确报错并提供重试，不注入演示数据。
- 规则结构由 `RuleEngine.evaluate_all` 判定，页面主读 `market_read` 四维读数（不造综合分）；`classify_structure` 仅是旧宽度标签的兼容别名。必须与 LLM 判断卡区分展示，不能把 LLM 观点写成规则结论。
- 资金流只作为交叉验证，不进入触发条件；徽章只由验证 Agent 写入；挂起判断置信度上限为 0.90。
- 不接券商下单 API；UI 唯一的写操作是人工二次确认留痕，不产生交易指令。
- 市场颜色沿用 A 股惯例：涨红、跌绿。
- 不把时间驱动的主动提醒夸大为离线推送；当前没有离线推送通道。

## Brand Commitments

产品名 Kagent；面向个人投资者、仅供学习用途。语气应克制、直接、可核对，避免把推断写成事实。

## Evidence on Hand

`README.md`、`DECISIONS.md`、`frontend/README.md` 记录了产品机制与近期 UI 决策；`docs/ui-shots/` 有 README 使用的界面截图；`frontend/src/` 是 React 19 + TypeScript + Vite 7 实现（Electron 45 桌面壳 + Lightweight Charts 5.4）；真实测试数据与行情快照在本地后端中。

## Product Principles

1. 先给此刻该看的，再给可追溯的证据。
2. 规则、判断、事实、推断各自标明边界。
3. 每个结论都带验证点或证伪条件。
4. 默认安静，只在阈值或结构变化时提高声量。
5. 最终决定属于人；界面帮助判断，不替用户下单。

## Accessibility & Inclusion

按 Web 基线执行：可读字号与对比度、键盘可达的控件与清晰焦点、尊重 `prefers-reduced-motion`。主要验收视口为桌面 1366×768 及以上；窄屏不能出现页面级横向溢出。
