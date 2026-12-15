"""把不可信的结案标为 invalid（不改写旧账；D15-25，Stage 0）。

标记对象（可复查）：
1. **测试夹具**：card_id 形如 ``J-0..J-5``（或 title 是 ``t0..t5``）；
   —— 从测试/种子数据漏进生产 verdict_log 的 6 条。
2. **坏数据 claim**：claim 里出现 ``成交 0 亿`` / ``0.00 倍`` / ``+0.00%`` /
   ``上涨 84%`` 之类明显来自坏快照（amount=0）的数字。

用法：``python -m scripts.feedback_cleanup [--dry-run]``
"""

from __future__ import annotations

import argparse
import re
import sys

from kagent.live import verdict_ledger as vl

_TEST_ID = re.compile(r"^J-\d{1,3}$")
_TEST_TITLE = re.compile(r"^t\d+$")
_BAD_CLAIM = re.compile(
    r"(成交(?:额)?\s*0\s*亿|0\.00\s*倍|0\.01\s*倍|[+\-]?0\.00\s*%|[+\-]?0\.00\s*pct|上涨\s*84\s*%)"
)


def classify(seals: list[dict]) -> list[tuple[dict, str]]:
    out: list[tuple[dict, str]] = []
    for r in seals:
        cid = str(r.get("card_id") or "")
        title = str(r.get("title") or "")
        claim = str(r.get("claim") or "")
        if _TEST_ID.match(cid) or _TEST_TITLE.match(title):
            out.append((r, "test_fixture"))
        elif _BAD_CLAIM.search(claim):
            out.append((r, "bad_data_claim"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    rows = vl.records(limit=5000)
    seals = [r for r in rows if r.get("kind") == "seal"]
    todo = classify(seals)
    print(f"seals {len(seals)}；待标 invalid {len(todo)} "
          f"(test {sum(1 for _, w in todo if w == 'test_fixture')} / "
          f"bad {sum(1 for _, w in todo if w == 'bad_data_claim')})")
    for r, why in todo:
        print(f"  - {r.get('as_of')} {r.get('card_id')} | {why} | {str(r.get('title'))[:34]}")
    if args.dry_run:
        print("dry-run：未写入")
        return 0

    for r, why in todo:
        vl.mark_invalid(str(r.get("card_id")), why, by="auto")
    inv = vl.invalid_ids()
    print(f"已标 invalid {len(inv)} 条；stats 现在：{vl.stats()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
