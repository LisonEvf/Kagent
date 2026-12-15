"""D15-22：回补的标的清单 + 空清单不得「假完成」。

2026-12-15 实测：`data/intraday` 空、`dim_symbol.parquet` 不存在 →
`BackfillWorker._symbols()` 返回 [] → 20 个 hday 全被标 `done_hdays`
但 `done_symbols=0`、`total_symbols=0` → 覆盖仍 0/20。
现在第 3 个来源：`data/cache/live/market_snapshot.json` 的 `_rows`（5578 个 code）。
"""

from __future__ import annotations

import json

from kagent.ivchannel import backfill
from kagent.live import service as svc


def test_symbols_falls_back_to_snapshot_rows(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    rows = [{"code": f"{600000 + i:06d}"} for i in range(150)]
    (cache / "market_snapshot.json").write_text(
        json.dumps({"value": {"_rows": rows}}), encoding="utf-8")
    monkeypatch.setattr(svc, "CACHE_DIR", cache)
    monkeypatch.setattr(backfill, "intraday_dir", lambda: tmp_path / "intraday")

    w = backfill.BackfillWorker(qps=10_000)
    syms = w._symbols()
    assert len(syms) == 150
    assert "SH.600000" in syms, "快照 code 要转成数仓键（SZ./SH. 前缀）"


def test_run_with_empty_symbols_does_not_mark_days_done(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "intraday_dir", lambda: tmp_path / "intraday")
    w = backfill.BackfillWorker(qps=10_000)
    monkeypatch.setattr(w, "_symbols", lambda: [])

    w._run(["2026-12-14", "2026-12-11"])

    st = w.status()
    assert list(st.done_hdays) == [], "空标的清单不能把 hday 标成 done"
    assert "标的清单为空" in (st.last_error or "")
