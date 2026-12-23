"""跟风观察（Follow-Watch）板块的验收测试。

守五件事：
1. 分类基准来自 C-0001 主样本（防手滑改错数字 / 漏掉「一字买不到」）；
2. 由 live 快照现算当天：涨停/一字/连板/代理命中正确，且不把炸板算进涨停；
3. 「昨日验证」聚合口径：高开率、gap、开→收、晋级率、条件高开低走率；
4. 只读：归档写入只在 follow_watch 自己的目录（KAGENT_FOLLOW_WATCH_DIR 可重定向）；
5. API 路由：/api/v2/follow-watch 与 /dates 返回结构正确、非法日期 400/404。
"""

from __future__ import annotations

import json

import pytest

from kagent.live import follow_watch as fw


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_FOLLOW_WATCH_DIR", str(tmp_path / "days"))
    monkeypatch.setattr(fw, "_read_snapshot", lambda: None)
    yield


# ────────────────────────────── ① 基准 ──────────────────────────────


def test_calibration_is_the_c0001_research_baseline():
    assert fw.CALIBRATION["study"] == "C-0001"
    assert fw.CALIBRATION["all"] == pytest.approx(38.11)
    # 只有一字达到「极高」；非一字涨停约六成
    assert fw.CALIBRATION["seal"]["一字"] >= 80
    assert 58 < fw.CALIBRATION["seal"]["非一字"] < 65
    # 六类代理都低于全市场基线
    for k in fw.DIST_PATTERNS:
        assert fw.CALIBRATION["dist"][k] < fw.CALIBRATION["all"], k
    # 每个代理都有定义
    assert set(fw.DIST_PATTERNS) == set(fw.DIST_DEFS)


def test_ref_seal_and_ref_dist():
    rate, label = fw.ref_seal("首板", one_word=True)
    assert rate == pytest.approx(86.50) and "买不到" in label
    rate, label = fw.ref_seal("首板", one_word=False)
    assert rate == pytest.approx(60.59) and "剔一字" in label
    # 非一字各身位基准都低于含一字身位基准（一字占比会放大梯度）
    for b in ("首板", "2板", "3板", "4板+"):
        assert fw.CALIBRATION["seal_ex_one"][b] < fw.CALIBRATION["seal"][b]
    lo, hi, lab = fw.ref_dist(["炸板", "长上影"])
    assert lo == pytest.approx(29.80) and hi == pytest.approx(33.27)
    assert lab == "29.8–33.3%"
    lo2, hi2, lab2 = fw.ref_dist(["炸板"])
    assert lab2 == "29.8%"


def test_bucket_labels():
    assert fw.bucket(1) == "首板"
    assert fw.bucket(2) == "2板"
    assert fw.bucket(3) == "3板"
    assert fw.bucket(4) == "4板+"
    assert fw.bucket(9) == "4板+"


# ────────────────────────────── ② live 现算 ──────────────────────────────


def _row(code, name, pre, o, h, l, c, chg, **kw):
    base = {
        "code": code,
        "name": name,
        "pre_close": pre,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "chg": chg,
        "amount_yi": 1.0,
        "vol_ratio": 1.0,
        "chg_20d": 5.0,
        "is_limit_up": False,
        "is_fail_limit": False,
    }
    base.update(kw)
    return base


def _snapshot():
    rows = [
        # 一字板（h=l=c=涨停价）：首板
        _row("000001", "一字股", 10.0, 11.0, 11.0, 11.0, 11.0, 10.0, is_limit_up=True, amount_yi=0.3),
        # 非一字涨停：回封（有 open_times 由分钟数据算，此处不提供分钟 → quality None）
        _row("000002", "换手板", 10.0, 10.2, 11.0, 10.1, 11.0, 10.0, is_limit_up=True, amount_yi=2.0, vol_ratio=3.0, chg_20d=22.0),
        # 炸板：高点触及涨停价 11.0，收盘 10.4
        _row("000003", "炸板股", 10.0, 10.5, 11.0, 10.4, 10.4, 4.0, is_fail_limit=True, amount_yi=3.0, vol_ratio=2.5),
        # 长上影：最高 +8%，收 +2%，上影 (10.8-10.2)/10=6%
        _row("000004", "长上影股", 10.0, 10.0, 10.8, 10.0, 10.2, 2.0, amount_yi=1.5, vol_ratio=1.6),
        # 高位放量阴线：20日 +30%、量比 1.8、收跌 -1%
        _row("000005", "高位阴线", 10.0, 10.1, 10.2, 9.85, 9.9, -1.0, amount_yi=1.2, vol_ratio=1.8, chg_20d=30.0),
        # 普通股：不命中任何代理
        _row("000006", "普通股", 10.0, 10.0, 10.1, 9.9, 10.0, 0.0, amount_yi=0.5),
    ]
    return {
        "as_of": "2026-12-24",
        "breadth": {
            "n": 6,
            "limit_up": 2,
            "fail_limit": 1,
            "touched_limit": 3,
            "fail_rate": 1 / 3,
            "up_ratio": 0.5,
            "median": 1.0,
            "amount_yi": 8.5,
        },
        "_rows": rows,
    }


def test_build_live_day_seal_classification():
    doc = fw.build_live_day(_snapshot())
    assert doc["date"] == "2026-12-24" and doc["source"] == "live-snapshot"
    seal = {x["code"]: x for x in doc["seal"]}
    assert set(seal) == {"000001", "000002"}
    # 一字：首板、ref=86.5、带不可买标签
    assert seal["000001"]["one_word"] is True
    assert seal["000001"]["quality"] == "一字"
    assert seal["000001"]["streak"] == 1 and seal["000001"]["bucket"] == "首板"
    assert seal["000001"]["ref_rate"] == pytest.approx(86.50)
    assert "一字·不可买" in seal["000001"]["tags"]
    # 非一字：ref=剔一字首板基准
    assert seal["000002"]["one_word"] is False
    assert seal["000002"]["ref_rate"] == pytest.approx(60.59)
    assert "20日高位" in seal["000002"]["tags"] and "放量" in seal["000002"]["tags"]
    # 炸板不算涨停
    assert "000003" not in seal
    assert doc["market"]["limit_up"] == 2 and doc["market"]["fail_limit"] == 1
    assert doc["market"]["max_streak"] == 1


def test_build_live_day_dist_proxies():
    doc = fw.build_live_day(_snapshot())
    dist = {x["code"]: x for x in doc["dist"]}
    assert "000003" in dist and "炸板" in dist["000003"]["patterns"]
    assert "长上影" in dist["000003"]["patterns"]  # 上影 (11-10.5)/10=5% ≥2%，最高+10% ≥5%
    assert "000004" in dist and "长上影" in dist["000004"]["patterns"]
    assert "000004" in dist and "长上影+放量" in dist["000004"]["patterns"]
    assert "000005" in dist and "高位放量阴线" in dist["000005"]["patterns"]
    assert "000006" not in dist
    for k in ("炸板", "长上影", "长上影+放量", "放量滞涨", "冲高回落≥3%", "高位放量阴线"):
        assert k in doc["dist_counts"]
    # 代理参考一定低于全市场基线 38.11
    for x in doc["dist"]:
        assert x["ref_rate_hi"] < fw.CALIBRATION["all"]


# ────────────────────────────── ③ 昨日验证 ──────────────────────────────


def test_summarize_verify_against_outcomes():
    prev = {
        "date": "2026-12-23",
        "seal": [
            {"code": "000001", "name": "A", "streak": 2, "bucket": "2板", "quality": "未开板", "one_word": False, "ref_rate": 60.15},
            {"code": "000002", "name": "B", "streak": 1, "bucket": "首板", "quality": None, "one_word": True, "ref_rate": 86.50},
            {"code": "000003", "name": "C", "streak": 1, "bucket": "首板", "quality": None, "one_word": False, "ref_rate": 60.59},
        ],
        "dist": [
            {"code": "000004", "name": "D", "patterns": ["炸板"], "ref_rate": 29.80},
            {"code": "000005", "name": "E", "patterns": ["长上影"], "ref_rate": 33.27},
        ],
    }
    out = {
        "000001": {"gap_pct": 3.0, "o2c_pct": 2.0, "chg_pct": 5.1, "is_lu": False},
        "000002": {"gap_pct": 5.0, "o2c_pct": -1.0, "chg_pct": 3.9, "is_lu": False},
        "000003": {"gap_pct": -1.0, "o2c_pct": 0.5, "chg_pct": -0.5, "is_lu": False},
        "000004": {"gap_pct": -2.0, "o2c_pct": 1.0, "chg_pct": -1.0, "is_lu": False},
        "000005": {"gap_pct": 1.0, "o2c_pct": -2.0, "chg_pct": -1.0, "is_lu": False},
    }
    v = fw.summarize_verify(prev, out)
    lu = v["lu"]
    assert lu["n"] == 3 and lu["matched"] == 3
    assert lu["gap_up_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert lu["avg_gap_pct"] == pytest.approx((3.0 + 5.0 - 1.0) / 3, abs=0.01)
    assert lu["promotion_rate"] == 0
    # 2 个高开，其中 1 个开→收为负 → 条件高开低走率 50%，无条件 1/3
    assert lu["fade_rate_cond"] == pytest.approx(0.5)
    assert lu["fade_rate"] == pytest.approx(1 / 3, abs=1e-4)
    # 按 ref_rate 的加权参考：平均 (60.15+86.5+60.59)/3
    assert lu["ref_rate"] == pytest.approx((60.15 + 86.50 + 60.59) / 3, abs=0.01)
    dist = v["dist"]
    assert dist["n"] == 2 and dist["gap_up_rate"] == pytest.approx(0.5)
    assert v["lu_items"] and [x["code"] for x in v["lu_items"]] == ["000001", "000002", "000003"]
    # 停牌/缺行情：不计入分母
    v2 = fw.summarize_verify(prev, {"000001": out["000001"]})
    assert v2["lu"]["matched"] == 1 and v2["dist"] is None


def test_build_live_day_verify_uses_prev_day():
    prev = {
        "date": "2026-12-23",
        "seal": [{"code": "000003", "name": "炸板股", "streak": 1, "bucket": "首板", "quality": None, "one_word": False, "ref_rate": 60.59}],
        "dist": [{"code": "000004", "name": "长上影股", "patterns": ["长上影"], "ref_rate": 33.27}],
    }
    doc = fw.build_live_day(_snapshot(), prev_day=prev)
    v = doc["verify"]
    assert v["prev_date"] == "2026-12-23"
    # 昨日名单里 000003 今天：pre_close 10.0，open 10.5 → gap +5%；close 10.4 → o2c -0.95%
    assert v["lu"]["gap_up_rate"] == pytest.approx(1.0)
    assert v["lu"]["avg_gap_pct"] == pytest.approx(5.0)
    assert v["lu"]["avg_o2c_pct"] == pytest.approx((10.4 / 10.5 - 1) * 100, abs=0.01)
    # 000004 今日 open 10.0（pre 10.0）→ gap 0 → 不算高开
    assert v["dist"]["gap_up_rate"] == pytest.approx(0.0)


# ────────────────────────────── ④ board / 归档 ──────────────────────────────


def test_board_reads_archive_and_attaches_meta():
    doc = fw.build_live_day(_snapshot())
    fw.save_day(doc)
    b = fw.board("2026-12-24")
    assert b["date"] == "2026-12-24"
    assert b["latest"] == "2026-12-24" and b["dates"] == ["2026-12-24"]
    assert b["calibration"]["all"] == pytest.approx(38.11)
    assert b["dist_patterns"] == fw.DIST_PATTERNS
    assert b["notes"] and any("不构成买卖建议" in n for n in b["notes"])
    assert b["stale"] is False


def test_board_missing_date_raises():
    with pytest.raises(FileNotFoundError):
        fw.board("2026-12-24")
    fw.save_day(fw.build_live_day(_snapshot()))
    with pytest.raises(KeyError):
        fw.board("2026-01-01")


def test_ensure_live_day_skips_when_snapshot_date_already_archived():
    fw.save_day(fw.build_live_day(_snapshot()))
    assert fw.ensure_live_day(_snapshot()) == "2026-12-24"


def test_ensure_live_day_does_not_write_in_api_test_mode(monkeypatch):
    monkeypatch.setenv("KAGENT_API_TEST_MODE", "1")
    snap = _snapshot()
    assert fw.ensure_live_day(snap) is None
    assert fw.dates() == []


# ────────────────────────────── ⑤ API ──────────────────────────────


def test_follow_watch_api_routes():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kagent.live.api_follow import router

    app = FastAPI()
    app.include_router(router)

    fw.save_day(fw.build_live_day(_snapshot()))
    with TestClient(app) as client:
        r = client.get("/api/v2/follow-watch")
        assert r.status_code == 200
        body = r.json()
        assert body["date"] == "2026-12-24"
        assert len(body["seal"]) == 2
        assert body["calibration"]["study"] == "C-0001"
        r2 = client.get("/api/v2/follow-watch?date=2026-12-24")
        assert r2.status_code == 200 and r2.json()["date"] == "2026-12-24"
        assert client.get("/api/v2/follow-watch?date=bad-date").status_code == 400
        assert client.get("/api/v2/follow-watch?date=2026-01-01").status_code == 404
        r3 = client.get("/api/v2/follow-watch/dates")
        assert r3.json()["dates"] == ["2026-12-24"] and r3.json()["latest"] == "2026-12-24"
