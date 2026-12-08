"""分析存档搜索（v4）：找回「分析过但忘了是哪只」的标的。

## 这组测试在保护什么

用户反馈「分析过的标的，我无法再次找到查看」。已有的读口全是**按代码查**，
忘了代码就没入口。搜索必须覆盖「用户可能记得的任何一丁点信息」——
尤其是**股票名称**，因为人往往记得名字、记不住代码。
"""

from __future__ import annotations

import pytest

from kagent.live import stock_memory


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_STOCK_ANALYSIS_PATH", str(tmp_path / "sa.jsonl"))
    yield


def rec(code: str, name: str, as_of: str, action: str = "watch",
        verdict: str = "", at: str = "", source: str = "llm",
        falsify: list[str] | None = None, **extra) -> dict:
    return {
        "id": f"{code}-{as_of}-{at or '1'}",
        "code": code, "name": name, "as_of": as_of,
        "at": at or f"{as_of}T10:00:00",
        "action": action, "confidence": 0.6, "source": source,
        "verdict": verdict, "reason": extra.pop("reason", ""),
        "pattern": extra.pop("pattern", ""),
        "judgement": extra.pop("judgement", ""),
        "falsify": falsify or ["跌破 MA20", "主力净额转负"],
        **extra,
    }


@pytest.fixture()
def seeded():
    rows = [
        rec("300308", "中际旭创", "2026-12-01", "buy", "光模块龙头放量突破"),
        rec("300308", "中际旭创", "2026-12-05", "watch", "高位缩量，等回踩"),
        rec("600519", "贵州茅台", "2026-12-05", "avoid", "区间顶部，不追高"),
        rec("688820", "盛合晶微", "2026-12-08", "buy", "先进封装订单落地",
            falsify=["跌破 150"]),
        rec("002131", "利欧股份", "2026-12-07", "watch", "传媒方向，观察",
            source="rules"),
    ]
    for r in rows:
        stock_memory.append(r)
    return rows


# ---------------------------------------------------------------- 基本搜索


def test_search_by_name(seeded):
    """只记得名字、忘了代码 —— 这是最常见的找回场景。"""
    res = stock_memory.search(q="茅台")
    assert res["total"] == 1
    assert res["codes"][0]["code"] == "600519"
    assert res["codes"][0]["name"] == "贵州茅台"


def test_search_by_code(seeded):
    res = stock_memory.search(q="300308")
    assert res["total"] == 2
    # 按票聚合后只有一只
    assert len(res["codes"]) == 1
    assert res["codes"][0]["n_analyses"] == 2


def test_search_by_verdict_text(seeded):
    """按结论措辞找 —— "我上次是不是说过光模块？"""
    res = stock_memory.search(q="光模块")
    assert res["total"] == 1
    assert res["codes"][0]["name"] == "中际旭创"


def test_search_by_falsify_text(seeded):
    res = stock_memory.search(q="150")
    assert any(c["code"] == "688820" for c in res["codes"])


def test_search_aggregates_latest_per_stock(seeded):
    """按票聚合时保留**最近一次**动作，而不是第一次。"""
    res = stock_memory.search(q="中际旭创")
    c = res["codes"][0]
    assert c["n_analyses"] == 2
    assert c["last_as_of"] == "2026-12-05"
    assert c["last_action"] == "watch"      # 12-01 是 buy，最新是 watch


def test_search_empty_returns_all(seeded):
    res = stock_memory.search()
    assert res["total"] == 5
    assert len(res["codes"]) == 4            # 300308 出现两次 → 聚合掉


def test_search_no_match(seeded):
    res = stock_memory.search(q="不存在的关键字")
    assert res["total"] == 0 and res["items"] == [] and res["codes"] == []


def test_search_on_empty_store():
    assert stock_memory.search(q="x") == {"items": [], "codes": [], "total": 0}


# ---------------------------------------------------------------- 过滤


def test_filter_by_action(seeded):
    res = stock_memory.search(action="buy")
    assert {c["code"] for c in res["codes"]} == {"300308", "688820"}


def test_filter_by_source(seeded):
    res = stock_memory.search(source="rules")
    assert [c["code"] for c in res["codes"]] == ["002131"]


def test_filter_by_date_range(seeded):
    res = stock_memory.search(date_from="2026-12-05", date_to="2026-12-07")
    days = {x["as_of"] for x in res["items"]}
    assert days == {"2026-12-05", "2026-12-07"}


def test_only_with_action_excludes_watch(seeded):
    """回看"真正动过手"的票：排除 watch 与被规则兜底的默认 watch。"""
    res = stock_memory.search(only_with_action=True)
    assert {c["code"] for c in res["codes"]} == {"300308", "600519", "688820"}
    assert all(c["last_action"] != "watch" for c in res["codes"])


def test_filters_combine(seeded):
    res = stock_memory.search(q="中际", action="buy")
    assert res["total"] == 1
    assert res["codes"][0]["last_action"] == "buy"


def test_code_filter_is_exact(seeded):
    """code 精确匹配，不与 q 的模糊匹配混淆。"""
    res = stock_memory.search(code="300308")
    assert res["total"] == 2
    res2 = stock_memory.search(code="30030")
    assert res2["total"] == 0


# ---------------------------------------------------------------- 排序与体积


def test_items_sorted_newest_first(seeded):
    res = stock_memory.search()
    ats = [x["at"] for x in res["items"]]
    assert ats == sorted(ats, reverse=True)


def test_items_are_summaries_not_full_records(seeded):
    """列表必须回摘要（不含 facts 正文），否则几百条记录会把前端卡住。"""
    res = stock_memory.search()
    for item in res["items"]:
        assert "facts_text" not in item
        assert "facts" not in item


def test_limit_is_respected(seeded):
    res = stock_memory.search(limit=2)
    assert len(res["items"]) == 2
    # total 仍是匹配总数，便于前端显示"共 N 条"
    assert res["total"] == 5