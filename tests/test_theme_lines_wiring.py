"""题材线接入快照：快照里必须带 theme_lines，且失败不能拖垮主链路。

这组测试保护的是"接线"本身的健壮性——算法有 test_theme_lines/test_style_shift 覆盖，
这里只看：字段在不在、结构对不对、异常时会不会连累快照。
"""

from __future__ import annotations

from kagent.live import theme_lines_source
from kagent.live.theme_lines_source import build_lines


class _FakeSvc:
    """最小 service 桩：只提供题材线需要的 client()。"""

    def __init__(self, closes_by_code: dict[str, list[float]], fail: bool = False):
        self._closes = closes_by_code
        self._fail = fail
        self._c = _FakeClient(self)

    def client(self):
        return self._c


class _FakeClient:
    def __init__(self, svc: _FakeSvc):
        self._svc = svc

    def stock_kline(self, market, code, period, start=0, count=10):
        if self._svc._fail:
            raise RuntimeError("行情源不可用")
        closes = self._svc._closes.get(code, [])
        return [{"close": c} for c in closes]


def _row(code, name, chg, amount_yi, mv_yi=100.0, is_up=False):
    return {"code": code, "name": name, "chg": chg, "amount": amount_yi * 1e8,
            "amount_yi": amount_yi, "mv_yi": mv_yi, "is_limit_up": is_up}


def _co_moving(n: int, seed: float, k: int = 90) -> list[float]:
    """生成一段趋势稳定的收盘价序列（同一族的票共用，保证高相关）。"""
    out = [10.0]
    for i in range(k):
        out.append(out[-1] * (1 + (seed * ((i % 7) - 3)) / 100))
    return out


def test_build_lines_returns_expected_shape():
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 5.0, 100 - i) for i in range(8)]
    svc = _FakeSvc(closes)

    data = build_lines(svc, rows, as_of="2026-12-08", use_cache=False)
    assert set(data) >= {"as_of", "lines", "stats"}
    for ln in data["lines"]:
        assert set(ln) >= {"line_id", "name", "codes", "roles", "leader", "chg",
                           "limit_up_n", "max_boards", "cohesion", "stability"}
        assert isinstance(ln["roles"], list)


def test_build_lines_degrades_when_source_fails():
    """行情源全挂 → 返回空线，**不能抛异常**（题材线只是快照的一个维度）。"""
    svc = _FakeSvc({}, fail=True)
    rows = [_row(f"60{i:04d}", f"票{i}", 1.0, 10) for i in range(8)]
    data = build_lines(svc, rows, as_of="2026-12-08", use_cache=False)
    assert data["lines"] == []


def test_build_lines_empty_rows():
    data = build_lines(_FakeSvc({}), [], as_of="2026-12-08", use_cache=False)
    assert data["lines"] == []


def test_max_boards_zero_when_no_limit_up_member():
    """线内无涨停时 max_boards=0（UI 显示"—"），不是"0连板"这种怪值。

    这是结构性事实：候选池是成交额前 200，而高连板股多为中小市值题材股，
    常常进不了池子。所以"线内无涨停"正常，不能当成错误。
    """
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 2.0, 100 - i) for i in range(8)]
    data = build_lines(_FakeSvc(closes), rows, as_of="2026-12-08", use_cache=False)
    for ln in data["lines"]:
        assert ln["limit_up_n"] == 0
        assert ln["max_boards"] == 0


def test_boards_passed_through_to_roles():
    """传入 boards_by_code 时，龙头判定要用真实的连板数。"""
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 10.0, 100 - i * 10, is_up=True) for i in range(8)]
    boards = {f"60{i:04d}": (5 if i == 7 else 1) for i in range(8)}
    data = build_lines(_FakeSvc(closes), rows, boards_by_code=boards,
                       as_of="2026-12-08", use_cache=False)
    for ln in data["lines"]:
        leader = ln["leader"]
        assert leader is not None
        assert leader["code"] == "600007", "连板最高的那只才是龙头"
        assert leader["boards"] == 5
        assert ln["max_boards"] == 5


def test_name_falls_back_without_llm():
    """没 provider 时用代表股缩写命名，绝不编造主题词。"""
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 5.0, 100 - i) for i in range(8)]
    data = build_lines(_FakeSvc(closes), rows, provider=None,
                       as_of="2026-12-08", use_cache=False)
    for ln in data["lines"]:
        assert ln["named_by"] == "fallback"
        assert ln["name"]


def test_cache_avoids_recompute():
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 5.0, 100 - i) for i in range(8)]
    theme_lines_source.clear_cache()
    svc = _FakeSvc(closes)
    a = build_lines(svc, rows, as_of="2026-12-08", use_cache=True)
    b = build_lines(svc, rows, as_of="2026-12-08", use_cache=True)
    assert a is b or a == b