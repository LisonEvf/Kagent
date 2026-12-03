"""pytest 公共 fixtures（plan §10 测试策略）。

全部测试离线跑，不依赖实时 opentdx 服务器：数据层走 fixture 回放，
LLM 走离线 fallback provider。
"""

from __future__ import annotations

import os

import pytest

# 强制 LLM 走离线 fallback，避免测试连接真实网关（未设置时默认空 → 离线）。
os.environ.setdefault("LLM_GATEWAY_URL", "")
# 测试模式：禁止 API 层「写仓库 data/」的副作用（每日快照落盘、历史补建）。
os.environ.setdefault("KAGENT_API_TEST_MODE", "1")

FIXTURE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "fixtures",
)


@pytest.fixture
def fixture_dir() -> str:
    """离线 fixture 根目录（stocks/ + sectors/）。"""
    return FIXTURE_DIR


@pytest.fixture
def adapter(fixture_dir):
    from kagent.data.adapter import DataAdapter

    return DataAdapter(fixture_dir=fixture_dir)


@pytest.fixture
def empty_cache():
    return {}


@pytest.fixture(autouse=True)
def _reset_shared_dedup():
    """D5：每次测试前后重置共享去重单例（跨调用去重状态不跨测试泄漏）。"""
    from kagent.agents.event_dedup import reset_dedup

    reset_dedup()
    yield
    reset_dedup()
