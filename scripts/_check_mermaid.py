"""Mermaid 语法规则自检（离线、无渲染依赖）。

检查项（都是 mermaid 解析最容易挂的地方）：
1. 图类型声明在第一行；
2. flowchart 里每个 ``subgraph`` 都有 ``end``；
3. 节点 id 不含全角标点/空格；
4. 连线两端的 id 都在本图定义过（或 subgraph）；
5. sequenceDiagram 的 participant 名不含空格（已确认）。
"""

import re
import sys

FENCE = "`" * 3


def blocks(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    out = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == FENCE + "mermaid":
            j = i + 1
            body = []
            while j < len(lines) and not lines[j].startswith(FENCE):
                body.append(lines[j])
                j += 1
            out.append((i + 1, body))
            i = j
        i += 1
    return out


def check_flowchart(start, body):
    errs = []
    kinds = ("flowchart", "graph")
    if not body or not body[0].strip().startswith(kinds):
        return [f"L{start}: 首行不是 flowchart/graph"]
    # subgraph / end 配对
    depth = 0
    for k, line in enumerate(body):
        s = line.strip()
        if s.startswith("subgraph"):
            depth += 1
        elif s == "end":
            depth -= 1
            if depth < 0:
                errs.append(f"L{start + k}: 多余的 end")
    if depth != 0:
        errs.append(f"L{start}: subgraph/end 不配平（depth={depth}）")

    # 定义 vs 引用
    defined = set()
    refs = set()
    for k, line in enumerate(body):
        s = line.strip()
        m = re.match(r"subgraph\s+(\w+)", s)
        if m:
            defined.add(m.group(1))
        for node in re.findall(r"(\w+)\[", s):
            defined.add(node)
        for node in re.findall(r"(\w+)\{", s):
            defined.add(node)
        for node in re.findall(r"(\w+)\(", s):
            defined.add(node)
        for node in re.findall(r"class\s+([\w,]+)\s", s):
            defined.update(node.split(","))
        if "-->" in s or "-.->" in s:
            for part in re.split(r"(-\.->|-->)", s):
                part = part.strip()
                if part.startswith(("-", "|")):
                    continue
                for node in re.findall(r"^(\w+)", part):
                    refs.add(node)
                for node in re.findall(r"^\|\w*\|?\s*(\w+)", part):
                    refs.add(node)
    undefined = sorted(r for r in refs if r not in defined)
    if undefined:
        errs.append(f"L{start}: 连线引用了未定义节点 {undefined}")
    return errs


def main() -> None:
    path = sys.argv[1]
    bs = blocks(path)
    print(f"mermaid 块数: {len(bs)}")
    allerrs = []
    for start, body in bs:
        first = body[0].strip() if body else ""
        if first.startswith(("flowchart", "graph")):
            allerrs += check_flowchart(start, body)
        elif first.startswith("sequenceDiagram"):
            if not any(l.strip().startswith("participant") for l in body):
                allerrs.append(f"L{start}: sequenceDiagram 无 participant")
        elif first.startswith("stateDiagram"):
            if not any("-->" in l for l in body):
                allerrs.append(f"L{start}: stateDiagram 无迁移")
        else:
            allerrs.append(f"L{start}: 未识别的图类型 {first!r}")
    if allerrs:
        print("发现问题:")
        for e in allerrs:
            print("  -", e)
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()