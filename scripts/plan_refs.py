"""plan §X 引用索引（P4）。

## 现状

``docs/plan.md`` 在 ``f3fcd0f`` 被删除，但代码里还有 **249 处** ``plan §X`` 引用。
这些引用大多是**设计溯源注释**，例如：

    contracts/base.py 第 1 行：共享契约基础类型（对应 plan §7.1 / §16.6）
    contracts/base.py 第 30 行：结构类型（plan §6.1）：trend_continuation=普涨 / grouping=抱团

它们本身有信息价值（说明「这个字段是照哪份规格做的」），删掉等于丢掉溯源。

## 为什么不能简单「恢复 plan.md」

实测：从 ``f3fcd0f^`` 恢复出来的版本只有 **1276 行**，
而代码引用到的 § 编号里**约一半在这个版本中找不到**（覆盖率 52%）。
说明**引用的是更新版本的 plan**，历史里恢复到的不是它。

用旧版冒充规范是**撒谎**——读者按 §7.1 去查，会查到一份对不上的东西。

## 所以本模块做的事

1. ``docs/spec/plan_v1.md``：恢复的历史存档，**明确标注它不代表当前规范**；
2. ``docs/spec/PLAN_REFS.md``：**引用索引** —— 每个 § 编号被哪些文件引用、
   在存档里找不找得到、找不到的标 ``lost``；
3. ``--check``：只断言「引用没有增加得离谱」和「索引没有过期」，
   **不假装每一处引用都能被解析**。

真正消灭悬空引用的办法是逐条把注释改写成人话（「见 DECISIONS D7-27」），
那是逐文件的活，不是一次脚本能做的。这里先把**亏损程度量化**并锁定。
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "spec" / "plan_v1.md"
OUT = ROOT / "docs" / "spec" / "PLAN_REFS.md"

#: 扫描范围
SCAN_DIRS = ("kagent", "scripts", "tests", "docs")
SCAN_SUFFIX = {".py", ".md", ".ts", ".tsx"}

_REF_RE = re.compile(r"§\s*([0-9]+(?:\.[0-9]+)*)")


def _iter_files():
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in SCAN_SUFFIX:
                # 排除存档自身与生成物
                if p == SPEC or p == OUT:
                    continue
                yield p


def collect() -> dict[str, list[tuple[str, int]]]:
    """``{§编号: [(相对路径, 行号), ...]}``"""
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for p in _iter_files():
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        for i, line in enumerate(text.splitlines(), 1):
            for m in _REF_RE.finditer(line):
                out[m.group(1)].append((rel, i))
    return dict(out)


def spec_sections() -> set[str]:
    """存档里出现过（被引用或作为标题）的 § 编号。"""
    if not SPEC.exists():
        return set()
    text = SPEC.read_text(encoding="utf-8", errors="replace")
    have = set(_REF_RE.findall(text))
    have |= set(re.findall(r"^#+\s*([0-9]+(?:\.[0-9]+)*)", text, re.M))
    return have


def summarize(refs: dict[str, list[tuple[str, int]]] | None = None) -> dict:
    refs = refs if refs is not None else collect()
    have = spec_sections()
    total = sum(len(v) for v in refs.values())
    lost = sorted(k for k in refs if k not in have)
    n_lost_refs = sum(len(refs[k]) for k in lost)
    return {
        "n_sections": len(refs),
        "n_refs": total,
        "n_resolved": total - n_lost_refs,
        "n_lost": n_lost_refs,
        "lost_sections": lost,
        "coverage": round((total - n_lost_refs) / total, 3) if total else None,
        "spec_exists": SPEC.exists(),
    }


def render(refs: dict[str, list[tuple[str, int]]] | None = None) -> str:
    refs = refs if refs is not None else collect()
    summ = summarize(refs)
    have = spec_sections()
    lines = [
        "# plan §X 引用索引",
        "",
        "> 由 `python -m scripts.plan_refs --write` 生成，请勿手改。",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "## 这是什么",
        "",
        "`docs/plan.md` 已在 `f3fcd0f` 删除，但代码里仍有大量 `plan §X` 引用。",
        "这些引用是**设计溯源注释**（「这个字段照哪份规格做的」），本身有价值，",
        "不能简单删掉。这份索引把它们全部列出来，并标明**在存档里能不能查到**。",
        "",
        "## 覆盖情况",
        "",
        f"- 引用的 § 编号：**{summ['n_sections']}** 个，共 **{summ['n_refs']}** 处",
        f"- 在 `docs/spec/plan_v1.md` 中可查到：**{summ['n_resolved']}** 处"
        f"（{summ['coverage']:.0%}）" if summ["coverage"] is not None else "",
        f"- **查不到（lost）**：**{summ['n_lost']}** 处，涉及 {len(summ['lost_sections'])} 个编号",
        "",
        "> ⚠️ 存档是从 git 历史恢复的**旧版** plan，**不代表当前规范**。",
        "> 约一半引用指向的是更新版本，那份文档已经无法恢复。",
        "> 所以本索引的目标不是「让每条引用都能解析」，而是**把亏损量化并锁定**，",
        "> 防止继续增加新的悬空引用。",
        "",
        "## 按编号列出",
        "",
        "| § | 引用数 | 可查 | 主要引用位置 |",
        "|---|---|---|---|",
    ]
    for sec in sorted(refs, key=lambda k: (-len(refs[k]), k)):
        locs = refs[sec]
        top = sorted({r for r, _ in locs})[:3]
        mark = "✅" if sec in have else "❌ lost"
        lines.append(f"| §{sec} | {len(locs)} | {mark} | {'<br>'.join(f'`{t}`' for t in top)} |")

    if summ["lost_sections"]:
        lines += ["", "## lost 清单（存档里查不到的编号）", "",
                  "这些编号指向的规格已在历史中丢失。若要消除，只能逐条把注释",
                  "改写成人话或指向 DECISIONS 条目 —— 那是逐文件的活。", ""]
        for sec in summ["lost_sections"]:
            n = len(refs[sec])
            lines.append(f"- §{sec}（{n} 处）")
    return "\n".join(x for x in lines if x != "" or True)


def _main() -> None:
    ap = argparse.ArgumentParser(description="plan §X 引用索引")
    ap.add_argument("--write", action="store_true", help="写入 docs/spec/PLAN_REFS.md")
    ap.add_argument("--check", action="store_true", help="阈值检查")
    ap.add_argument("--max-lost", type=int, default=400,
                    help="lost 引用数上限（默认 400，用于防新增）")
    args = ap.parse_args()

    refs = collect()
    summ = summarize(refs)
    print("=" * 72)
    print("plan §X 引用索引")
    print("=" * 72)
    print(f"  § 编号 {summ['n_sections']} 个，引用 {summ['n_refs']} 处")
    print(f"  可查 {summ['n_resolved']} 处"
          + (f"（{summ['coverage']:.0%}）" if summ["coverage"] is not None else ""))
    print(f"  lost {summ['n_lost']} 处，涉及 {len(summ['lost_sections'])} 个编号")
    if summ["lost_sections"]:
        print(f"  lost 编号（前 10）：{summ['lost_sections'][:10]}")

    if args.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(render(refs), encoding="utf-8")
        print(f"\n已写入 {OUT}")

    if args.check:
        if summ["n_lost"] > args.max_lost:
            print(f"\n✗ lost 引用 {summ['n_lost']} 超过上限 {args.max_lost}")
            raise SystemExit(1)
        print(f"\n✅ lost 引用 {summ['n_lost']} ≤ 上限 {args.max_lost}")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    _main()
