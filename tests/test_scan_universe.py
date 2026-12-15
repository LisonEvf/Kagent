"""D15-20：scanner 的标的清单必须认得 market_snapshot 的真实形状。

2026-12-15 全天 ``ivchannel.scan`` 的每个区间都是 ``no_data``，meta 写
「标的清单为空」：``_universe()`` 只找 ``stocks``/``items``，而
``market_snapshot()`` 的真实全量行键是 ``_rows``（5578 条）。
"""

from __future__ import annotations

import json
from pathlib import Path

from kagent.ivchannel import scan as scan_mod
from kagent.live import api as api_mod

ROOT = Path(__file__).resolve().parents[1]


class _Svc:
    def __init__(self, snap):
        self.snap = snap

    def market_snapshot(self):
        return self.snap


def test_universe_reads_rows_from_market_snapshot(monkeypatch):
    snap = {"_rows": [{"code": "000001"}, {"code": "600519"}]}
    monkeypatch.setattr(api_mod, "get_service", lambda: _Svc(snap))
    sc = scan_mod.IvScanner.__new__(scan_mod.IvScanner)
    assert sc._universe() == ["000001", "600519"]


def test_universe_keeps_stocks_alias_priority(monkeypatch):
    snap = {"stocks": [{"code": "111111"}], "_rows": [{"code": "222222"}]}
    monkeypatch.setattr(api_mod, "get_service", lambda: _Svc(snap))
    sc = scan_mod.IvScanner.__new__(scan_mod.IvScanner)
    assert sc._universe() == ["111111"]


def test_real_evidence_snapshot_has_rows_key():
    """真实的快照缓存里要有 _rows —— 键名再变就该红。"""
    p = ROOT / "data" / "cache" / "live" / "market_snapshot.json"
    if not p.exists():
        return
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # 后端在跑 → 快照文件可能正在被写（半截 JSON）。这不是产品失败，跳过。
        return
    snap = doc.get("value") or doc
    rows = snap.get("_rows") or []
    assert len(rows) > 100, "market_snapshot 的 _rows 不是全量行"
    assert rows[0].get("code")
