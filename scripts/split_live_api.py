"""D11-08：把 ``kagent/live/api.py`` 里成组的路由搬到子模块（一次性代码生成器）。

## 为什么这么拆

``live/api.py`` 有 1600+ 行、40 个端点、8 类职责。拆分目标只有一个：
**改 LLM 配置不用在 1600 行里找、review 一个 diff 不用跨 8 个无关功能。**

## 为什么不直接做成独立 APIRouter

测试与脚本里有大量 ``monkeypatch.setattr(live_api, "_service", stub)`` /
``monkeypatch.setattr(live_api, "llm_allowed", ...)`` 这类基于「模块全局命名空间」的
注入。端点搬进独立模块后，函数体内的名字解析换到了新模块的 globals，
**patch 会静默失效**（看起来通过、其实测的是旧实现）。

因此采用「物理拆分、逻辑不拆」：

1. 端点源码原样搬到 ``api_llm.py`` / ``api_portfolio_input.py``；
2. 新模块的函数通过 ``from kagent.live import api as _api`` **延迟访问**可变绑定；
3. 原模块在原位置保留 ``def <name>(*a, **kw): return _impl_<name>(*a, **kw)`` 薄壳，
   于是 ``kagent.live.api.llm_models`` 依旧存在、``router`` 依旧在 app 上、
   monkeypatch 依旧有效；
4. 共享的可变容器（``_cache`` / ``_narrative`` …）由 ``api_state.bind()`` **按引用**登记。

用法（仓库根目录）::

    python scripts/split_live_api.py
"""

from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = ROOT / "kagent" / "live" / "api.py"

GROUPS = {
    "api_llm": {
        "doc": "LLM 接入配置路由（从 live/api.py 拆出，D11-08）",
        "funcs": ["llm_get_config", "llm_set_config", "llm_models", "llm_test",
                  "llm_reset", "llm_regenerate"],
        "bodies": ["LlmConfigBody", "LlmModelsBody"],
        "router": "router_llm",
        "helpers": ["_reset_llm_runtime"],
        "imports": [
            "import time",
            "from types import SimpleNamespace",
            "from fastapi import APIRouter, HTTPException",
            "from pydantic import BaseModel, Field",
            "from kagent.llm import settings_store",
            "from kagent.live.narrator import get_narrator",
        ],
        "deferred": "",
    },
    "api_portfolio_input": {
        "doc": "持仓录入与成交回单路由（从 live/api.py 拆出，D11-08）",
        "funcs": ["holdings_get", "holdings_add", "holdings_del",
                  "fills_preview", "fills_save", "fills_list", "fills_clear"],
        "bodies": ["HoldingBody", "FillsBody"],
        "router": "router_input",
        "helpers": ["_fills_analysis"],
        "imports": [
            "from fastapi import APIRouter, HTTPException",
            "from pydantic import BaseModel, Field",
            "from kagent.live import fills_store, holdings_store",
            "from kagent.live.deviation import analyze as analyze_fills",
            "from kagent.live.fills import parse_fills",
        ],
        "deferred": "",
    },
}

HEADER_TMPL = '''"""{doc}。

## 为什么是本模块 + 显式 router

端点与 ``live/api.py`` 共享同一批模块级对象，而这些对象会被测试用
``monkeypatch.setattr(live_api, ...)`` 替换。为了让注入继续生效，本模块通过
``from kagent.live import api as _api`` **延迟访问**可变绑定，而不是在 import 期
固化引用；同时把端点注册到本模块自己的 router 上（由 ``live/api.py`` 负责挂载）。

## 边界

- 不下单、不接券商；写操作只落本地 JSON；
- 任何写操作都会让 ``action`` / ``bootstrap`` 缓存失效（计划依赖持仓与回单）。
"""

from __future__ import annotations

{imports}

{router} = APIRouter(prefix="/api/v2", tags=["{tag}"])

# 延迟访问 live/api.py 的模块级可变绑定（monkeypatch 友好）
from kagent.live import api as _api  # noqa: E402


def __getattr__(name: str):
    """把本模块里未定义的名字转发到 ``kagent.live.api``（供 ``from kagent.live.api_llm import X`` 用）。"""
    if name.startswith("_"):
        return getattr(_api, name)
    raise AttributeError(f"module {{__name__!r}} has no attribute {{name!r}}")


# ⚠️ 函数体内的全局查找走的是本模块 ``__dict__``，**不经过** 模块级 ``__getattr__``。
# 因此被端点直接使用的共享对象必须在这里显式绑定。它们是同一个 dict / 同一个 list
# 的**引用**（不是副本），所以 ``_cache.pop(...)`` 对 ``live/api.py`` 同样生效。
from kagent.live.api_state import _cache, _narrative, _narrative_fail  # noqa: E402
from kagent.live.api_state import get_analyst, set_analyst  # noqa: E402
from kagent.live.api import get_service  # noqa: E402
from kagent.live.api import _bootstrap, _schedule_enrich  # noqa: E402

'''


def rename_refs(code: str, mapping: dict[str, str]) -> str:
    """只做整词替换（避免 llm_test 里出现别的东西）。"""
    for old, new in mapping.items():
        code = re.sub(rf"\b{re.escape(old)}\b", new, code)
    return code


def main() -> None:
    src = API.read_text(encoding="utf-8")
    lines = src.splitlines()
    tree = ast.parse(src)

    spans: dict[str, tuple[int, int]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            spans[node.name] = (node.lineno, node.end_lineno)

    removed: list[tuple[int, int]] = []
    for mod, spec in GROUPS.items():
        router = spec["router"]
        # 端点里所有 ``@router.`` 装饰器改成子模块自己的 router
        chunks = []
        for name in spec["bodies"] + spec["funcs"] + spec.get("helpers", []):
            if name not in spans:
                raise SystemExit(f"找不到 {name}")
            lo, hi = spans[name]
            # ⚠️ ast 节点的 lineno 是 ``def`` 那一行，**不含装饰器**。
            # 必须向上回溯到第一条 ``@`` 装饰器行，否则搬走的是「没有路由的函数」。
            while lo - 1 >= 1 and lines[lo - 2].lstrip().startswith("@"):
                lo -= 1
            block = "\n".join(lines[lo - 1:hi])
            block = block.replace("@router.", f"@{router}.")
            # _analyst 可能在别处被重新赋值 → 统一走 get_analyst()/set_analyst()
            block = block.replace("_analyst.reload_provider()", "get_analyst().reload_provider()")
            block = block.replace("if _analyst is not None:", "if get_analyst() is not None:")
            # 端点里对其它端点的**同模块内调用**（如 _fills_analysis → action()）：
            # 被调用方仍在 live/api.py，必须延迟解析，否则 NameError。
            import re as _re2

            block = _re2.sub(r"(?<![\w.])action\(\)", "_api.action()", block)
            chunks.append((lo, hi, block))
        chunks.sort(key=lambda c: c[0])
        removed.extend((c[0], c[1]) for c in chunks)

        header = HEADER_TMPL.format(
            doc=spec["doc"],
            imports="\n".join(spec["imports"]),
            router=router,
            tag="llm-config" if mod == "api_llm" else "portfolio-input",
        )
        body = "\n\n\n".join(c[2] for c in chunks)
        out = ROOT / "kagent" / "live" / f"{mod}.py"
        out.write_text(header + body + "\n", encoding="utf-8")
        print(f"写出 {out.relative_to(ROOT)}（{len(chunks)} 段，{len(body.splitlines())} 行）")

    keep = list(lines)
    for lo, hi in sorted(removed, reverse=True):
        del keep[lo - 1:hi]

    # 在原位置插入薄壳 + router 挂载
    anchor = None
    for i, line in enumerate(keep):
        if line.startswith('@router.get("/action")'):
            anchor = i
            break
    if anchor is None:
        raise SystemExit("找不到 /action 锚点")

    stub_lines: list[str] = ["# ---- D11-08：从本文件拆出的路由（薄壳转发，保持对外符号不变）----"]
    for mod, spec in GROUPS.items():
        for name in spec["funcs"]:
            stub_lines.append(
                f"def {name}(*args, **kwargs):\n"
                f'    """薄壳：实现位于 :mod:`kagent.live.{mod}`。"""\n'
                f"    return _{mod}.{name}(*args, **kwargs)\n"
            )
        for body_name in spec["bodies"]:
            stub_lines.append(f"from kagent.live.{mod} import {body_name} as {body_name}  # noqa: F401\n")
    keep[anchor:anchor] = [""] + "\n".join(stub_lines).splitlines() + [""]

    # ⚠️ 子模块 import **不能放顶部**：子模块要 ``from kagent.live.api import get_service``，
    # 会与「api → 子模块」形成循环导入。统一放到文件末尾，那时 api 的名字都已定义。
    keep.append("")
    keep.append("# D11-08：子模块导入放在末尾（子模块反向依赖本模块的 get_service / _bootstrap）。")
    keep.append("from kagent.live import api_llm as _api_llm  # noqa: E402")
    keep.append("from kagent.live import api_portfolio_input as _api_portfolio_input  # noqa: E402")
    # ---- api.py 一侧：把共享对象改为 api_state 的同一个对象（不是副本）----
    for i, line in enumerate(keep):
        if line.startswith("_cache: dict[str, tuple[float, dict]] = {}"):
            keep[i] = ("# D11-08：被拆出去的子模块与这里必须用**同一个** dict，"
                       "因此统一来自 api_state\n"
                       "from kagent.live.api_state import (_cache, _narrative, _narrative_fail,"
                       " get_analyst, set_analyst)")
            break
    else:
        raise SystemExit("找不到 _cache 定义行")
    # 删掉紧随其后的 _narrative / _narrative_fail 定义（已由 api_state 提供）
    keep = [ln for ln in keep
            if not ln.startswith("_narrative: dict[str, tuple[dict, dict]] = {}")
            and not ln.startswith("_narrative_fail: dict[str, tuple[float, dict, int]] = {}")]

    # api.py 里对 _analyst 的读写统一走 api_state（子模块才能看到热切换后的实例）
    joined = "\n".join(keep)
    joined = joined.replace("_analyst: PhaseAnalyst | None = None", "")
    joined = joined.replace("_analyst = PhaseAnalyst()", "set_analyst(PhaseAnalyst())")
    joined = joined.replace("_analyst = None", "set_analyst(None)")
    joined = joined.replace("if _analyst is not None:", "if get_analyst() is not None:")
    joined = joined.replace("_analyst.due(", "get_analyst().due(")
    joined = joined.replace("_analyst.analyze(", "get_analyst().analyze(")
    joined = joined.replace("_analyst.reload_provider()", "get_analyst().reload_provider()")
    joined = joined.replace("if _analyst is None or", "if get_analyst() is None or")
    keep = joined.splitlines()

    API.write_text("\n".join(keep) + "\n", encoding="utf-8")
    print(f"已从 live/api.py 删除 {len(removed)} 段，插入薄壳")
    print("下一步：在 kagent/api/app.py 里 include router_llm 与 router_input。")


if __name__ == "__main__":
    main()