# Vendored: opentdx + opentdx_protocol

这是 Kagent 自带的一份旧 `opentdx` Python TDX 客户端快照，迁移方式与 tdxview 的
`app/worker/opentdx/` 相同：源码随项目走，运行时不从外部仓库或 site-packages 导入。

- 来源：本地 `opentdx` 0.2.4 工作树（上游 `https://github.com/LisonEvf/opentdx`，
  基线 commit `45d9e9f`，2026-12-25 复制；包含该工作树当时的未提交修正）。
- 范围：`opentdx/`（TdxClient 与 MAC 协议客户端）+ `opentdx_protocol/`
  （它依赖的纯协议层）。只带这两个 Python 包，未带上游仓库的测试、网关与其他子项目。
- 许可：MIT；见同目录 `LICENSE`（同时覆盖 `opentdx_protocol/`）。
- 用途：Kagent 的 `kagent/data/gateway.py` 是唯一创建 `TdxClient` 的入口；实时行情
  走这里的客户端，历史行情走迁入的 `kagent/data/tdxview` + canonical Parquet。
- 升级：用新的上游源码覆盖这两个目录（保留本文件与 LICENSE），然后跑
  `tests/test_tdx_pool.py`、`tests/test_gateway_registry.py`、`tests/test_live_v2.py`
  以及打包后的行情冒烟。不要再把 `opentdx` 加回 `pyproject.toml` 依赖。
