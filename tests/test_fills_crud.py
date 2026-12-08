"""成交回单的单条增删改。

## 这组测试在保护什么

用户反馈「成交回单无法增删改」。原来只有「批量导入 CSV」和「清空」两个动作，
实际用起来立刻遇到三个问题：

- 录错一条就得**清空重来**；
- 漏一笔只能再粘一遍 CSV，而重复行被去重**静默吞掉**，用户不知道加没加上；
- 看得到但**删不掉单条**。

另外 ``normalize`` 的校验必须精确：回单是资金账，输错价格/数量的代价远大于报错。
"""

from __future__ import annotations

import pytest

from kagent.live import fills_store


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")
    yield


def row(**kw):
    base = {"date": "2026-12-09", "code": "300308", "side": "买入",
            "price": 100.5, "shares": 100, "time": "10:01:00"}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 规范化


def test_normalize_chinese_side():
    assert fills_store.normalize(row(side="买入"))["side"] == "buy"
    assert fills_store.normalize(row(side="卖出"))["side"] == "sell"
    assert fills_store.normalize(row(side="证券买入"))["side"] == "buy"


def test_normalize_english_side():
    assert fills_store.normalize(row(side="BUY"))["side"] == "buy"
    assert fills_store.normalize(row(side="sell"))["side"] == "sell"


def test_normalize_strips_market_prefix():
    assert fills_store.normalize(row(code="SZ300308"))["code"] == "300308"
    assert fills_store.normalize(row(code="sh600519"))["code"] == "600519"


def test_normalize_rounds_price():
    assert fills_store.normalize(row(price=100.123456))["price"] == 100.1235


@pytest.mark.parametrize("bad,msg", [
    ({"code": "30030"}, "代码格式"),
    ({"code": "abcdef"}, "代码格式"),
    ({"side": "追涨"}, "方向"),
    ({"price": 0}, "价格"),
    ({"shares": 0}, "数量"),
    ({"date": ""}, "日期"),
])
def test_normalize_rejects_bad_rows(bad, msg):
    """校验失败要**说清楚哪个字段错了**，不能静默丢弃。"""
    with pytest.raises(ValueError) as ei:
        fills_store.normalize(row(**bad))
    assert msg in str(ei.value)


# ---------------------------------------------------------------- 增


def test_add_one_persists():
    rec = fills_store.add_one(row())
    assert rec["duplicate"] is False
    assert len(fills_store.list_fills()) == 1


def test_add_one_duplicate_is_reported_not_silent():
    """重复回单要**明确告诉用户**，而不是静默吞掉。"""
    fills_store.add_one(row())
    rec = fills_store.add_one(row())
    assert rec["duplicate"] is True
    assert len(fills_store.list_fills()) == 1


def test_add_one_same_code_different_price_is_not_duplicate():
    fills_store.add_one(row(price=100.5))
    rec = fills_store.add_one(row(price=101.0))
    assert rec["duplicate"] is False
    assert len(fills_store.list_fills()) == 2


# ---------------------------------------------------------------- 改


def test_update_one():
    rec = fills_store.add_one(row())
    upd = fills_store.update_one(rec["key"], row(price=99.9))
    assert upd["before_key"] == rec["key"]
    items = fills_store.list_fills()
    assert len(items) == 1
    assert items[0]["price"] == 99.9


def test_update_changes_key_because_key_is_content_hash():
    """key 是内容哈希：改任何字段都会换 key。

    前端必须用返回的新 key 继续操作，否则第二次编辑会 404。
    """
    rec = fills_store.add_one(row())
    upd = fills_store.update_one(rec["key"], row(price=88.0))
    assert upd["key"] != rec["key"]
    # 用新 key 能继续改
    upd2 = fills_store.update_one(upd["key"], row(price=77.0))
    assert fills_store.list_fills()[0]["price"] == 77.0
    assert upd2["before_key"] == upd["key"]


def test_update_missing_key_raises():
    with pytest.raises(KeyError):
        fills_store.update_one("nope", row())


def test_update_rejects_invalid_row():
    rec = fills_store.add_one(row())
    with pytest.raises(ValueError):
        fills_store.update_one(rec["key"], row(price=0))
    # 原记录没被破坏
    assert fills_store.list_fills()[0]["price"] == 100.5


# ---------------------------------------------------------------- 删


def test_delete_one():
    a = fills_store.add_one(row())
    fills_store.add_one(row(price=105.0))
    fills_store.delete_one(a["key"])
    items = fills_store.list_fills()
    assert len(items) == 1
    assert items[0]["price"] == 105.0


def test_delete_missing_key_raises():
    with pytest.raises(KeyError):
        fills_store.delete_one("nope")


def test_delete_does_not_affect_others():
    keys = [fills_store.add_one(row(price=p))["key"] for p in (100.0, 101.0, 102.0)]
    fills_store.delete_one(keys[1])
    prices = sorted(i["price"] for i in fills_store.list_fills())
    assert prices == [100.0, 102.0]


# ---------------------------------------------------------------- 批量导入不受影响


def test_batch_import_still_dedupes():
    rows = [fills_store.normalize(row(price=p)) for p in (100.0, 100.0, 101.0)]
    _, added = fills_store.add_fills(rows)
    assert added == 2
    assert len(fills_store.list_fills()) == 2


def test_clear_removes_everything():
    fills_store.add_one(row())
    fills_store.clear()
    assert fills_store.list_fills() == []