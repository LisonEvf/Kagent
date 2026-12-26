"""Kagent's slim local opentdxd client.

All requests are semantic method RPCs over the loopback Socket.  C++ owns TDX
request construction, caching, upstream scheduling and parsing; Python only
sends method parameters and adapts the returned document to legacy shapes.
"""

from __future__ import annotations

import json
import socket
import struct
import threading
from datetime import date
from enum import Enum

from kagent.data import semantic_adapters as _a
from kagent.data.enums import (
    ADJUST,
    BOARD_TYPE,
    CATEGORY,
    EX_BOARD_TYPE,
    EX_MARKET,
    SORT_ORDER,
    SORT_TYPE,
)
from kagent.data.fields import PresetField, normalize_fields

_RPC_MSG_ID = 0x7FFD
_REPLY_MAGIC = b"TDXJ"
_MAX_FRAME = 64 * 1024 * 1024
_HK_LOT_MARKETS = frozenset({
    EX_MARKET.HK_INDEX, EX_MARKET.HK_MAIN_BOARD, EX_MARKET.HK_GEM,
    EX_MARKET.HK_FUND, EX_MARKET.HK_STOCK_GGT, EX_MARKET.HK_DARK_POOL,
})


def _value(obj):
    return obj.value if isinstance(obj, Enum) else int(obj)


def _field_bits(fields) -> list[int] | None:
    if fields is None:
        return None
    return [int(bit.value) for bit in normalize_fields(fields)]


def _board_code(board_symbol) -> int:
    """Port of the board-symbol → numeric board code mapping."""
    if not isinstance(board_symbol, str):
        return int(getattr(board_symbol, "code", board_symbol))
    symbol = board_symbol.upper()
    if symbol in CATEGORY.__members__:
        return int(CATEGORY[symbol].code)
    if symbol.startswith("US"):
        return 30000 + int(symbol.replace("US", ""))
    if symbol.startswith("HK"):
        return 20000 + int(symbol.replace("HK", ""))
    if symbol.startswith("000"):
        return 31000 + int(symbol)
    if symbol.startswith("399") and len(symbol) == 6:
        return int(symbol) - 399000 + 30000
    if symbol.startswith("899") and len(symbol) == 6:
        return int(symbol) - 899000 + 32000
    if symbol.startswith("88") and len(symbol) == 6:
        return int(symbol) - 880000 + 20000
    return int(symbol)


def _exclude_byte(exclude_flags) -> int:
    return sum(int(f.value) for f in (exclude_flags or []))


def _normalize_code_list(code_list):
    if code_list is None:
        return []
    if (isinstance(code_list, (list, tuple)) and len(code_list) == 2
            and isinstance(code_list[0], (int, Enum))):
        return [tuple(code_list)]
    return list(code_list)


def _paginate(fetch, page_size: int, count: int, start: int = 0,
              prepend: bool = False) -> list:
    results: list = []
    remaining = count if count != 0 else float("inf")
    pages = 0
    while remaining > 0:
        pages += 1
        if pages > 10000:
            break
        req_count = min(remaining, page_size)
        part = fetch(start, req_count) or []
        items = part.get("items", []) if isinstance(part, dict) else part
        if prepend:
            results = list(items) + results
        else:
            results.extend(items)
        if len(items) < req_count:
            break
        remaining -= len(items)
        start += len(items)
    return results


class SemanticClient:
    """Loopback-only high-level client.  No upstream host probing or TDX parsers."""

    def __init__(self, endpoint: tuple[str, int], *, timeout: float = 5.0,
                 raise_exception: bool = False):
        self._endpoint = (str(endpoint[0]), int(endpoint[1]))
        self._timeout = float(timeout)
        self._raise_exception = bool(raise_exception)
        self._sock: socket.socket | None = None
        self._lock = threading.RLock()
        self._closed = False

    # ---- lifecycle ----
    def connect(self):
        with self._lock:
            if self._sock is None or self._closed:
                sock = socket.create_connection(self._endpoint, timeout=self._timeout)
                sock.settimeout(self._timeout)
                self._sock = sock
                self._closed = False
        return self

    def disconnect(self) -> None:
        with self._lock:
            sock, self._sock = self._sock, None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    close = disconnect
    __del__ = disconnect

    def __enter__(self):
        return self.connect()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()
        return False

    # ---- RPC ----
    def _rpc(self, method: str, params: dict) -> dict | None:
        payload = json.dumps({"method": method, "params": params},
                             ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        body = struct.pack("<H", _RPC_MSG_ID) + payload
        if len(body) > 0xFFFF:
            raise ValueError("semantic RPC request exceeds 16-bit TDX frame limit")
        frame = struct.pack("<BIBHH", 0x0C, 0, 1, len(body), len(body)) + body
        try:
            with self._lock:
                self.connect()
                sock = self._sock
                if sock is None:
                    raise ConnectionError("opentdxd socket is closed")
                sock.sendall(frame)
                head = self._recv_exact(sock, 8)
                if head[:4] != _REPLY_MAGIC:
                    raise ConnectionError("unexpected opentdxd structured reply")
                size = struct.unpack("<I", head[4:])[0]
                if size > _MAX_FRAME:
                    raise ConnectionError("opentdxd structured reply too large")
                reply = json.loads(self._recv_exact(sock, size).decode("utf-8"))
            if not reply.get("ok"):
                raise RuntimeError(str(reply.get("error") or "semantic RPC failed"))
            return reply
        except Exception:  # noqa: BLE001 - map transport failures to legacy None semantics
            with self._lock:
                sock, self._sock = self._sock, None
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
            if self._raise_exception:
                raise
            return None

    @staticmethod
    def _recv_exact(sock: socket.socket, size: int) -> bytes:
        buf = bytearray()
        while len(buf) < size:
            chunk = sock.recv(size - len(buf))
            if not chunk:
                raise ConnectionError("opentdxd socket closed mid-reply")
            buf.extend(chunk)
        return bytes(buf)

    def _doc(self, method: str, params: dict) -> dict | None:
        reply = self._rpc(method, params)
        return None if reply is None else reply.get("document")

    # ---- public methods (same signatures as the former TdxClient) ----
    def stock_kline(self, market, code: str, period, start: int = 0, count: int = 800,
                    times: int = 1, adjust=ADJUST.NONE) -> list[dict]:
        hk_lot = isinstance(market, EX_MARKET) and market in _HK_LOT_MARKETS

        def _fetch(start_pos, page_size):
            doc = self._doc("stock_kline", {
                "market": _value(market), "code": code, "period": _value(period),
                "times": times, "start": start_pos, "count": page_size,
                "adjust": _value(adjust),
            })
            return [] if not doc else _a.kline_charts(doc, period=period, hk_lot=hk_lot)

        return _paginate(_fetch, 700, count, start=start, prepend=True)

    def stock_tick_chart(self, market, code: str, query_date: date | None = None,
                         start: int = 0, count: int = 0xBA00, **kwargs) -> list[dict]:
        if "date" in kwargs:
            query_date = kwargs.pop("date")
        ymd = (query_date.year * 10000 + query_date.month * 100 + query_date.day
               if query_date else 0)
        doc = self._doc("stock_tick_chart", {
            "market": _value(market), "code": code, "ymd": ymd,
        })
        return [] if not doc else _a.tick_charts(doc)

    def stock_auction(self, market, code: str) -> dict | None:
        doc = self._doc("stock_auction", {"market": _value(market), "code": code})
        return None if not doc else _a.auction_result(doc, market)

    def stock_board_list(self, market=BOARD_TYPE.ALL, count: int = 10000) -> list[dict]:
        if not isinstance(market, (BOARD_TYPE, EX_BOARD_TYPE)):
            return None

        def _fetch(start, page_size):
            doc = self._doc("stock_board_list", {
                "board_type": _value(market), "start": start, "page_size": page_size,
            })
            return [] if not doc else _a.board_list_items(doc)

        return _paginate(_fetch, 150, count)

    def stock_board_members(
        self, board_symbol="881001", count: int = 100000,
        sort_type=SORT_TYPE.CHANGE_PCT, sort_order=SORT_ORDER.DESC,
        fields=None,
    ) -> list[dict]:
        bits = _field_bits(fields if fields is not None else PresetField.COMMON) or []
        if any(bit >= 128 for bit in bits):
            raise ValueError("0x122C 板块成分报价不支持位 128+ 的字段")
        code = _board_code(board_symbol)

        def _fetch(start, page_size):
            doc = self._doc("stock_board_members", {
                "board_code": code, "start": start, "page_size": page_size,
                "sort_type": _value(sort_type), "sort_order": _value(sort_order),
                "fields": bits, "exclude_byte": 0,
            })
            return [] if not doc else _a.quote_rows(doc)

        return _paginate(_fetch, 80, count)

    def stock_belong_board(self, market, code: str) -> list[dict] | None:
        doc = self._doc("stock_belong_board", {"market": _value(market), "code": code})
        return None if not doc else _a.belong_board_data(doc)

    def stock_capital_flow(self, market, code: str) -> dict | None:
        doc = self._doc("stock_capital_flow", {"market": _value(market), "code": code})
        return None if not doc else _a.capital_flow_data(doc)

    def stock_quotes_fields(self, code_list, fields=None) -> list[dict]:
        pairs = _normalize_code_list(code_list)
        if not pairs:
            return []
        bits = _field_bits(fields if fields is not None else PresetField.COMMON) or []
        stocks: list[dict] = []
        for i in range(0, len(pairs), 80):
            chunk = [[_value(market), code] for market, code in pairs[i:i + 80]]
            doc = self._doc("stock_quotes_fields", {"pairs": chunk, "fields": bits})
            if doc:
                stocks.extend(_a.quote_rows(doc))
        return stocks

    def stock_symbol_info(self, market, code: str) -> dict | None:
        doc = self._doc("stock_symbol_info", {"market": _value(market), "code": code})
        return None if not doc else _a.symbol_info(doc, market)
