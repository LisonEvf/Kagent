"""检查「别人从仓库拉取后能否一键启动」。

## 为什么单独一个脚本

「一键启动」这类承诺最容易烂掉，而且烂了没人知道：维护者机器上依赖永远齐全
（全局 site-packages 装着、node_modules 早就在），所以本地**永远看不出来**。
只能靠一个能对着「干净克隆」跑的检查。

## 检查什么

1. ``pyproject.toml`` 里每个依赖都能在 PyPI 上解析到（防 ``redis-py`` 这类
   包名写错 —— 它会让 ``pip install -e .`` 在第一步就失败）；
2. 仓库自带的入口脚本存在且可解析：``start.ps1`` / ``stop.ps1``；
3. ``start.ps1`` / ``stop.ps1`` 是 **UTF-8 带 BOM** —— Windows PowerShell 5.1
   对无 BOM 的 UTF-8 按 ANSI 解码，中文字符串被读坏后直接变成语法错误；
4. ``.gitattributes`` 把 ``*.ps1`` 固化为 ``working-tree-encoding=UTF-8``，
   防止编辑一次就把 BOM 剥掉；
5. 关键路径可导入（``kagent.api.app`` / ``kagent.scanner_core``），
   且包数据（``scanner.yaml``）随包安装。

用法::

    python scripts/check_bootstrap.py          # 离线部分（不联网）
    python scripts/check_bootstrap.py --net    # 额外校验 PyPI 依赖可解析

退出码：0 通过；1 有问题。
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _force_utf8_console() -> None:
    """Windows 控制台默认不是 UTF-8，中文会变成乱码 —— 体检报告自己先乱码，
    等于让结论不可读。

    ⚠️ 只能在**作为脚本运行**时调用：在 import 阶段替换 ``sys.stdout``
    会把 pytest 的捕获流关掉（``ValueError: I/O operation on closed file``），
    让这条检查反而变成测试污染源。
    """
    for stream in ("stdout", "stderr"):
        cur = getattr(sys, stream)
        if hasattr(cur, "buffer"):
            setattr(sys, stream, io.TextIOWrapper(
                cur.buffer, encoding="utf-8", errors="replace"))

#: Windows 自带 PowerShell 5.1 会按 ANSI 解码无 BOM 的 UTF-8。
#: 这些脚本里有中文字符串，没有 BOM 就是一堆语法错误。
_BOM_SCRIPTS = ("start.ps1", "stop.ps1")


def _ensure_repo_on_path() -> None:
    """把仓库根加进 sys.path。

    直接 ``python scripts/xxx.py`` 时，``sys.path[0]`` 是 ``scripts/`` 而不是
    仓库根，于是 ``import kagent`` 失败 —— 报出来的却是「关键模块不可导入」，
    把「没装」和「路径不对」混成一件事。
    """
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def check_pyproject() -> list[str]:
    """依赖必须能在 PyPI 解析到。最常见的是包名写错（redis-py vs redis）。"""
    problems: list[str] = []
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - py>=3.11 保证有
        return problems

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = data.get("project", {}).get("dependencies") or []
    if not deps:
        problems.append("pyproject.toml 没有声明 dependencies")
    for spec in deps:
        # 只做形状校验：包名 + 可选版本约束
        if not re.match(r"^[A-Za-z0-9_.\-]+(\[[^\]]+\])?([<>=!~].*)?$", spec.strip()):
            problems.append(f"依赖写法可疑：{spec!r}")
    return problems


def _pypi_exists(name: str) -> bool | None:
    """包是否存在于 PyPI。

    :returns: ``True`` 存在 / ``False`` **明确 404**（包名写错） /
        ``None`` 网络不可用（无法判断，**不能当成通过**）

    ⚠️ 第一版把所有异常都当成「网络不可用 → 放行」，结果 404 也被放行，
    ``redis-py`` 这种写错的包名照样检查通过 —— 检查器自己成了摆设。
    「查不到」与「查不了」必须分开。
    """
    import urllib.error

    url = f"https://pypi.org/pypi/{name}/json"
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            json.loads(r.read().decode("utf-8"))
        return True
    except urllib.error.HTTPError as exc:
        # 404 = 这个包真的不存在；其它状态码（5xx/429）算「查不了」
        return False if exc.code == 404 else None
    except Exception:  # noqa: BLE001 - 网络/超时/DNS，无法判断
        return None


def check_pypi_resolvable() -> list[str]:
    """逐个去 PyPI 查一遍（需要网络）。查不到就是包名写错。"""
    problems: list[str] = []
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        return problems

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for spec in data.get("project", {}).get("dependencies") or []:
        name = re.split(r"[\[<>=!~ ]", spec.strip(), maxsplit=1)[0]
        found = _pypi_exists(name)
        if found is False:
            problems.append(f"PyPI 上找不到包 {name!r}（来自依赖 {spec!r}）")
        elif found is None:
            problems.append(
                f"无法确认 {name!r} 是否存在（网络不可用）——不能当作通过，请重试")
    return problems


def check_scripts() -> list[str]:
    """入口脚本存在、且是 UTF-8 带 BOM。"""
    problems: list[str] = []
    for name in _BOM_SCRIPTS:
        p = ROOT / name
        if not p.exists():
            problems.append(f"缺少入口脚本 {name}")
            continue
        head = p.read_bytes()[:3]
        if head != b"\xef\xbb\xbf":
            problems.append(
                f"{name} 不是 UTF-8 带 BOM —— Windows PowerShell 5.1 会按 ANSI "
                f"解码，中文字符串被读坏后直接语法错误（新人跑不起来）")
    return problems


def check_gitattributes() -> list[str]:
    """ps1 的编码规则必须被固化，否则编辑一次 BOM 就没了。"""
    p = ROOT / ".gitattributes"
    if not p.exists():
        return ["缺少 .gitattributes —— ps1 的 UTF-8 BOM 无法保证持久"]
    text = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^\*\.ps1\s+(.*)$", text, re.MULTILINE)
    if not m:
        return [".gitattributes 没有针对 *.ps1 的规则"]
    if "working-tree-encoding=UTF-8" not in m.group(1):
        return [".gitattributes 的 *.ps1 规则缺少 working-tree-encoding=UTF-8"]
    return []


def check_imports() -> list[str]:
    """关键路径可导入；包数据随包安装。"""
    problems: list[str] = []
    _ensure_repo_on_path()
    try:
        import kagent.api.app  # noqa: F401
        import kagent.agents.orchestrator  # noqa: F401
        import kagent.live.api  # noqa: F401
        import kagent.scanner_core  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        problems.append(f"导入失败：{type(exc).__name__}: {exc}")
        return problems

    try:
        from importlib import resources

        yaml = resources.files("kagent.scanner_core").joinpath("config/scanner.yaml")
        if not yaml.is_file():
            problems.append("kagent.scanner_core/config/scanner.yaml 未随包安装")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"包数据检查失败：{type(exc).__name__}: {exc}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description="检查开箱即用（一键启动）能力")
    ap.add_argument("--net", action="store_true", help="额外校验 PyPI 依赖可解析")
    args = ap.parse_args()

    _force_utf8_console()
    _ensure_repo_on_path()
    sections = [
        ("pyproject 依赖形状", check_pyproject),
        ("入口脚本与 BOM", check_scripts),
        (".gitattributes 编码规则", check_gitattributes),
        ("关键模块可导入", check_imports),
    ]
    if args.net:
        sections.append(("PyPI 依赖可解析", check_pypi_resolvable))

    failed = 0
    for title, fn in sections:
        problems = fn()
        if problems:
            failed += len(problems)
            print(f"[X] {title}")
            for p in problems:
                print(f"    - {p}")
        else:
            print(f"[OK] {title}")

    print("=" * 46)
    if failed:
        print(f"发现 {failed} 个问题 —— 新人按 README 操作可能卡住")
        return 1
    print("开箱即用检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
