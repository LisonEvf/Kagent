"""数据层自有的路径解析（不依赖 kagent.paths / kagent.config）。

数据源包必须能脱离应用单独import和测试；因此这里只保留数据层真正需要的
三个根：仓库/包根、可写数据根、分时目录。解析口径与 kagent.paths 保持一致，
由 tests/test_data_layer_isolation.py 校验。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Kagent"


def _env_path(*names: str) -> Path | None:
    for name in names:
        raw = os.environ.get(name, "").strip()
        if raw:
            return Path(raw).expanduser()
    return None


def repo_root() -> Path:
    # kagent/data/_paths.py → kagent/data → kagent → repo
    return Path(__file__).resolve().parents[2]


def bundle_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else repo_root()


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def data_root() -> Path:
    override = _env_path("KAGENT_DATA_ROOT", "OPENTDX_DATA", "KAGENT_DATA_DIR")
    if override:
        return override
    if _is_frozen():
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME / "data"
    return repo_root() / "data"


def intraday_dir() -> Path:
    return _env_path("IV_INTRADAY_DIR") or (data_root() / "intraday")


__all__ = ["repo_root", "bundle_dir", "data_root", "intraday_dir"]
