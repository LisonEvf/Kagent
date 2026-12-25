"""行情缓存键不能逃出缓存根目录。"""

from __future__ import annotations

import pytest

from kagent.live.service import LiveMarketService


def test_stock_rejects_path_traversal_before_fetch(tmp_path):
    svc = LiveMarketService(cache_dir=tmp_path / "cache")
    with pytest.raises(ValueError):
        svc.stock("..\\..\\..\\escaped")


def test_disk_path_rejects_escaping_key(tmp_path):
    svc = LiveMarketService(cache_dir=tmp_path / "cache")
    with pytest.raises(ValueError, match="非法缓存键"):
        svc._disk_path("stock_..\\..\\..\\escaped_w0")


def test_disk_path_keeps_normal_key_inside_cache(tmp_path):
    svc = LiveMarketService(cache_dir=tmp_path / "cache")
    path = svc._disk_path("stock_600000_w0")
    assert path.parent == (tmp_path / "cache").resolve()
