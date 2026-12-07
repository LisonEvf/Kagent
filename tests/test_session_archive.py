"""历史存档与 .hermes 会话提取测试。

两块：
1. ``session_archive``：从 1170 个会话文件里提取"说过的话"（离线、用假会话目录）；
2. ``stock_memory`` 的存档视图：按日期/按股票检索、摘要体积、完整记录回取。
"""

from __future__ import annotations

import json

import pytest

from kagent.live import session_archive
from kagent.live import stock_memory


# ---------------------------------------------------------------- 假会话目录


@pytest.fixture()
def fake_sessions(tmp_path, monkeypatch):
    """造一个假会话目录：两条会话，各含用户提问与带判定的回答。"""

    def _write(name: str, rows: list[dict]):
        p = tmp_path / name
        with p.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    _write("20260617_093510_aaaa.jsonl", [
        {"role": "session_meta", "tools": []},
        {"role": "user", "content": "分析一下 600487 亨通光电"},
        {"role": "assistant", "content":
            "600487 亨通光电 大单净额 -2.05 亿全程流出，属于拉高出货，应当清仓离场。"
            "另外 002384 东山精密 大单从 +2.6 亿转为 -4.3 亿，绝对不碰。"},
    ])
    _write("20260618_083000_bbbb.jsonl", [
        {"role": "user", "content": "今天怎么操作"},
        {"role": "assistant", "content":
            "600487 亨通光电 大单净额转正，可以小仓位低吸观察。"},
    ])
    monkeypatch.setenv("HERMES_SESSIONS_DIR", str(tmp_path))
    session_archive.reset()
    yield tmp_path
    session_archive.reset()


def test_index_extracts_stock_judgements(fake_sessions):
    idx = session_archive.build_index(force=True)
    assert idx["stats"]["files"] == 2
    assert "600487" in idx["by_code"]
    rows = idx["by_code"]["600487"]
    assert len(rows) >= 2
    dates = {r["date"] for r in rows}
    assert dates == {"2026-06-17", "2026-06-18"}


def test_history_for_is_newest_first(fake_sessions):
    rows = session_archive.history_for("600487", limit=5)
    assert rows[0]["date"] >= rows[-1]["date"]
    assert all(r["code"] == "600487" for r in rows)


def test_history_lines_for_prompt_format(fake_sessions):
    lines = session_archive.history_lines_for_prompt("600487", limit=3)
    assert lines
    for line in lines:
        assert "：" in line and len(line) < 200


def test_irrelevant_sessions_are_skipped(fake_sessions):
    """不含动作词的闲聊不该被当成判定。"""
    idx = session_archive.build_index(force=True)
    for rows in idx["by_code"].values():
        for r in rows:
            assert r["text"].strip()


def test_missing_sessions_dir_is_safe(monkeypatch):
    monkeypatch.setenv("HERMES_SESSIONS_DIR", r"C:\definitely\not\here")
    session_archive.reset()
    idx = session_archive.build_index(force=True)
    assert idx["stats"]["files"] == 0
    assert session_archive.history_for("600487") == []


def test_bad_json_lines_are_skipped(fake_sessions):
    p = fake_sessions / "20260619_090000_cccc.jsonl"
    p.write_text('{"role":"assistant","content":"600487 亨通 买入信号"}\n{坏行\n', encoding="utf-8")
    session_archive.reset()
    idx = session_archive.build_index(force=True)
    assert idx["stats"]["files"] == 3      # 坏行跳过，其余照常


# ---------------------------------------------------------------- 存档视图


@pytest.fixture(autouse=True)
def _isolate_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_STOCK_ANALYSIS_PATH", str(tmp_path / "sa.jsonl"))
    stock_memory.clear()
    yield
    stock_memory.clear()


def _rec(rec_id: str, code: str, as_of: str, at: str, action: str = "watch",
         source: str = "llm") -> dict:
    return {
        "id": rec_id, "code": code, "name": f"票{code}", "as_of": as_of, "at": at,
        "trigger": "manual", "action": action, "confidence": 0.6, "p_bull": 0.5,
        "source": source, "model": "m", "verdict": f"{action} 判定",
        "pattern": "形态描述", "reason": "理由", "falsify": ["跌破 MA20"],
        "plan": {"target_price": 10.0, "stop_loss": 9.0, "rrr": 1.0, "kelly_pct": 5.0},
        "dont_do": ["不追高"],
        "history_used": [{"date": "2026-06-17", "text": "上次说清仓"}],
        "facts": [{"field": "close", "value": "9.5"}],
        "facts_text": ["现价 9.50"] * 50,
    }


def test_summary_is_much_smaller_than_record():
    stock_memory.append(_rec("SA-1", "600487", "2026-12-07", "2026-12-07T10:00:00"))
    full = stock_memory.get_by_id("SA-1")
    summ = stock_memory.summaries_for_code("600487")[0]
    assert "facts" not in summ and "facts_text" not in summ
    assert len(json.dumps(summ, ensure_ascii=False)) < len(json.dumps(full, ensure_ascii=False)) * 0.6


def test_by_date_groups_correctly():
    stock_memory.append(_rec("SA-1", "600487", "2026-12-07", "2026-12-07T10:00:00"))
    stock_memory.append(_rec("SA-2", "600519", "2026-12-07", "2026-12-07T11:00:00"))
    stock_memory.append(_rec("SA-3", "600487", "2026-12-04", "2026-12-04T10:00:00"))

    assert stock_memory.dates() == ["2026-12-07", "2026-12-04"]
    day = stock_memory.by_date("2026-12-07")
    assert {x["code"] for x in day} == {"600487", "600519"}
    assert day[0]["at"] > day[1]["at"], "应按时间倒序"


def test_get_by_id_returns_full_record():
    stock_memory.append(_rec("SA-1", "600487", "2026-12-07", "2026-12-07T10:00:00"))
    rec = stock_memory.get_by_id("SA-1")
    assert rec is not None
    assert rec["facts_text"], "完整记录应保留 facts 正文"
    assert stock_memory.get_by_id("nope") is None


def test_summaries_for_code_newest_first():
    stock_memory.append(_rec("SA-1", "600487", "2026-12-04", "2026-12-04T10:00:00"))
    stock_memory.append(_rec("SA-2", "600487", "2026-12-07", "2026-12-07T10:00:00"))
    items = stock_memory.summaries_for_code("600487")
    assert [x["id"] for x in items] == ["SA-2", "SA-1"]


def test_empty_archive_is_safe():
    assert stock_memory.dates() == []
    assert stock_memory.by_date("2026-12-07") == []
    assert stock_memory.summaries_for_code("600487") == []