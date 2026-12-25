"""日K 向前翻页：从本地 history/kline 读更早历史（不依赖实时源）。"""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from kagent.live.api import stock_kline_page


def _write_kline(root, code: str, rows: list[dict]) -> None:
    d = root / "history" / "kline"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{code}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
        encoding="utf-8",
    )


def _row(day: str, close: float) -> dict:
    return {"d": day, "o": close - 0.1, "h": close + 0.2,
            "l": close - 0.2, "c": close, "v": 1000.0}


def test_stock_kline_page_reads_older_bars_ascending(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_DATA_ROOT", str(tmp_path))
    _write_kline(tmp_path, "300058", [
        _row("2026-01-01", 10), _row("2026-01-02", 11),
        _row("2026-01-03", 12), _row("2026-01-04", 13),
        _row("2026-01-05", 14),
    ])
    r = stock_kline_page("SZ300058", before="2026-01-05", limit=2)
    assert [b["d"] for b in r["bars"]] == ["2026-01-03", "2026-01-04"]
    assert r["has_more"] is True
    assert r["next_before"] == "2026-01-03"
    assert r["earliest"] == "2026-01-01"

    tail = stock_kline_page("300058", before="2026-01-03", limit=2)
    assert [b["d"] for b in tail["bars"]] == ["2026-01-01", "2026-01-02"]
    assert tail["has_more"] is False
    assert tail["next_before"] == "2026-01-01"


def test_stock_kline_page_validates_code_and_before(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_DATA_ROOT", str(tmp_path))
    with pytest.raises(HTTPException) as exc:
        stock_kline_page("not-a-code", before=None, limit=20)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        stock_kline_page("300058", before="2026/01/01", limit=20)
    assert exc.value.status_code == 400


def test_stock_kline_page_missing_file_is_empty_not_error(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_DATA_ROOT", str(tmp_path))
    r = stock_kline_page("300058", before=None, limit=20)
    assert r["bars"] == [] and r["has_more"] is False
    assert r["earliest"] is None
