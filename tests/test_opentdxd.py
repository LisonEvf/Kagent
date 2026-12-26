"""opentdxd 守护进程接入：参数、端点覆盖、全量走 daemon 且无直连旁路。"""

from __future__ import annotations

from pathlib import Path

import pytest

from kagent.data import gateway as gw
from kagent.data import opentdxd


def test_default_daemon_command_is_socket_only_and_no_ephemeral(monkeypatch):
    for name in ("KAGENT_OPENTDXD_HTTP", "KAGENT_OPENTDXD_REALTIME_TTL"):
        monkeypatch.delenv(name, raising=False)
    args = opentdxd._build_command(
        Path("tdx_server.exe"), Path("warehouse"), Path("state.duckdb"),
        Path("feedback.jsonl"), 19001, None,
    )
    assert "--no-http" in args
    assert "--forward-ephemeral" not in args
    assert args[args.index("--realtime-ttl-sec") + 1] == "1.0"
    assert args[args.index("--socket-port") + 1] == "19001"
    assert "--http-port" not in args


def test_http_flag_never_enables_ephemeral(monkeypatch):
    monkeypatch.setenv("KAGENT_OPENTDXD_REALTIME_TTL", "0.5")
    args = opentdxd._build_command(
        Path("tdx_server.exe"), Path("warehouse"), Path("state.duckdb"),
        Path("feedback.jsonl"), 19001, 19002,
    )
    assert "--forward-ephemeral" not in args
    assert args[args.index("--http-port") + 1] == "19002"
    assert "--no-http" not in args
    assert args[args.index("--realtime-ttl-sec") + 1] == "0.5"


def test_tdx_client_endpoint_uses_one_socket_port():
    from opentdx import TdxClient
    from opentdx.client import MacExtendedClient, MacStandardClient

    with pytest.raises(ValueError):
        TdxClient(share_connection=True, endpoint=("127.0.0.1", 19001))
    a = MacStandardClient(True, True, False, False, endpoint=("127.0.0.1", 19001))
    b = MacExtendedClient(True, True, False, False, endpoint=("127.0.0.1", 19001))
    assert a._t.hosts == [("opentdxd", "127.0.0.1", 19001)]
    assert b._t.hosts == [("opentdxd", "127.0.0.1", 19001)]
    assert a.connected is False and b.connected is False


def test_all_pools_use_daemon(monkeypatch):
    calls: list[int | None] = []

    def fake_make(size=None):
        calls.append(size)

        class P:
            def __init__(self):
                self._closed = False
                self.size = size

            def close(self):
                self._closed = True

        return P()

    monkeypatch.setattr(gw, "make_session_pool", fake_make)
    gw.reset_pools_for_tests()
    gw.get_pool("canonical-ingest", size=8)
    gw.get_pool("iv-scan", size=8)
    gw.get_pool("live-read", size=4)
    assert calls == [8, 8, 4]
    gw.reset_pools_for_tests()


def test_gateway_uses_daemon_endpoint_and_never_direct(monkeypatch):
    endpoint = ("127.0.0.1", 19001)
    monkeypatch.setattr(opentdxd, "active_endpoint", lambda: endpoint)
    monkeypatch.setattr(opentdxd, "ensure_started", lambda: None)
    client = gw.new_tdx_client()
    try:
        assert client._endpoint == endpoint
        assert client._share_connection is False
        assert client._structured_docs is True
    finally:
        client.__exit__(None, None, None)


def test_gateway_fails_closed_when_daemon_unavailable(monkeypatch):
    monkeypatch.setattr(opentdxd, "active_endpoint", lambda: None)
    monkeypatch.setattr(opentdxd, "ensure_started", lambda: None)
    with pytest.raises(RuntimeError, match="opentdxd 未就绪"):
        gw.new_tdx_client()


def test_gateway_autostarts_daemon_when_no_active_endpoint(monkeypatch):
    endpoint = ("127.0.0.1", 19002)
    state = {"endpoint": None}

    class _Handle:
        pass

    def _ensure():
        state["endpoint"] = endpoint
        h = _Handle()
        h.endpoint = endpoint
        return h

    monkeypatch.setattr(opentdxd, "active_endpoint", lambda: state["endpoint"])
    monkeypatch.setattr(opentdxd, "ensure_started", _ensure)
    client = gw.new_tdx_client()
    try:
        assert client._endpoint == endpoint
        assert client._structured_docs is True
    finally:
        client.__exit__(None, None, None)


@pytest.mark.live
def test_live_opentdxd_kline(monkeypatch, tmp_path):
    """需要外网或真实上游；默认 pytest 已排除 live 标记。"""
    monkeypatch.setenv("KAGENT_OPENTDXD_STATE_DB", str(tmp_path / "state.duckdb"))
    monkeypatch.setenv("KAGENT_OPENTDXD_LOG", str(tmp_path / "daemon.log"))
    handle = opentdxd.ensure_started()
    if handle is None:
        pytest.skip("opentdxd 二进制不可用")
    try:
        from opentdx import ADJUST, MARKET, PERIOD, TdxClient

        via = TdxClient(share_connection=False, endpoint=handle.endpoint)
        via.__enter__()
        try:
            b = via.stock_kline(MARKET.SH, "600000", PERIOD.DAILY, count=3, adjust=ADJUST.QFQ)
            assert len(b) == 3
            assert b[-1]["close"] > 0
        finally:
            via.__exit__(None, None, None)
    finally:
        opentdxd.stop()
