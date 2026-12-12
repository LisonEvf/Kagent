"""多日推演 + 规则标注链路的验收测试。

覆盖三件事：

1. **多日推演**（``ivchannel/infer.py``）：序列、迁移、位置、博弈点、意图归纳，
   以及最重要的——**证据不足时必须输出待定**；
2. **规则标注落库**：``confirm/falsify`` 必须能一路落盘并读回；
3. **静默失败修复**：分时取不到时必须报 ``no_data``，不得再写 ``ok``。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

SCANNER = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "opentdx", "scanner"))


@pytest.fixture(autouse=True)
def _path():
    if SCANNER not in sys.path:
        sys.path.insert(0, SCANNER)
    yield


# ───────────────────────── 构造数据 ─────────────────────────
def _hit(hday, iv_code, rule_id, direction="bullish", z=1.0, close_pos=0.5):
    from kagent.ivchannel.infer import RULE_GROUP

    return {
        "hday": hday, "iv_code": iv_code, "rule_id": rule_id,
        "rule_name": RULE_GROUP.get(rule_id, rule_id),
        "direction": direction, "strength": 0.5, "evidence_level": "O1",
        "z_pts": z, "close_pos": close_pos, "iv_ret": 0.01,
        "pending_missing": False, "illiquid": False,
    }


def _kline(n=25, start=10.0, step=0.1):
    out = []
    for i in range(n):
        c = start + i * step
        out.append({"d": f"2026-11-{i+1:02d}", "o": c, "h": c * 1.02, "l": c * 0.98, "c": c, "v": 1000})
    return out


# ───────────────────────── 序列 ─────────────────────────
def test_infer_build_sequence_groups_by_day():
    from kagent.ivchannel import infer

    hits = [
        _hit("2026-12-01", "O1", "5★"), _hit("2026-12-01", "M1", "19", "bearish"),
        _hit("2026-12-02", "O1", "5★"),
    ]
    seq = infer.build_sequence(hits, None, days=10)
    assert [d.hday for d in seq] == ["2026-12-01", "2026-12-02"]
    assert seq[0].n_hits == 2
    assert seq[0].groups["放量推进"] == 1
    assert seq[0].groups["放量滞涨"] == 1


def test_infer_sequence_ignores_vector_snapshot_rows():
    """``rule_id`` 为空的是「区间向量快照」，不是规则命中，不能进序列。"""
    from kagent.ivchannel import infer

    hits = [_hit("2026-12-01", "O1", ""), _hit("2026-12-01", "O1", "5★")]
    seq = infer.build_sequence(hits, None, days=10)
    assert seq[0].n_hits == 1


# ───────────────────────── 迁移 ─────────────────────────
def test_infer_transition_insufficient_below_three_days():
    from kagent.ivchannel import infer

    hits = [_hit("2026-12-01", "O1", "5★"), _hit("2026-12-02", "O1", "5★")]
    seq = infer.build_sequence(hits, None, days=10)
    t = infer.analyse_transition(seq)
    assert t["status"] == "insufficient"
    assert "3" in t["note"]


def test_infer_transition_detects_turn_up():
    """前段出货、后段承接 → 转折向上。"""
    from kagent.ivchannel import infer

    hits = []
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        hits.append(_hit(d, "O1", "2★", "bearish"))
        hits.append(_hit(d, "M1", "12", "bearish"))
    for d in ("2026-12-04", "2026-12-05", "2026-12-06"):
        hits.append(_hit(d, "O1", "5★"))
        hits.append(_hit(d, "M1", "10"))
    seq = infer.build_sequence(hits, None, days=10)
    t = infer.analyse_transition(seq)
    assert t["status"] == "ok"
    assert t["label"] == "转折向上"
    assert t["direction"] == "bullish"


def test_infer_transition_detects_turn_down():
    from kagent.ivchannel import infer

    hits = []
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        hits.append(_hit(d, "O1", "5★"))
    for d in ("2026-12-04", "2026-12-05", "2026-12-06"):
        hits.append(_hit(d, "O1", "2★", "bearish"))
        hits.append(_hit(d, "M1", "12", "bearish"))
    seq = infer.build_sequence(hits, None, days=10)
    t = infer.analyse_transition(seq)
    assert t["label"] == "转折向下"
    assert t["direction"] == "bearish"


# ───────────────────────── 位置与博弈点 ─────────────────────────
def test_infer_position_unknown_is_explicit():
    from kagent.ivchannel import infer

    p = infer.position_of(None)
    assert p["position"] == "unknown"
    assert "未知" in p["label"]


def test_infer_position_label_combines_trend():
    from kagent.ivchannel import infer

    p = infer.position_of({"position": "low", "trend": "down", "phase": "mid", "pos120": 0.2})
    assert p["label"].startswith("低位")
    assert "下跌趋势" in p["label"]


def test_infer_battle_levels_without_kline_is_unavailable():
    from kagent.ivchannel import infer

    seq = infer.build_sequence([_hit("2026-12-01", "O1", "5★")], None, days=10)
    b = infer.battle_levels(seq)
    assert b["available"] is False
    assert "日线" in b["note"]


def test_infer_battle_levels_uses_kline():
    from kagent.ivchannel import infer

    hits = [_hit("2026-11-05", "O1", "5★")]
    seq = infer.build_sequence(hits, _kline(10), days=10)
    b = infer.battle_levels(seq)
    assert b["available"] is True
    assert b["support"] is not None and b["resistance"] is not None
    assert b["support"] <= b["pivot"] <= b["resistance"]


# ───────────────────────── 意图归纳 ─────────────────────────
def test_infer_insufficient_evidence_returns_unclear():
    """只有 1 天 → 必须「待定」，不许硬编结论。"""
    from kagent.ivchannel import infer

    hits = [_hit("2026-12-01", "O1", "5★")]
    res = infer.infer(hits, kline=_kline(10), ctx={"position": "low", "trend": "up"})
    assert res["intent"]["direction"] == "unclear"
    assert "证据不足" in res["intent"]["summary"]


def test_infer_unknown_position_returns_unclear():
    """位置缺失 → 待定（位置是判断的核心，不能省）。"""
    from kagent.ivchannel import infer

    hits = [_hit(d, "O1", "5★") for d in ("2026-12-01", "2026-12-02", "2026-12-03")]
    res = infer.infer(hits, kline=_kline(10), ctx=None)
    assert res["intent"]["direction"] == "unclear"
    assert any("位置" in m for m in [res["intent"]["summary"]])


def test_infer_low_position_volume_up_is_bullish_candidate():
    from kagent.ivchannel import infer

    hits = [_hit(d, "O1", "5★") for d in ("2026-12-01", "2026-12-02", "2026-12-03")]
    res = infer.infer(hits, kline=_kline(10), ctx={"position": "low", "trend": "up",
                                                   "phase": "early", "pos120": 0.2})
    assert res["intent"]["direction"] == "bullish"
    assert "低位" in res["intent"]["label"]


def test_infer_never_outputs_buy_or_sell():
    """铁律：只出候选方向，绝不出现买卖字样。"""
    from kagent.ivchannel import infer

    hits = []
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        hits += [_hit(d, "O1", "5★"), _hit(d, "M1", "19", "bearish")]
    for ctx in ({"position": "low", "trend": "up"}, {"position": "high", "trend": "down"}):
        res = infer.infer(hits, kline=_kline(10), ctx=ctx)
        blob = json.dumps(res, ensure_ascii=False)
        assert "买入" not in blob and "卖出" not in blob
        assert res["intent"]["direction"] in ("bullish", "bearish", "neutral", "unclear")


def test_infer_conflict_downgrades_to_neutral():
    """冲突场景：最近主导形态是空方（出货），但多日结构从观望转为多方 → 必须降级。

    这是真正需要拦的情况——只看「最近一天出货」会判偏空，只看「多日转多」会判偏多，
    两者打架时系统的答案是「暂不给单向」，而不是挑一个更好听的。
    """
    from kagent.ivchannel import infer

    hits = []
    # 前段：缩量整理（观望）
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        hits.append(_hit(d, "O1", "1★", "neutral"))
    # 后段：放量推进（多方），但最后一天主导是放量下杀（空方）
    for d in ("2026-12-04", "2026-12-05"):
        hits.append(_hit(d, "O1", "5★"))
    hits.append(_hit("2026-12-06", "O1", "2★", "bearish"))

    res = infer.infer(hits, kline=_kline(10),
                      ctx={"position": "mid", "trend": "range", "phase": "mid"})
    # 最近形态与多日结构不一致 → 中性，且必须说明原因
    assert res["intent"]["direction"] == "neutral"
    assert "不一致" in res["intent"]["summary"] or "切换" in res["intent"]["summary"]


def test_infer_aligned_signal_is_not_downgraded():
    """对齐场景：位置偏多 + 最近形态偏多 + 多日结构转多 → 保留 bullish。"""
    from kagent.ivchannel import infer

    hits = []
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        hits.append(_hit(d, "O1", "2★", "bearish"))
    for d in ("2026-12-04", "2026-12-05", "2026-12-06"):
        hits.append(_hit(d, "O1", "5★"))

    res = infer.infer(hits, kline=_kline(10),
                      ctx={"position": "low", "trend": "up", "phase": "early"})
    assert res["intent"]["direction"] == "bullish"


def test_infer_every_conclusion_has_evidence_and_falsify():
    from kagent.ivchannel import infer

    hits = [_hit(d, "O1", "5★") for d in ("2026-12-01", "2026-12-02", "2026-12-03")]
    res = infer.infer(hits, kline=_kline(10), ctx={"position": "low", "trend": "up"})
    assert res["intent"]["evidence"]
    assert res["intent"]["falsify"]
    assert res["intent"]["source"] in ("rules", "derived")


def test_infer_no_hits_returns_no_data():
    from kagent.ivchannel import infer

    res = infer.infer([], kline=_kline(10), ctx={"position": "low"})
    assert res["status"] == "no_data"
    assert res["intent"] is None


# ───────────────────────── 落库：confirm/falsify ─────────────────────────
def test_store_persists_confirm_and_falsify(tmp_path, monkeypatch):
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    from kagent.ivchannel import store

    row = {
        "hday": "2026-12-09", "iv_idx": 3, "iv_code": "O3", "sym": "SZ.000001",
        "rule_id": "5★", "rule_name": "放量上涨", "direction": "bullish",
        "strength": 0.5, "evidence_level": "O1", "entered_kagent": False,
        "basis": "低位放量上涨", "z_pts": 2.1, "pctl120": 0.8, "close_pos": 0.9,
        "upper_shadow": 0.1, "lower_shadow": 0.1, "body_ratio": 0.6,
        "iv_ret": 0.02, "suppressed_extreme": False, "pending_missing": False,
        "illiquid": False, "triggered_at": "2026-12-09T10:00:00",
        "confirm": ["突破后缩量回踩不破"], "falsify": ["z>1.5 且 close<L_iv"],
    }
    store.write_day("2026-12-09", [row])
    got = store.read_day("2026-12-09")[0]
    # 关键：读回必须是 list，不能是 numpy 数组（否则 `if got["confirm"]` 会抛异常）
    assert isinstance(got["confirm"], list)
    assert got["confirm"] == ["突破后缩量回踩不破"]
    assert got["falsify"] == ["z>1.5 且 close<L_iv"]
    assert bool(got["confirm"]) is True


def test_store_empty_confirm_reads_back_as_empty_list(tmp_path, monkeypatch):
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    from kagent.ivchannel import store

    row = {
        "hday": "2026-12-09", "iv_idx": 3, "iv_code": "O3", "sym": "SH.600000",
        "rule_id": "", "rule_name": "", "direction": "neutral", "strength": 0.0,
        "evidence_level": "M2", "entered_kagent": False, "basis": "",
        "confirm": [], "falsify": [],
    }
    store.write_day("2026-12-09", [row])
    got = store.read_day("2026-12-09")[0]
    assert got["confirm"] == [] and got["falsify"] == []
    assert bool(got["confirm"]) is False


# ───────────────────────── 静默失败修复 ─────────────────────────
def test_scan_reports_no_data_not_ok_when_feed_disabled(monkeypatch):
    """分时取不到时必须报 no_data——这是 2026-12-10/11 落库为空却显示 ok 的修复。

    模拟「调用方没传 intraday，扫描器自取，但实时分时被关掉」这条真实路径。
    """
    monkeypatch.setenv("IV_LIVE_INTRADAY", "0")
    from kagent.ivchannel.scan import IvScanner

    class _Clock:
        def by_code(self, c):
            from datetime import time as _t

            class _Iv:
                idx, code = 3, "O3"
                start, end = _t(9, 45), _t(10, 0)

            return _Iv()

    class _Backend:
        name = "fake"

        def features_for_interval(self, **kw):
            assert kw["intraday"] == {}
            return []

    s = IvScanner(_Clock(), backend=_Backend())
    meta = s.scan_boundary(hday="2026-12-09", boundary=(10, 0, "O3"),
                           snapshot={"breadth": {}})
    assert meta["status"] == "no_data"
    assert "未做任何判断" in (meta.get("note") or "")


def test_scan_caller_supplied_but_empty_intraday_also_no_data():
    """调用方显式传空 dict = 明确表示「没有分时」，同样不能写 ok。"""
    from kagent.ivchannel.scan import IvScanner

    class _Clock:
        def by_code(self, c):
            from datetime import time as _t

            class _Iv:
                idx, code = 3, "O3"
                start, end = _t(9, 45), _t(10, 0)

            return _Iv()

    class _Backend:
        name = "fake"

        def features_for_interval(self, **kw):
            return []

    s = IvScanner(_Clock(), backend=_Backend())
    meta = s.scan_boundary(hday="2026-12-09", boundary=(10, 0, "O3"),
                           snapshot={"breadth": {}}, intraday={})
    assert meta["status"] == "no_data"


def test_scan_reports_no_baseline_when_backend_returns_empty_despite_data():
    """有分时、计算层却一个标的都没算出来 → 必须报 no_baseline，不能报 ok。

    真实成因：回放早期交易日时，该日之前没有 N≥min_valid 天分时，
    同时点基线建不出来，scanner_core 直接 ``return []``。
    旧实现把这个记成 ``status=ok, n_symbols=0``——与 2026-12-10/11 线上
    「落库为空却显示 ok」是同一形态的静默失败。
    """
    from kagent.ivchannel.scan import IvScanner

    class _Clock:
        def by_code(self, c):
            from datetime import time as _t

            class _Iv:
                idx, code = 3, "O3"
                start, end = _t(9, 45), _t(10, 0)

            return _Iv()

    class _Backend:
        name = "fake"

        def features_for_interval(self, **kw):
            assert kw["intraday"], "本测试的前提是「有分时」"
            return []

    s = IvScanner(_Clock(), backend=_Backend())
    meta = s.scan_boundary(
        hday="2026-09-29", boundary=(10, 0, "O3"),
        snapshot={"breadth": {}},
        intraday={"SZ.000001": [{"t": "09:30", "price": 10.0, "vol": 100}]},
    )
    assert meta["status"] == "no_baseline"
    assert "历史分时不足" in (meta.get("note") or "")
    assert meta["n_symbols"] == 0


def test_scan_reports_no_baseline_when_all_pending():
    from kagent.ivchannel.scan import IvScanner

    class _Clock:
        def by_code(self, c):
            from datetime import time as _t

            class _Iv:
                idx, code = 3, "O3"
                start, end = _t(9, 45), _t(10, 0)

            return _Iv()

    class _F:
        code = "SZ.000001"
        z_pts = None
        pctl120 = None
        n_valid = 0
        iv_ret = 0.01
        close_pos = 0.5
        upper_shadow = 0.1
        lower_shadow = 0.1
        body_ratio = 0.5
        suppressed_extreme = False
        pending_missing = True
        illiquid = False
        hits: list = []

    class _Backend:
        name = "fake"

        def features_for_interval(self, **kw):
            return [_F()]

    s = IvScanner(_Clock(), backend=_Backend())
    meta = s.scan_boundary(hday="2026-12-09", boundary=(10, 0, "O3"),
                           snapshot={"breadth": {}}, intraday={"SZ.000001": [{"t": "09:30"}]})
    assert meta["status"] == "no_baseline"# ───────────────────────── 图表标注的日期对齐 ─────────────────────────
def test_bars_day_uses_prev_when_today_fell_back():
    """2026-12-12（周六）实测 bug：请求「今天」→ 行情回退到 prev:2026-12-11，
    但规则标注仍用请求日去读 → 永远 0 条、图上一条色带都没有，接口还返回 200。

    修复：标注必须用**实际取到行情的那一天**。
    """
    from kagent.live.api_iv_chart import _bars_day

    assert _bars_day("live", "2026-12-12") == "2026-12-12"
    assert _bars_day("ok", "2026-12-11") == "2026-12-11"
    assert _bars_day("prev:2026-12-11", "2026-12-12") == "2026-12-11"
    assert _bars_day("fallback:warehouse:2026-12-10", "2026-12-12") == "2026-12-10"
    # 无法解析时保守用请求日，不能抛
    assert _bars_day("weird", "2026-12-12") == "2026-12-12"
    assert _bars_day("", "2026-12-12") == "2026-12-12"


def test_chart_marks_read_the_fallback_day(tmp_path, monkeypatch):
    """端到端：请求日无当日数据、回退到上一交易日时，标注要能读出来。"""
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    from kagent.ivchannel import store

    row = {
        "hday": "2026-12-11", "iv_idx": 5, "iv_code": "M2", "sym": "SH.600000",
        "rule_id": "20", "rule_name": "缩量不跌", "direction": "bullish",
        "strength": 0.35, "evidence_level": "M1", "entered_kagent": False,
        "basis": "缩量且价格抗跌", "confirm": ["放量向上"], "falsify": ["放量跌破支撑"],
        "z_pts": -1.0, "close_pos": 1.0, "iv_ret": 0.01,
        "upper_shadow": 0.1, "lower_shadow": 0.1, "body_ratio": 0.5,
        "suppressed_extreme": False, "pending_missing": False,
        "illiquid": False, "triggered_at": "2026-12-11T11:00:00",
    }
    store.write_day("2026-12-11", [row])

    from kagent.live.api_iv_chart import _iv_marks

    bars = [{"t": "09:30"}, {"t": "10:00"}, {"t": "11:00"}]
    # 用「行情实际所属日」去读 → 能读到
    assert len(_iv_marks("600000", "2026-12-11", bars, 1)) == 1
    # 用「请求日」去读（旧行为）→ 读不到，这正是当初的 bug
    assert _iv_marks("600000", "2026-12-12", bars, 1) == []