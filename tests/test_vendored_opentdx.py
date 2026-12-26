"""TDX 客户端源码随仓库（vendor）而不是依赖外部 opentdx。

2026-12-25：按 tdxview 的做法，把运行用的 opentdx + opentdx_protocol 两个包搬进
仓库根；pyproject 只保留它们所需的 click，不允许再声明外部 opentdx 发行包。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_opentdx_imports_resolve_inside_repo():
    import opentdx
    import opentdx_protocol

    for mod in (opentdx, opentdx_protocol):
        path = Path(mod.__file__).resolve()
        assert path.is_relative_to(ROOT), f"{mod.__name__} 仍在仓库外：{path}"


def test_gateway_default_client_is_the_vendored_independent_session(monkeypatch):
    from kagent.data import opentdxd
    from kagent.data.gateway import new_tdx_client

    endpoint = ("127.0.0.1", 19001)
    monkeypatch.setattr(opentdxd, "active_endpoint", lambda: endpoint)
    monkeypatch.setattr(opentdxd, "ensure_started", lambda: None)
    client = new_tdx_client()
    try:
        assert type(client).__module__.startswith("opentdx")
        assert getattr(client, "_share_connection", None) is False
        assert client._endpoint == endpoint
    finally:
        client.__exit__(None, None, None)


def test_pyproject_vendors_both_packages_and_drops_external_dependency():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    deps = [str(item).lower() for item in cfg["project"]["dependencies"]]
    assert not any(dep.startswith("opentdx") for dep in deps), deps
    include = cfg["tool"]["setuptools"]["packages"]["find"]["include"]
    assert "opentdx*" in include and "opentdx_protocol*" in include


def test_vendored_license_and_protocol_payload_present():
    assert (ROOT / "opentdx" / "LICENSE").is_file()
    assert (ROOT / "opentdx" / "VENDORED.md").is_file()
    assert (ROOT / "opentdx_protocol" / "compliance" / "golden_frames.json").is_file()
