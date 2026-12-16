"""数仓与本地状态目录的**唯一**解析入口（区间通道 / 日线语境 / 筹码 / K 线共用）。

## 为什么要有这个模块

改造前同一件事被解释了七遍，而且散落在两个仓库里：

- ``kagent/ivchannel/coverage.py`` → ``../opentdx/db/data/intraday``
- ``kagent/live/api_iv_chart.py`` → ``../opentdx/db/data``
- ``kagent/live/chip_intraday.py`` → ``../opentdx/db/data``（另一个环境变量名 ``OPENTDX_DATA``）
- ``kagent/live/api_iv.py`` → ``../opentdx/db/data/fakt_kline/4/1``（``SCANNER_KLINE_DIR``）
- ``scanner_core/iv_backend.py`` → ``../opentdx/db/data``（``_repo_data()``）
- ``scanner_core/iv_backend.py`` → ``<scanner>/var/context``
- ``kagent/ivchannel/snapshot.py`` → ``../opentdx/db/data/intraday``

``scanner_core`` 搬进本仓库后，那条「向上三级跳出 Kagent 去隔壁 opentdx 找数据」
的路径就成了**跨目录依赖**：换一台机器、只 checkout 本仓库时，它指向哪里完全
取决于本仓库被放在哪个父目录下。所以把解析集中到这里：

1. **只在本仓库之内**做默认推导（``<repo>/data/...``）→ 仓库可以独立克隆运行；
2. 外部数仓通过**显式环境变量**接入，不再靠目录布局猜测。

## 解析顺序

每个目录都是「环境变量 → 仓库内默认」，互不牵连：

============== ============================== ==========================
目录           环境变量                         默认值
============== ============================== ==========================
数仓根         ``KAGENT_DATA_ROOT``            ``<repo>/data``
分时           ``IV_INTRADAY_DIR``             ``<数仓根>/intraday``
日线           ``SCANNER_KLINE_DIR``           ``<数仓根>/fakt_kline/4/1``
区间基线快照   ``IV_SNAPSHOT_DIR``             ``<repo>/var/iv_snapshot``
日线语境缓存   ``SCANNER_CTX_DIR``             ``<repo>/var/context``
区间扫描落库   ``IV_OUT_DIR``                  ``<repo>/var/iv``
分钟复盘产物   ``KAGENT_MINUTE_DIR``            ``<repo>/var/minute_review``
============== ============================== ==========================

``OPENTDX_DATA`` 作为 ``KAGENT_DATA_ROOT`` 的**历史别名**继续识别（兼容既有的
启动脚本与文档），但新代码不要再写它。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 本模块位于 ``<repo>/kagent/paths.py``，所以 parents[1] 就是仓库根。
REPO_ROOT = Path(__file__).resolve().parents[1]

#: 桌面应用名（冻结态的 ``%LOCALAPPDATA%/<APP_NAME>``）
APP_NAME = "Kagent"


# ---------------------------------------------------------------- 冻结态（P1-6）
#
# 这一组来自 ``feat/win-desktop-package`` 侧枝。它解决的**不是**同一件事：
# 上面那套回答「数仓在哪」，这组回答「跑到打包后的 exe 里时，可写的用户状态放哪」。
# 两者必须**一起**工作，否则打包版会往 ``sys._MEIPASS``（onefile 的临时解包目录）
# 里写数据 —— 重启即丢；写进安装目录则要管理员权限。


def is_frozen() -> bool:
    """是否运行在打包后的可执行文件里。"""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """随包分发的**只读**资源根（内含 ``data/fixtures`` 与前端产物）。

    - 冻结态：PyInstaller 的 ``sys._MEIPASS``；
    - 源码态：仓库根。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return REPO_ROOT


def app_root() -> Path:
    """应用数据根（冻结态 ``%LOCALAPPDATA%/Kagent``；源码态仓库根）。"""
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return REPO_ROOT


def _env_path(*names: str) -> Path | None:
    """按顺序取第一个**非空**环境变量；都没设返回 None。"""
    for name in names:
        raw = os.environ.get(name)
        if raw:
            return Path(raw).expanduser()
    return None


def repo_root() -> Path:
    return REPO_ROOT


def data_root() -> Path:
    """数仓根目录。默认 ``<repo>/data``（本仓库内），可用 ``KAGENT_DATA_ROOT`` 覆盖。

    冻结态（桌面版）默认落到 :func:`app_root` 的 ``data/`` ——
    写进 ``_MEIPASS`` 会「每次重启都丢」，写进安装目录在 Program Files 下还要管理员权限。
    ``KAGENT_DATA_DIR`` 作为桌面分支引入的别名一并识别。
    """
    override = _env_path("KAGENT_DATA_ROOT", "OPENTDX_DATA", "KAGENT_DATA_DIR")
    if override:
        return override
    if is_frozen():
        return app_root() / "data"
    return REPO_ROOT / "data"


def intraday_dir() -> Path:
    """分时（分钟明细）日文件目录 ``{hday}.parquet``。"""
    return _env_path("IV_INTRADAY_DIR") or (data_root() / "intraday")


def kline_dir() -> Path:
    """日线（fakt_kline）目录，每只票一个 parquet。"""
    return _env_path("SCANNER_KLINE_DIR") or (data_root() / "fakt_kline" / "4" / "1")


def var_dir() -> Path:
    """运行时状态目录（gitignore 内，不属数仓）。冻结态落到可写根下。"""
    return (app_root() if is_frozen() else REPO_ROOT) / "var"


def snapshot_dir() -> Path:
    """区间基线快照目录（``kagent.ivchannel.snapshot`` 写入）。"""
    return _env_path("IV_SNAPSHOT_DIR") or (var_dir() / "iv_snapshot")


def context_dir() -> Path:
    """日线语境缓存目录（``scanner_core.iv_backend`` 写入的 ``{hday}.npz``）。"""
    return _env_path("SCANNER_CTX_DIR") or (var_dir() / "context")


def iv_dir() -> Path:
    """区间扫描落库目录（``kagent.ivchannel.store`` 写入的 ``{hday}.parquet``）。"""
    return _env_path("IV_OUT_DIR") or (var_dir() / "iv")


def minute_dir() -> Path:
    """分钟复盘中间件目录（事件 / 题材强度 / 时间线，``{date}/review.json``）。"""
    return _env_path("KAGENT_MINUTE_DIR") or (var_dir() / "minute_review")


__all__ = [
    "REPO_ROOT",
    "APP_NAME",
    "is_frozen",
    "bundle_dir",
    "app_root",
    "repo_root",
    "data_root",
    "intraday_dir",
    "kline_dir",
    "var_dir",
    "snapshot_dir",
    "context_dir",
    "iv_dir",
    "minute_dir",
]
