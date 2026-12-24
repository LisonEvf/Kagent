"""tdxview 本地数据源 & DuckDB 数据库（2026-12-24 从 sibling 项目 tdxview 迁入）。

- ``data_service.py``：只读 canonical Parquet + DuckDB 的 ``DataService``（原样迁入，
  仅把 ``qlib_alpha158`` 改为包内相对导入）；
- ``qlib_alpha158.py``：健康检查/因子目录需要的常量（MIT，见 tdxview 的
  THIRD_PARTY_NOTICES.md）。

Kagent 侧用 ``kagent.data.tdxview_bridge``（单例 + path 解析 + Kagent shapes）。
"""

from .data_service import DataService

__all__ = ["DataService"]
