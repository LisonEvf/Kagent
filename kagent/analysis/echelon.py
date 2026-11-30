"""Area 8 §8.3.1：板块内梯队排序引擎。

将板块成分股按连板高度、封板时间、封单强度分为四层梯队。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class EchelonRank(BaseModel):
    code: str
    name: str = ""
    echelon: Literal["leader", "vanguard", "second_tier", "follower"]
    board_count: int = 0
    first_limit_time: str = ""  # 首封时间 HH:MM
    seal_strength: float = 0.0  # 封单强度（封单量/流通盘，0-1）
    sector: str = ""


# 梯队优先级映射（数字越小越靠前）
_ECHELON_ORDER = {
    "leader": 0,
    "vanguard": 1,
    "second_tier": 2,
    "follower": 3,
}


def _seal_strength(member: dict) -> float:
    """计算封单强度 = seal_amount / float_shares，安全处理零值。"""
    seal = member.get("seal_amount", 0.0) or 0.0
    shares = member.get("float_shares", 0.0) or 0.0
    if shares <= 0:
        return 0.0
    val = seal / shares
    # 钳制到 [0, 1]
    return max(0.0, min(1.0, val))


def _parse_time(time_str: str) -> tuple[int, int]:
    """将 HH:MM 解析为 (hour, minute)，无效返回 (99, 99) 排到最后。"""
    if not time_str or not isinstance(time_str, str):
        return (99, 99)
    parts = time_str.strip().split(":")
    if len(parts) != 2:
        return (99, 99)
    try:
        h, m = int(parts[0]), int(parts[1])
        return (h, m)
    except ValueError:
        return (99, 99)


def rank_sector_echelon(
    sector: str,
    members: list[dict],
) -> list[EchelonRank]:
    """板块内梯队排序（纯规则）。

    排序逻辑：
    - leader:     最高连板 + 最早封板 + 封单最强（取1只）
    - vanguard:   连板≥leader-1 或 同日首封前3（不含leader）
    - second_tier:有涨停但连板<leader-1
    - follower:   涨幅>5%但未涨停

    Parameters
    ----------
    sector : str
        板块名称。
    members : list[dict]
        每项至少含: code, change_pct(涨跌幅%), limit_up(bool),
        board_count(int), first_limit_time(str), seal_amount(float),
        float_shares(float)。可选: name。

    Returns
    -------
    list[EchelonRank]
        按 echelon 优先级排序的列表。
    """
    if not members:
        return []

    # ── Step 1: 预处理所有成员 ──────────────────────────────
    processed: list[dict] = []
    for m in members:
        processed.append({
            "code": m.get("code", ""),
            "name": m.get("name", ""),
            "change_pct": float(m.get("change_pct", 0.0)),
            "limit_up": bool(m.get("limit_up", False)),
            "board_count": int(m.get("board_count", 0)),
            "first_limit_time": str(m.get("first_limit_time", "")),
            "seal_amount": float(m.get("seal_amount", 0.0)),
            "float_shares": float(m.get("float_shares", 0.0)),
            "seal_strength": _seal_strength(m),
        })

    # ── Step 2: 分离涨停股与非涨停股 ────────────────────────
    limit_up_stocks = [p for p in processed if p["limit_up"]]
    non_limit_up = [p for p in processed if not p["limit_up"]]

    results: list[EchelonRank] = []

    # ── Step 3: 无涨停股 → 只有 follower ────────────────────
    if not limit_up_stocks:
        for p in non_limit_up:
            if p["change_pct"] > 5.0:
                results.append(EchelonRank(
                    code=p["code"],
                    name=p["name"],
                    echelon="follower",
                    board_count=0,
                    first_limit_time="",
                    seal_strength=p["seal_strength"],
                    sector=sector,
                ))
        # 按涨幅降序排列 follower
        results.sort(key=lambda r: -next(
            (p["change_pct"] for p in non_limit_up if p["code"] == r.code), 0.0
        ))
        return results

    # ── Step 4: 选 leader ───────────────────────────────────
    # 排序键：(-board_count, first_limit_time升序, -seal_strength)
    def _leader_sort_key(p: dict) -> tuple:
        t = _parse_time(p["first_limit_time"])
        return (-p["board_count"], t, -p["seal_strength"])

    limit_up_sorted = sorted(limit_up_stocks, key=_leader_sort_key)
    leader = limit_up_sorted[0]
    leader_board = leader["board_count"]

    results.append(EchelonRank(
        code=leader["code"],
        name=leader["name"],
        echelon="leader",
        board_count=leader["board_count"],
        first_limit_time=leader["first_limit_time"],
        seal_strength=leader["seal_strength"],
        sector=sector,
    ))

    # ── Step 5: 剩余涨停股分 vanguard / second_tier ─────────
    remaining_limit = limit_up_sorted[1:]

    # 找同日首封前3（不含 leader），用于 vanguard 判定
    # 按首封时间升序取前3
    by_first_time = sorted(
        remaining_limit,
        key=lambda p: _parse_time(p["first_limit_time"]),
    )
    early_seal_codes = {p["code"] for p in by_first_time[:3]}

    for p in remaining_limit:
        is_vanguard = False
        # 条件1: 连板 ≥ leader_board - 1
        if leader_board > 0 and p["board_count"] >= leader_board - 1:
            is_vanguard = True
        # 条件2: 同日首封前3
        if p["code"] in early_seal_codes:
            is_vanguard = True

        echelon: Literal["vanguard", "second_tier"] = (
            "vanguard" if is_vanguard else "second_tier"
        )
        results.append(EchelonRank(
            code=p["code"],
            name=p["name"],
            echelon=echelon,
            board_count=p["board_count"],
            first_limit_time=p["first_limit_time"],
            seal_strength=p["seal_strength"],
            sector=sector,
        ))

    # ── Step 6: 非涨停股中涨幅>5% → follower ────────────────
    for p in non_limit_up:
        if p["change_pct"] > 5.0:
            results.append(EchelonRank(
                code=p["code"],
                name=p["name"],
                echelon="follower",
                board_count=0,
                first_limit_time="",
                seal_strength=p["seal_strength"],
                sector=sector,
            ))

    # ── Step 7: 最终排序 ────────────────────────────────────
    # 同梯队内：leader/vanguard/second_tier 按连板降序→封板时间升序→封单降序
    # follower 按涨幅降序
    def _final_sort_key(r: EchelonRank) -> tuple:
        ech_order = _ECHELON_ORDER.get(r.echelon, 99)
        if r.echelon == "follower":
            # follower 内部按 change_pct 降序（从原始数据取）
            cp = next(
                (p["change_pct"] for p in processed if p["code"] == r.code),
                0.0,
            )
            return (ech_order, -cp, "", 0.0)
        t = _parse_time(r.first_limit_time)
        return (ech_order, -r.board_count, t, -r.seal_strength)

    results.sort(key=_final_sort_key)
    return results
