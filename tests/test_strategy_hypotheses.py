"""策略假设库（P3-3）。

## 这个库要防的是什么

项目失败过一次，原因不是“没找到好策略”，而是**没人记得已经证伪过什么**：
同一类「追涨停」思路被反复重提，每次都要花几天重新发现它是负期望。

所以这里的测试重点不是“数字对不对”（那要靠回测复现），
而是**结构约束**：

1. 负结论**永远排在最前**（计划明写「必须比任何正结果更显眼」）；
2. 每个条目**必须有证伪条件** —— 没有它就不是假设，只是一句感想；
3. 标了 ``rejected``/``supported`` 的条目**必须有可复现来源与样本量**；
4. 策略库**永不自动改规则**（``auto_applied`` 恒为 False）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from kagent.strategy import hypotheses as hy

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 排序


def test_negative_conclusions_come_first():
    """**核心规则**：负结论永远排在最前。"""
    order = [h.conclusion for h in hy.ranked(hy.load())]
    first_positive = next((i for i, c in enumerate(order) if c == hy.POSITIVE), len(order))
    last_negative = max((i for i, c in enumerate(order) if c == hy.NEGATIVE), default=-1)
    assert last_negative < first_positive, f"负结论必须排在正结论前：{order}"


def test_rejected_before_provisional_within_negative():
    """同为负结论时，已证伪的排在「待验证」前面。"""
    items = [
        hy.Hypothesis(id="A", title="待验证的负", claim="x", falsify=["y"],
                      conclusion=hy.NEGATIVE, samples=9999, status="provisional"),
        hy.Hypothesis(id="B", title="已证伪", claim="x", falsify=["y"],
                      conclusion=hy.NEGATIVE, samples=10, status="rejected",
                      source="s"),
    ]
    assert [h.id for h in hy.ranked(items)] == ["B", "A"]


def test_ranked_orders_by_samples_within_same_status():
    items = [
        hy.Hypothesis(id="A", title="a", claim="x", falsify=["y"],
                      conclusion=hy.NEGATIVE, samples=10, status="rejected", source="s"),
        hy.Hypothesis(id="B", title="b", claim="x", falsify=["y"],
                      conclusion=hy.NEGATIVE, samples=500, status="rejected", source="s"),
    ]
    assert [h.id for h in hy.ranked(items)] == ["B", "A"]


# ---------------------------------------------------------------- 条目合规


def test_builtin_library_is_valid():
    assert hy.summary(hy.load())["problems"] == []


def test_every_builtin_has_falsification_condition():
    """没有证伪条件的假设不是假设。"""
    for h in hy.load():
        assert h.falsify, f"{h.id} 缺证伪条件"
        assert h.claim.strip(), f"{h.id} 缺 claim"


def test_rejected_requires_source_and_samples():
    item = hy.Hypothesis(id="X", title="t", claim="c", falsify=["f"],
                         conclusion=hy.NEGATIVE, status="rejected")
    problems = item.check()
    assert any("来源" in p for p in problems)
    assert any("样本" in p for p in problems)


def test_rejected_must_be_negative():
    item = hy.Hypothesis(id="X", title="t", claim="c", falsify=["f"],
                         conclusion=hy.POSITIVE, status="rejected",
                         source="s", samples=10)
    assert any("负期望" in p for p in item.check())


def test_supported_must_be_positive():
    item = hy.Hypothesis(id="X", title="t", claim="c", falsify=["f"],
                         conclusion=hy.NEGATIVE, status="supported",
                         source="s", samples=10)
    assert any("正期望" in p for p in item.check())


def test_idea_needs_no_source():
    """还没测的 idea 不需要来源 —— 否则连想法都记不下来。"""
    item = hy.Hypothesis(id="X", title="t", claim="c", falsify=["f"], status="idea")
    assert item.check() == []


# ---------------------------------------------------------------- 保守性


def test_provisional_items_are_marked():
    """样本不足的条目必须是 provisional，不能被当成结论。"""
    prov = [h for h in hy.load() if h.status == "provisional"]
    assert prov, "至少应有一条待验证条目（区间证据）"
    for h in prov:
        assert h.to_dict()["status_label"] == "待验证"


def test_iv_evidence_is_not_yet_supported():
    """区间证据（H-004）**必须**保持 provisional。

    它的表面数字很强（三天全正、胜率 81% vs 64%），但样本只有 165 只 / 3 天，
    且校准方向表与检验用的是同一批数据。一旦有人把它改成 supported，
    就等于用同一批数据既训练又验证 —— 这条断言拦住这个动作。
    """
    h = next(x for x in hy.load() if x.id == "H-004")
    assert h.status == "provisional", (
        "H-004 需要**样本外**检验才能升级为 supported，见 DECISIONS D15-10")
    assert h.samples < 1000


def test_library_never_auto_applies():
    """策略库永不自动改规则/阈值。"""
    assert hy.summary()["auto_applied"] is False


# ---------------------------------------------------------------- 与 DECISIONS 的一致性


def test_sources_point_at_reproducible_commands():
    """已证伪/有支持的条目，source 必须是一个能跑的命令或明确的记录。"""
    for h in hy.load():
        if h.status in ("rejected", "supported"):
            assert ("python" in h.source or "DECISIONS" in h.source
                    or ".py" in h.source), (
                f"{h.id} 的来源不像可复现命令：{h.source!r}")


def test_backtest_numbers_match_decisions_record():
    """H-002 / H-003 的样本数与胜率必须能在 DECISIONS 里找到（防止两边各记一套）。

    D15-14：数字改为从策略库条目动态取 —— 旧版硬编码 486/513/46.9/43.9，
    重跑后忘了改测试就会「测试说旧数、代码说新数」。
    """
    text = (ROOT / "DECISIONS.md").read_text("utf-8")
    items = {h.id: h for h in hy.load()}
    for hid in ("H-002", "H-003"):
        h = items[hid]
        assert str(h.samples) in text, f"{hid} 的样本数 {h.samples} 不在 DECISIONS 中"
        pct = f"{h.metrics['win_rate'] * 100:.1f}"
        assert pct in text, f"{hid} 的胜率 {pct}% 不在 DECISIONS 中"
        assert h.metrics["expectancy_r_net"] < 0, f"{hid} 净期望应为负"


# ---------------------------------------------------------------- CLI


def test_cli_check_passes():
    proc = subprocess.run([sys.executable, "-m", "scripts.strategy_library", "--check"],
                          cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_render_markdown_puts_negatives_first():
    md = hy.render_markdown()
    idx = md.index("## 概览")
    body = md[idx:]
    pos_h = body.find("正期望")
    neg_h = body.find("负期望")
    # 概览里先出现"负期望"字样
    assert neg_h != -1
    assert neg_h < pos_h or pos_h == -1


@pytest.mark.parametrize("hid", ["H-001", "H-002", "H-003", "H-004", "H-005"])
def test_each_builtin_id_is_present(hid):
    assert any(h.id == hid for h in hy.load())
