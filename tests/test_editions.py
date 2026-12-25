"""两个发行版（无后端 local / 云端网关 cloud）的选择与路由边界。"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from kagent.edition import CLOUD, DEFAULT_EDITION, LOCAL, resolve_edition


def test_resolve_edition_uses_branch_default_in_source_mode(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert resolve_edition([], environ={}) == DEFAULT_EDITION
    assert resolve_edition([], environ={}, default="local") == LOCAL


def test_resolve_edition_cli_overrides_environment():
    assert resolve_edition(["--edition", "cloud"], environ={"KAGENT_EDITION": "local"}) == CLOUD
    assert resolve_edition(["--edition=local"], environ={"KAGENT_EDITION": "cloud"}) == LOCAL
    assert resolve_edition([], environ={"KAGENT_EDITION": "gateway"}) == CLOUD
    assert resolve_edition([], environ={"KAGENT_EDITION": "standalone"}) == LOCAL


def test_resolve_edition_rejects_unknown_value():
    with pytest.raises(ValueError, match="local 或 cloud"):
        resolve_edition(["--edition", "something-else"], environ={})
    with pytest.raises(ValueError, match="需要一个值"):
        resolve_edition(["--edition"], environ={})


def test_resolve_edition_from_packaged_folder_or_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Kagent-cloud" / "Kagent.exe"))
    assert resolve_edition([], environ={}) == CLOUD

    labelled_dir = tmp_path / "Kagent-test"
    labelled_dir.mkdir()
    (labelled_dir / "edition.txt").write_text("cloud\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(labelled_dir / "Kagent.exe"))
    assert resolve_edition([], environ={}) == CLOUD

    other = tmp_path / "build"
    other.mkdir()
    (other / "edition.txt").write_text("local\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(other / "Kagent.exe"))
    assert resolve_edition([], environ={}) == LOCAL


def _create(**kwargs):
    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    return create_app(
        InMemoryMemoryStore(), EventBus(), serve_frontend=False, **kwargs
    )


def test_local_app_exposes_user_llm_config_and_mode():
    from fastapi.testclient import TestClient

    app = _create()
    client = TestClient(app)
    mode = client.get("/api/v2/app/mode").json()
    assert mode == {"edition": "local", "local_llm": True, "cloud_account": False}
    assert "/api/v2/llm/config" in {getattr(r, "path", "") for r in app.routes}
    assert client.get("/api/v2/llm/config").status_code == 200


def test_cloud_app_hides_local_llm_override_routes():
    from fastapi.testclient import TestClient

    app = _create(client_cloud=True)
    client = TestClient(app)
    mode = client.get("/api/v2/app/mode").json()
    assert mode == {"edition": "cloud", "local_llm": False, "cloud_account": True}
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/v2/llm/config" not in paths
    assert "/api/v2/llm/test" not in paths
    assert client.put("/api/v2/llm/config", json={"provider": "offline"}).status_code == 404


@pytest.mark.parametrize(
    ("edition", "cloud", "local_llm"),
    [("local", False, True), ("cloud", True, False)],
)
def test_desktop_create_app_passes_edition_boundary(monkeypatch, tmp_path, edition, cloud, local_llm):
    from kagent import desktop
    from kagent.api import app as app_module

    seen = {}

    def fake_create_app(*args, **kwargs):
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(app_module, "create_app", fake_create_app)
    machine = "KAG-AAAA-BBBB-CCCC-DDDD"
    applied = []
    if cloud:
        monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm.cloud.json"))
        monkeypatch.setattr("kagent.machine_code.ensure_machine_code", lambda: machine)
        monkeypatch.setattr(
            "kagent.client_cloud.begin_session",
            lambda remote, code: SimpleNamespace(gateway_url=remote, machine_code=code),
        )
        monkeypatch.setattr(
            "kagent.client_cloud.apply_session_llm_settings",
            lambda session: applied.append(session),
        )

    app, code = desktop.create_desktop_app(edition, "https://cloud.example" if cloud else None)
    assert app is not None
    assert seen["serve_frontend"] is False
    assert seen["client_cloud"] is cloud
    assert seen["local_llm"] is local_llm
    assert code == (machine if cloud else None)
    assert bool(applied) is cloud


def test_desktop_cloud_requires_remote_url():
    """cloud 版没给地址时要在起窗口前给出明确错误：exitCode=3（对齐旧桌面）。"""
    from kagent import desktop

    with pytest.raises(desktop.DesktopStartError) as exc:
        desktop.create_desktop_app("cloud", None)
    assert exc.value.exit_code == 3
    assert "--remote-url" in str(exc.value)


def test_frozen_desktop_finds_bundled_tdxview_warehouse(tmp_path, monkeypatch):
    """local 版不连后端：必须能在 _internal（PyInstaller bundle）下找到 canonical 仓库。"""
    from kagent.data import catalog as catalog

    bundle = tmp_path / "bundle"
    expected = bundle / "data" / "warehouse" / "2026_12_parquet"
    (expected / "md").mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(catalog, "repo_root", lambda: tmp_path / "source")
    for name in ("KAGENT_TDXVIEW_WAREHOUSE", "TDXVIEW_WAREHOUSE_ROOT"):
        monkeypatch.delenv(name, raising=False)
    assert catalog.warehouse_root() == expected
