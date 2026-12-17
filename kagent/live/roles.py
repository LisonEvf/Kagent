"""观察池角色（role）：按**规则**判定，不按列表位置。

## 为什么单独抽出来

观察池 L2 旧实现是这一行：

```python
"role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)]   # ← 按列表下标
```

也就是说「第 1 名永远是龙头」，与它是不是真龙头毫无关系。
而 `snap["leaders"]` 是按**成交额**降序排的，于是**盘中成交额排名一变，
角色就跟着跳**——用户反馈的「龙头反复跳」就是这么来的。

`live/theme_lines.py` 早就按规则判过角色（龙头=线内连板最高），并且模块
文档里点名批评过这种按下标发角色的写法；但那只修了题材线，观察池还是老写法。
本模块把同一条规则抽出来给观察池用，两边从此**同一口径**。

## 规则

| 角色 | 判定 |
|---|---|
| 龙头 | 涨停且**连板最高**（同高取成交额最大）；无连板数据时退化为成交额最大 |
| 先锋 | 其余涨停股中**最早封板**的（无封板时间时取涨幅最高） |
| 中军 | 未涨停中**成交额最大**的（承接大资金那只） |
| 跟风 | 其余涨停股 |
| 观察 | 其余未涨停票 |

`role_reason` 写明判定依据，让用户能看懂「为什么它是龙头」——
**「为什么」和「是不是」一样重要**。

## 边界

- 连板数据（`boards`）由快照侧提供；缺失时**不假装知道**，退化为成交额口径
  并在 `role_reason` 里写明「连板数据不可得」，而不是默默当首板。
"""

from __future__ import annotations

from typing import Iterable

LEADER = "龙头"
VANGUARD = "先锋"
MAIN = "中军"
FOLLOWER = "跟风"
WATCH = "观察"

ROLE_ORDER = {LEADER: 0, VANGUARD: 1, MAIN: 2, FOLLOWER: 3, WATCH: 4}
ROLE_DEFINITION_VERSION = "strength-roles-v1.2"
ROLE_SCOPE_MARKET = "market_emotion"
ROLE_SCOPE_LINE = "line"
# 首板不是「连板」。最高板只有 1 板时不能把同板涨停全都叫龙头。
LEADER_MIN_BOARDS = 2


def _amount(row: dict) -> float:
    return float(row.get("amount_yi") or row.get("amount") or 0)


def _amount_yi(row: dict) -> float:
    """统一成亿元，供展示/门槛；没有 amount_yi 才从 amount 换算。"""
    try:
        got = float(row.get("amount_yi") or 0)
        if got > 0:
            return got
    except (TypeError, ValueError):
        pass
    try:
        return float(row.get("amount") or 0) / 1e8
    except (TypeError, ValueError):
        return 0.0


def _boards(row: dict) -> int:
    try:
        return int(row.get("boards") or 0)
    except (TypeError, ValueError):
        return 0


def _infer_limit_up(row: dict) -> bool:
    """``is_limit_up`` 缺失时的兜底：按当日涨幅是否达到分板涨停幅判定。

    为什么需要兜底：``snap["leaders"]`` 旧版本没有这个字段，上游还有
    若干调用方（历史快照、测试 fixture）传的是精简行。没有它，涨停股会
    被当成非涨停 → 角色全变成「中军/观察」（宁可退化也不能全错）。

    ⚠️ 这是**近似**（按涨幅比涨停幅，容差 0.05pct），只在缺字段时用；
    有 ``is_limit_up`` 时以它为准（那个是拿收盘价与交易所涨停价比出来的）。
    """
    from kagent.data.limit_rules import true_limit_pct

    try:
        # true_limit_pct 返回**小数**（0.2 = 20%），这里换成百分数与 chg 同量纲
        cap = float(true_limit_pct(str(row.get("code") or ""),
                                   str(row.get("name") or ""))) * 100.0
    except Exception:  # noqa: BLE001 - 判不出涨停幅就按主板 10%
        cap = 10.0
    try:
        chg = float(row.get("chg") or 0.0)
    except (TypeError, ValueError):
        return False
    return chg >= cap - 0.05


def _is_st_or_bj(row: dict) -> bool:
    """市场情绪龙头的排除条件：ST/*ST、北交所。"""
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    if row.get("is_bj") or code.startswith(("4", "8", "92")):
        return True
    if row.get("is_st"):
        return True
    try:
        from kagent.data.limit_rules import is_st

        return bool(is_st(name))
    except Exception:  # noqa: BLE001
        return "ST" in name.upper()


def _seal_of(row: dict, seal_by_code: dict | None = None) -> str:
    code = str(row.get("code") or "")
    return str((seal_by_code or {}).get(code) or row.get("first_seal") or "").strip()


def _seal_rank(value: str) -> tuple[int, str]:
    """首封时间早→晚；取不到时间的排最后（0=有值，1=缺）。"""
    return (0, value) if value else (1, "")


def _eligible_limit_up(row: dict, boards_by_code: dict | None = None) -> tuple[bool, int]:
    """(是否是可用于市场情绪龙头的涨停票, 实际连板数)。缺连板=不可确认。"""
    if not is_leader_candidate(row) or not bool(row.get("is_limit_up")):
        return False, 0
    code = str(row.get("code") or "")
    b = _boards(row)
    if boards_by_code is not None and code in boards_by_code:
        try:
            b = int(boards_by_code.get(code) or 0)
        except (TypeError, ValueError):
            b = 0
    return (b >= LEADER_MIN_BOARDS), b


def is_leader_candidate(row: dict) -> bool:
    """共同排除项（市场/线内龙头同一口径）：ST、北交、无成交/无有效行情。"""
    if _is_st_or_bj(row):
        return False
    if _amount_yi(row) <= 0:
        return False
    try:
        if row.get("close") is not None and float(row.get("close") or 0) <= 0:
            return False
    except (TypeError, ValueError):
        return False
    return True


def market_emotion_leaders(
    rows: Iterable[dict],
    *,
    boards_by_code: dict | None = None,
    seal_by_code: dict | None = None,
) -> list[dict]:
    """全市场**情绪龙头**：实际连板（≥2板）最高，最高板全部并列。

    规则合同见 ``docs/STRENGTH_ROLE_ONTOLOGY.md``。与旧 ``assign_roles`` 的局部池
    「取一个成交额最大」不同：这里没有成交额截断，也不用涨幅最高者冒充。
    无涨停/无连板事实 → ``[]``；返回每项都是原行的浅拷贝，带 role/role_reason。
    """
    eligible: list[tuple[dict, int]] = []
    for r in rows or []:
        ok, b = _eligible_limit_up(r, boards_by_code)
        if ok:
            eligible.append((r, b))
    if not eligible:
        return []
    top_boards = max(b for _, b in eligible)
    top = [(r, b) for r, b in eligible if b == top_boards]
    top.sort(key=lambda rb: (
        _seal_rank(_seal_of(rb[0], seal_by_code)),
        -_amount_yi(rb[0]), str(rb[0].get("code") or ""),
    ))
    n = len(top)
    out: list[dict] = []
    for i, (row, b) in enumerate(top, 1):
        d = dict(row)
        concept_names = row.get("boards") if isinstance(row.get("boards"), list) else None
        d["boards"] = b
        if concept_names is not None:
            d["board_names"] = concept_names
        d["first_seal"] = _seal_of(row, seal_by_code)
        d["amount_yi"] = _amount_yi(row)
        if d.get("main_net_yi") is None and d.get("main_net") is not None:
            try:
                d["main_net_yi"] = round(float(row["main_net"]) / 1e8, 2)
            except (TypeError, ValueError):
                pass
        d["role"] = LEADER
        d["role_scope"] = ROLE_SCOPE_MARKET
        d["role_label"] = "市场情绪龙头"
        d["role_reason"] = (
            f"全市场可交易涨停池最高 {b} 连板（≥{LEADER_MIN_BOARDS}板）"
            + (f"（{n} 只并列；同板按首封时间→成交额排序）" if n > 1 else "")
        )
        d["leader_rank"] = i
        out.append(d)
    return out


def resolve_market_leaders(snap: dict) -> list[dict]:
    """从快照取市场情绪龙头（新字段优先；旧测试 fixture 回退到 leaders 列表）。"""
    if "market_emotion_leaders" in (snap or {}):
        return list(snap.get("market_emotion_leaders") or [])
    return market_emotion_leaders((snap or {}).get("leaders") or [])


def assign_roles(
    rows: Iterable[dict],
    *,
    limit_up_of=None,
    seal_of=None,
    leader_codes: Iterable[str] | None = None,
) -> list[dict]:
    """给一组候选票按规则判定角色，返回**同一批 dict 的浅拷贝 + 角色字段**。

    :param rows: 候选票（``snap["leaders"]`` 之类）。
    :param limit_up_of: ``callable(row) -> bool``，判定是否涨停。缺省读
        ``row["is_limit_up"]``，该字段缺失时按当日涨幅近似推断（见
        :func:`_infer_limit_up`）。
    :param seal_of: ``callable(row) -> str``，取首封时间 ``HH:MM``。缺省读
        ``row["first_seal"]``。
    :param leader_codes: 已由**全市场涨停池**判定出的 ``market_emotion_leaders``
        code 集合。给定时只认这批龙头，不再从传入的局部观察名单里另选一个
        「龙头」。W3 的观察池必须显式传它；隐藏默认路径只留给纯局部测试。
    :return: 每项在原字段基础上加了 ``role`` / ``role_reason`` / ``role_scope``，
        按角色排序。

    W3 起：最高连板可以**并列**（最高板全部为龙头）；无连板事实时不再用成交额
    最大者冒充龙头。``role_scope`` 区分 ``market_emotion``（显式全市场）与
    ``local_pool``（只在这批局部候选里成立，仅供兼容/测试）。
    """
    if limit_up_of is None:
        def limit_up_of(r: dict) -> bool:
            v = r.get("is_limit_up")
            return _infer_limit_up(r) if v is None else bool(v)

    seal_of = seal_of or (lambda r: str(r.get("first_seal") or ""))

    items: list[dict] = []
    for r in rows:
        d = dict(r)
        d["_up"] = bool(limit_up_of(r))
        items.append(d)
    if not items:
        return []

    ups = [d for d in items if d["_up"]]
    rest = [d for d in items if not d["_up"]]
    roles: dict[int, tuple[str, str]] = {}

    # ① 龙头：最高板≥2且并列保留。全市场观察池显式传 leader_codes；否则仅是局部池。
    explicit = leader_codes is not None
    allowed = {str(c) for c in (leader_codes or [])}
    leads: list[dict] = []
    if ups and explicit:
        leads = [d for d in ups if str(d.get("code") or "") in allowed
                 and _boards(d) >= LEADER_MIN_BOARDS]
    elif ups:
        top_boards = max((_boards(d) for d in ups), default=0)
        if top_boards >= LEADER_MIN_BOARDS:
            leads = [d for d in ups if _boards(d) == top_boards]
            leads.sort(key=lambda d: (
                _seal_rank(seal_of(d)), -_amount_yi(d), str(d.get("code") or "")
            ))
    for d in leads:
        if explicit:
            why = str(d.get("role_reason") or "全市场情绪龙头：最高连板（全市场涨停池口径）")
        else:
            b = _boards(d)
            why = (f"局部池中涨停最高（{b} 连板）"
                   + (f"，{len(leads)} 只并列" if len(leads) > 1 else ""))
        roles[id(d)] = (LEADER, why)
    if not ups and rest:
        # 一个涨停都没有（盘中早段/弱市）：取涨幅最高者为「观察」，
        # 不冒用「龙头」这个称呼——没有涨停就没有可确认的龙头。
        top = max(rest, key=lambda d: (float(d.get("chg") or 0), _amount(d)))
        roles[id(top)] = (WATCH, "无涨停，取涨幅最高者为观察")

    # ② 先锋：其余涨停股中最早封板的（无封板时间取涨幅最高）
    cands = [d for d in ups if id(d) not in roles]
    if cands:
        timed = [d for d in cands if seal_of(d)]
        if timed:
            pick = min(timed, key=seal_of)
            why = f"涨停中最早封板 {seal_of(pick)}"
        else:
            pick = max(cands, key=lambda d: float(d.get("chg") or 0))
            why = "封板时间不可得，取涨停中涨幅最高者为先锋"
        roles[id(pick)] = (VANGUARD, why)

    # ③ 中军：未涨停中成交额最大（承接大资金）
    big = [d for d in rest if id(d) not in roles]
    if big:
        pick = max(big, key=_amount)
        roles[id(pick)] = (MAIN, f"未涨停中成交额最大（{_amount(pick):.1f} 亿），承接大资金")

    for d in items:
        role, why = roles.get(id(d), (FOLLOWER if d["_up"] else WATCH,
                                      "其余涨停股" if d["_up"] else "非涨停候补"))
        d["role"] = role
        d["role_reason"] = why
        if role == LEADER:
            d["role_scope"] = ROLE_SCOPE_MARKET if explicit else "local_pool"
            d["role_label"] = "市场情绪龙头" if explicit else "局部池角色（非全市场龙头）"
        else:
            d["role_scope"] = "local_pool"
        d.pop("_up", None)

    items.sort(key=lambda d: (ROLE_ORDER.get(d["role"], 9), -_amount(d)))
    return items


__all__ = [
    "LEADER", "VANGUARD", "MAIN", "FOLLOWER", "WATCH", "ROLE_ORDER",
    "ROLE_DEFINITION_VERSION", "ROLE_SCOPE_MARKET", "ROLE_SCOPE_LINE",
    "LEADER_MIN_BOARDS",
    "assign_roles", "market_emotion_leaders", "resolve_market_leaders",
    "is_leader_candidate",
]
