"""缺失数据不得让整张判断卡崩掉（D4 的护栏）。

## 踩过的坑

``judgements_parts/cards.py`` 里有两处直接把指数涨幅当数字用：

```python
"tone": "up" if kc["chg"] > 0 else "down"          # None > 0 → TypeError
"score": round(_signed(float(kc["chg"]), ...))       # float(None) → TypeError
```

只要某一次取数失败（或夹具缺字段），**整张卡就生成不出来**——
而 ``/action`` 是行动台的主入口，它挂了等于整个决策界面空白。

这不是"边界情况"：D4 明确写着「取不到给 None，不给 0」，
意味着 ``None`` 是**正常状态**，代码必须能接住它。

这个文件把「缺字段时仍能出卡」钉死。
"""

from __future__ import annotations

import pytest

from kagent.live.judgements_parts.scoring import _tone


# ---------------------------------------------------------------- _tone


def test_tone_none_is_flat_not_down():
    """**核心**：取不到值 → flat，绝不能显示成"在跌"。"""
    assert _tone(None) == "flat"


def test_tone_positive_and_negative():
    assert _tone(0.5) == "up"
    assert _tone(-0.5) == "down"
    assert _tone(0) == "down"


# ---------------------------------------------------------------- 整卡不崩


def _real_snapshot() -> dict:
    """取一份**真实结构**的快照当底稿。

    手造夹具的问题是：字段名凭印象写，一跑就 KeyError，
    于是测试测的是"我的夹具对不对"而不是"代码扛不扛得住缺数据"。
    这里直接读落盘快照，拿不到时退回一个最小骨架。
    """
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    p = root / "data" / "cache" / "live" / "market_snapshot.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        val = doc.get("value") if isinstance(doc, dict) and "value" in doc else doc
        if isinstance(val, dict) and val.get("indexes"):
            return json.loads(json.dumps(val))       # 深拷贝，避免改到原对象
    except (OSError, json.JSONDecodeError):
        pass
    return {
        "as_of": "2026-12-15",
        "liquidity": {"amount_yi": 12000.0, "ratio": 1.05, "state": "NORMAL"},
        "sentiment": {"phase": "NORMAL", "available": True, "metrics": {}},
        "size_bias": {"large": 0.3, "small": -0.2, "spread": 0.5, "state": "均衡"},
        "breadth": {"limit_up": 40, "up_ratio": 0.55, "up": 2800, "down": 2400,
                    "touched_limit": 48, "fail_limit": 8, "fail_rate": 0.17},
        "indexes": {
            "000001": {"chg": 0.5, "close": 3300.0, "dev_ma20": 0.3},
            "000688": {"chg": 1.2, "close": 1000.0, "dev_ma20": 0.5},
            "399006": {"chg": 0.8, "close": 2100.0, "dev_ma20": 0.4},
        },
        "daily": [],
        "concepts": [],
    }


def test_card_builds_when_kc_chg_is_missing():
    """科创50 涨幅缺失 → 仍能出卡，且该项标注"缺数据"。"""
    from kagent.live.judgements_parts import cards

    snap = _real_snapshot()
    # indexes 是 list[dict]（每项带 code），不是 dict —— 按真实结构改
    for ix in snap["indexes"]:
        if ix.get("code") == "000688":
            ix.pop("chg", None)                        # 拿掉 chg
            break
    else:
        snap["indexes"].append({"code": "000688", "close": 1000.0})
    # 不应抛异常
    out = cards.build_judgements(snap, "2026-12-15")
    assert out, "缺一个指数涨幅不应该让整批卡都出不来"

    # 找情绪位置卡，确认它把缺失说清楚了
    texts = str(out)
    assert "缺数据" in texts or "待开盘" in texts, (
        "缺失必须被标注出来，不能悄悄消失")


def test_card_builds_when_index_missing_entirely():
    """指数整块缺失 → 也不能崩。"""
    from kagent.live.judgements_parts import cards

    snap = _real_snapshot()
    snap["indexes"] = []
    out = cards.build_judgements(snap, "2026-12-15")
    assert isinstance(out, list)


def test_no_bare_none_arithmetic_in_cards():
    """静态扫一遍：``cards.py`` 里不允许出现裸的 ``x["chg"] >`` 或 ``float(x["chg"])``。

    这类写法在字段存在时完全正常，只在缺数据时炸 —— 而缺数据是常态。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "kagent" / "live" / "judgements_parts" / "cards.py").read_text("utf-8")
    bad: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        # 同一行若已带 None 防护就不算问题
        if "is not None" in stripped or "_tone(" in stripped or "or 0" in stripped:
            continue
        # 跨行写法：下一行是 ``if ... is not None else`` 的情形也算已防护
        nxt = lines[i].strip() if i < len(lines) else ""
        if "is not None" in nxt or "else 0" in nxt or "else '待开盘'" in nxt:
            continue
        if '["chg"] >' in stripped or '["chg"] <' in stripped:
            bad.append(f"L{i}: {stripped[:90]}")
        if 'float(kc["chg"])' in stripped:
            bad.append(f"L{i}: {stripped[:90]}")
    assert bad == [], ("发现未做 None 防护的涨幅比较：\n" + "\n".join(bad))


@pytest.mark.parametrize("field", ["breadth", "indexes"])
def test_card_survives_missing_top_level_field(field):
    from kagent.live.judgements_parts import cards

    snap = _real_snapshot()
    snap.pop(field, None)
    out = cards.build_judgements(snap, "2026-12-15")
    assert isinstance(out, list)
