# 文档地图（先看这里）

默认只读这些，够了解当前产品：

- 产品：[`README.md`](../README.md) · [`PRODUCT.md`](../PRODUCT.md) · [`DESIGN.md`](../DESIGN.md)
- 分钟复盘：`MINUTE_REVIEW.md`
- 数据源与接口设计考察（对照 streamTDX）：`STREAMTDX_REVIEW.md`
- 行情数据完整路径（**唯一口径**；实时/历史/数据库/未收口项）：`MARKET_DATA_PATH.md`
- 行情数据完整流程图（**Mermaid**：总览 / ingestion / 历史查询）：`DATA_FLOW.md`
- 5 分钟量能结构（v1 pilot，盘后参考假设；入口：个股页「量能结构」页签）：`VOLUME_STRUCTURE.md`
- 入场模板候选雷达（L1，只读观察；独立于观察池/自选，不是买入建议）：`CANDIDATE_RADAR.md`
- 超跌反弹参考标准（reference_only，只读；不是选股模板或交易信号）：`OVERSOLD_REBOUND_REFERENCE.md`
- 阶段关注档案（每个时间段的关注标的冻结 + 进出场原因留痕；回看入口「更多 → 关注档案」）：`WATCH_ARCHIVE.md`
- 自我提升与结果口径（优化路线 + 预注册实验）：`OPTIMIZATION_PLAN.md` · `EXPERIMENT_PLAN.md`
- 聚焦观察（剔除封死涨停，只看「加速上涨 / 题材线引领」的观察名单标的）：`FOCUS_WATCH.md`
- 跟风观察（C-0001 落成的只读观察板：强封板→次日跟风基准 / 出货不顺利→诱多证伪 / 昨日验证；入口：顶栏「跟风观察」或「更多 → 观察」）：`FOLLOW_WATCH.md`
- 时段结论（各时段「现在做什么 / 不做什么」的结论 + 冻结存档，回看点时间轴即读当时那份）：`SLOT_CONCLUSION.md`
- 测试：`TESTING.md`
- 两个发行版（无后端 local / 云端网关 cloud）：`EDITIONS.md`
- 桌面打包：`DESKTOP.md`
- 云端网关（机器码 / 充值 / LLM Token 计费）：`CLOUD.md`
- 前端：`../frontend/README.md`

按需查（**不要默认通读**，都是长账本或历史归档）：

- `DECISIONS.md` —— 编号决策记录，查某条「为什么」时按编号搜
- `CAUSAL_LINKS.md` · `STRATEGY_LIBRARY.md` · `HOLDOUT.md` —— 生成型账本
- `docs/spec/` —— 历史计划存档（不是当前规范）
- `contracts/` —— 自动生成的接口契约

2026-12-16 已清理一次过程文档：能力评估、复盘、整改计划、试验审计、
教学评析、前端验收截图档案等不再放工作树。需要旧内容时用
`git log --all -- <path>` / `git show <old-commit>:<path>` 找回，不要拉回
默认上下文。

2026-12-17 又清理了 `var/` 下的过程报告（可买漏斗评估、量能结构计划 / pilot / holdout、
前端验收表格等）。结论与关键数字已收进 `DECISIONS.md` 与功能文档；过程文件不入库、不留工作树。
