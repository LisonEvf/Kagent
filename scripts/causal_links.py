"""因果链登记与校验（P3-2）。

## 要解决的问题

计划原文：

> 每条「教训」必须能被一条**可执行断言**复述。
> 产出 `docs/CAUSAL_LINKS.md`：`因果 → 断言 → 文件:行号 → 最近一次通过时间`。断点数 ≥ 10。

为什么需要它：这个项目的教训大多以**散文形式**躺在 DECISIONS 里，比如
「拆股后市值字段缺失导致中军模板全灭」。散文不能被执行，于是同一个坑
可以踩第二次、第三次 —— 复盘里列出的失败模式大多如此。

把教训变成 ``test_xxx`` 之后，它就有了两个好处：
1. 回归会**自动**发现；
2. 有人想「简化」掉那段代码时，测试会拦住。

但**光有测试不够**：测试可能被删、被 skip、被改名而文档不动。
所以本模块的核心不是登记表，而是 :func:`verify` ——
它真的去跑每个断点，确认「还在、还在跑、还通过」。

## 一条链长什么样

::

    CausalLink(
        id="C-01",
        lesson="拆股后市值字段缺失，导致中军模板全灭",
        assertion="test_no_missing_mv_is_treated_as_zero_mv",
        test_file="tests/test_entry_setups.py",
        code_ref="kagent/strategy/entry_setups.py",
        why="『取不到』与『是 0』必须区分（D4）",
    )

``verify()`` 会：
- 用 ``pytest --collect-only`` 确认该测试**存在**；
- 用 ``pytest <nodeid>`` 确认它**通过**；
- 记录通过时间。

任一不满足 → 该链标为 ``broken``，``--check`` 退出码非 0。
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "CAUSAL_LINKS.md"


@dataclass
class CausalLink:
    id: str
    lesson: str            # 教训（人话）
    assertion: str         # 断言（测试函数名）
    test_file: str         # 文件路径
    code_ref: str          # 被守住的代码
    why: str = ""          # 为什么这条断言能复述这条教训
    last_pass: str = ""    # 最近一次通过时间（verify() 填）

    @property
    def nodeid(self) -> str:
        return f"{self.test_file}::{self.assertion}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["nodeid"] = self.nodeid
        return d


def _builtin() -> list[CausalLink]:
    """内置因果链。**每条都必须真实存在且通过**（verify 会核对）。"""
    return [
        CausalLink(
            id="C-01",
            lesson="「没取到市值」被当成「市值是 0」，中军模板全灭",
            assertion="test_missing_mv_rejects_by_default",
            test_file="tests/test_plan_source.py",
            code_ref="kagent/strategy/entry_setups.py",
            why="缺数据必须淘汰并说明，不能默认通过",
        ),
        CausalLink(
            id="C-02",
            lesson="缺主力资金被渲染成「净流出 +0.00 亿」，用户以为资金在跑",
            assertion="test_no_fund_inflow_is_rejected",
            test_file="tests/test_entry_setups.py",
            code_ref="kagent/strategy/entry_setups.py",
            why="取不到时应「缺数据（不参与打分）」，不是 0.00",
        ),
        CausalLink(
            id="C-03",
            lesson="回测 import live 层 = 用未来信息（live 拿的是今天的盘面）",
            assertion="test_plan_source_does_not_import_live",
            test_file="tests/test_plan_source.py",
            code_ref="kagent/strategy/plan_source.py",
            why="未来函数是回测里最隐蔽的谎言",
        ),
        CausalLink(
            id="C-04",
            lesson="跨模板按 RR 排序：回踩（止损 3%）挤掉中军（止损 6%），胜率 46.9%→38.8%",
            assertion="test_rank_orders_by_score_not_raw_rr",
            test_file="tests/test_entry_setups.py",
            code_ref="kagent/strategy/entry_setups.py",
            why="RR 分母不同的东西不可比",
        ),
        CausalLink(
            id="C-05",
            lesson="毛 R 在扣成本前就被改写，导致「扣费」是假的",
            assertion="test_gross_r_is_computed_before_cost_mutation",
            test_file="tests/test_plan_source.py",
            code_ref="kagent/strategy/backtest.py",
            why="先算毛、再扣费，顺序错了数字就是错的",
        ),
        CausalLink(
            id="C-06",
            lesson="结案不带 cause，51 条结案里 25 条原因是空的",
            assertion="test_auto_seal_writes_a_cause",
            test_file="tests/test_verdict_cause.py",
            code_ref="kagent/live/memory_mirror.py",
            why="没有原因的结案等于没结案",
        ),
        CausalLink(
            id="C-07",
            lesson="盘中每轮都结案一次：J-20261214-05 当天被结案 94 次、翻转 52 次",
            assertion="test_eod_still_idempotent",
            test_file="tests/test_verdict_cause.py",
            code_ref="kagent/live/memory_mirror.py",
            why="日终判重只看 eod 行",
        ),
        CausalLink(
            id="C-08",
            lesson="验证引擎状态不落盘，进程一重启就回基线，51 条结案 44 条是 SUSPENDED",
            assertion="test_state_survives_restart",
            test_file="tests/test_verify_state_persistence.py",
            code_ref="kagent/live/verify.py",
            why="「是不是首次求值」必须跨重启成立",
        ),
        CausalLink(
            id="C-09",
            lesson="8 个阶段 job 是空操作而自检报 0 条——「没报警」被当成「没问题」",
            assertion="test_selfcheck_reports_remaining_noop",
            test_file="tests/test_phase_jobs.py",
            code_ref="kagent/runtime/trigger_owners.py",
            why="登记与实现脱离比明确说没做更难发现",
        ),
        CausalLink(
            id="C-10",
            lesson="「契约零漂移」是假的：生成器只列 12 个模块，iv/stock_analysis 从没快照",
            assertion="test_contract_generator_covers_every_contract_module",
            test_file="tests/test_contract_types.py",
            code_ref="docs/generate_contract_schemas.py",
            why="手抄清单漏掉的东西，永远不会被发现漂移",
        ),
        CausalLink(
            id="C-11",
            lesson="缺一个字段就让整批判断卡出不来，行动台整个空白",
            assertion="test_card_builds_when_kc_chg_is_missing",
            test_file="tests/test_cards_null_safety.py",
            code_ref="kagent/live/judgements_parts/cards.py",
            why="D4：取不到给 None 是**正常状态**，代码必须接住",
        ),
        CausalLink(
            id="C-12",
            lesson="区间规则的方向表凭语义写，6/10 条与实测相反",
            assertion="test_direction_table_is_backed_by_calibration",
            test_file="tests/test_iv_evidence.py",
            code_ref="kagent/live/iv_evidence.py",
            why="语义直觉不能代替数据定标",
        ),
        CausalLink(
            id="C-13",
            lesson="测试隔离对 data/cache 失效，跑一次全量写 7 个生产文件",
            assertion="test_cache_dir_redirect_actually_takes_effect",
            test_file="tests/test_isolation_effective.py",
            code_ref="kagent/live/service.py",
            why="dataclass 默认值在类定义时就固化了",
        ),
        CausalLink(
            id="C-14",
            lesson="回踩模板 257 天 0 命中：enrich 只认实盘字段名 d/o/h/l/c/v",
            assertion="test_enrich_accepts_history_dataset_field_names",
            test_file="tests/test_plan_source.py",
            code_ref="kagent/strategy/entry_setups.py",
            why="历史数据与实盘数据的字段名不是一套",
        ),
    ]


# ---------------------------------------------------------------- 校验


def _run_pytest(args: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", *args, "-q", "-p", "no:faulthandler"],
                          cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


#: 测试文件 → 该文件里收集到的测试名集合（可选项缓存）。
#:
#: 一次 ``verify(run=False)`` 会为**每条链**收集一次，14 条链挤在
#: 不到 10 个文件里 —— 不缓存就要 fork 14 次 pytest。
#: 缓存按进程存活：测试里反复调用不会重复收集，生产中只调一次也无所谓。
_COLLECT_CACHE: dict[str, set[str]] = {}


def _collect_names(test_file: str) -> set[str]:
    """取该文件里定义的测试函数名。

    **用 AST 解析而不是跑 ``pytest --collect-only``**：后者每次要 fork 一个
    Python 进程（约 1.5s），14 条链就是 20s；更麻烦的是它会在
    「门禁 → pytest → 本模块」的嵌套里再起一层 pytest，
    和后端抢 ``data/`` 时会偶发失败（实测：单独跑全绿，门禁里 error 但报不出原因）。

    AST 解析只看源码，零副作用，也足够回答「这个测试函数还在不在」。
    「还在跑且通过」由全量回归保证。
    """
    if test_file in _COLLECT_CACHE:
        return _COLLECT_CACHE[test_file]
    names: set[str] = set()
    try:
        import ast

        src = (ROOT / test_file).read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test_"):
                    names.add(node.name)
    except (OSError, SyntaxError):
        names = set()
    _COLLECT_CACHE[test_file] = names
    return names


def verify(links: list[CausalLink] | None = None, *, run: bool = True) -> dict:
    """核对每条链：测试**存在**且**通过**。返回 ``{ok, broken, results}``。

    :param run: ``False`` 时只检查存在性（快，但不证明它还通过）
    """
    links = links if links is not None else _builtin()
    results: list[dict] = []
    broken: list[str] = []

    for link in links:
        item = {"id": link.id, "nodeid": link.nodeid, "exists": False,
                "passes": None, "status": "unknown"}
        # ① 存在性（按文件缓存，避免 14 次 collect）
        item["exists"] = link.assertion in _collect_names(link.test_file)
        if not item["exists"]:
            item["status"] = "missing"
            broken.append(f"{link.id}: 测试不存在 {link.nodeid}")
            results.append(item)
            continue
        # ② 通过性
        if run:
            p2 = _run_pytest([link.nodeid])
            item["passes"] = p2.returncode == 0
            item["status"] = "ok" if item["passes"] else "failing"
            if not item["passes"]:
                broken.append(f"{link.id}: 测试失败 {link.nodeid}")
        else:
            item["status"] = "exists"
        if item["status"] == "ok":
            link.last_pass = datetime.now().isoformat(timespec="seconds")
        results.append(item)

    return {"ok": not broken, "broken": broken, "results": results,
            "n": len(links), "n_ok": sum(1 for r in results if r["status"] == "ok")}


def render_markdown(links: list[CausalLink] | None = None,
                    results: dict | None = None) -> str:
    """生成 ``docs/CAUSAL_LINKS.md``。"""
    links = links if links is not None else _builtin()
    res = results if results is not None else verify(links, run=False)
    by_id = {r["id"]: r for r in res["results"]}
    checked = datetime.now().strftime("%Y-%m-%d %H:%M")

    out = ["# 因果链：教训 → 可执行断言", "",
           "> 由 `python -m scripts.causal_links --write` 生成，请勿手改。",
           f"> 上次校验：{checked}　断点 {res['n']} 条，通过 {res['n_ok']} 条", "",
           "## 为什么要有这份文件", "",
           "这个项目的教训大多以**散文形式**躺在 DECISIONS 里，例如",
           "「拆股后市值字段缺失导致中军模板全灭」。散文不能被执行，",
           "于是同一个坑可以踩第二次、第三次。", "",
           "每条教训在这里都被绑定到一条**可执行断言**。断言挂了 = 教训要重演了。", "",
           "## 断点清单", "",
           "| ID | 教训 | 断言 | 状态 |",
           "|---|---|---|---|"]
    for link in links:
        r = by_id.get(link.id) or {}
        mark = {"ok": "✅ 通过", "failing": "❌ 失败",
                "missing": "⛔ 缺失", "exists": "❔ 未跑"}.get(r.get("status", ""), "—")
        out.append(f"| {link.id} | {link.lesson} | `{link.assertion}` | {mark} |")

    out += ["", "## 明细", ""]
    for link in links:
        r = by_id.get(link.id) or {}
        out.append(f"### {link.id} · {link.lesson}")
        out.append("")
        out.append(f"- **断言**：`{link.nodeid}`")
        out.append(f"- **守住的位置**：`{link.code_ref}`")
        if link.why:
            out.append(f"- **为什么这条断言能复述这条教训**：{link.why}")
        if link.last_pass:
            out.append(f"- **最近一次通过**：{link.last_pass}")
        elif r.get("status"):
            out.append(f"- **状态**：{r['status']}")
        out.append("")

    if res["broken"]:
        out += ["## ⚠️ 断掉的链", ""]
        for b in res["broken"]:
            out.append(f"- {b}")
        out.append("")
    return "\n".join(out)


def _main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="因果链：教训 -> 可执行断言")
    ap.add_argument("--check", action="store_true", help="逐条跑断言（慢但真实）")
    ap.add_argument("--write", action="store_true", help="生成 docs/CAUSAL_LINKS.md")
    args = ap.parse_args()

    links = _builtin()
    print("=" * 78)
    print("因果链：教训 -> 可执行断言")
    print("=" * 78)

    if args.check or args.write:
        res = verify(links, run=True)
        for r in res["results"]:
            mark = {"ok": "\u2705", "failing": "\u274c", "missing": "\u26d4",
                    "exists": "\u2754"}.get(r["status"], "-")
            print(f"  {mark} {r['id']:<6} {r['nodeid']}")
        print(f"\n  {res['n_ok']}/{res['n']} 条通过")
        if args.write:
            OUT.write_text(render_markdown(links, res), encoding="utf-8")
            print(f"\n已写入 {OUT}")
        if res["broken"]:
            print("\n断掉的链：")
            for b in res["broken"]:
                print(f"  x {b}")
            raise SystemExit(1)
        if not args.write:
            print("  全部断点健在")
    else:
        res = verify(links, run=False)
        # 单引号里放转义符会让 3.11 报 invalid-syntax（f-string 内反斜杠 3.12 才合法），
        # 这里把符号提到变量里，也不依赖版本。
        _ok, _bad = "\u2705", "\u26d4"
        for r in res["results"]:
            print(f"  {_ok if r['exists'] else _bad} {r['id']:<6} {r['nodeid']}")
        n_ok = sum(1 for r in res["results"] if r["exists"])
        print(f"\n  {n_ok}/{res['n']} 条断言存在（用 --check 验证是否通过）")
        if res["broken"]:
            raise SystemExit(1)


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    _main()


__all__ = ["CausalLink", "verify", "render_markdown", "OUT", "_builtin"]
