"""题材线（ThemeLine）：按「市场自己的共动结构」划分主线，并在每条线上定角色。

## 为什么需要这一层

旧实现的观察池 L2 是这样造出来的：

```python
"role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)],   # ← 按列表下标
```

也就是说**第 1 名永远是"龙头"**，与它是不是真龙头毫无关系。而 `leaders` 是按
成交额+涨幅排的，盘中排名一变，角色就跟着跳——用户看到的「龙头反复跳」就是这么来的。

更根本的问题：全市场只有一个 `leaders` 列表，于是**只能有一个龙头**。
而真实市场是「芯片的龙头」「机器人的龙头」「新能源车的龙头」各不相同。

## 为什么用共动聚类而不是现成板块

现成概念板块（同花顺/opentdx 分类）是**静态人工分类**：一只票可能同时挂在
十几个概念里，而且分类本身滞后于市场。用户要的是「市场今天把哪些票当成同一个东西」。

所以用 HIST 同源方法：成交额前 N 的 90 日**残差收益**（去市场均值）做相关，
阈值图连通分量切簇。

## 为什么必须按簇大小过滤（实测教训）

在 2026-12-08 的真实数据上跑过：阈值 0.55 切出 51 个类，但**最大的两个是
74 只和 58 只**，内容是「科技成长」和「大票蓝筹」——这不是题材，是**市值风格因子**。
残差相关捕捉的是"资金一起进出的节奏"，而节奏主要被风格主导。

所以必须有大小区间：`MIN_SIZE=6`（<6 视为噪声碎片）到 `MAX_SIZE=50`
（>50 视为风格类，丢弃）。相关分布的中位数是 -0.027，说明大部分票互不共动，
能自然落进这个区间的才是真题材。

## 角色规则（按规则算，不按位置）

| 角色 | 判定 |
|---|---|
| 龙头 | 该线内涨停且**连板最高**（同高取成交额最大） |
| 先锋 | 该线内**最早封板**的非龙头（封板时间取不到时退化为涨幅最高） |
| 中军 | 该线内**市值最大且未涨停**（承接大资金的那只） |
| 跟风 | 该线内其余涨停股 |

同一只票在不同线里可以是不同角色，这正是「多个龙头」的正确表达。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 簇大小区间。上限 40（原定 50）：实测 49 只那个簇是"大票风格类"
# （平安银行/美的/TCL/工商银行），不是题材。真题材实测在 10~18 只，
# 所以 40 留出足够余量、又能把风格巨类挡在门外。
MIN_SIZE = 6
MAX_SIZE = 40

# 共动阈值。
#
# 实测（2026-12-08，成交额前 200，90 日残差收益）的相关分布：
#   mean -0.004 / p50 -0.025 / p90 0.381 / p99 0.826
# 即：绝大多数票互不共动，只有约 1% 的配对真的很像。所以阈值必须取在 p90 之上，
# 0.6 是实测能切出「6~50 只」粒度的一档（0.55 会出 72/54 只的巨类）。
MIN_CORR = 0.60

# 连通分量有**链式传递**问题：A~B、B~C 但 A≁C 也会连成一片，
# 于是两个不相干题材被并成一个巨类。这里额外要求簇的**平均相关**达标。
#
# 门槛怎么定的（2026-12-08 实测，min_corr=0.60 下的所有候选簇）：
#   size=18 cohesion=0.488 → 半导体设备（北方华创/中微/拓荆…）✅ 真题材
#   size=14 cohesion=0.566 → 光模块（中际旭创/新易盛/天孚…）  ✅ 真题材
#   size=10 cohesion=0.552 → PCB 覆铜板（沪电/深南/生益…）     ✅ 真题材
#   size=49 cohesion=0.509 → 平安银行/美的/TCL（大票风格）      ❌ 靠大小过滤掉
# 真题材的凝聚度落在 0.48~0.57，所以门槛取 0.45（只挡极松散的链式伪簇），
# 主要靠**簇大小**区分题材与风格。曾经把门槛设成 0.62，结果把真题材全砍掉了。
MIN_COHESION = 0.45

#: 线内中军的最低成交额（亿元）。中军 = 线内未涨停且成交额最大的成员，
#: 但这个「最大」必须达标；否则宁可不设。与中军蓄势模板的 2 亿门槛同量级。
MAIN_MIN_AMOUNT_YI = 2.0
# 带动效应最低门槛：线内至少 3 只涨停（龙头 + ≥2 只同排/跟风）。
# 只有 1–2 只涨停的线，没有「带动」可确认，不设龙头。
LINE_LEADER_MIN_LIMIT_UPS = 3

# 聚类窗口（交易日）
WINDOW = 90

# 候选池大小（成交额前 N）
POOL_N = 200

# 主题线命名缓存上限
MAX_NAME_CACHE = 300


@dataclass
class Role:
    """一只票在某条题材线里的角色。"""

    code: str
    name: str
    role: str            # 龙头 / 先锋 / 中军 / 跟风
    chg: float = 0.0
    amount_yi: float = 0.0
    boards: int = 0      # **连板数**（1=首板，2=二连板…）；0=未涨停
    is_limit_up: bool = False
    mv_yi: float = 0.0
    first_seal: str = ""  # 首次封板时间 HH:MM:SS（取不到为空）
    reason: str = ""      # 为什么是它（给人看的判定依据）

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code, "name": self.name, "role": self.role,
            "chg": self.chg, "amount_yi": self.amount_yi, "boards": self.boards,
            "is_limit_up": self.is_limit_up, "mv_yi": self.mv_yi,
            "first_seal": self.first_seal, "reason": self.reason,
        }


@dataclass
class ThemeLine:
    """一条题材线 = 一簇共动股票 + 它们的角色 + 一个名字。"""

    line_id: str
    codes: list[str]
    chg: float = 0.0              # 该线平均涨幅（成分股等权）
    limit_up_n: int = 0           # 该线涨停家数
    amount_yi: float = 0.0        # 该线成交额合计
    max_boards: int = 0           # 该线最高**连板数**（1=首板, 2=二连板…）
    cohesion: float = 0.0         # 簇内平均相关（"这条线有多像一条线"）
    name: str = ""                # LLM 自动命名，可被人工覆盖
    named_by: str = ""            # llm / fallback / manual
    roles: list[Role] = field(default_factory=list)
    # 该线**全部**成分（含未入选角色的），按涨幅降序；UI 成员列表用
    members: list[Role] = field(default_factory=list)
    stability: float | None = 0.0  # 稳定性 0~1；None=历史不足/待确认
    stability_note: str = ""
    # ok / no_limit_up / first_board_only（仅首板） /
    # insufficient_followthrough（涨停不足3只，无带动）/ unknown
    leader_status: str = "unknown"
    low_confidence: bool = False

    @property
    def leader(self) -> Role | None:
        return next((r for r in self.roles if r.role == "龙头"), None)

    @property
    def leaders(self) -> list[Role]:
        """线内龙头（最高板可能并列；每条都带 line_id/scope 在 to_dict 中）。"""
        return [r for r in self.roles if r.role == "龙头"]

    def to_dict(self) -> dict[str, Any]:
        def _role_dict(r: Role) -> dict[str, Any]:
            d = r.to_dict()
            d["line_id"] = self.line_id
            d["role_scope"] = "line"
            if r.role == "龙头":
                d["role_label"] = "线内龙头"
            return d

        role_items = [_role_dict(r) for r in self.roles]
        leader_items = [r for r in role_items if r["role"] == "龙头"]
        return {
            "line_id": self.line_id,
            "name": self.name,
            "named_by": self.named_by,
            "codes": self.codes,
            "chg": round(self.chg, 2),
            "limit_up_n": self.limit_up_n,
            "amount_yi": round(self.amount_yi, 2),
            "max_boards": self.max_boards,
            "cohesion": round(self.cohesion, 3),
            "stability": (round(self.stability, 3)
                          if self.stability is not None else None),
            "stability_note": self.stability_note,
            "low_confidence": bool(self.low_confidence),
            "leader_status": self.leader_status,
            "roles": role_items,
            "members": [m.to_dict() for m in self.members],
            "leader": leader_items[0] if leader_items else None,
            "leaders": leader_items,
            "leader_scope": "line",
        }


# ---------------------------------------------------------------- 聚类


def cluster_codes(
    returns: dict[str, list[float]],
    *,
    min_corr: float = MIN_CORR,
    min_size: int = MIN_SIZE,
    max_size: int = MAX_SIZE,
    min_cohesion: float = MIN_COHESION,
) -> list[tuple[list[str], float]]:
    """残差收益 → 相关矩阵 → 阈值图连通分量。返回 ``[(codes, 簇内平均相关)]``。

    纯 Python 实现（不引入 scipy 依赖）：阈值图 + 并查集，与 HIST 在无 scipy
    时的降级路径一致。

    三道过滤，缺一不可（都是实测踩出来的）：

    1. ``min_corr``：边的门槛。阈值图对阈值极其敏感——0.55 时两个巨类
       （72/54 只）吃掉大半股票，6~50 只的"正中间"几乎不存在。
    2. ``max_size / min_size``：把**风格巨类**（>50 只，实为市值/成长风格因子）
       与**噪声碎片**（<6 只，常是两个不相干的票凑巧同涨）都挡在门外。
    3. ``min_cohesion``：连通分量有**链式传递**——A~B、B~C 但 A≁C 也会连成一片。
       所以再看簇内平均相关，松散的"名义簇"直接丢弃。
    """
    import math

    codes = sorted(c for c, r in returns.items() if len(r) >= 20)
    if len(codes) < min_size:
        return []
    n = len(codes)
    # 标准化（均值已在取数端去掉了市场均值，这里只做尺度归一）
    norm: list[list[float]] = []
    for c in codes:
        r = returns[c]
        m = sum(r) / len(r)
        var = sum((x - m) ** 2 for x in r) / max(1, len(r) - 1)
        sd = math.sqrt(var) or 1e-12
        norm.append([(x - m) / sd for x in r])

    length = min(len(v) for v in norm)
    norm = [v[:length] for v in norm]

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # 相关矩阵 + 边
    corr = [[0.0] * n for _ in range(n)]
    for i in range(n):
        vi = norm[i]
        for j in range(i + 1, n):
            vj = norm[j]
            s = sum(x * y for x, y in zip(vi, vj)) / length
            s = max(-1.0, min(1.0, s))
            corr[i][j] = corr[j][i] = s
            if s >= min_corr:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    out: list[tuple[list[str], float]] = []
    for idxs in groups.values():
        if not (min_size <= len(idxs) <= max_size):
            continue          # ← 风格巨类(>50) 与噪声碎片(<6) 在这里被挡掉
        vals = [corr[i][j] for a, i in enumerate(idxs) for j in idxs[a + 1:]]
        cohesion = sum(vals) / len(vals) if vals else 0.0
        if cohesion < min_cohesion:
            continue          # ← 链式传递凑出来的"名义簇"，实质松散
        out.append(([codes[i] for i in idxs], cohesion))
    out.sort(key=lambda t: (-len(t[0]), -t[1]))
    return out


# ---------------------------------------------------------------- 角色


def assign_roles(
    codes: list[str],
    rows_by_code: dict[str, dict],
    boards_by_code: dict[str, int] | None = None,
    seal_by_code: dict[str, str] | None = None,
) -> list[Role]:
    """在一条题材线内按**规则**判定角色（不按列表位置）。

    同一只票在不同线里可以是不同角色——这正是「多个龙头」的正确表达。

    **输入回退（P0-3 修复）**：``boards_by_code`` / ``seal_by_code`` 是外部
    补齐的事实，但它们**可能根本没被传**（概念线、测试、预热任务都可能不传）。
    此前缺失时一律按「首板/无封板时间」处理，于是连板 2 的票被当成首板、
    「先锋」永远退化成「涨幅次高」——2026-12-14 实测 5 只涨停股 boards 全 0、
    first_seal 全空，角色于是又回到成交额序。现在优先用行内自带的事实，
    外部字典只做覆盖；两边都没有时才如实降级。
    """
    boards_by_code = boards_by_code or {}
    seal_by_code = seal_by_code or {}

    def _row_boards(key: str) -> int:
        try:
            return int(r.get(key) or 0)          # type: ignore[union-attr]
        except (TypeError, ValueError):
            return 0

    members: list[dict] = []
    for c in codes:
        r = rows_by_code.get(c)
        if not r:
            continue
        is_up = bool(r.get("is_limit_up"))
        if c in boards_by_code:
            boards = int(boards_by_code.get(c) or 0)
        else:
            # W3：没连板事实就记 0/未知，不能把每只涨停都默认「首板」来造龙头。
            boards = (_row_boards("boards") or 0) if is_up else 0
        seal = seal_by_code.get(c) or str(r.get("first_seal") or "")
        mv = r.get("mv_yi")
        if mv is None and r.get("total_market_cap_ab") is not None:
            mv = float(r.get("total_market_cap_ab") or 0) / 1e8
        amount_val = float(r.get("amount") or 0)
        amount_yi_val = float(r.get("amount_yi") or 0) or amount_val / 1e8
        members.append({
            "code": c,
            "name": str(r.get("name") or ""),
            "chg": float(r.get("chg") or 0),
            "amount": amount_val,
            "amount_yi": amount_yi_val,
            "is_limit_up": is_up,
            "mv_yi": float(mv or 0),
            # 连板数：1=首板。未涨停记 0；涨停就有至少 1 板。
            "boards": boards if is_up else 0,
            "first_seal": seal,
        })
    if not members:
        return []

    ups = [m for m in members if m["is_limit_up"]]
    rest = [m for m in members if not m["is_limit_up"]]

    roles: dict[str, Role] = {}

    # ① 线内龙头：**实际连板≥2**的最高板中，**只取一只**（同板最早封板→成交额→code）。
    # 还需要「带动效应」：线内至少 3 只涨停（龙头 + 至少 2 只同排/跟风）。
    # 首板不是连板：最高只有 1 板时不设龙头；1–2 只涨停也不叫龙头。
    leaders: list[dict] = []
    if ups:
        from kagent.live.roles import LEADER_MIN_BOARDS, is_leader_candidate

        eligible = [m for m in ups
                    if m["boards"] >= LEADER_MIN_BOARDS
                    and is_leader_candidate(
                        {**m, "amount": m.get("amount_yi", 0) * 1e8})]
        top_boards = max((m["boards"] for m in eligible), default=0)
        if top_boards >= LEADER_MIN_BOARDS and len(ups) >= LINE_LEADER_MIN_LIMIT_UPS:
            ranked = [m for m in eligible if m["boards"] == top_boards]
            ranked.sort(key=lambda m: (
                (0, m["first_seal"]) if m["first_seal"] else (1, ""),
                -m["amount_yi"], m["code"],
            ))
            # 每个题材只能有一个龙头：同为最高板时，只取最先封板那只；
            # 不能因为同板并列就把整条线都标成龙头。
            leaders = ranked[:1]
            for m in leaders:
                n_note = (f"，同板 {len(ranked)} 只中首封最早" if len(ranked) > 1 else "")
                roles[m["code"]] = Role(
                    code=m["code"], name=m["name"], role="龙头",
                    chg=m["chg"], amount_yi=m["amount_yi"], boards=m["boards"],
                    is_limit_up=True, mv_yi=m["mv_yi"], first_seal=m["first_seal"],
                    reason=(f"本线最高 {m['boards']} 连板{n_note}；"
                            f"线内涨停 {len(ups)} 家（≥{LINE_LEADER_MIN_LIMIT_UPS}，按首封→成交额取首只）"),
                )

    # ② 先锋：最早封板的非龙头（封板时间缺失时取涨幅次高）
    candidates = [m for m in ups if m["code"] not in roles]
    if candidates:
        timed = [m for m in candidates if m["first_seal"]]
        if timed:
            pick = min(timed, key=lambda m: m["first_seal"])
            why = f"本线最早封板 {pick['first_seal']}"
        else:
            pick = max(candidates, key=lambda m: m["chg"])
            why = "封板时间不可得，取涨幅次高者为先锋"
        roles[pick["code"]] = Role(
            code=pick["code"], name=pick["name"], role="先锋",
            chg=pick["chg"], amount_yi=pick["amount_yi"], boards=pick["boards"],
            is_limit_up=True, mv_yi=pick["mv_yi"], first_seal=pick["first_seal"],
            reason=why,
        )

    # ③ 中军：线内未涨停、成交额最大，且必须达到最低门槛（不再用市值）。
    big = [m for m in rest if m["code"] not in roles]
    big = [m for m in big if m["amount_yi"] >= MAIN_MIN_AMOUNT_YI]
    if big:
        pick = max(big, key=lambda m: (m["amount_yi"], m["code"]))
        roles[pick["code"]] = Role(
            code=pick["code"], name=pick["name"], role="中军",
            chg=pick["chg"], amount_yi=pick["amount_yi"],
            is_limit_up=False, boards=0, mv_yi=pick["mv_yi"],
            reason=(f"本线未涨停中成交额最大（{pick['amount_yi']:.1f}亿"
                    f"≥{MAIN_MIN_AMOUNT_YI:g}亿）"),
        )

    # ④ 跟风：其余涨停股
    for m in ups:
        if m["code"] in roles:
            continue
        roles[m["code"]] = Role(
            code=m["code"], name=m["name"], role="跟风",
            chg=m["chg"], amount_yi=m["amount_yi"], boards=m["boards"],
            is_limit_up=True, mv_yi=m["mv_yi"], first_seal=m["first_seal"],
            reason="本线其余涨停股",
        )

    order = {"龙头": 0, "先锋": 1, "中军": 2, "跟风": 3}
    leader_roles = [r for r in roles.values() if r.role == "龙头"]
    other_roles = sorted((r for r in roles.values() if r.role != "龙头"),
                         key=lambda r: (order.get(r.role, 9), -r.chg))
    return leader_roles + other_roles


# ---------------------------------------------------------------- 稳定性


def compute_stability(
    history: list[list[list[str]]], code: str
) -> tuple[float | None, str]:
    """一条线的稳定性：最近 N 次快照里，``code`` 有多少次与它同簇。

    :param history: 最近几次快照的簇列表（每次是若干 ``codes`` 列表）
    :param code: 本条线的代表股

    稳定性低 → 这条"线"可能只是今天凑巧一起涨，UI 上标「题材待确认」，
    避免跟着一条噪声线做决策。
    """
    if not history:
        # W3：没有历史就不知道是否稳定。0.5 会被 UI 当成「中等稳定」，
        # 也会被风格切换当成有把握的新主线——缺数据必须是 None。
        return None, "历史不足，稳定性待确认"
    hits = 0
    for clusters in history[-5:]:
        for cl in clusters:
            if code in cl:
                hits += 1
                break
    score = hits / min(5, len(history[-5:]))
    if score >= 0.8:
        return score, "近 5 次快照稳定同簇"
    if score >= 0.5:
        return score, "近 5 次部分同簇，题材尚在形成"
    return score, "题材待确认（近期簇不稳定）"
