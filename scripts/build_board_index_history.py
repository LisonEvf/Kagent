"""拉取官方概念指数日 K，供 W2 的 persistence 与 live 同源。

输出：``data/history/board_kline.json``（被 .gitignore 的本地数据，不进仓库）。
它只存官方概念指数（``BOARD_TYPE.GN``）的日期+收盘，日涨幅在
``history_dataset.official_board_series`` 里按与 live 相同的方式重算；
没有这个文件时 ``board_series`` 仍回退旧等权成员代理（不能用于 parity）。

用法::

    python -X utf8 -m scripts.build_board_index_history
    python -X utf8 -m scripts.build_board_index_history --days 400
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_OUT = ROOT / "data" / "history" / "board_kline.json"


def _retry(fn, *, tries: int = 4):
    last = None
    for i in range(tries):
        try:
            last = fn()
        except Exception:  # noqa: BLE001 - try again below
            last = None
        if last:
            return last
        time.sleep(0.2 * (i + 1))
    return last


def build(days: int = 400) -> dict:
    from kagent.data.enums import BOARD_TYPE, MARKET, PERIOD

    from kagent.live.service import LiveMarketService

    svc = LiveMarketService()
    client = svc.client()
    boards = _retry(lambda: client.stock_board_list(BOARD_TYPE.GN)) or []
    out: dict[str, dict] = {}
    for b in boards:
        code = str(b.get("code") or "")
        if not code:
            continue
        kl = _retry(lambda code=code: client.stock_kline(
            MARKET.SH, code, PERIOD.DAILY, 0, int(days))) or []
        bars: list[list] = []
        for k in kl:
            day = str(k.get("datetime") or k.get("date") or "")[:10]
            try:
                close = float(k.get("close") or 0)
            except (TypeError, ValueError):
                continue
            if day and close > 0:
                # 保留 opentdx 原始 float：日收益要 round 到 2 位后与 live 一致；
                # 先 round 再求收益会引入边界并列误差（全历史对照曾漂 4 天）。
                bars.append([day, close])
        bars.sort(key=lambda x: x[0])
        if bars:
            out[code] = {"name": str(b.get("name") or ""), "bars": bars}
    return {
        "source": "opentdx BOARD_TYPE.GN stock_kline",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "days_requested": int(days),
        "board_n": len(out),
        "boards": out,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    doc = build(args.days)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out} boards={doc['board_n']} days_requested={doc['days_requested']}")
    return 0 if doc["board_n"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
