"""测试隔离是否**真的**生效（P1-4）。

## 为什么单独立一个文件

``tests/conftest.py`` 里做了一堆重定向，但「写了重定向」不等于「重定向生效」。
实测踩到过两次同一类坑：

1. ``pool_store.DIR`` 只隔离到 module 级 → 被 module 级 fixture 绕过；
2. ``service.CACHE_DIR`` 重定向后**对新建实例无效** ——
   因为 ``cache_dir: Path = CACHE_DIR`` 是 **dataclass 默认值，类定义时求值**。
   后果：跑一次全量就写 7 个生产缓存文件，而 ``test_gate.py`` 的保护目录里
   又恰好没有 ``data/cache``，**完全隐形**。

所以这里的用例直接断言"效果"，而不是断言"代码里有那段 patch"。
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_cache_dir_redirect_actually_takes_effect(tmp_path, monkeypatch):
    """改模块级 ``CACHE_DIR`` 之后，**新建实例**的 ``cache_dir`` 必须跟着变。

    这条用例就是上面那个 bug 的回归测试。它失败的信号非常明确：
    「隔离生效: False」→ 测试开始往生产目录写。
    """
    svc = importlib.import_module("kagent.live.service")
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path, raising=True)
    inst = svc.LiveMarketService()
    assert inst.cache_dir == tmp_path, (
        "CACHE_DIR 是模块级常量，但 dataclass 默认值在类定义时已固化 —— 重定向无效。"
        f"实际 cache_dir={inst.cache_dir}")


def test_explicit_cache_dir_still_wins(tmp_path):
    """显式传入的 ``cache_dir`` 必须优先于模块常量（别为了修隔离把入参弄坏）。"""
    svc = importlib.import_module("kagent.live.service")
    explicit = tmp_path / "explicit"
    inst = svc.LiveMarketService(cache_dir=explicit)
    assert inst.cache_dir == explicit


def test_production_cache_dir_is_not_used_under_tests():
    """测试进程里，默认实例**不得**指向仓库的 ``data/cache/live``。"""
    svc = importlib.import_module("kagent.live.service")
    prod = ROOT / "data" / "cache" / "live"
    inst = svc.LiveMarketService()
    assert Path(inst.cache_dir).resolve() != prod.resolve(), (
        "测试期间的默认实例仍指向生产缓存目录 —— conftest 隔离没生效")


def test_gate_protects_data_cache():
    """门禁的保护目录必须包含 ``data/cache``。

    否则「隔离失效 → 写生产缓存」这件事在门禁里看不见 ——
    这正是它潜伏了那么久的原因。
    """
    gate = importlib.import_module("scripts.test_gate")
    protected = {Path(p).resolve() for p in gate.PROTECTED_DIRS}
    assert (ROOT / "data" / "cache").resolve() in protected, (
        f"test_gate 的保护目录缺 data/cache：{sorted(str(p) for p in protected)}")
