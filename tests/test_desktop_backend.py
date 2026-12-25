"""Electron 后端子进程的 stdio JSON-RPC 协议测试（不启动端口、不触网）。"""

from __future__ import annotations

import io
import json
import sys
from types import SimpleNamespace

from kagent import desktop as desktop_backend


class _FakeHost:
    def rpc(self, request):
        return {
            "jsonrpc": "2.0",
            "id": request.get("id"),
            "result": {"echo": request.get("method"), "params": request.get("params")},
        }


def test_stdio_bridge_reads_json_lines_and_emits_json_rpc():
    out = io.StringIO()
    bridge = desktop_backend.StdioBridge(_FakeHost(), out, max_workers=2)
    bridge.serve(io.StringIO(
        '{"jsonrpc":"2.0","id":"a","method":"ping","params":{}}\n'
        '{"jsonrpc":"2.0","id":"b","method":"bootstrap.get","params":{"force":true}}\n'
    ))
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    assert {row["id"] for row in rows} == {"a", "b"}
    by_id = {row["id"]: row for row in rows}
    assert by_id["a"]["result"] == {"echo": "ping", "params": {}}
    assert by_id["b"]["result"]["params"] == {"force": True}


def test_stdio_bridge_reports_invalid_json_without_dying():
    out = io.StringIO()
    bridge = desktop_backend.StdioBridge(_FakeHost(), out, max_workers=1)
    bridge.serve(io.StringIO("not-json\n"))
    row = json.loads(out.getvalue().splitlines()[0])
    assert row["id"] is None
    assert row["error"]["code"] == -32700


def test_run_backend_emits_ready_then_services_requests(monkeypatch):
    class FakeBridgeHost:
        created = []

        def __init__(self, app, *, start_runtime=True):
            self.app = app
            self.start_runtime = start_runtime
            self.closed = False
            self.__class__.created.append(self)

        def start(self, timeout=None):
            self.start_timeout = timeout
            return None

        def rpc(self, request):
            return {"jsonrpc": "2.0", "id": request.get("id"), "result": {"ok": True}}

        def close(self):
            self.closed = True

    monkeypatch.setattr(desktop_backend, "create_desktop_app", lambda edition, remote: (object(), None))
    monkeypatch.setitem(
        sys.modules, "kagent.bridge_host", SimpleNamespace(BridgeHost=FakeBridgeHost)
    )
    stdin = io.StringIO('{"jsonrpc":"2.0","id":"p1","method":"ping","params":{}}\n')
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", out)

    rc = desktop_backend.run_backend(["--edition", "local"])

    assert rc == 0
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    assert rows[0]["type"] == "ready"
    assert rows[0]["protocolVersion"] == 1
    assert rows[0]["edition"] == "local"
    assert rows[0]["machine_code"] is None
    assert rows[1] == {"jsonrpc": "2.0", "id": "p1", "result": {"ok": True}}
    assert FakeBridgeHost.created and FakeBridgeHost.created[0].closed


def test_run_backend_cloud_without_remote_returns_3(monkeypatch):
    monkeypatch.setattr(desktop_backend, "resolve_remote_url", lambda argv: (None, None))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    rc = desktop_backend.run_backend(["--edition", "cloud"])
    assert rc == 3
    row = json.loads(out.getvalue().splitlines()[0])
    assert row["type"] == "fatal"
    assert row["exitCode"] == 3
