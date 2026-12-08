"""可执行性（actionability）：买点价格现在到底能不能成交。

## 为什么需要这一层

2026-12-02 收盘，行动台给出三个买点（华胜天成 26.05–26.97 / 拓维信息 30.55–31.62 /
润和软件 43.74–45.28），用户的实际反馈是：**「都是涨停票，无法买入」**。

原因是买点公式写的是「今收 ±3%」，而三只票里有两只当天收盘就是涨停价
（20cm 的润和软件收 43.96，涨停价 47.65，贴着 20cm 上沿走）。涨停股次日
**竞价一字 / 秒板**是常态，「回到区间里」只在小概率下发生；用户照计划挂单，
结果是一整天买不到，而系统把它记成「计划未执行」。

更糟的是：即使真买到了涨停价，下一笔买点的盈亏比也已经崩了——
同一条「2R 目标」在涨停附近往往意味着次日就要冲 20cm。

所以，在谈「买什么、买多少」之前，必须先回答：

1. 这首票今天是否已经封死（``SEALED``）——**追不进去，也不该追**；
2. 如果没封死，是放过量的换手板（可等回踩）还是一字板（不可追）；
3. 这个计划标的本身是不是已经涨到没有性价比（``EXPENSIVE``）；
4. 市场里有没有**同板块、但还没涨停、量价健康**的替代票（``substitutes``）。

对应外部研究，这条规则等于 Mark Minervini 的「不要在延伸段买入」与
William O'Neil 的「只在枢轴点买入」的 A 股落地版本：涨停价进场 = 在延伸段买入。

## 判定口径（纯规则，全部可追溯到字段）

| 档位 | 含义 | 依据 |
|---|---|---|
| ``SEALED`` | 今天收在涨停且封单未撤 | 现价 = 涨停价 且 买一量 > 0 |
| ``ONE_WORD`` | 一字板（开=高=低=收 且收在涨停） | 需要日 K |
| ``LIMIT_UP_OPEN`` | 涨停过但开板了 | 盘中高 = 涨停价 但收盘 < 涨停价 |
| ``EXTENDED`` | 未涨停但当日涨幅 ≥ 分板「延伸线」 | 追高性价比差 |
| ``TRADABLE`` | 可以按计划价买入 | 其余情况 |

买点区间是否「逻辑上无法成交」单独给 ``entry_unreachable``：计划标的已封板，
或买点上沿仍在涨停价之上。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.data.limit_rules import LIMIT_PCT, board_label, extend_ratio, is_st

# ---------------------------------------------------------------- 档位

TRADABLE = "TRADABLE"
EXTENDED = "EXTENDED"
LIMIT_UP_OPEN = "LIMIT_UP_OPEN"
SEALED = "SEALED"
ONE_WORD = "ONE_WORD"
UNKNOWN = "UNKNOWN"

EXEC_LABEL = {
    TRADABLE: "可买",
    EXTENDED: "涨幅已延伸",
    LIMIT_UP_OPEN: "涨停后开板",
    SEALED: "已封死涨停",
    ONE_WORD: "一字板（无法买入）",
    UNKNOWN: "数据不足",
}

# 已封死的两档不允许再挂买点（次日大概率一字/高开抢筹）
UNTRADABLE = {SEALED, ONE_WORD}

# 「延伸段」阈值：当日涨幅超过分板涨停幅的这一比例，就视为追高性价比差。
# D11-12：已抽出到 ``limit_rules.EXTEND_RATIO_BY_BOARD`` 按板块分档
# （10cm 0.70 / 20cm 0.75 / 30cm 0.80）。此处仅保留名称，供旧调用方引用。
EXTEND_RATIO = 0.7

# 封单强度（封单金额 / 成交额）达到此值 → 明天大概率一字，连回踩都没有
STRONG_SEAL_RATIO = 0.10


def limit_up_price(code: str, name: str, pre_close: float) -> float:
    """按分板涨停幅算涨停价（四舍五入到分）。

    ⚠️ 用**真实涨停幅度**（10%/5%/20%/30%），不是 ``LIMIT_PCT`` 里的执行阈值
    （9.8%/4.8%/…）。用执行阈值算出来的价格偏低 3~5 分钱，会让"接近但未涨停"
    被判成涨停——连板天数因此虚增。见 ``limit_rules.TRUE_LIMIT_PCT``。
    """
    from kagent.data.limit_rules import true_limit_pct

    return round(pre_close * (1 + true_limit_pct(code, name)), 2)


def _board_key(code: str) -> str:
    from kagent.data.limit_rules import board_of
    return board_of(code)


def is_limit_up_close(code: str, name: str, pre_close: float, close: float) -> bool:
    """收盘价是否就是涨停价（价格口径，容差 0.011 元）。

    ⚠️ 必须判「**正好**在涨停价」，不能写成 ``close >= 涨停价``：
    涨幅明显超过涨停幅的票（例如 ST 股 +12%，或数据源把涨停幅算错）
    不是涨停，而是异常；单向比较会把它们全算成涨停。
    """
    if not pre_close or not close:
        return False
    return abs(float(close) - limit_up_price(code, name, pre_close)) <= 0.011


def seal_strength(bid_volume: float | None, bid_price: float | None,
                  amount: float | None) -> float | None:
    """封单强度 = 买一金额 / 当日成交额。

    :param bid_volume: 买一量（股）
    :param bid_price: 买一价（元）
    :param amount: 当日成交额（元）
    :return: 比例；任一缺失返回 ``None``（不猜）。
    """
    if not bid_volume or not bid_price or not amount:
        return None
    return round(float(bid_volume) * float(bid_price) / float(amount), 6)


@dataclass
class Executability:
    """一个计划标的的「今天到底能不能买」。"""

    level: str
    label: str
    tradable: bool                       # 能否按计划价位成交
    reasons: list = field(default_factory=list)
    next_day_note: str = ""
    entry_unreachable: bool = False
    seal_ratio: float | None = None
    gap_to_limit_pct: float | None = None   # 现价距涨停价还差多少（%）

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "label": self.label,
            "tradable": self.tradable,
            "reasons": list(self.reasons),
            "next_day_note": self.next_day_note,
            "entry_unreachable": self.entry_unreachable,
            "seal_ratio": self.seal_ratio,
            "gap_to_limit_pct": self.gap_to_limit_pct,
        }


def classify_execution(
    *,
    code: str,
    name: str,
    close: float,
    pre_close: float,
    high: float | None = None,
    open_: float | None = None,
    low: float | None = None,
    chg: float | None = None,
    bid_volume: float | None = None,
    bid_price: float | None = None,
    amount: float | None = None,
    entry_zone: tuple[float, float] | None = None,
    main_net_yi: float | None = None,
) -> Executability:
    """判定「今天能不能按计划买到」。

    :param entry_zone: 计划买点区间 ``(下沿, 上沿)``；给出时额外判断
        ``entry_unreachable``（涨停股 + 区间在涨停价附近 = 实际上买不到）。
    :param main_net_yi: 当日主力净流入（亿元），可选；净流出的封板会额外警示。
    """
    reasons: list[str] = []
    chg = chg if chg is not None else (
        (close / pre_close - 1) * 100 if pre_close else 0.0)

    if not pre_close or not close:
        return Executability(UNKNOWN, EXEC_LABEL[UNKNOWN], True,
                             ["缺少昨收/现价，无法判定涨停状态"])

    lu_price = limit_up_price(code, name, pre_close)
    gap = round((lu_price / close - 1) * 100, 2) if close else None
    sealed = is_limit_up_close(code, name, pre_close, close)
    ratio = seal_strength(bid_volume, bid_price, amount)

    if sealed:
        # 一字板：开=高=低=收，且都等于涨停价
        one_word = (open_ is not None and high is not None and low is not None
                    and abs(open_ - close) < 0.011 and abs(high - close) < 0.011
                    and abs(low - close) < 0.011)
        if one_word:
            return Executability(
                ONE_WORD, EXEC_LABEL[ONE_WORD], False,
                [f"一字板：开/高/低/收均 {close:.2f}（涨停价 {lu_price:.2f}）",
                 "开盘即封，普通委托全天无成交机会"],
                "次日高开概率大；不给买点，只作为主线强度的证据（能不能连板）。",
                entry_unreachable=True, seal_ratio=ratio, gap_to_limit_pct=gap,
            )
        why = [f"收盘封在涨停价 {lu_price:.2f}（{chg:+.2f}%）"]
        if ratio is None:
            why.append("封单强度取不到（缺买一量/成交额），保守按「封死」处理")
            strong = True
        else:
            why.append(f"封单/成交额 = {ratio:.1%}")
            strong = ratio >= STRONG_SEAL_RATIO
        note = ("封单强 → 次日一字或大幅高开概率高，不追。"
                if strong else "封单偏弱 → 次日可能开板，但开板价通常已远离今天的买点区间。")
        # 用「主力净流入」做方向提示：净流出的封板，次日更可能是诱多
        if main_net_yi is not None and main_net_yi < 0:
            note += f"当日主力净流出 {main_net_yi:+.2f} 亿（价涨钱走），次日冲高回落概率大，不追。"
        return Executability(
            SEALED, EXEC_LABEL[SEALED], False, why,
            "今天的涨停价买入 = 在延伸段买入；明天的机会在「开板回踩」而不是「接力一字」。"
            + note,
            entry_unreachable=True, seal_ratio=ratio, gap_to_limit_pct=0.0,
        )

    touched_limit = bool(high and high >= lu_price - 0.011)
    if touched_limit:
        return Executability(
            LIMIT_UP_OPEN, EXEC_LABEL[LIMIT_UP_OPEN], True,
            [f"盘中触及涨停 {lu_price:.2f} 后未封住（收 {close:.2f}，{chg:+.2f}%）",
             "开板股次日方向不确定，只能小仓试错或等回踩"],
            "开板 = 分歧；按计划区间下沿挂单，不追竞价高开。",
            entry_unreachable=False, seal_ratio=ratio, gap_to_limit_pct=gap,
        )

    pct_cap = LIMIT_PCT["ST"] if is_st(name) else LIMIT_PCT[_board_key(code)]
    # D11-12：延伸比例按板块分档（10cm 0.70 / 20cm 0.75 / 30cm 0.80），
    # 不再对 20cm、30cm 票沿用 10cm 的 0.7 —— 波动率不同，同一个相对位置
    # 意味着完全不同的「剩余空间」。
    ratio_of_board = extend_ratio(code, name)
    extend_line = round(pct_cap * 100 * ratio_of_board, 2)
    if chg >= extend_line:
        cap_txt = f"{pct_cap * 100:.0f}% × {ratio_of_board:.0%}"
        return Executability(
            EXTENDED, EXEC_LABEL[EXTENDED], True,
            [(f"当日 {chg:+.2f}% ≥ 延伸线 {extend_line:.1f}%"
              f"（{board_label(code, name)}涨停幅 {cap_txt}）"),
             "离涨停太近，剩余空间小于止损空间，盈亏比不划算"],
            "等回踩到买点区间下沿再动，不在这里追。",
            entry_unreachable=False, seal_ratio=ratio, gap_to_limit_pct=gap,
        )

    # 未涨停、也未见顶：能不能按区间成交，看区间是否已经在涨停价之上
    unreachable = False
    if entry_zone:
        _lo, hi = entry_zone
        if hi > lu_price - 0.011:
            unreachable = True
            reasons.append(f"买点上沿 {hi:.2f} 高于涨停价 {lu_price:.2f}，该价位不存在")
    if not reasons:
        gap_txt = f"{gap:.2f}%" if gap is not None else "—"
        reasons = [f"未涨停（{chg:+.2f}%），距涨停 {gap_txt}，计划区间可成交"]
    return Executability(
        TRADABLE, EXEC_LABEL[TRADABLE], not unreachable,
        reasons,
        "按计划区间挂单；跌破止损位当日止损。",
        entry_unreachable=unreachable, seal_ratio=ratio, gap_to_limit_pct=gap,
    )