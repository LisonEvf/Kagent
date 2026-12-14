"""测试隔离：``data/memory`` 的三处写盘必须被重定向（门禁实测回归）。

## 病灶

``scripts/test_gate.py`` 在第 3 步比对 ``data/`` 的 MD5，实测跑一遍全量回归后
有 **3 个生产记忆文件被改写**：

    data/memory/analysis_trace.jsonl   61MB 分析轨迹
    data/memory/hermes_index.json      会话索引
    data/memory/human_decisions.jsonl  人工决策留痕

在 HEAD 上原样复跑同样会脏（而且还会多脏 ``signal_ledger`` / ``pool`` /
``watchlist``），所以不是本轮改动引入的——但「跑测试 = 往生产记忆里追加测试数据」
是必须修掉的那类问题：用户看到的判断历史里会混进 ``J-T-1`` 这种夹具卡。

这里钉的是 **conftest 的隔离覆盖面**：断言这三条路径在测试进程内都已指向临时目录。
"""
from __future__ import annotations


def test_trace_memory_path_is_isolated():
    from kagent.live import trace_memory

    p = trace_memory._path()
    assert "analysis_trace.jsonl" in str(p)
    assert "data" not in p.parts[:p.parts.index("memory") + 1], (
        f"analysis_trace 仍指向生产目录：{p}")


def test_decisions_store_path_is_isolated():
    from kagent.live import decisions_store

    p = decisions_store._path()
    assert "human_decisions.jsonl" in str(p)
    assert "data" not in p.parts[:p.parts.index("memory") + 1], (
        f"human_decisions 仍指向生产目录：{p}")


def test_session_archive_index_is_isolated():
    from kagent.live import session_archive

    assert session_archive.INDEX_PATH.name == "hermes_index.json"
    assert "data" not in session_archive.INDEX_PATH.parts, (
        f"hermes_index 仍指向生产目录：{session_archive.INDEX_PATH}")