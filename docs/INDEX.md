# 文档地图（先看这里）

2026-12-25 精简后只保留运行、构建、验证和数据口径所需的核心文档；过程性计划、审计、验收记录与研究稿已移出工作树（需要时用 `git log --all -- <path>` 查历史）。

## 入门与产品

- [`README.md`](../README.md) — 项目定位、启动方式、能力与边界
- [`PRODUCT.md`](../PRODUCT.md) — 产品定义与原则
- [`DESIGN.md`](../DESIGN.md) — Night Ledger 视觉与交互规范
- [`frontend/README.md`](../frontend/README.md) — 前端命令与组件地图
- [`docs/ARCHITECTURE_MAP.md`](ARCHITECTURE_MAP.md) — 当前目录 ↔ 模块 ↔ 运行链总图

## 运行、构建与架构

- [`docs/DESKTOP.md`](DESKTOP.md) — Electron 桌面壳 + Python sidecar
- [`docs/EDITIONS.md`](EDITIONS.md) — local / cloud 两个发行版
- [`docs/TRANSPORT_BRIDGE.md`](TRANSPORT_BRIDGE.md) — Electron IPC + JSON-RPC over stdio
- [`docs/CLOUD.md`](CLOUD.md) — 云网关、机器码与计费
- [`docs/DATA_LAYER.md`](DATA_LAYER.md) — **当前数据层唯一口径**：opentdxd + catalog + 边界
- [`docs/MARKET_DATA_PATH.md`](MARKET_DATA_PATH.md) — 2026-12-24 数据路径详录（部分被 DATA_LAYER 取代）
- [`docs/DATA_SOURCE_CAPABILITIES.md`](DATA_SOURCE_CAPABILITIES.md) — 数据源能力调查：实测可用表、覆盖、质量、缺口（2026-12-25）
- [`docs/FORWARD_EVALUATION.md`](FORWARD_EVALUATION.md) — 前向收益标签、基线对照、block bootstrap、状态/收益分离（2026-12-25）
- [`docs/DATA_FLOW.md`](DATA_FLOW.md) — Mermaid 数据流程图
- [`docs/STRENGTH_ROLE_ONTOLOGY.md`](STRENGTH_ROLE_ONTOLOGY.md) — 强势角色字段合同
- [`vendor/opentdx/README.md`](../vendor/opentdx/README.md) — vendored C++ 行情服务、补丁与重建
- [`opentdx/VENDORED.md`](../opentdx/VENDORED.md) — 随仓库 vendor 的 Python TDX 协议客户端来源与升级
- [`schema/`](../schema) — tdxview 数仓表 / 字段 / 视图

## 工程约束与记录

- [`docs/TESTING.md`](TESTING.md) — 测试分层、隔离纪律与命令
- [`docs/contracts/index.md`](contracts/index.md) — 自动生成的 API 契约（`python docs/generate_contract_schemas.py`）
- [`DECISIONS.md`](../DECISIONS.md) — 编号决策记录；查「为什么」时按编号搜
- [`docs/CAUSAL_LINKS.md`](CAUSAL_LINKS.md) · [`docs/STRATEGY_LIBRARY.md`](STRATEGY_LIBRARY.md) — 自动生成的教训断言与策略假设账本
- [`docs/HOLDOUT.md`](HOLDOUT.md) — 样本外数据使用记录与锁
- [`docs/spec/`](spec/) — 历史计划存档，**不是当前规范**
- [`scripts/README.md`](../scripts/README.md) · [`data/warehouse/README.md`](../data/warehouse/README.md) — 脚本与数仓指针

> 运行数据（`data/memory/`、`data/settings/`、`data/warehouse/`）与本地工具状态不入库，也不属于文档。
