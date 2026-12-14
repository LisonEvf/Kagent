"""scanner_core — 区间扫描的计算层（分钟 Bar 化 / 同时点基线 / 区间向量 / 规则库）。

## 与 Kagent 的关系

本包原先是独立 scanner 仓库里的 ``scanner_core``，靠 ``PYTHONPATH`` 接进 Kagent。
现已**并入本仓库**，因为区间扫描已经是一条与 Kagent 同生共死的产线：

- 包内不 import 任何 ``kagent.*``（除路径解析 ``kagent.paths``），四个核心模块
  仍可单独 import、单独测试；
- 反过来 ``kagent.ivchannel`` 直接 ``from kagent.scanner_core...``，
  **不再有 SCANNER_SRC / sys.path 注入**；
- ``config/*.yaml`` 是包内数据（区间表与阈值的唯一来源），见 :mod:`config`。

## 模块职责

=================  ============================================================
``config``         区间表 / 子段 / 阈值表的加载与校验（唯一入口）
``bars``           分钟矩阵、差分 VWAP 重建、零成交分钟、区间聚合（DEC-58/59/60）
``baseline``       同时点基线 μ/σ，方差合成（DEC-16/17/18/55）
``features``       区间向量 V1-V4 / P1-P7 / 语境（Kagent 规则库的唯一输入）
``rules``          18 条量价规则 + 门控链
``iv_backend``     ``ComputeBackend`` 契约实现（Kagent ``ivchannel.scan`` 调用它）
=================  ============================================================

设计文档（区间表、口径取舍、证据台账）不在本仓库内，见部署侧 scanner 文档库。
"""

__version__ = "0.1.0"
