"""默认（非 UTF-8）控制台下的输出不能崩（D15-14）。

## 背景

项目大量脚本打印 ``✅ / ❌``。本机 Windows 默认控制台编码是 GBK：

- ``python -m pytest`` 跑全量时，``test_plan_refs::test_lost_references_do_not_grow``
  里的子进程 ``python -m scripts.plan_refs`` 打 ✅ → ``UnicodeEncodeError``
  → **1 failed**；门禁第 7 步「因果链有断点」同样是因为脚本打 ✅ 崩了。
- 加 ``PYTHONIOENCODING=utf-8`` 才通过。

同一份代码两种环境结论相反 = 门禁不可复现。现在脚本在 ``__main__`` 入口
把 stdout 重配为 UTF-8，门禁也把该环境变量传给子进程。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env_without_utf8() -> dict:
    return {k: v for k, v in os.environ.items()
            if k.upper() != "PYTHONIOENCODING"}


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *argv], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300, env=_env_without_utf8())


def test_plan_refs_prints_emoji_on_gbk_console():
    """无 PYTHONIOENCODING 时也不得 UnicodeEncodeError。"""
    proc = _run(["-m", "scripts.plan_refs", "--check", "--max-lost", "400"])
    assert proc.returncode == 0, f"stderr:\n{(proc.stderr or '')[-800:]}"


def test_causal_links_prints_emoji_on_gbk_console():
    proc = _run(["-m", "scripts.causal_links"])
    assert proc.returncode == 0, f"stderr:\n{(proc.stderr or '')[-800:]}"


def test_gate_gives_subprocesses_utf8_env():
    """门禁自身设了 utf-8 还不够，子进程也要继承（源码约束）。"""
    text = (ROOT / "scripts" / "test_gate.py").read_text("utf-8")
    assert 'os.environ.setdefault("PYTHONIOENCODING", "utf-8")' in text
