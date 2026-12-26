"""补齐数据集的股票名称（D11-24 补充步骤）。

## 为什么单独一步

`names.json` 是重建涨停池判定的**必需输入**：ST 股的涨停幅是 5%（不是 10%），
没有名字，`limit_rules.is_st()` 就永远返回 False，ST 股会被当成「没涨停」。

而抓 K 线要 3~4 分钟、拿名字只要 1 次全 A 快照（约 1.5 秒）——拆开之后，
补名字不必重抓日线。

用法::

    python -m scripts.backfill_dataset_names [--data data/history]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser(description="为历史数据集补齐股票名称")
    ap.add_argument("--data", default=str(ROOT / "data" / "history"))
    args = ap.parse_args()

    from kagent.data.enums import CATEGORY, MARKET
    from kagent.data.gateway import new_tdx_client

    base = Path(args.data)
    if not (base / "kline").exists():
        raise SystemExit(f"没有数据集：{base}\n先运行 scripts.build_history_dataset")

    client = new_tdx_client()
    try:
        client.stock_symbol_info(MARKET.SH, "000001")
    except Exception:  # noqa: BLE001
        pass

    members = client.stock_board_members(CATEGORY.A) or []
    names = {}
    for m in members:
        code = str(m.get("code") or "").strip().upper()
        for p in ("SH", "SZ", "BJ"):
            if code.startswith(p):
                code = code[2:]
        nm = str(m.get("name") or "").strip()
        if code and nm:
            names[code] = nm

    (base / "names.json").write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")

    # 更新 meta
    mp = base / "meta.json"
    meta = {}
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
    meta["names"] = len(names)
    meta["names_updated_at"] = datetime.now().isoformat(timespec="seconds")
    mp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"已写入 {len(names)} 个股票名称 → {base / 'names.json'}")


if __name__ == "__main__":
    main()
