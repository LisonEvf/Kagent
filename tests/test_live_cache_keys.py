"""行情缓存：per-key 单飞与磁盘缓存治理（2026-12-24）。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from kagent.live.service import LiveMarketService


def test_singleflight_is_per_key_not_global(tmp_path):
    """慢 key（全 A 快照）的构建不得阻塞其它 key 的构建。"""
    svc = LiveMarketService(ttl_s=60, cache_dir=tmp_path)
    started = {"slow": threading.Event(), "fast": threading.Event()}
    release = {"slow": threading.Event(), "fast": threading.Event()}

    def build(key):
        started[key].set()
        assert release[key].wait(3), f"{key} 构建未被放行"
        return {"key": key}

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_slow = pool.submit(svc.cached, "slow_key", 60, lambda: build("slow"))
        assert started["slow"].wait(2)
        f_fast = pool.submit(svc.cached, "fast_key", 60, lambda: build("fast"))
        assert started["fast"].wait(1), "fast_key 被 slow_key 的构建阻塞（全局锁回归）"
        release["fast"].set()
        release["slow"].set()
        assert f_fast.result(timeout=2) == {"key": "fast"}
        assert f_slow.result(timeout=2) == {"key": "slow"}


def test_same_key_concurrent_only_builds_once(tmp_path):
    svc = LiveMarketService(ttl_s=60, cache_dir=tmp_path)
    calls: list[int] = []
    started = threading.Event()
    release = threading.Event()

    def build():
        calls.append(1)
        started.set()
        release.wait(3)
        return {"v": 1}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(svc.cached, "same_key", 60, build) for _ in range(4)]
        assert started.wait(2)
        time.sleep(0.05)
        release.set()
        outs = [f.result(timeout=3) for f in futures]
    assert len(calls) == 1, f"同一 key 并发只应回源一次，实际 {len(calls)}"
    assert all(o == {"v": 1} for o in outs)


def test_prune_disk_cache_removes_old_and_surplus(tmp_path):
    import os

    svc = LiveMarketService(ttl_s=60, cache_dir=tmp_path)
    now = time.time()
    # 2 个过期 + 3 个近期：max_age=14 删掉过期的；max_files=2 再删最旧的一个。
    files = []
    for i, age_days in enumerate((30, 20, 5, 4, 3)):
        p = tmp_path / f"key{i}.json"
        p.write_text("{}", encoding="utf-8")
        ts = now - age_days * 86400
        os.utime(p, (ts, ts))
        files.append(p)
    stats = svc.prune_disk_cache(max_age_days=14, max_files=2)
    assert stats["removed"] == 3
    remaining = sorted(p.name for p in tmp_path.glob("*.json"))
    assert remaining == ["key3.json", "key4.json"]   # 保留最新的 2 个

