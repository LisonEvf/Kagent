"""健康检查 / 降级（plan §8.1.2 + Phase 0 DoD：健康检查且失败可降级）。

通过 monkeypatch 让 TdxClient.server_info() 抛异常，模拟 live 不可用，
断言 health_check 正确降级到 fixture / degraded。
"""

from __future__ import annotations

import os


from kagent.data.health import DataSourceHealth, health_check


class _FakeTdxClient:
    """假 TdxClient：server_info 抛异常，模拟 live 源不可用。"""

    def __init__(self, raise_on_info=True):
        self._raise = raise_on_info

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def server_info(self):
        if self._raise:
            raise OSError("live 源不可用（测试注入）")
        return {"msg": "ok"}


class _GoodTdxClient(_FakeTdxClient):
    """成功探活的假 TdxClient。"""

    def __init__(self):
        super().__init__(raise_on_info=False)


def test_health_dataclass_defaults():
    h = DataSourceHealth()
    assert h.source == "unknown"
    assert h.live_healthy is True
    assert h.fixture_available is False


def test_health_live_success(monkeypatch):
    monkeypatch.setattr("kagent.data.health._probe_live", lambda: None)
    h = health_check(fixture_dir=None)
    assert h.live_healthy is True
    assert h.source == "live"
    assert h.error is None


def test_health_degrades_to_fixture(monkeypatch, fixture_dir):
    """live 失败但 fixture 可用 → source=fixture。"""

    def _boom():
        raise OSError("live 源不可用（测试注入）")

    monkeypatch.setattr("kagent.data.health._probe_live", _boom)
    h = health_check(fixture_dir=fixture_dir)
    assert h.live_healthy is False
    assert h.source == "fixture"
    assert h.fixture_available is True
    assert h.error is not None


def test_health_degrades_when_no_fixture(monkeypatch, tmp_path):
    """live 失败且无 fixture → source=degraded。"""

    def _boom():
        raise OSError("live 源不可用（测试注入）")

    monkeypatch.setattr("kagent.data.health._probe_live", _boom)
    missing = os.path.join(str(tmp_path), "does_not_exist")  # 不存在的目录
    h = health_check(fixture_dir=missing)
    assert h.live_healthy is False
    assert h.source == "degraded"
    assert h.fixture_available is False


def test_health_context_manager(adapter):
    """DataAdapter 上下文管理器应初始化 health 并返回 adapter 自身。"""
    with adapter as da:
        assert isinstance(da.health, DataSourceHealth)
        assert da is adapter
