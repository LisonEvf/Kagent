"""D15-25：从 history kline 重建收盘宽度（actuals_rebuild）。

保护：涨停按「板别 + pre_close round(2) + 涨停价四舍五入」判定（不看 ST 名字）；
up_ratio / amount / limit_up 从日线重算；build 落盘、load 读回。
"""

from __future__ import annotations

import json

import pytest

from kagent.live import actuals_rebuild as ar


def _write(tmp_path, code: str, rows: list[dict]) -> None:
    p = tmp_path / f"{code}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


@pytest.fixture()
def kline_dir(tmp_path):
    kd = tmp_path / "kline"
    kd.mkdir()
    # 000001：10.0 → 11.0 主板 10% 涨停 ✓
    _write(kd, "000001", [
        {"d": "2026-12-01", "c": 10.0, "amount": 1e8},
        {"d": "2026-12-02", "c": 11.0, "amount": 2e8},
    ])
    # 300001：10.0 → 12.0 创业板 20% 涨停 ✓
    _write(kd, "300001", [
        {"d": "2026-12-01", "c": 10.0, "amount": 1e8},
        {"d": "2026-12-02", "c": 12.0, "amount": 2e8},
    ])
    # 600001：10.0 → 12.0 主板 +20% 不是涨停（只算上涨）
    _write(kd, "600001", [
        {"d": "2026-12-01", "c": 10.0, "amount": 1e8},
        {"d": "2026-12-02", "c": 12.0, "amount": 2e8},
    ])
    # 600002：10.0 → 9.0 主板 -10% 跌停
    _write(kd, "600002", [
        {"d": "2026-12-01", "c": 10.0, "amount": 1e8},
        {"d": "2026-12-02", "c": 9.0, "amount": 2e8},
    ])
    return kd


def test_limit_price_rounding_and_boards():
    from decimal import Decimal

    assert ar.limit_ratio("000001") == Decimal("0.10")
    assert ar.limit_ratio("300001") == Decimal("0.20")
    assert ar.limit_ratio("688001") == Decimal("0.20")
    assert ar.limit_ratio("920001") == Decimal("0.30")
    assert ar.limit_price(1.01, Decimal("0.10")) == 1.11     # 1.111 → 1.11
    assert ar.limit_price(10.0, Decimal("0.20")) == 12.0
    # float32 噪声：19.549999 → 先 round 到 19.55 → 21.51（不是 21.50）
    assert ar.limit_price(19.549999237060547, Decimal("0.10")) == 21.51


def test_rebuild_counts_and_ratios(kline_dir):
    out = ar.rebuild(["2026-12-02"], kline_dir=kline_dir)
    a = out["2026-12-02"]
    assert a["n"] == 4
    assert a["up"] == 3 and a["down"] == 1
    assert a["up_ratio"] == pytest.approx(0.75)
    assert a["limit_up"] == 2          # 000001 + 300001
    assert a["limit_down"] == 1        # 600002
    assert a["amount_yi"] == pytest.approx(8.0)
    assert a["structure"] == ""        # 日线不能还原结构 → 留空


def test_build_persists_and_loads(tmp_path, kline_dir, monkeypatch):
    p = tmp_path / "rebuilt.json"
    monkeypatch.setenv("KAGENT_REBUILT_ACTUALS_PATH", str(p))
    out = ar.build(["2026-12-02", "2026-12-09"], kline_dir=kline_dir)
    assert "2026-12-02" in out and "2026-12-09" not in out   # 无数据的日子不产出
    assert p.exists()
    got = ar.load()
    assert got["2026-12-02"]["limit_up"] == 2
    assert got["2026-12-02"]["source"] == "history_kline_rebuilt"
