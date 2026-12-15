"""策略库 CLI（P3-3）。

用法::

    python -m scripts.strategy_library            # 打印（负结果在前）
    python -m scripts.strategy_library --write    # 生成 docs/STRATEGY_LIBRARY.md
    python -m scripts.strategy_library --check    # 校验：不合法条目 → 退出码 1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "STRATEGY_LIBRARY.md"


def main() -> None:
    ap = argparse.ArgumentParser(description="策略假设库")
    ap.add_argument("--write", action="store_true", help="写入 docs/STRATEGY_LIBRARY.md")
    ap.add_argument("--check", action="store_true", help="只校验条目是否合规")
    args = ap.parse_args()

    from kagent.strategy import hypotheses as hy

    items = hy.load()
    summ = hy.summary(items)

    print("=" * 72)
    print("策略假设库")
    print("=" * 72)
    print(f"  {summ['headline']}")
    print()
    print(f"  {'ID':<7}{'结论':<8}{'状态':<8}{'样本':>7}  标题")
    for h in hy.ranked(items):
        d = h.to_dict()
        print(f"  {h.id:<7}{d['conclusion_label']:<8}{d['status_label']:<8}"
              f"{h.samples:>7}  {h.title}")

    if summ["problems"]:
        print("\n条目问题：")
        for p in summ["problems"]:
            print(f"  ✗ {p['id']}: {p['problem']}")

    if args.check:
        if summ["problems"]:
            print(f"\n{len(summ['problems'])} 个条目不合规")
            raise SystemExit(1)
        print("\n全部条目合规")
        return

    if args.write:
        md = hy.render_markdown(items)
        OUT.write_text(md, encoding="utf-8")
        print(f"\n已写入 {OUT}")
        return

    print("\n（用 --write 生成文档，--check 做校验）")


if __name__ == "__main__":
    main()
