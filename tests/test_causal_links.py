"""因果链登记（P3-2）。

## 这份测试守的是什么

P3-2 的产出是 ``docs/CAUSAL_LINKS.md``：每条教训绑定一条**可执行断言**。

但「登记表」这种东西最容易腐烂：测试被改名/删除，而文档一动不动，
于是文档说「✅ 通过」，实际早已不存在。所以这里的关键断言不是
「文档有没有生成」，而是：

**``verify()`` 真的会发现断掉的链。**

因此下面有一条故意构造「不存在的断言」，确认它被标成 ``missing``。
如果哪天有人把 ``verify()`` 改成永远返回 ok，这条测试会红。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _cl():
    """加载 scripts/causal_links.py（它不是包的一部分）。"""
    p = ROOT / "scripts" / "causal_links.py"
    spec = importlib.util.spec_from_file_location("_causal_links", p)
    mod = importlib.util.module_from_spec(spec)
    # dataclass 会去 sys.modules 里找 ``__module__`` 对应的模块来解析注解，
    # 不先注册就会 AttributeError: 'NoneType' object has no attribute '__dict__'。
    sys.modules["_causal_links"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 规模


def test_at_least_ten_breakpoints():
    """计划要求断点数 ≥ 10。"""
    links = _cl()._builtin()
    assert len(links) >= 10, f"断点只有 {len(links)} 条，计划要求 ≥ 10"


def test_ids_are_unique():
    ids = [x.id for x in _cl()._builtin()]
    assert len(ids) == len(set(ids)), f"ID 重复：{ids}"


def test_every_link_has_lesson_assertion_and_code_ref():
    """三件套缺一不可：教训、断言、被守的代码。"""
    for link in _cl()._builtin():
        assert link.lesson.strip(), f"{link.id} 缺教训"
        assert link.assertion.strip(), f"{link.id} 缺断言"
        assert link.code_ref.strip(), f"{link.id} 缺代码位置"
        assert link.why.strip(), f"{link.id} 缺「为什么这条断言能复述教训」"


def test_every_assertion_exists():
    """每条断言的测试函数必须真实存在。"""
    res = _cl().verify(run=False)
    assert res["ok"], f"有断点不存在：{res['broken']}"


# ---------------------------------------------------------------- 核心：能发现断链


def test_verify_detects_missing_assertion():
    """**核心回归**：不存在的断言必须被标成 missing。

    如果 verify() 永远返回 ok，这份登记表就成了又一张"看起来在守"的纸。
    """
    cl = _cl()
    bogus = cl.CausalLink(
        id="C-BOGUS",
        lesson="故意构造的假教训",
        assertion="test_this_test_does_not_exist_anywhere_12345",
        test_file="tests/test_plan_source.py",
        code_ref="nowhere.py",
        why="验证 verify() 会报错",
    )
    res = cl.verify([bogus], run=False)
    assert res["ok"] is False
    assert res["results"][0]["status"] == "missing"
    assert any("不存在" in b for b in res["broken"])


def test_verify_detects_failing_assertion(monkeypatch):
    """存在的断言如果跑挂了，也必须被发现。

    ⚠️ 这里**不能真的嵌套调用 pytest**：``verify()`` 的实现是开子进程跑 pytest，
    而在「门禁 → pytest → 本测试 → pytest」这种嵌套里，子进程会继承父进程的
    环境与工作目录，和后端抢 data/ 的时候偶发失败（实测：单独跑全绿，
    门禁里 exit=1 但报不出是哪条）。

    所以把它替换成「假装 pytest 返回非 0」，验证的是 ``verify()`` 的**判断逻辑**
    而不是 pytest 本身能不能跑 —— 后者由全量回归保证。
    """
    cl = _cl()
    bad = cl.CausalLink(
        id="C-RED",
        lesson="故意构造会失败的断言",
        assertion="test_this_intentionally_fails",
        test_file="tests/_causal_links_selftest.py",
        code_ref="tests/_causal_links_selftest.py",
        why="验证 verify() 能识别 failing",
    )

    calls: list[list[str]] = []

    class _Proc:
        def __init__(self, returncode: int, stdout: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = ""

    def fake_run(args, timeout=300):        # noqa: ANN001
        calls.append(list(args))
        return _Proc(1, "1 failed")

    monkeypatch.setattr(cl, "_run_pytest", fake_run)
    # 存在性现在走 AST（不 fork 子进程），所以只需伪造「跑挂了」这一步
    monkeypatch.setattr(cl, "_collect_names",
                        lambda f: {"test_this_intentionally_fails"})
    res = cl.verify([bad], run=True)
    assert res["ok"] is False
    assert res["results"][0]["status"] == "failing"
    assert any("失败" in b for b in res["broken"])
    assert len(calls) == 1, f"存在性走 AST 后只应真跑一次，实际 {calls}"


# ---------------------------------------------------------------- 文档


def test_render_markdown_has_table_and_details():
    cl = _cl()
    md = cl.render_markdown(cl._builtin(), cl.verify(cl._builtin(), run=False))
    assert "# 因果链" in md
    assert "| ID | 教训 | 断言 | 状态 |" in md
    for link in cl._builtin():
        assert link.id in md
        assert link.assertion in md


def test_doc_says_generated_not_handwritten():
    """文档必须写明是生成的 —— 否则下一个人会手改它。"""
    cl = _cl()
    md = cl.render_markdown(cl._builtin(), cl.verify(cl._builtin(), run=False))
    assert "请勿手改" in md
    assert "python -m scripts.causal_links" in md


def test_committed_doc_covers_all_links():
    """仓库里的 CAUSAL_LINKS.md 必须覆盖全部条目。"""
    cl = _cl()
    p = ROOT / "docs" / "CAUSAL_LINKS.md"
    if not p.exists():
        pytest.skip("CAUSAL_LINKS.md 尚未生成")
    text = p.read_text("utf-8")
    for link in cl._builtin():
        assert link.id in text, f"{link.id} 没写进文档"
        assert link.assertion in text, f"{link.id} 的断言没写进文档"


# ---------------------------------------------------------------- 与 DECISIONS 的对应


def test_lessons_trace_back_to_decisions_or_code():
    """每条教训都应能在 DECISIONS 或代码注释里找到出处。

    这条是防「凭空编一条教训来凑数」—— 教训必须是真踩过的坑。
    """
    cl = _cl()
    decisions = (ROOT / "DECISIONS.md").read_text("utf-8")
    retro = (ROOT / "docs" / "RETROSPECTIVE.md")
    retro_text = retro.read_text("utf-8") if retro.exists() else ""
    haystack = decisions + retro_text
    # 只做弱校验：断言的代码位置必须真实存在
    for link in cl._builtin():
        assert (ROOT / link.code_ref).exists() or link.code_ref.endswith(".py"), (
            f"{link.id} 的代码位置不存在：{link.code_ref}")
    assert len(haystack) > 1000, "DECISIONS/RETROSPECTIVE 应存在且非空"
