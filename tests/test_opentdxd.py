"""opentdxd 守护进程接入：参数、端点覆盖与批量车道分流。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kagent.data import gateway as gw
from kagent.data import opentdxd


def test_default_daemon_command_is_socket_only_and_no_ephemeral(monkeypatch):
    for name in ("KAGENT_OPENTDXD_MODE", "KAGENT_OPENTDXD_HTTP", "KAGENT_OPENTDXD_REALTIME_TTL"):
        monkeypatch.delenv(name, raising=False)
    args = opentdxd._build_command(
        Path("tdx_server.exe"), Path("warehouse"), Path("state.duckdb"),
        Path("feedback.jsonl"), 19001, None, "semantic",
    )
    assert "--no-http" in args
    assert "--forward-ephemeral" not in args
    assert args[args.index("--realtime-ttl-sec") + 1] == "1.0"
    assert args[args.index("--socket-port") + 1] == "19001"
    assert "--http-port" not in args


def test_relay_and_http_flags(monkeypatch):
    monkeypatch.setenv("KAGENT_OPENTDXD_REALTIME_TTL", "0.5")
    args = opentdxd._build_command(
        Path("tdx_server.exe"), Path("warehouse"), Path("state.duckdb"),
        Path("feedback.jsonl"), 19001, 19002, "relay",
    )
    assert "--forward-ephemeral" in args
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


def test_batch_lanes_bypass_daemon(monkeypatch):
    calls: list[tuple[int | None, bool]] = []

    def fake_make(size=None, *, use_daemon=True):
        calls.append((size, use_daemon))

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
    assert calls == [(8, False), (8, False), (4, True)]
    gw.reset_pools_for_tests()


@pytest.mark.live
def test_live_opentdxd_matches_direct_kline(monkeypatch, tmp_path):
    """需要外网或真实上游；默认 pytest 已排除 live 标记。"""
    monkeypatch.setenv("KAGENT_OPENTDX_DAEMON", "1")
    monkeypatch.setenv("KAGENT_OPENTDXD_STATE_DB", str(tmp_path / "state.duckdb"))
    monkeypatch.setenv("KAGENT_OPENTDXD_LOG", str(tmp_path / "daemon.log"))
    handle = opentdxd.ensure_started()
    if handle is None:
        pytest.skip("opentdxd 二进制不可用")
    try:
        from opentdx import ADJUST, MARKET, PERIOD, TdxClient

        direct = TdxClient(share_connection=False)
        via = TdxClient(share_connection=False, endpoint=handle.endpoint)
        direct.__enter__()
        via.__enter__()
        try:
            a = direct.stock_kline(MARKET.SH, "600000", PERIOD.DAILY, count=3, adjust=ADJUST.QFQ)
            b = via.stock_kline(MARKET.SH, "600000", PERIOD.DAILY, count=3, adjust=ADJUST.QFQ)
            assert a == b and len(a) == 3
        finally:
            via.__exit__(None, None, None)
            direct.__exit__(None, None, None)
    finally:
        opentdxd.stop()
        os.environ.pop("KAGENT_OPENTDX_DAEMON", None)
