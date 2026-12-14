"""区间扫描产线工具（tools/scan_iv.py）的参数与前置检查。

这些测试只覆盖**不依赖真实行情**的部分：区间过滤、未知区间报错、
无分时数据时的处置。计算层（``kagent.scanner_core``）本身由
``tests/scanner_test_*.py`` 与 ``tests/test_ivchannel.py`` 覆盖。

为什么要测这些「边角」：
产线脚本最容易犯的错是**参数错了却照常跑**——比如 `--iv M1` 拼成 `--iv m1`
被静默忽略于是跑满 8 个边界，或者计算层缺失时产出空结果而 UI 显示「没命中」。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "scan_iv.py"


@pytest.fixture(scope="module")
def tool():
    """按文件路径加载 tools/scan_iv.py（它不是一个可 import 的包模块）。"""
    spec = importlib.util.spec_from_file_location("scan_iv_tool", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["scan_iv_tool"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_tool_file_exists():
    assert TOOL.is_file(), "区间扫描产线脚本缺失"


def test_no_iv_filter_means_all_boundaries(tool):
    """不传 --iv 时不过滤，交给 clock 给全部边界。"""
    assert tool._parse_ivs(None) is None
    assert tool._parse_ivs("") is None


def test_iv_filter_keeps_requested_only(tool):
    from kagent.ivchannel.clock import default_clock

    all_b = default_clock().boundary_jobs()
    got = tool._parse_ivs("M1")
    assert got, "M1 应存在"
    assert all(b[2] == "M1" for b in got)
    assert len(got) < len(all_b), "过滤后应少于全部边界"


def test_iv_filter_is_case_insensitive_and_multi(tool):
    """`o1,m2` 与 `O1,M2` 等价——大小写不该影响产出哪些区间。"""
    low = tool._parse_ivs("o1,m2")
    up = tool._parse_ivs("O1,M2")
    assert {b[2] for b in low} == {b[2] for b in up} == {"O1", "M2"}


def test_unknown_iv_aborts_instead_of_running_everything(tool):
    """未知区间必须报错退出，**不能**静默退化成「跑全部」。"""
    with pytest.raises(SystemExit):
        tool._parse_ivs("NOPE")


def test_backend_missing_is_explicit(tool, monkeypatch, capsys):
    """计算层缺失时脚本以退出码 2 结束，并提示怎么修——**不产出空结果**。

    这条与 scan.py 里 ``backend_missing`` 同一条原则：宁可明确报「没跑」，
    也不能让一份空数据冒充「今天没有命中」。
    """
    from kagent.ivchannel import scan as scan_mod

    monkeypatch.setattr(scan_mod, "get_backend", lambda: None)
    monkeypatch.setattr(sys, "argv", ["scan_iv.py", "--day", "2026-12-11"])

    assert tool.main() == 2
    err = capsys.readouterr().err
    # 计算层在本仓库内（kagent/scanner_core），所以修复方式不再是「配 PYTHONPATH
    # 指向外部 scanner 仓库」，而是「把本仓库装成可导入包」。
    assert "kagent.scanner_core" in err
    assert "pip install -e" in err
