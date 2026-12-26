"""1 秒逐笔层（FastTicker）：指数 / 龙头 / 持仓 / 竞价的高频报价。

为什么不是「全 A 每秒」：一次全 A 快照约 1.3s、30 次调用，1 秒节奏会把数据源打满，
而且宽度/涨停统计本身不需要 1 秒粒度。所以拆两层：

- **慢层**（`service.market_snapshot`，20~30s）：全 A 宽度、涨停、板块、龙头榜；
- **快层**（本模块，默认 1s）：6 个指数 + 龙头 + 持仓的报价，竞价窗口额外拉 9:15 序列。

快层用**独立 TdxClient**（独立连接），避免和慢层抢同一个 socket；失败指数退避。
输出结构固定且小（约 1–2 KB），供前端 1s 轮询或 SSE 推送。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from kagent.data.enums import MARKET

from kagent.live.service import (
    LiveMarketService,
    _f,
    _round,
    bare_code,
    market_of,
    market_open_now,
)

INDEX_CODES = [
    (MARKET.SH, "000001", "上证指数"),
    (MARKET.SZ, "399001", "深证成指"),
    (MARKET.SZ, "399006", "创业板指"),
    (MARKET.SH, "000688", "科创50"),
    (MARKET.SH, "000852", "中证1000"),
    (MARKET.SH, "000016", "上证50"),
]


def _quote(client, mk, code: str, name: str) -> dict:
    """单只报价（首连握手期可能返回空，重试 3 次）。"""
    raw = None
    for i in range(3):
        try:
            raw = client.stock_symbol_info(mk, code)
        except Exception:  # noqa: BLE001
            raw = None
        info = raw[0] if isinstance(raw, list) and raw else (raw or {})
        if _f(info.get("close")) > 0:
            break
        time.sleep(0.2 * (i + 1))
    info = raw[0] if isinstance(raw, list) and raw else (raw or {})
    pre = _f(info.get("pre_close"))
    close = _f(info.get("close"))
    return {
        "code": code,
        "name": str(info.get("name") or name),
        "price": _round(close, 2),
        "pre_close": _round(pre, 2),
        "chg": _round((close / pre - 1) * 100, 2) if pre else 0.0,
        "amount_yi": _round(_f(info.get("amount")) / 1e8, 2),
        "vol": _f(info.get("vol")),
        "t": datetime.now().strftime("%H:%M:%S"),
    }


class FastTicker:
    """后台线程：1s 刷新指数/龙头/持仓，竞价窗口附带 9:15 序列。"""

    def __init__(self, service: LiveMarketService, interval_s: float = 1.0,
                 slow_interval_s: float = 5.0, auction_every_s: float = 2.0) -> None:
        self.service = service
        self.interval_s = max(0.5, float(interval_s))
        self.slow_interval_s = max(self.interval_s, float(slow_interval_s))
        self.auction_every_s = float(auction_every_s)
        self._client = None
        self._lock = threading.RLock()
        self._tick: dict | None = None
        self._seq = 0
        self._last_auction = 0.0
        self._auction_cache: dict[str, dict] = {}
        self._watch: list[dict] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.quality = "ok"
        self.error = ""

    # ---- 生命周期 ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="fast-ticker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def latest(self) -> dict:
        with self._lock:
            return self._tick or {"seq": 0, "quality": "init", "indexes": [], "leaders": [],
                                  "holdings": [], "auction": {"active": False, "leaders": []}}

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.time()
            try:
                tick = self._build()
                self.quality = "ok"
                self.error = ""
                with self._lock:
                    self._seq += 1
                    tick["seq"] = self._seq
                    self._tick = tick
            except Exception as exc:  # noqa: BLE001 - 快层失败不能拖垮慢层
                self.quality = "degraded"
                self.error = f"{type(exc).__name__}: {exc}"
                time.sleep(min(5.0, self.slow_interval_s))
            elapsed = time.time() - t0
            wait = (self.interval_s if market_open_now() else self.slow_interval_s) - elapsed
            self._stop.wait(max(0.2, wait))

    # ---- 取数 ----
    def _build(self) -> dict:
        if self._client is None:
            # 2026-12-24：快层也走会话池；不再独占/争抢慢层同一条 socket。
            from kagent.config import settings
            from kagent.data import api as market_data

            self._client = market_data.make_session_pool(size=settings.opentdx_pool_size)
            try:  # 首连握手：第一次请求可能被丢
                self._client.stock_symbol_info(MARKET.SH, "000001")
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.fast:131', exc, kind="degraded")
        c = self._client
        now = datetime.now()
        hm = now.hour * 60 + now.minute
        auction_active = 555 <= hm < 570

        indexes = [_quote(c, mk, code, name) for mk, code, name in INDEX_CODES]

        # 只读内存快照：逐笔层绝不能被全 A 构建（1.3s）阻塞
        peek = getattr(self.service, "snapshot_peek", None)
        snap = (peek() if callable(peek) else None) or {}
        active_amount = (snap.get("active_amount_leaders")
                         or snap.get("leaders") or [])
        if active_amount or snap.get("market_emotion_leaders"):
            self._watch = [{"code": l["code"], "name": l.get("name") or ""}
                           for l in active_amount[:6]]
            seen = {w["code"] for w in self._watch}
            for l in snap.get("market_emotion_leaders") or []:
                if l.get("code") and l["code"] not in seen:
                    self._watch.append({"code": l["code"], "name": l.get("name") or ""})
                    seen.add(l["code"])
        watch: list[dict] = list(getattr(self, "_watch", []))
        try:
            from kagent.live import holdings_store

            for h in holdings_store.list_holdings():
                if all(w["code"] != h["code"] for w in watch):
                    watch.append({"code": h["code"], "name": h.get("name") or ""})
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.fast:155', exc, kind="degraded")

        quotes = []
        for w in watch:
            code = bare_code(w["code"])
            try:
                quotes.append(_quote(c, market_of(code), code, w["name"]))
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.fast:165', exc, kind="degraded")
                continue

        # 竞价窗口：每 2s 拉一次 9:15 序列（源本身 3–6s 更新一次）
        auction_leaders = []
        if auction_active and time.time() - self._last_auction >= self.auction_every_s:
            self._last_auction = time.time()
            for w in watch[:3]:
                code = bare_code(w["code"])
                try:
                    raw = c.stock_auction(market_of(code), code) or {}
                    items = raw.get("items") or []
                    valid = [i for i in items if _f(i.get("price")) > 0]
                    if not valid:
                        continue
                    last = valid[-1]
                    pre = _f(valid[0].get("pre_close"))  # 不一定有，回退用行情
                    self._auction_cache[code] = {
                        "price": _round(_f(last.get("price")), 2),
                        "matched": int(_f(last.get("matched"))),
                        "unmatched": int(_f(last.get("unmatched"))),
                        "n": len(valid),
                    }
                except Exception as exc:  # noqa: BLE001
                    from kagent.runtime import faults as _faults
                    _faults.record('silent.live.fast:190', exc, kind="degraded")
                    continue
        if auction_active:
            for w in watch[:3]:
                code = bare_code(w["code"])
                q = next((x for x in quotes if x["code"] == code), None)
                a = self._auction_cache.get(code)
                if not a:
                    continue
                pre = (q or {}).get("pre_close") or 0
                auction_leaders.append({
                    "code": code,
                    "name": (q or {}).get("name") or w["name"],
                    "price": a["price"],
                    "matched": a["matched"],
                    "unmatched": a["unmatched"],
                    "open_pct": _round((a["price"] / pre - 1) * 100, 2) if pre else 0.0,
                })

        with self._lock:
            seq = self._seq
        return {
            "t": now.strftime("%H:%M:%S"),
            "ts": now.isoformat(timespec="seconds"),
            "seq": seq,
            "quality": self.quality,
            "error": self.error,
            "trading": market_open_now(),
            "interval_s": self.interval_s,
            "effective_s": self.interval_s if market_open_now() else self.slow_interval_s,
            "indexes": indexes,
            "leaders": quotes[:6],
            "holdings": quotes[6:],
            "auction": {"active": auction_active, "leaders": auction_leaders},
        }
