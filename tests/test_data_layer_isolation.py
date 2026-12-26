"""数据源包的独立边界：不反向依赖应用配置/运行时/业务模块。"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "kagent" / "data"
ALLOWED_PREFIXES = ("kagent.data", "kagent.contracts")
# 上层只允许通过这些稳定门面/无状态规则模块访问数据层；
# 分钟读取与实时会话池统一走 api，不再直接依赖 Parquet/DuckDB/opentdx 适配器。
PUBLIC_UPPER_ENTRYPOINTS = {
    "kagent.data.api",
    "kagent.data.calendar",
    # 本地协议常量/字段位图是上层构造请求参数的公开类型，不暴露实现细节。
    "kagent.data.enums",
    "kagent.data.fields",
    "kagent.data.limit_rules",
}


def _imported_kagent_modules(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("kagent"):
            found.append((node.lineno, node.module))
            # ``from kagent import paths`` 的 module 是 "kagent"，真实依赖在 names。
            if node.module == "kagent":
                found.extend((node.lineno, f"kagent.{a.name}") for a in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("kagent"):
                    found.append((node.lineno, alias.name))
    return found


def test_data_package_has_no_upward_kagent_imports():
    violations: list[str] = []
    for path in DATA_DIR.rglob("*.py"):
        for line, module in _imported_kagent_modules(path):
            if not module.startswith(ALLOWED_PREFIXES):
                violations.append(f"{path.relative_to(ROOT)}:{line} -> {module}")
    assert not violations, "数据源包出现越界依赖：\n" + "\n".join(violations)


def test_upper_layers_only_use_public_data_entrypoints():
    violations: list[str] = []
    for path in (ROOT / "kagent").rglob("*.py"):
        if DATA_DIR in path.parents:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if node.module.startswith("kagent.data."):
                if node.module not in PUBLIC_UPPER_ENTRYPOINTS:
                    violations.append(
                        f"{path.relative_to(ROOT)}:{node.lineno} -> {node.module}"
                    )
            elif node.module == "kagent.data":
                for alias in node.names:
                    full = f"kagent.data.{alias.name}"
                    if full not in PUBLIC_UPPER_ENTRYPOINTS:
                        violations.append(
                            f"{path.relative_to(ROOT)}:{node.lineno} -> {full}"
                        )
    assert not violations, "上层绕过数据门面直接依赖实现：\n" + "\n".join(violations)


def test_data_path_resolution_stays_in_sync_with_app_paths(monkeypatch):
    from kagent import paths
    from kagent.data import _paths

    for name in ("KAGENT_DATA_ROOT", "OPENTDX_DATA", "KAGENT_DATA_DIR", "IV_INTRADAY_DIR"):
        monkeypatch.delenv(name, raising=False)
    assert _paths.repo_root() == paths.repo_root()
    assert _paths.bundle_dir() == paths.bundle_dir()
    assert _paths.data_root() == paths.data_root()
    assert _paths.intraday_dir() == paths.intraday_dir()

    monkeypatch.setenv("KAGENT_DATA_ROOT", str(ROOT / "tmp_data_root_review"))
    assert _paths.data_root() == paths.data_root()
