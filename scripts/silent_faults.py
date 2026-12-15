"""把「有意的静默」接到 faults（P4）。

## 问题

项目里有 82 处 ``except Exception: pass`` / ``continue``。
它们**全部**写了注释说明为什么可以静默，例如：

    except Exception:  # noqa: BLE001 - 联动是增强项，失败不影响判断
        pass

设计意图是对的（增强项失败不该拖垮主流程）。但**「说好了静默」被实现成了「真的不留痕」**：

- 首屏的题材联动挂了，用户看到的是"没有联动"，不是"联动失败了"；
- 这类失败会持续发生而无人知晓 —— 复盘里「静默失效（跑了但没产出）」
  被列为头号失败模式，就是这个形状。

## 做法

保留 ``pass`` / ``continue``（**不改变控制流**），只在前面加一行
``faults.record(scope, exc, kind="degraded")``：

    except Exception as exc:  # noqa: BLE001 - 联动是增强项，失败不影响判断
        faults.record("live.api.bootstrap", exc, kind="degraded")
        pass

这样：
- 行为不变（仍然吞掉异常、仍然继续）；
- 但 ``/health`` 里的 ``faults`` 计数会涨，``pulse`` 能看到；
- 复盘时能回答「今天有什么静默失败过」。

## 为什么用脚本而不是手改

82 处分散在几十个文件里。手改容易漏、也容易改错控制流。
脚本做的是**纯文本插入**：只在 ``except Exception`` 行尾把 ``:`` 改成
``as exc:``，并在下一行（``pass``/``continue``）前插入一行。

``--check`` 模式只统计，不改文件。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_EXC_RE = re.compile(r"^(\s*)except Exception(\s*)(:)(\s*)(#.*)?$")
_BODY = {"pass", "continue"}


def _scope_for(path: Path, idx: int) -> str:
    """生成 faults 的 scope 名：模块路径 + 行号，足够定位。"""
    rel = path.relative_to(ROOT).with_suffix("")
    parts = [p for p in rel.parts if p not in ("kagent", "scripts")]
    return "silent." + ".".join(parts) + f":{idx}"


def scan() -> list[dict]:
    """列出所有「有意的静默」点。"""
    out: list[dict] = []
    for p in sorted((ROOT / "kagent").rglob("*.py")):
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, ln in enumerate(lines):
            m = _EXC_RE.match(ln)
            if not m:
                continue
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if nxt not in _BODY:
                continue
            out.append({
                "file": str(p.relative_to(ROOT)).replace("\\", "/"),
                "line": i + 1,
                "kind": nxt,
                "note": (m.group(5) or "").strip(),
                "has_exc": "as exc" in ln or "as _exc" in ln,
            })
    return out


def fix(dry: bool = False) -> dict:
    """把静默点接到 faults。返回 ``{fixed, skipped, details}``。"""
    fixed = 0
    skipped = 0
    details: list[str] = []
    for p in sorted((ROOT / "kagent").rglob("*.py")):
        raw = p.read_text(encoding="utf-8")
        lines = raw.splitlines()
        changed = False
        i = 0
        while i < len(lines):
            ln = lines[i]
            m = _EXC_RE.match(ln)
            if not m:
                i += 1
                continue
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if nxt not in _BODY:
                i += 1
                continue
            indent, sp, _colon, sp2, note = m.groups()
            body_indent = lines[i + 1][: len(lines[i + 1]) - len(lines[i + 1].lstrip())]
            # 已经有 faults.record 的不动
            if i + 2 < len(lines) and "faults.record" in lines[i + 2]:
                skipped += 1
                i += 1
                continue
            scope = _scope_for(p, i + 1)
            head = f"{indent}except Exception as exc:{sp2 or '  '}" + (f"  {note}" if note else "")
            # 行内 import：实测 26 个文件**完全没有** import faults，
            # 另有 5 个只在别的函数里局部 import。直接引用会 NameError，
            # 而不能指望每个文件都在顶层 import（很多模块刻意不在顶层拉重依赖）。
            # 行内 import 只在这个 except 分支执行，代价可忽略。
            imp_line = f"{body_indent}from kagent.runtime import faults as _faults"
            rec_line = f"{body_indent}_faults.record({scope!r}, exc, kind=\"degraded\")"
            lines[i] = head
            lines.insert(i + 1, imp_line)
            lines.insert(i + 2, rec_line)
            fixed += 1
            changed = True
            details.append(f"{scope} ({p.name}:{i + 1})")
            i += 3
        if changed and not dry:
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"fixed": fixed, "skipped": skipped, "details": details}


def _main() -> None:
    ap = argparse.ArgumentParser(description="把有意的静默接到 faults")
    ap.add_argument("--check", action="store_true", help="只统计，不改文件")
    args = ap.parse_args()

    sites = scan()
    print("=" * 72)
    print("有意的静默 -> faults")
    print("=" * 72)
    print(f"  静默点 {len(sites)} 处")
    by_note = sum(1 for s in sites if s["note"])
    print(f"  其中写了原因注释的 {by_note} 处（{by_note / max(1, len(sites)):.0%}）")

    if args.check:
        # 检查是否还有未接 faults 的
        pending = [s for s in sites if not s["has_exc"]]
        print(f"  未接 faults 的 {len(pending)} 处")
        return

    res = fix()
    print(f"\n  已接 {res['fixed']} 处，跳过 {res['skipped']} 处（已有 record）")
    if res["fixed"]:
        print("  注意：这些文件需要补 `from kagent.runtime import faults` 或函数内导入。")

    # 补 import
    missing_import = 0
    for p in sorted((ROOT / "kagent").rglob("*.py")):
        text = p.read_text(encoding="utf-8")
        if "faults.record(" in text and "import faults" not in text:
            missing_import += 1
            print(f"  ⚠️ 缺 import: {p.relative_to(ROOT)}")
    if not missing_import:
        print("  ✅ 所有文件都能解析 faults")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    _main()
