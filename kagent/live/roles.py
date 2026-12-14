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


def _amount(row: dict) -> float:
    return float(row.get("amount_yi") or row.get("amount") or 0)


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


def assign_roles(
    rows: Iterable[dict],
    *,
    limit_up_of=None,
    seal_of=None,
) -> list[dict]:
    """给一组候选票按规则判定角色，返回**同一批 dict 的浅拷贝 + 角色字段**。

    :param rows: 候选票（``snap["leaders"]`` 之类）。
    :param limit_up_of: ``callable(row) -> bool``，判定是否涨停。缺省读
        ``row["is_limit_up"]``，该字段缺失时按当日涨幅近似推断（见
        :func:`_infer_limit_up`）。
    :param seal_of: ``callable(row) -> str``，取首封时间 ``HH:MM``。缺省读
        ``row["first_seal"]``。
    :return: 每项在原字段基础上加了 ``role`` 与 ``role_reason``，按角色排序。

    同一批票里**龙头只有一个**，但不同题材线可以各有龙头——这正是
    「多个龙头」的正确表达（线内角色见 ``theme_lines.assign_roles``）。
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

    # ① 龙头：涨停且连板最高（同高取成交额最大）
    if ups:
        has_boards = any(_boards(d) > 0 for d in ups)
        top = max(ups, key=lambda d: (_boards(d), _amount(d)))
        if has_boards:
            b = _boards(top)
            basis = f"{b} 连板" if b >= 2 else "首板"
            why = f"涨停中连板最高（{basis}），同高度取成交额最大"
        else:
            why = "连板数据不可得，按成交额最大取涨停最强"
        roles[id(top)] = (LEADER, why)
    elif rest:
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
        d.pop("_up", None)

    items.sort(key=lambda d: (ROLE_ORDER.get(d["role"], 9), -_amount(d)))
    return items


__all__ = ["LEADER", "VANGUARD", "MAIN", "FOLLOWER", "WATCH", "ROLE_ORDER", "assign_roles"]