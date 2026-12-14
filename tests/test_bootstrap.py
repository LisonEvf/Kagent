"""开箱即用（一键启动）的自检用例。

## 为什么要有一条测试守这个

「别人 clone 下来能不能跑起来」是**只有新人会踩**的坑：维护者机器上
依赖永远齐全、node_modules 早就在、PowerShell 也常是 pwsh 7，
所以本地怎么试都正常。一旦坏了，代价是新人在第一步就放弃。

本轮实际翻出三个：
1. ``pyproject.toml`` 写成 ``redis-py``（PyPI 上没有这个包）→ ``pip install -e .`` 直接失败；
2. ``start.ps1`` / ``stop.ps1`` 是 UTF-8 **无 BOM**，Windows PowerShell 5.1 按 ANSI
   解码，中文被读坏 → 语法错误，脚本根本起不来；
3. ``start.ps1`` 后端依赖缺失时只报错退出，而前端却会自动装 —— 一键启动不成立。

这里把它们钉住。**不联网**（PyPI 校验放在 ``--net`` 里手工跑）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _toml_deps() -> list[str]:
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data.get("project", {}).get("dependencies") or []


# ---------------------------------------------------------------- 依赖声明


def test_dependency_names_are_valid_pypi_identifiers():
    """依赖项写法必须是「包名 + 可选版本约束」。"""
    deps = _toml_deps()
    assert deps, "pyproject.toml 必须声明 dependencies"
    for spec in deps:
        assert re.match(r"^[A-Za-z0-9_.\-]+(\[[^\]]+\])?([<>=!~].*)?$", spec.strip()), (
            f"依赖写法可疑：{spec!r}")


def test_redis_dependency_uses_real_package_name():
    """``redis-py`` 是 GitHub 仓库名，PyPI 上叫 ``redis``。

    写成前者会让 ``pip install -e .`` 报
    ``No matching distribution found for redis-py``，新人第一步就卡死。
    """
    names = [re.split(r"[\[<>=!~ ]", d.strip(), maxsplit=1)[0] for d in _toml_deps()]
    assert "redis" in names, f"缺少 redis 依赖：{names}"
    assert "redis-py" not in names, "redis-py 在 PyPI 上不存在，应写 redis"


def test_scanner_package_data_declared():
    """scanner.yaml / thresholds.yaml 是包内数据，必须随包安装。

    少了声明，``kagent.ivchannel.clock`` 在 import 阶段就会炸。
    """
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "package-data" in text and "kagent.scanner_core" in text


# ---------------------------------------------------------------- 入口脚本


@pytest.mark.parametrize("name", ["start.ps1", "stop.ps1"])
def test_powershell_scripts_have_utf8_bom(name):
    """Windows PowerShell 5.1 对无 BOM 的 UTF-8 按 ANSI 解码。

    这两个脚本含中文字符串，没有 BOM 会直接变成语法错误：
    ``Unexpected token '}'`` / ``The string is missing the terminator``。
    实测无 BOM 时 start.ps1 报 6 处、stop.ps1 报 3 处解析错误。
    """
    p = ROOT / name
    assert p.exists(), f"缺少入口脚本 {name}"
    assert p.read_bytes()[:3] == b"\xef\xbb\xbf", (
        f"{name} 不是 UTF-8 带 BOM —— PowerShell 5.1 下会语法错误")


def test_gitattributes_pins_ps1_encoding():
    """固化为 UTF-8 工作树编码，避免编辑器保存一次就把 BOM 剥掉。"""
    ga = (ROOT / ".gitattributes").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^\*\.ps1\s+(.*)$", ga, re.MULTILINE)
    assert m, ".gitattributes 缺少 *.ps1 规则"
    assert "working-tree-encoding=UTF-8" in m.group(1)


def test_start_script_auto_installs_backend_deps():
    """后端依赖缺失时必须自动安装 —— 与前端 npm install 保持对称。

    旧版只 ``Write-Fail '...请先执行 pip install -e .'; exit 1``，
    于是「一键启动」在前端过了之后卡在后端。
    """
    text = (ROOT / "start.ps1").read_text(encoding="utf-8-sig")
    assert "pip install -e ." in text, "start.ps1 应自动执行 pip install -e ."
    # 探测必须避开 *Stop 模式把 stderr 当异常抛出的坑
    assert "Test-BackendDeps" in text
    assert "$ErrorActionPreference = 'Continue'" in text


def test_start_script_checks_python_version():
    """pyproject 要求 >=3.11，启动脚本应当提前说清楚，而不是在 import 阶段炸。"""
    text = (ROOT / "start.ps1").read_text(encoding="utf-8-sig")
    assert "3.11" in text


# ---------------------------------------------------------------- 模块可用性


def test_key_modules_import():
    """核心路径必须可导入（含 scanner_core 的包数据）。"""
    sys.path.insert(0, str(ROOT))
    import kagent.agents.orchestrator  # noqa: F401
    import kagent.api.app  # noqa: F401
    import kagent.live.api  # noqa: F401
    import kagent.scanner_core  # noqa: F401

    from importlib import resources

    yaml = resources.files("kagent.scanner_core").joinpath("config/scanner.yaml")
    assert yaml.is_file(), "scanner.yaml 未随包安装"


def test_bootstrap_checker_script_runs():
    """体检脚本本身要能跑通（离线部分）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "check_bootstrap", ROOT / "scripts" / "check_bootstrap.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    for fn in (mod.check_pyproject, mod.check_scripts,
               mod.check_gitattributes, mod.check_imports):
        assert fn() == [], f"{fn.__name__} 报出问题"