"""因果链自检用的**故意失败**断言（P3-2）。

## 为什么要有一个故意红的测试文件

`scripts/causal_links.py` 的 ``verify()`` 声称能发现「断言跑挂了」。
但一个只会说 ok 的检查函数看起来和真的一样 —— 必须证明它**会红**。

`tests/test_causal_links.py::test_verify_detects_failing_assertion`
正是拿本文件里的 ``test_this_intentionally_fails`` 去喂 ``verify()``，
确认它返回 ``status="failing"``。

## ⚠️ 这个文件不会被默认回归跑到

它**不叫** ``test_*.py``，所以 ``pytest tests/`` 不会收集它。
只有 ``verify()`` 显式指定 ``tests/test_causal_links_selftest.py::...`` 时才会执行。

这是刻意的：故意失败的测试混进常规回归，会让「全绿」这个信号失效。
"""

from __future__ import annotations


def test_this_intentionally_fails():
    """永远失败 —— 仅供 verify() 的自检使用。"""
    assert False, "这是故意的失败，用于验证 causal_links.verify() 能识别红测试"
