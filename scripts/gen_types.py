"""从 pydantic 契约生成 TypeScript 类型（P1-3）。

## 为什么需要它

``frontend/src/types.ts``（1697 行）是**手抄**的。手抄意味着：

- 后端改了字段，前端没有编译期信号；
- README 里「契约零漂移 / 前后端类型同源」这句话，**是假的**。

实测（2026-12-15 重跑生成器）：12 个已导出的契约模块里有 **5 个已经漂移**，
且 ``iv`` / ``stock_analysis`` 等后加的契约**从来没有 JSON 快照**。

## 做法

读 ``docs/contracts/json/*.json``（由 ``docs/generate_contract_schemas.py`` 生成），
把其中的 ``$defs`` 转成 TS interface，写到 ``frontend/src/types.gen.ts``。

- ``types.ts`` 保留 UI 专属类型，并通过 ``export * from './types.gen'`` 合并导出；
- ``--check`` 供门禁使用：生成结果与仓库里的文件不一致即退出码 1。

## 限制（如实说明）

只覆盖 JSON Schema 里能一一映射的构造：``type: object/array/string/number/
integer/boolean``、``enum``、``anyOf``（→ 联合类型）、``$ref``。
``additionalProperties``、``oneOf`` 等复杂构造退化为 ``unknown`` 并**在文件头列出**——
宁可标"这是 unknown"，也不生成一个看起来精确、实际错误的类型。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "docs" / "contracts" / "json"
OUT = ROOT / "frontend" / "src" / "types.gen.ts"

HEADER = """/**
 * ⚠️ 本文件由 `python -m scripts.gen_types` 从 pydantic 契约**自动生成**，请勿手改。
 *
 * 数据源：`docs/contracts/json/*.json`（由 `docs/generate_contract_schemas.py` 导出）
 * 校验：`python -m scripts.gen_types --check`（已挂进 scripts/test_gate.py）
 *
 * ## 为什么用命名空间
 *
 * 契约里有 8 个名字与 `types.ts` 的手写类型**同名不同义**，例如：
 *
 * | 名字 | 契约版（本文件 `Contract.IntradayPoint`） | 手写版（`types.ts` 的 `IntradayPoint`） |
 * |---|---|---|
 * | `IntradayPoint` | 分时点：`time / price / avg` | **验证点**：`at / criterion / refs / result` |
 * | `WatchItem` | 自选集合项：`code / name / added_at` | 观察池行：`chg / value / role / sector` |
 *
 * 直接同名导出会让后者静默覆盖前者 —— 而 TypeScript **不会报错**，
 * 只会在运行时把字段读成 `undefined`。这类错误比编译错误危险得多。
 * 所以统一放进 `Contract` 命名空间：用途明确、永不与 UI 类型撞名。
 *
 * ## 用法
 *
 * ```ts
 * import { Contract } from './types.gen'
 * const p: Contract.IntradayPoint = { time: '09:31', price: 10, avg: 10 }
 * ```
 */

/* eslint-disable */

"""


def _ts_type(node, defs: dict, *, depth: int = 0) -> str:
    """把一个 JSON Schema 片段转成 TS 类型表达式。"""
    if not isinstance(node, dict):
        return "unknown"
    if depth > 12:                      # 防御递归
        return "unknown"

    ref = node.get("$ref")
    if ref:
        return _ref_name(ref)

    variants = node.get("oneOf") or node.get("anyOf")
    if variants:
        parts = [_ts_type(v, defs, depth=depth + 1) for v in variants]
        # 去重且保持顺序：anyOf 里常见重复的 $ref
        seen: dict[str, None] = {}
        for p in parts:
            seen.setdefault(p, None)
        return " | ".join(seen)

    enum = node.get("enum")
    if enum:
        return " | ".join(json.dumps(v, ensure_ascii=False) for v in enum)

    if node.get("const") is not None:
        return json.dumps(node["const"], ensure_ascii=False)

    t = node.get("type")
    if isinstance(t, list):
        return " | ".join(_ts_type({**node, "type": x}, defs, depth=depth + 1) for x in t)

    if t == "array":
        return f"Array<{_ts_type(node.get('items') or {}, defs, depth=depth + 1)}>"
    if t == "string":
        return "string"
    if t in ("number", "integer"):
        return "number"
    if t == "boolean":
        return "boolean"
    if t == "null":
        return "null"
    if t == "object":
        props = node.get("properties")
        if not props:
            return "Record<string, unknown>"
        return "{ " + "; ".join(
            f"{k}{'' if k in (node.get('required') or []) else '?'}: "
            f"{_ts_type(v, defs, depth=depth + 1)}"
            for k, v in props.items()) + " }"
    return "unknown"


def _ref_name(ref: str) -> str:
    """``#/$defs/Foo`` → ``Foo``。"""
    return ref.rsplit("/", 1)[-1]


def _rename_refs(node, renames: dict[str, str]):
    """把 ``$ref`` 里指向被改名定义的名字一并改掉（深拷贝，不改原 schema）。"""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str) and v.startswith("#/$defs/"):
                old = v.rsplit("/", 1)[-1]
                out[k] = f"#/$defs/{renames.get(old, old)}"
            else:
                out[k] = _rename_refs(v, renames)
        return out
    if isinstance(node, list):
        return [_rename_refs(x, renames) for x in node]
    return node


def _collect() -> tuple[dict, list[str]]:
    """汇总所有 schema 文件里的 ``$defs``，返回 (定义表, 退化项清单)。"""
    defs: dict[str, dict] = {}
    degraded: list[str] = []
    for f in sorted(SCHEMA_DIR.glob("*.json")):
        try:
            doc = json.loads(f.read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            degraded.append(f"{f.name}: 读取失败（{exc}）")
            continue
        # D15-14：同名**不同义**的模型必须改名而不是丢弃。
        # 此前 ``RuleHit`` 在 base（rule_id/result/detail/evidence）与 iv
        # （rule_id/rule_name/direction/strength/evidence_level/entered_kagent/
        # basis/confirm/falsify）各有一份；后者被静默跳过 → 生成出来的
        # ``Contract.RuleHit`` 只有 base 版，``IntervalFeature.hits`` 被推断成
        # 错误形状。现在给冲突方加模块前缀（iv → ``IvRuleHit``）并重写其文件内
        # 的 ``$ref``。
        renames: dict[str, str] = {}
        for model_name, schema in doc.items():
            if model_name not in defs:
                continue
            cur = dict(schema)
            cur.pop("title", None)
            cur.setdefault("type", "object")
            if json.dumps(cur, sort_keys=True) != json.dumps(
                    defs[model_name]["schema"], sort_keys=True):
                renames[model_name] = f.stem.title().replace("_", "") + model_name
        if renames:
            degraded.append(
                f"{f.stem}: 同名不同义 {sorted(renames)} → {sorted(renames.values())}"
                "（加模块前缀，引用已重写）")
        for model_name, schema in doc.items():
            body = dict(schema)
            body.pop("title", None)
            body.setdefault("type", "object")
            out_name = renames.get(model_name, model_name)
            if renames:
                body = _rename_refs(body, renames)
            # 同名且同义（pydantic 导出的同一份定义）→ 保留先见者即可
            if out_name in defs:
                continue
            defs[out_name] = {"schema": body, "src": f.stem}
            if "oneOf" in schema:
                degraded.append(f"{out_name}: 含 oneOf，已按联合类型展开")
            if schema.get("additionalProperties"):
                degraded.append(f"{out_name}: 含 additionalProperties，额外字段为 unknown")
    return defs, degraded


def render() -> str:
    defs, degraded = _collect()
    lines = [HEADER]
    lines.append("/* eslint-disable */\n\n")
    if degraded:
        lines.append("/*\n * 生成时记录的退化项（这些位置是 unknown，不是精确类型）：\n")
        for d in degraded[:40]:
            lines.append(f" *   - {d}\n")
        if len(degraded) > 40:
            lines.append(f" *   … 另有 {len(degraded) - 40} 条\n")
        lines.append(" */\n\n")

    lines.append("export namespace Contract {\n")      # 见文件头「为什么用命名空间」
    for name in sorted(defs):
        entry = defs[name]
        body = entry["schema"]
        props = body.get("properties") or {}
        required = set(body.get("required") or [])
        lines.append(f"  /** 来自 contracts/{entry['src']}.json */\n")
        lines.append(f"  export interface {name} {{\n")
        for fname, fschema in props.items():
            opt = "" if fname in required else "?"
            ts = _ts_type(fschema, defs)
            desc = fschema.get("description") or ""
            py_name = fschema.get("title") or ""
            key = fname if fname.isidentifier() else json.dumps(fname)
            comment = ""
            if desc or py_name:
                text = (f"{desc} " if desc else "") + (f"[{py_name}]" if py_name and py_name != fname else "")
                comment = f"    /** {text.strip()} */\n"
            lines.append(comment)
            lines.append(f"    {key}{opt}: {ts}\n")
        lines.append("  }\n\n")
    lines.append("}\n")
    return "".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="生成前端 TS 类型")
    ap.add_argument("--check", action="store_true", help="只校验，不一致退出码 1")
    ap.add_argument("--show", action="store_true", help="打印到 stdout")
    args = ap.parse_args()

    if not SCHEMA_DIR.exists():
        raise SystemExit(f"没有契约 JSON：{SCHEMA_DIR}\n先跑 python docs/generate_contract_schemas.py")

    text = render()
    if args.show:
        print(text)
        return
    if args.check:
        if not OUT.exists():
            print(f"缺少 {OUT}，请运行 python -m scripts.gen_types")
            raise SystemExit(1)
        cur = OUT.read_text("utf-8").replace("\r\n", "\n")
        if cur != text:
            print("types.gen.ts 已过期，请运行：python -m scripts.gen_types")
            raise SystemExit(1)
        print("types.gen.ts 与契约一致")
        return
    OUT.write_text(text, encoding="utf-8")
    n = text.count("export interface ")
    print(f"已写入 {OUT}（{n} 个 interface）")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    main()
    sys.exit(0)
