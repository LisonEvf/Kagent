"""Windows 控制台 / 管道下的 UTF-8 输出兜底（D15-14）。

## 为什么需要

多个脚本会打印 ``✅ / ❌ / ⚠️``。本机默认控制台编码是 **GBK**，于是：

- ``python -m pytest`` 跑 ``test_plan_refs`` 时，子进程 ``python -m scripts.plan_refs``
  打印 ✅ 直接 ``UnicodeEncodeError`` → 全量 **1 failed**、门禁第 7 步「因果链有断点」；
- 同一个命令加 ``PYTHONIOENCODING=utf-8`` 才通过。

**同一份代码在默认环境与 UTF-8 环境下结论相反**，等于门禁不可复现。

这里统一在脚本入口把 stdout/stderr 重配为 UTF-8（不改变测试内的模块级状态，
只在 ``__main__`` 里调用）。
"""

from __future__ import annotations

import io
import sys


def force_utf8() -> None:
    """把当前进程的 stdout / stderr 重配为 utf-8（失败静默 —— 输出只是观测）。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
            continue
        except (AttributeError, ValueError):
            pass
        try:
            buf = getattr(stream, "buffer", None)
            if buf is not None:
                setattr(sys, name, io.TextIOWrapper(buf, encoding="utf-8",
                                                   errors="replace"))
        except (AttributeError, ValueError):
            pass


__all__ = ["force_utf8"]
