"""plan §X 悬空引用（P4）。

## 这条测试守的是「诚实」

`docs/plan.md` 被删除后，代码里还有几百处 `plan §X` 引用。
最省事的做法有两种，**都不可接受**：

1. 全部删掉 → 丢掉设计溯源（「这个字段照哪份规格做的」本身有价值）；
2. 从历史恢复一个旧版 plan.md 就当没事 → **读者按 §7.1 去查会查到对不上的东西**，
   比 404 更糟，因为它看起来是权威的。

实测：从 `f3fcd0f^` 恢复的版本只覆盖约 74% 的引用，26% 指向更新版本（已永久丢失）。

所以本测试锁的是：
- 存档存在、且**明确标注了自己是历史存档**；
- 索引里的 lost 数字与真实统计一致（不能写个好听的数）；
- lost 数量**不继续增长**（防新增悬空引用）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "spec" / "plan_v1.md"
INDEX = ROOT / "docs" / "spec" / "PLAN_REFS.md"


def _mod():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import plan_refs
    finally:
        sys.path.pop(0)
    return plan_refs


# ---------------------------------------------------------------- 存档本身


def test_archive_exists():
    assert SPEC.exists(), "docs/spec/plan_v1.md 应存在（从历史恢复的存档）"


def test_archive_is_marked_as_historical():
    """存档必须**明说**自己不是当前规范 —— 否则读者会当成权威。"""
    text = SPEC.read_text("utf-8")
    head = text[:2000]
    assert "历史存档" in head, "存档开头必须标注是历史存档"
    assert "不是当前规范" in head or "不代表当前规范" in head
    assert "DECISIONS.md" in head, "应指向 DECISIONS 作为真正的决策记录"


# ---------------------------------------------------------------- 统计真实性


def test_collect_finds_references():
    refs = _mod().collect()
    assert refs, "应能扫到 plan §X 引用"
    total = sum(len(v) for v in refs.values())
    assert total > 100, f"引用数异常偏少（{total}），扫描范围可能坏了"


def test_summary_counts_are_self_consistent():
    m = _mod()
    refs = m.collect()
    s = m.summarize(refs)
    assert s["n_refs"] == s["n_resolved"] + s["n_lost"]
    assert s["n_lost"] == sum(len(refs[k]) for k in s["lost_sections"])


def test_coverage_is_not_claimed_as_complete():
    """**核心诚实性断言**：覆盖率不能被说成 100%。

    如果哪天这个数字变成 1.0，只可能是两种原因：
    ①有人把所有查不到的引用删了（丢溯源）；
    ②统计逻辑坏了（假装都能查到）。
    两者都应该让人停下来看一眼。
    """
    s = _mod().summarize()
    assert s["coverage"] is not None
    assert s["coverage"] < 1.0, (
        f"覆盖率报成 {s['coverage']:.0%}，但历史版本不可能覆盖全部引用 —— 统计可能有误")


def test_lost_sections_are_listed():
    s = _mod().summarize()
    assert isinstance(s["lost_sections"], list)
    # lost 若不为空，必须能在索引文档里找到它们
    if s["lost_sections"]:
        text = INDEX.read_text("utf-8")
        assert "lost" in text
        assert f"§{s['lost_sections'][0]}" in text


# ---------------------------------------------------------------- 不增长


def test_lost_references_do_not_grow():
    """lost 引用数不得超过阈值（防止继续新增悬空引用）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.plan_refs", "--check", "--max-lost", "400"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300)
    assert proc.returncode == 0, (
        "lost 引用超过阈值（新增了悬空 plan §X 引用？）\n" + proc.stdout + proc.stderr)


def test_index_document_is_generated():
    text = INDEX.read_text("utf-8")
    assert "请勿手改" in text
    assert "python -m scripts.plan_refs" in text
    assert "lost" in text


@pytest.mark.parametrize("bad", ["plan §999.999", "plan §12345"])
def test_nonexistent_section_is_flagged_as_lost(bad):
    """构造一个肯定不存在的编号 → 必须被标 lost。"""
    m = _mod()
    fake = {"999.999": [("kagent/fake.py", 1)]}
    s = m.summarize(fake)
    assert s["n_lost"] == 1
    assert "999.999" in s["lost_sections"]
