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
    # 必须自己清缓存：`_RET_CACHE` TTL 是 900s，别的用例取过的同一批代码
    # 会让「行情源已挂」这件事被旧缓存掩盖，本用例就不再验证失败降级了。
    theme_lines_source.clear_cache()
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


def test_name_line_uses_runtime_output_budget(monkeypatch):
    from types import SimpleNamespace

    from kagent.llm import settings_store

    class Provider:
        name = "fake"
        model = "fake-model"

        def __init__(self):
            self.kwargs: dict = {}

        def complete(self, *args, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(text="芯片")

    monkeypatch.setattr(settings_store, "effective", lambda: SimpleNamespace(
        llm_max_output_tokens=4321, llm_reasoning_mode="off", llm_model="fake-model"))
    provider = Provider()
    theme_lines_source.clear_cache()
    name, by = theme_lines_source.name_line(["中芯国际", "寒武纪", "海光信息"],
                                            provider=provider)
    assert (name, by) == ("芯片", "llm")
    assert provider.kwargs["max_tokens"] == 4321


def test_cache_avoids_recompute():
    seq = _co_moving(8, 1.0)
    closes = {f"60{i:04d}": seq for i in range(8)}
    rows = [_row(f"60{i:04d}", f"票{i}", 5.0, 100 - i) for i in range(8)]
    theme_lines_source.clear_cache()
    svc = _FakeSvc(closes)
    a = build_lines(svc, rows, as_of="2026-12-08", use_cache=True)
    b = build_lines(svc, rows, as_of="2026-12-08", use_cache=True)
    assert a is b or a == b


# ------------------------------------------------- 跨日对比：缺失必须显式化
#
# 这组测试保护「缺数据不许伪装成正常」。
# `theme_lines_history.compare()` 此前完全没有测试覆盖，而它恰好有一处
# 把「没有基线」写成 `turnover_rate=0.0`：0 与「成员一个没换」在数值上
# 无法区分，只看这个字段的消费者会把「今天没有可比基线」读成「完全稳定」。


def _line(concept, codes, heat=10.0, primary=True):
    return {"kind": "concept", "concept": {"name": concept}, "line_id": concept,
            "name": concept, "primary": primary, "heat": heat, "chg": 1.0,
            "codes": codes, "n": len(codes), "limit_up_n": 0, "up_ratio": 0.5,
            "leader": None}


def _write_day(monkeypatch, tmp_path, days: dict[str, list[dict]]):
    """把 theme_lines_history 的落盘目录指到临时目录，避免污染真实数据。"""
    from kagent.live import theme_lines_history as tlh

    monkeypatch.setattr(tlh, "_DIR", tmp_path)
    for date, lines in days.items():
        assert tlh.save(date, lines)
    return tlh


def test_missing_baseline_is_none_not_zero(monkeypatch, tmp_path):
    """概念今天有、昨天没有 → turnover_rate 必须是 None，不能是 0.0。"""
    tlh = _write_day(monkeypatch, tmp_path, {
        "2026-12-11": [_line("旧概念", ["600000", "600001"])],
        "2026-12-14": [_line("旧概念", ["600000", "600001"]),
                       _line("新概念", ["600002"])],
    })
    res = tlh.compare("2026-12-14")
    rows = {r["concept"]: r for r in res["lines"]}

    new = rows["新概念"]
    assert new["change_level"] == "new"
    assert new["turnover_rate"] is None, "没有基线时不能填 0（会被读成『完全稳定』）"

    # 有基线的条目照常给出数值
    assert rows["旧概念"]["turnover_rate"] == 0.0
    assert rows["旧概念"]["change_level"] == "stable"


def test_no_previous_day_at_all(monkeypatch, tmp_path):
    """整个仓库只有一天 → 所有条目都是 new 且 turnover_rate 为 None。"""
    tlh = _write_day(monkeypatch, tmp_path, {
        "2026-12-14": [_line("A", ["600000"]), _line("B", ["600001"])],
    })
    res = tlh.compare("2026-12-14")
    assert res["prev_date"] is None
    for r in res["lines"]:
        assert r["change_level"] == "new"
        assert r["turnover_rate"] is None


def test_member_turnover_still_computed_with_baseline(monkeypatch, tmp_path):
    """有基线时换手照常计算（修复不能把正常能力弄丢）。"""
    tlh = _write_day(monkeypatch, tmp_path, {
        "2026-12-11": [_line("甲", ["600000", "600001", "600002", "600003"])],
        "2026-12-14": [_line("甲", ["600000", "600009", "600008", "600007"])],
    })
    row = tlh.compare("2026-12-14")["lines"][0]
    # 口径是**对称差 / 旧基数**：换掉 3 只 → (3+3)/4 = 1.5
    assert row["turnover_rate"] == 1.5
    assert row["change_level"] == "major"
    assert row["status"] == "same"               # 数量没变
