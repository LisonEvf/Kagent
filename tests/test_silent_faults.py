"""有意的静默必须留痕（P4）。

## 这个改造解决什么

项目里有 82 处 ``except Exception: pass`` / ``continue``，**全部**写了原因注释
（「联动是增强项，失败不影响判断」之类）。设计意图是对的。

但「说好了静默」被实现成了「真的不留任何痕迹」：

- 首屏的题材联动挂了 → 用户看到的是"没有联动"，不是"联动失败了"；
- 这种失败会持续发生而无人知晓。

复盘把「静默失效（跑了但没产出）」列为**头号失败模式**，就是这个形状。

## 现在

每个静默点前加一行 ``_faults.record(scope, exc, kind="degraded")``：

- **控制流不变**（仍吞异常、仍继续）—— 这是关键，改造不能改变行为；
- 但 ``faults`` 计数会涨，``/health`` 与 ``pulse`` 能看到。

本测试守两件事：
1. 改造**没有减少**静默点数量之外的东西（行为不变）；
2. 不留痕的静默点**不再新增**（防回退）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _sf():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import silent_faults
    finally:
        sys.path.pop(0)
    return silent_faults


def _wired_sites() -> list[str]:
    """列出所有**已接 faults** 的静默点位置。"""
    import re

    out: list[str] = []
    for p in (ROOT / "kagent").rglob("*.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"_faults\.record\('(silent\.[^']+)'", text):
            out.append(m.group(1))
    return out


def test_wired_sites_exist():
    """改造后应有成批的静默点接上了 faults（原状是 0 处）。"""
    sites = _wired_sites()
    assert len(sites) >= 50, (
        f"只有 {len(sites)} 处接了 faults —— 改造丢失，静默失效会重新不可见")


def test_no_unwired_silent_sites_left():
    """**核心**：不应再有「既静默又不留痕」的点。

    ``scan()`` 找的正是这类：``except Exception:`` 直接跟 ``pass``/``continue``
    且没有 faults 记录。改造后应为 0。
    """
    leftover = _sf().scan()
    assert leftover == [], (
        "还有静默点没有接 faults：\n"
        + "\n".join(f"{s['file']}:{s['line']}" for s in leftover[:10]))


def test_every_silent_site_has_a_reason_note():
    """每处**静默**都必须写了原因 —— 「为什么可以吞异常」要有据可查。

    注意：``except Exception as exc: raise HTTPException(...)`` 这种**重新抛出**
    不是静默，不需要原因注释（它的行为是显式的）。
    只检查「吞掉并继续」的那些。
    """
    import re

    missing: list[str] = []
    for p in (ROOT / "kagent").rglob("*.py"):
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, line in enumerate(lines):
            if not re.match(r"\s*except Exception as exc:", line):
                continue
            if "#" in line:
                continue
            # 看这个分支是「吞掉」还是「重新抛出」
            body = "\n".join(lines[i + 1:i + 5])
            if re.search(r"^\s*raise\b", body, re.M):
                continue          # 重新抛出，不属于静默
            missing.append(f"{p.name}:{i + 1}")
    assert missing == [], (
        "以下静默点没有写原因：\n" + "\n".join(missing[:10]))

def test_control_flow_is_preserved():
    """**关键**：改造不得改变控制流。

    ``except`` 分支里原本就有 ``return []`` 这类**降级返回值**（是设计的一部分，
    不是本次改造引入的），所以不能简单断言「record 之后不能有 return」。

    真正要守的是：改造**没有把吞异常变成抛异常**。
    静默点的语义是「出了错也继续」，如果哪里被改成了 ``raise``，
    原本的降级行为就没了 —— 那才是行为改变。
    """
    import re

    raised: list[str] = []
    for p in (ROOT / "kagent").rglob("*.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        # 找到「except Exception as exc: ... _faults.record(...)」之后紧跟的语句
        for m in re.finditer(
                r"except Exception as exc:[^\n]*\n"
                r"(?:\s*\n)*"
                r"\s*from kagent\.runtime import faults as _faults\n"
                r"\s*_faults\.record\([^\n]*\)\n"
                r"(\s*)(\S[^\n]*)", text):
            nxt = m.group(2).strip()
            if nxt.startswith("raise"):
                raised.append(f"{p.name}: {nxt[:60]}")
    assert raised == [], (
        "改造把吞异常变成了抛出，控制流被改变了：\n" + "\n".join(raised[:10]))


def test_original_degraded_returns_are_kept():
    """降级返回值（``return []`` 等）是原有设计，改造不能删掉它们。

    这类「出错就返回空结果」的行必须仍在 —— 删掉会让调用方拿到 None 而不是空列表。
    """
    import re

    n_returns = 0
    for p in (ROOT / "kagent").rglob("*.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        n_returns += len(re.findall(
            r"_faults\.record\([^\n]*\)\n\s*return\b", text))
    assert n_returns >= 5, (
        f"只找到 {n_returns} 处 record 后跟 return —— 降级返回值可能被误删")

def test_faults_import_is_local_not_top_level():
    """插入的 faults import 必须是**行内**的。

    实测 26 个文件原本完全没有 import faults。如果在顶层加 import，
    会让这些模块在导入时就拉起 runtime 依赖 —— 有意延迟导入的模块会受影响。
    """
    import re

    offenders: list[str] = []
    for p in (ROOT / "kagent").rglob("*.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        # 只关心新插入的 `as _faults` 这种别名
        for line in text.splitlines():
            if "import faults as _faults" in line and not line.startswith((" ", "\t")):
                offenders.append(f"{p.name}: {line.strip()}")
    assert offenders == [], (
        "faults import 出现在顶层（应行内导入）：\n" + "\n".join(offenders[:5]))


def test_events_actually_get_recorded():
    """端到端：一个静默失败真的会出现在 faults 里。"""
    from kagent.runtime import faults

    faults.reset()
    try:
        # 模拟「增强项失败」：走真实的 record 路径
        faults.record("silent.test:1", RuntimeError("模拟联动失败"), kind="degraded")
        snap = faults.snapshot()
        assert snap, "记录之后 snapshot 不应为空"
        assert "silent.test:1" in str(snap)
    finally:
        faults.reset()
