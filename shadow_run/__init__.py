"""影子运行包（plan §9 Phase 6：影子运行 5 日）。

- :mod:`shadow_run.scenarios` — 5 交易日合成场景数据
- :mod:`shadow_run.runner` — 5 日影子运行 + DoD 自检

运行时按需导入 runner（避免 ``python -m shadow_run.runner`` 的 runpy 循环提示）。
"""

from __future__ import annotations

from types import ModuleType as _ModuleType
from typing import Any


def __getattr__(name: str) -> Any:  # PEP 562 模块级懒加载
    if name in ("ShadowDayResult", "ShadowReport", "run_shadow"):
        from shadow_run import runner as _runner

        return getattr(_runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["ShadowDayResult", "ShadowReport", "run_shadow"]
