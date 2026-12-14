"""计算层已并入本仓库：**不得再跨目录依赖**。

## 为什么需要这一组

``scanner_core`` 原先是独立 scanner 仓库里的包，Kagent 靠 ``SCANNER_SRC`` /
``../opentdx/scanner`` 往 ``sys.path`` 里塞外部目录来 import 它。那是一条跨目录依赖：

- 换台机器、或只 checkout 本仓库 → ``import kagent.ivchannel.clock`` 直接在
  **模块导入阶段**抛 ImportError，连区间表都读不到；
- 同一台机器上路径对不对，取决于仓库被放在哪个父目录下——没人说得清。

这里钉死三件事：

1. 计算层从**包内**导入，顶层 ``scanner_core`` 不得出现在 ``sys.modules``；
2. 数据目录默认落在**本仓库之内**，且只由 :mod:`kagent.paths` 解析；
3. 区间表 / 阈值表是**包内数据**，随包发布（否则装出来的 wheel 会在 import 阶段崩）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


# ───────────────────────── 1. 导入不跨目录 ─────────────────────────
def test_compute_layer_imports_from_package_not_sys_path():
    """计算层必须从 ``kagent.scanner_core`` 导入，且不往 sys.path 塞外部目录。

    ``sys.path`` 快照在 import 前后必须一致——改造前 ``clock.py`` 会执行
    ``sys.path.insert(0, .../opentdx/scanner)``，这条就是防它回来。
    """
    before = list(sys.path)
    import kagent.scanner_core  # noqa: F401
    from kagent.ivchannel.clock import default_clock

    default_clock()
    assert list(sys.path) == before, "导入链路不得修改 sys.path（那是跨目录依赖）"
    assert "scanner_core" not in sys.modules, (
        "不得载入顶层 scanner_core：计算层在本仓库的 kagent/scanner_core"
    )


def test_backend_is_the_packaged_implementation():
    from kagent.ivchannel.scan import get_backend

    be = get_backend()
    assert be is not None
    assert type(be).__module__ == "kagent.scanner_core.iv_backend"


# ───────────────────────── 2. 数据目录默认在仓库内 ─────────────────────────
def test_default_data_paths_stay_inside_repo(monkeypatch):
    """没有任何环境变量时，所有数据目录都必须落在本仓库内。"""
    for env in ("KAGENT_DATA_ROOT", "OPENTDX_DATA", "IV_INTRADAY_DIR",
                "SCANNER_KLINE_DIR", "IV_SNAPSHOT_DIR", "SCANNER_CTX_DIR", "IV_OUT_DIR"):
        monkeypatch.delenv(env, raising=False)

    from kagent import paths

    repo = paths.repo_root()
    for name, p in [
        ("data_root", paths.data_root()),
        ("intraday_dir", paths.intraday_dir()),
        ("kline_dir", paths.kline_dir()),
        ("snapshot_dir", paths.snapshot_dir()),
        ("context_dir", paths.context_dir()),
        ("iv_dir", paths.iv_dir()),
    ]:
        assert repo in p.parents or p == repo, f"{name}={p} 跑到仓库外面去了"
        assert "opentdx" not in p.parts, f"{name}={p} 仍指向隔壁 opentdx 目录"


def test_data_root_env_overrides_are_honoured(monkeypatch, tmp_path):
    """外部数仓通过**显式环境变量**接入，而不是猜目录布局。"""
    from kagent import paths

    monkeypatch.setenv("KAGENT_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("IV_INTRADAY_DIR", raising=False)
    monkeypatch.delenv("SCANNER_KLINE_DIR", raising=False)
    assert paths.data_root() == tmp_path
    assert paths.intraday_dir() == tmp_path / "intraday"
    assert paths.kline_dir() == tmp_path / "fakt_kline" / "4" / "1"

    # 单项覆盖优先于数仓根
    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path / "custom_intraday"))
    assert paths.intraday_dir() == tmp_path / "custom_intraday"


def test_opentdx_data_is_legacy_alias_only(monkeypatch, tmp_path):
    """``OPENTDX_DATA`` 作为历史别名继续识别，但 ``KAGENT_DATA_ROOT`` 优先。"""
    from kagent import paths

    monkeypatch.delenv("KAGENT_DATA_ROOT", raising=False)
    monkeypatch.setenv("OPENTDX_DATA", str(tmp_path / "legacy"))
    assert paths.data_root() == tmp_path / "legacy"

    monkeypatch.setenv("KAGENT_DATA_ROOT", str(tmp_path / "new"))
    assert paths.data_root() == tmp_path / "new", "新变量必须压过历史别名"


def test_backend_history_reads_from_intraday_dir(monkeypatch, tmp_path):
    """计算层读历史时用的是 :func:`kagent.paths.intraday_dir`，不是自己拼路径。"""
    pytest.importorskip("pandas")
    import pandas as pd

    from kagent.scanner_core import iv_backend

    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path))
    pd.DataFrame({
        "symbol_key": ["SZ.000001"], "time": ["09:30"],
        "price": [10.0], "vol": [100.0], "avg": [10.0],
    }).to_parquet(tmp_path / "2026-11-10.parquet")

    be = iv_backend.ScannerBackend()
    assert "2026-11-10" in be._load_history("2026-11-11")


# ───────────────────────── 3. 配置是包内数据 ─────────────────────────
def test_config_files_ship_inside_the_package():
    """区间表与阈值表必须在包目录里（否则 wheel 装出来会在 import 阶段崩）。"""
    from kagent.scanner_core.config import CONFIG_DIR, SCANNER_YAML, THRESHOLDS_YAML

    pkg = Path(__file__).resolve().parents[1] / "kagent" / "scanner_core"
    assert pkg in CONFIG_DIR.parents, f"配置目录 {CONFIG_DIR} 不在包内"
    assert SCANNER_YAML.is_file(), "缺 scanner.yaml"
    assert THRESHOLDS_YAML.is_file(), "缺 thresholds.yaml"


def test_interval_table_loads_from_packaged_config(monkeypatch):
    """不清任何环境变量也能读到区间表——这是「仓库可独立克隆运行」的最小证据。"""
    for env in ("SCANNER_CONFIG_DIR", "SCANNER_SRC"):
        monkeypatch.delenv(env, raising=False)

    from kagent.scanner_core.config import load_interval_table

    codes = [iv.code for iv in load_interval_table()]
    assert codes == ["PRE", "O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3", "POST"]


def test_context_thresholds_come_from_yaml_not_literals():
    """语境位置阈值必须读 thresholds.yaml（DEC-21），不得是代码里的第二份字面量。"""
    from kagent.scanner_core import features
    from kagent.scanner_core.config import THRESHOLDS_YAML, _load_yaml

    cfg = _load_yaml(THRESHOLDS_YAML)["context"]["position"]
    assert features.LOW_POS120_MAX == pytest.approx(float(cfg["low"]["pos120_max"]))
    assert features.LOW_POS250_MAX == pytest.approx(float(cfg["low"]["pos250_max"]))
    assert features.HIGH_POS120_MIN == pytest.approx(float(cfg["high"]["pos120_min"]))
    assert features.HIGH_POS250_MIN == pytest.approx(float(cfg["high"]["pos250_min"]))