"""行动台缓存：时间戳取完成时间 + 并发单飞。

这两个点是 2026-12-23 09:36–09:42 线上卡死的直接原因：
旧实现把入口 ``now`` 写进缓存，构建 39.8s > TTL 30s → 写完即过期；
同时 pulse 一轮调 4 次 action()、HTTP 并发再各建一次，没有单飞。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace


def test_action_singleflight_and_cache_timestamp_after_build(monkeypatch):
    from kagent.live import api as live_api
    from kagent.live import candidate_radar

    calls: list[float] = []

    def slow_build(snap, cards, stock_fn, holdings, fills):
        calls.append(time.time())
        time.sleep(0.25)
        return {"plans": [], "playbook": {}, "holdings": []}

    class Svc:
        def market_snapshot(self):
            return {"as_of": "2026-12-23", "breadth": {}}

        def stock(self, code):
            return {}

    monkeypatch.setattr(live_api, "session_phase",
                        lambda: ("INTRADAY_MONITOR", "盘中"))
    monkeypatch.setattr(live_api, "bootstrap", lambda: {"judgements": []})
    monkeypatch.setattr(live_api, "get_service", lambda: Svc())
    monkeypatch.setattr(live_api, "build_action", slow_build)
    monkeypatch.setattr(live_api, "attach_strategy",
                        lambda payload, snap, cards, ctx: payload)
    monkeypatch.setattr(live_api, "strategy_context", lambda snap, svc: {})
    monkeypatch.setattr(live_api, "_attach_slot_conclusion",
                        lambda payload, data: None)
    monkeypatch.setattr(candidate_radar, "view", lambda payload: {})
    monkeypatch.setattr(live_api.holdings_store, "list_holdings", lambda: [])
    monkeypatch.setattr(live_api.fills_store, "list_fills", lambda: [])

    live_api._cache.clear()
    started = time.time()
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            outs = [f.result() for f in
                    [pool.submit(live_api.action) for _ in range(3)]]
        finished = time.time()
        assert len(calls) == 1, "并发 action() 必须单飞，只构建一次"
        assert all(o["plans"] == [] for o in outs)
        stamp = live_api._cache["action"][0]
        # 旧写法 stamp≈started；新写法必须在慢构建结束之后（≥0.20s）。
        assert stamp - started >= 0.20
        assert stamp <= finished
        assert finished - started < 1.0
    finally:
        live_api._cache.clear()
