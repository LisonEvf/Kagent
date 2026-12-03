"""组合层约束（D11-08）：单票上限对了，组合风险仍然可能严重超配。

## 问题

旧实现只有两道约束：单票 ≤ ``MAX_SINGLE_ABS``（20%）、总仓 ≤ ``regime.max_total``。
但**标的之间的相关性没有被考虑**：

    3 只同属「数据中心」的票各开 20% → 总仓 60%，
    可它们同涨同跌，实际风险暴露 ≈ 单票 60%（在极端日就是一次 60% 的方向性下注）。

这正是「凯利算的是单笔、系统评估的是组合」之间的断层。

## 做法

在分配权重之后加一道**板块暴露上限**：

1. 先把每只票映射到「主线」（``hot_concepts`` 的前 N 个概念 / 计划自带的 ``sector``）；
2. 同一主线上所有票的权重之和 ≤ ``SECTOR_CAP × max_total``（默认 70%）；
3. 超出的部分按比例裁掉，**不重新分配给别人**——组合层面宁可少下注；
4. 无板块归属的票按独立的 ``UNKNOWN_GROUP`` 单独成组（不默认与主线相关）。

## 为什么用「主线」而不是「行业」

同一天涨停最多的两个概念常常成分大量重叠（芯片 / 数据中心）。按**概念**分组会
低估相关性；但项目里概念归属是 ``hot_concepts`` 给的统一口径，且已在别处使用，
业界做法也是按「当前主线」控暴露。这里沿用同一口径，并在证据里写明分组依据。

阈值是默认值（``SECTOR_CAP`` / ``MAX_GROUPS``），改动需人工确认（plan §0-5）。
"""

from __future__ import annotations

# 单一主线可占用的最大权重比例（相对总仓预算）
SECTOR_CAP = 0.70
# 最多识别几条主线（与 hot_concepts 的展示口径一致）
MAX_GROUPS = 3
# 无板块归属的票归到这个「虚拟组」
UNKNOWN_GROUP = "__unknown__"

GROUP_LABEL_ALL = "全市场"


def group_of(plan: dict, hot: list[dict] | None = None) -> dict:
    """给一只计划标的找「主线归属」。

    优先级：计划自带 ``sector`` / ``board`` > ``hot_concepts`` 里成分包含该票 > 未归属。

    :return: ``{"group": str, "label": str, "basis": str}``
    """
    code = str(plan.get("code") or "")
    explicit = plan.get("sector") or plan.get("board") or plan.get("theme")
    if explicit:
        return {"group": str(explicit), "label": str(explicit), "basis": "plan.sector"}
    for h in (hot or [])[:MAX_GROUPS]:
        members = h.get("members") or h.get("codes") or []
        if code and code in {str(m) for m in members}:
            return {"group": str(h.get("code") or h.get("name")), "label": str(h.get("name") or ""),
                    "basis": "hot_concepts 成分"}
    return {"group": UNKNOWN_GROUP, "label": "未归属主线", "basis": "无板块归属"}


def apply_sector_cap(
    allocations: list[dict],
    *,
    max_total: float,
    hot: list[dict] | None = None,
    plans: list[dict] | None = None,
    sector_cap: float = SECTOR_CAP,
) -> tuple[list[dict], list[dict]]:
    """对逐票权重施加板块暴露上限，返回 ``(调整后的权重, 裁剪记录)``。

    :param allocations: ``[{"code","name","kelly_pct","weight",...}]``（会被原地补充字段）
    :param max_total: 总仓预算
    :param hot: ``snap["hot_concepts"]``
    :param plans: 原始计划（用来取 sector / code）
    :param sector_cap: 单一主线可占比（相对 ``max_total``）
    :return: ``(allocations, trims)``；``trims`` 逐条说明「谁被裁了多少、为什么」。
    """
    if not allocations:
        return allocations, []
    cap = max(0.0, max_total) * sector_cap
    by_code = {str(p.get("code")): p for p in (plans or [])}

    # 1) 归组
    for a in allocations:
        plan = by_code.get(str(a.get("code"))) or a
        g = group_of(plan, hot)
        a.update({"group": g["group"], "group_label": g["label"], "group_basis": g["basis"]})

    # 2) 逐组裁剪
    groups: dict[str, list[dict]] = {}
    for a in allocations:
        groups.setdefault(a["group"], []).append(a)

    trims: list[dict] = []
    for gid, items in groups.items():
        used = sum(float(a.get("weight") or 0) for a in items)
        if used <= cap + 1e-9 or cap <= 0:
            continue
        scale = cap / used
        for a in items:
            before = float(a.get("weight") or 0)
            after = round(before * scale, 4)
            a["weight"] = after
            a["trimmed_from"] = round(before, 4)
            a["trim_reason"] = (f"主线「{items[0].get('group_label')}」合计 {used:.1%} 超上限 "
                                f"{cap:.1%}（{sector_cap:.0%} × 总仓 {max_total:.0%}）")
            trims.append({"code": a.get("code"), "name": a.get("name"),
                          "group": gid, "before": round(before, 4), "after": after,
                          "reason": a["trim_reason"]})
    return allocations, trims


def summarize_groups(allocations: list[dict]) -> list[dict]:
    """按主线汇总暴露（供 UI「板块暴露」条展示）。"""
    acc: dict[str, dict] = {}
    for a in allocations:
        gid = str(a.get("group") or UNKNOWN_GROUP)
        row = acc.setdefault(gid, {"group": gid,
                                   "label": a.get("group_label") or gid,
                                   "weight": 0.0, "codes": []})
        row["weight"] = round(row["weight"] + float(a.get("weight") or 0), 4)
        row["codes"].append(a.get("code"))
    return sorted(acc.values(), key=lambda r: -r["weight"])