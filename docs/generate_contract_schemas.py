"""生成 docs/contracts/ 下的 JSON Schema 参考文档（从 pydantic 模型导出）。

用法：python docs/generate_contract_schemas.py
"""

from __future__ import annotations

import json
import os
import importlib
import pkgutil
import inspect
import sys

import pydantic

# 支持从任意目录运行（如 python docs/generate_contract_schemas.py）：
# 将仓库根目录加入 sys.path，确保 `import kagent` 可解析。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import kagent.contracts as _contracts


def _discover_modules() -> dict:
    """**自动发现** ``kagent.contracts`` 下所有含 pydantic 模型的模块。

    旧实现手写 12 个模块名，于是 ``iv``（12-12）、``stock_analysis``（12-10）
    这些后加的契约**从来没有 JSON 快照**——「契约零漂移」的话说得出口，
    是因为根本没人比对过它们。改成自动发现后，新增契约模块自动进入导出。

    跳过以下划线开头的模块（``__init__`` 等），语义各模块自行负责。
    """
    out: dict = {}
    for info in pkgutil.iter_modules(_contracts.__path__):
        name = info.name
        if name.startswith("_"):
            continue
        mod = importlib.import_module(f"kagent.contracts.{name}")
        out[name] = mod
    return out


MODULES = _discover_modules()


def _model_name(m: type[pydantic.BaseModel]) -> str:
    return m.__name__


def dump_module_docs(module) -> str:
    models = []
    for name, obj in inspect.getmembers(module, inspect.isclass):
        if not (isinstance(obj, type) and issubclass(obj, pydantic.BaseModel) and obj.__module__ == module.__name__):
            continue
        schema = obj.model_json_schema()
        props = schema.get("properties", {})
        required = schema.get("required", [])
        lines = [f"### `{name}`", ""]
        lines.append("| 字段 | 类型 | 必填 | 说明 |")
        lines.append("|---|---|---|---|")
        for fname, fdef in props.items():
            ftype = fdef.get("type", fdef.get("$ref", "?"))
            req = "是" if fname in required else "否"
            desc = ""
            if "description" in fdef:
                desc = fdef["description"]
            elif "title" in fdef:
                desc = fdef["title"]
            lines.append(f"| `{fname}` | {ftype} | {req} | {desc} |")
        lines.append("")
        if "$defs" in schema:
            lines.append("**内部定义：**")
            lines.append("")
            for dname in schema["$defs"]:
                lines.append(f"- `{dname}`")
            lines.append("")
        models.append("\n".join(lines))
    return "\n".join(models)


def main() -> None:
    out_dir = os.path.join(os.path.dirname(__file__), "contracts")
    os.makedirs(out_dir, exist_ok=True)

    header = "# Kagent 数据契约（JSON Schema 参考）\n\n"
    header += "> 由 `docs/generate_contract_schemas.py` 从 pydantic 模型自动导出，对应 plan §7 + §16.6。\n"
    header += "> 所有模型为 pydantic v2 BaseModel；Agent 侧只读不写 `verdict` / `structure_type`（由规则引擎回填）。\n\n"
    header += "---\n\n"

    parts = [header]
    for mod_name, module in MODULES.items():
        parts.append(dump_module_docs(module))

    with open(os.path.join(out_dir, "index.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(parts))

    # 同时导出各模块的 raw JSON Schema
    schema_dir = os.path.join(out_dir, "json")
    os.makedirs(schema_dir, exist_ok=True)
    for mod_name, module in MODULES.items():
        schemas = {}
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if not (isinstance(obj, type) and issubclass(obj, pydantic.BaseModel) and obj.__module__ == module.__name__):
                continue
            schemas[name] = obj.model_json_schema()
        with open(os.path.join(schema_dir, f"{mod_name}.json"), "w", encoding="utf-8") as f:
            json.dump(schemas, f, ensure_ascii=False, indent=2)

    print(f"Wrote {out_dir}/index.md and {schema_dir}/*.json")


if __name__ == "__main__":
    main()
