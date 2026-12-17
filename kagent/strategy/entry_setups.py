"""入场模板（entry_setups）：回答「**什么值得买**」，而不是「谁是龙头」。

## 为什么要和「找龙头」分开

系统里原本只有一个 ``leaders`` 列表，它同时承担两件事：
① 说明主线强不强（观测）；② 告诉我该买哪只（决策）。

而 ``leaders`` 的选法是「涨停 / 涨幅≥9% 里成交额最大的」——**涨停股**天然
成交额大，于是选出来的必然是**最买不到的那批**，随后 ``actionability``
很正确地把它判成 ``SEALED`` → 仓位归零。用户感受就是「系统天天说龙头，
天天买不到」。2026-12-02「都是涨停票，无法买入」这句反馈，根因在这里。

所以本模块把两者拆开：

- **龙头是观测变量**：用来判断主线还在不在（见 ``live/roles.py``）；
- **候选是决策变量**：本模块只问「此刻能买、且赔率够的那只在哪」。

## 只有两类模板（先落地最容易回测的）

``strategy/selection.py`` 的原有打分（资金/量能/位置）只回答「这只票健康吗」，
不回答「它属于哪种机会」。同一套加权分会把「中军蓄势」（主线里没涨停的
大票）和「回踩确认」（涨过一波后缩量回踩）混在一起排序，而这两类
**买点位置、止损位、持有周期完全不同**。所以先按形态分类，再各自打分。

### ① 中军蓄势（ZHONGJUN）

主线的中大市值核心，龙头封板时它**没涨停**、资金在承接。

| 判据 | 阈值 | 为什么 |
|---|---|---|
| 未涨停、非一字、非涨停后开板 | — | 买不到的一律不选 |
| 当日涨幅 | ``2% ≤ chg < 延伸线`` | 太低＝没被选中；接近涨停＝追高 |
| 量比 | ``1.2 ≤ vr ≤ 3.0`` | 放量承接，但不要情绪化爆量 |
| 主力净流入 | ``> 0`` | 资金真在进 |
| 市值 | ≥ ``30`` 亿 | 中军是承接大资金的，太小不是中军 |

### ② 回踩确认（PULLBACK）

票涨过一波后回踩到支撑位，**缩量不破**。

| 判据 | 阈值 | 为什么 |
|---|---|---|
| 距 20 日高点回撤 | ``3% ≤ dd ≤ 12%`` | 太小没回踩；太大是破位 |
| 当日跌幅 | ``> -6%`` | 暴跌不是「回踩」而是「出货」 |
| 量能 | ``vr ≤ 0.8`` | 缩量回踩才是健康的 |
| 未涨停 | — | 同上 |

> ``chg_5d / chg_20d`` 板块成分接口**不返回**（见 ``live/api._alternatives_for``）。
> 缺失时**不猜**：中军模板不依赖它们；回踩模板需要「距 20 日高点回踩」，
> 缺 ``dd_20d`` 就**如实淘汰并写明缺数据**，而不是拿中性分糊弄过去。

## 赔率是硬闸门

``selection.py`` 原实现完全没有赔率维度。这里对每一类都要求
``risk_reward ≥ MIN_RR``：目标位取最近的**阻力**（前高 / 涨停价），
止损位取 ``max(现价×(1-止损%), 当日最低)``。赔率不够就淘汰——
「买到了但没赔率」和被拦在涨停板上一样糟。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.data.limit_rules import board_of, is_st, true_limit_pct

# 模板类型
ZHONGJUN = "中军蓄势"
PULLBACK = "回踩确认"

# 通用硬闸门
MIN_AMOUNT_YI = 2.0          # 成交额下限（亿）
MIN_RR = 2.0                 # 最小盈亏比
STOP_PCT = 6.0               # 中军蓄势的止损幅度（%）
# 回踩确认的止损更紧：回踩买点的天然止损位就是「破前低」，它本来就近。
# 两个模板共用 6% 会自相矛盾——实测：6% 止损 + 2R 要求目标比现价高 12%，
# 而回踩上限只有 12%（否则算破位），于是**只有 dd≈11%~12% 那一丁点位置**
# 才能通过，等于把「回踩确认」变成了空集。
PB_STOP_PCT = 3.0

# ① 中军蓄势
ZJ_MIN_MV_YI = 30.0          # 市值下限（亿）：中军要能承接大资金
ZJ_MIN_CHG = 2.0             # 当日涨幅下限（%）
ZJ_MIN_VOL_RATIO = 1.2       # 量比下限
ZJ_MAX_VOL_RATIO = 3.0       # 量比上限（超过＝情绪化爆量）
ZJ_EXTEND_RATIO = 0.55       # 当日涨幅 ≥ 涨停幅 × 此比例视为追高

# ② 回踩确认
PB_MIN_DD = 3.0              # 距 20 日高点回撤下限（%）
PB_MAX_DD = 12.0             # 回撤上限（%）：超过就是破位
PB_MAX_VOL_RATIO = 0.8       # 缩量上限
PB_MIN_CHG = -6.0            # 当日跌幅下限（%）


@dataclass
class Setup:
    """一个可执行的入场机会。"""

    code: str
    name: str
    kind: str                     # 中军蓄势 / 回踩确认
    chg: float
    close: float
    amount_yi: float
    vol_ratio: float
    #: 主力净流入（亿元）；``None`` = 没取到（不等于「净流入 0」）
    main_net_yi: float | None
    entry: float                  # 建议买点（现价，回踩位由行动台细化）
    stop: float                   # 止损价
    target: float                 # 目标价（最近阻力）
    risk_reward: float            # 盈亏比
    score: float                  # 0~100
    parts: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    #: 真 = 这条命中是在「市值缺数据、未过滤」的前提下产生的（回测候选通道专用）。
    #: 实盘永远是 False —— 实盘不可能走到 allow_missing_mv 分支。
    mv_missing: bool = False

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "kind": self.kind,
            "chg": self.chg, "close": self.close, "amount_yi": self.amount_yi,
            "vol_ratio": self.vol_ratio, "main_net_yi": self.main_net_yi,
            "entry": self.entry, "stop": self.stop, "target": self.target,
            "risk_reward": self.risk_reward, "score": self.score,
            "parts": self.parts, "reasons": list(self.reasons),
            "mv_missing": self.mv_missing,
        }


def _f(v, default: float = 0.0) -> float:
    try:
        return default if v is None else float(v)
    except (TypeError, ValueError):
        return default


def _bar_high(bar: dict) -> float:
    """一根日线的最高价。兼容实盘 ``high`` 与历史数据集 ``h`` 两套字段名。"""
    v = bar.get("high")
    if v is None:
        v = bar.get("h")
    return _f(v)


def _bar_date(bar: dict) -> str:
    """一根日线的日期（``YYYY-MM-DD``）。兼容 ``datetime`` / ``date`` / ``d``。"""
    for k in ("datetime", "date", "d"):
        v = bar.get(k)
        if v:
            return str(v)
    return ""


def limit_up_price_of(row: dict) -> float:
    """该行对应的涨停价：优先交易所给的 ``buy_price_limit``，其次快照算好的
    ``limit_up_price``（交易所口径，同上），都没有才按昨收自算。

    ⚠️ 自算是**最后手段**：候选池行不带 limit 字段时，只按昨收×涨停幅推算会
    踩两类已知坑（浮点截断、ST 幅度过时，见 DECISIONS D13-03）。
    """
    lu = _f(row.get("buy_price_limit"))
    if lu > 0:
        return lu
    lu = _f(row.get("limit_up_price"))
    if lu > 0:
        return lu
    pre = _f(row.get("pre_close"))
    if pre <= 0:
        return 0.0
    return round(pre * (1 + true_limit_pct(str(row.get("code") or ""),
                                           str(row.get("name") or ""))), 2)


def _resistance(row: dict, close: float, lu: float) -> float:
    """最近的上方阻力：前高（``high_20d``）或涨停价，取更近的那个。"""
    cands: list[float] = []
    hi20 = row.get("high_20d")
    if hi20 is not None and _f(hi20) > close:
        cands.append(_f(hi20))
    if lu > close:
        cands.append(lu)
    return min(cands) if cands else 0.0


def _rr(close: float, stop: float, target: float) -> float:
    risk = close - stop
    reward = target - close
    if risk <= 0 or reward <= 0:
        return 0.0
    return round(reward / risk, 2)


def _with_iv_evidence(base_score: float, ev: dict | None,
                      max_delta: float = 15.0) -> tuple[float, str]:
    """把区间证据叠到得分上，返回 ``(score, 理由文案)``。

    ## 为什么是「叠分」而不是「改闸门」

    plan §0 硬边界：**资金流与衍生信号只做交叉验证，不进入触发条件**。
    区间命中属于衍生信号，所以它只能影响「同批候选里谁排前面」，
    不能让一只 RR 不够、买不到的票变成可选——那些是准入条件。

    所以这里只动 ``score``（0~100，用于 ``rank`` 排序），
    上下限 ``max_delta=15`` 分：证据再强也翻不了盘，最多把同分档的往前挪。

    :param ev: ``IvEvidence.to_dict()``；``None`` / 未进入决策 → 原样返回。
    """
    # W1：H-004/H-005 之后方向表既未经样本外验证、校准符号又会被原方向
    # 覆盖；默认不再让它给排序分加权。显式打开才走旧计算（供复现/新验证）。
    from kagent.strategy import method_switches

    if not method_switches.iv_score_enabled():
        return round(base_score, 1), ""
    if not ev or not ev.get("entered"):
        return round(base_score, 1), ""
    try:
        s = float(ev.get("score") or 0.0)
    except (TypeError, ValueError):
        return round(base_score, 1), ""
    delta = max(-max_delta, min(max_delta, s * 10.0))     # score 量级约 ±1.5
    score = max(0.0, min(100.0, base_score + delta))
    names = "、".join(str(h.get("rule_name") or h.get("rule_id") or "?")
                     for h in (ev.get("hits") or []))
    sign = "+" if delta >= 0 else ""
    return round(score, 1), f"区间证据 {ev.get('verdict')}：{names}（得分 {sign}{delta:.1f}）"


def _main_net_yi_of(row: dict) -> float | None:
    """主力净流入（亿元）：外层字段优先，其次元字段；都没有 = None（不猜 0）。"""
    if row.get("main_net_yi") is not None:
        return _f(row.get("main_net_yi"))
    if row.get("main_net_amount") is not None:
        return _f(row.get("main_net_amount")) / 1e8
    return None


def _mv_yi_of(row: dict) -> float | None:
    """总市值（亿元）：``total_market_cap_ab`` 原值优先（元→亿），其次 ``mv_yi``。"""
    if row.get("total_market_cap_ab") is not None:
        return _f(row.get("total_market_cap_ab")) / 1e8
    if row.get("mv_yi") is not None:
        return _f(row.get("mv_yi"))
    return None


def cheap_setup_candidate(row: dict) -> bool:
    """不读日 K 的粗筛：这只有没有可能命中任一入场模板（决定是否值得补日 K）。

    D15-30：旧 ``_setups_for`` 的预筛是 ``chg < 0 → 跳过`` + ``vol_ratio > 0``，
    与两个模板各自的真实条件不一致——回踩模板允许 ``chg > -6%``、要求
    ``vol_ratio ≤ 0.8``，却被``selection`` 的 ``vol_ratio ≥ 1`` 和这条 ``chg < 0``
    在更早的环节滤死，live 从未命中过回踩。这里按模板各自条件做「廉价可能集」：

    - 中军：2% ≤ chg < 涨停幅×55%、量比 1.2–3.0、主力净流入 > 0（缺数据不排除）、
      市值 ≥ 30 亿、成交额 ≥ 2 亿、非涨停/开板、非 ST/北交；
    - 回踩：chg > -6%、量比 ≤ 0.8（20 日回撤需要日 K，留到 ``evaluate_setup``）。

    返回 True 只说明「值得补日 K」；最终是否命中仍由 :func:`evaluate_setup` 裁决，
    本条不改变任何阈值、不替代最终闸门。
    """
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    if not code or is_st(name) or board_of(code) == "BJ":
        return False
    pre = _f(row.get("pre_close"))
    close = _f(row.get("close"))
    if pre <= 0 or close <= 0:
        # 关键字段缺失时无法在日 K 前裁决——交给 evaluate_setup 去拒并给理由，
        # 不在粗筛里静默丢掉（与「缺数据不猜」同向；也兼容只传部分字段的调用方）。
        return True
    lu = limit_up_price_of(row)
    lu_known = lu > 0
    if lu_known and close >= lu - 0.011:
        return False
    high = _f(row.get("high"))
    if high > 0 and lu_known and high >= lu - 0.011:
        return False
    amount_yi = _f(row.get("amount_yi"), _f(row.get("amount")) / 1e8)
    if amount_yi < MIN_AMOUNT_YI:
        return False
    vol_ratio = _f(row.get("vol_ratio"))
    if vol_ratio <= 0:          # 缺量比不能当成「缩量」放行（回踩）或「放量」（中军）
        return False
    chg = round((close / pre - 1) * 100, 2)
    cap_pct = true_limit_pct(code, name) * 100.0
    main_net_yi = _main_net_yi_of(row)
    mv_yi = _mv_yi_of(row)
    zj = (
        chg >= ZJ_MIN_CHG
        and chg < cap_pct * ZJ_EXTEND_RATIO
        and ZJ_MIN_VOL_RATIO <= vol_ratio <= ZJ_MAX_VOL_RATIO
        and (main_net_yi is None or main_net_yi > 0)
        and mv_yi is not None and mv_yi >= ZJ_MIN_MV_YI
    )
    pb = chg >= PB_MIN_CHG and vol_ratio <= PB_MAX_VOL_RATIO
    return bool(zj or pb)


def evaluate_setup(row: dict, *, sector_limit_ups: int = 0,
                   allow_missing_mv: bool = False,
                   iv_evidence: dict | None = None) -> tuple[Setup | None, str]:
    """对一只票尝试匹配入场模板。返回 ``(Setup, "")`` 或 ``(None, 淘汰理由)``。

    :param allow_missing_mv: ``True`` 时，**市值缺失**不再淘汰中军模板
        （其它闸门照旧）。**只给回测的「候选通道」用**，实盘必须保持 ``False``：
        「不知道市值」与「市值够大」是两件事，实盘不能拿未知当选。
        受影响的 Setup 会带 ``mv_missing=True``，让报告能把这一臂单独标出来。
    :param iv_evidence: 区间证据（``live.iv_evidence.IvEvidence.to_dict()``）。
        ⚠️ **只影响得分与排序，不改变任何准入条件**——这是 plan §0
        「衍生信号只交叉验证、不进入触发条件」的落实。
        一只不合格的票，不会因为区间命中就变成合格。
    """
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    if not code:
        return None, "缺代码"
    if is_st(name):
        return None, "ST（波动与流动性不适合）"
    if board_of(code) == "BJ":
        return None, "北交所（流动性不适合）"

    pre = _f(row.get("pre_close"))
    close = _f(row.get("close"))
    if pre <= 0 or close <= 0:
        return None, "缺昨收/现价"

    chg = round((close / pre - 1) * 100, 2)
    lu = limit_up_price_of(row)
    # 涨停价缺失时不能「按昨收自算」——那会让 `_resistance` 拿到一个假阻力，
    # 目标位凭空出现在 +10% 处、赔率随之虚高（见下方「目标」取值的说明）。
    lu_known = lu > 0
    if lu_known and close >= lu - 0.011:
        return None, "已涨停（买不到）"
    high = _f(row.get("high"))
    if high > 0 and lu_known and high >= lu - 0.011:
        return None, "涨停后开板（分歧方向未定）"

    amount_yi = _f(row.get("amount_yi"), _f(row.get("amount")) / 1e8)
    if amount_yi < MIN_AMOUNT_YI:
        return None, f"成交额 {amount_yi:.1f} 亿 < {MIN_AMOUNT_YI:g} 亿（流动性不足）"

    vol_ratio = _f(row.get("vol_ratio"))
    # 主力净流入：「没取到」与「净流出 0 亿」是两件事，必须分开（D4）。
    #
    # ⚠️ 原实现 `_f(row.get("main_net_yi"), _f(row.get("main_net_amount")) / 1e8)`
    # 对外层 None 也会返回默认值 —— 默认值 `None/1e8` 又炸 TypeError，
    # 被内层的 except 吞成 0.0。于是**缺数据被渲染成「主力净流出 +0.00 亿」**，
    # 用户看到的是「资金在跑」，真相是「这一项没取到」。
    # 回测（历史日 K 没有主力资金字段）里这条会把**每一只**候选都淘汰，
    # 2026-12-14 实测：60 个候选 → 中军模板命中 0。
    main_net_yi = _main_net_yi_of(row)
    # 市值：优先 raw 字段，其次快照里已换算好的 ``mv_yi``（单位：亿）。
    #
    # ⚠️ 缺陷来源（P0-3a）：候选池 ``snap["_candidates"]`` 只挑了部分键，
    # 长期**不含** ``total_market_cap_ab``，于是这里恒读到 0，中军模板每一只都判
    # 「市值 0 亿 < 30 亿」——2026-12-14 实测 24/24 候选全灭，入场模板从未生效。
    # 现在兼容 ``mv_yi``；而「字段缺失」与「市值真的很小」必须分开报告：
    # 前者是没取到数（不能当成「这票不是中军」），后者才是真淘汰。
    mv_yi = _mv_yi_of(row)
    cap_pct = true_limit_pct(code, name) * 100.0

    setups: list[tuple[Setup, float]] = []

    # ---------------- ① 中军蓄势 ----------------
    why_zj = ""
    if chg < ZJ_MIN_CHG:
        why_zj = f"当日 {chg:+.2f}% < {ZJ_MIN_CHG:g}%（没被资金选中）"
    elif chg >= cap_pct * ZJ_EXTEND_RATIO:
        why_zj = f"当日 {chg:+.2f}% ≥ 涨停幅 {cap_pct:.0f}%×{ZJ_EXTEND_RATIO:.0%}（追高）"
    elif vol_ratio < ZJ_MIN_VOL_RATIO:
        why_zj = f"量比 {vol_ratio:.2f} < {ZJ_MIN_VOL_RATIO:g}（没有放量承接）"
    elif vol_ratio > ZJ_MAX_VOL_RATIO:
        why_zj = f"量比 {vol_ratio:.2f} > {ZJ_MAX_VOL_RATIO:g}（情绪化爆量）"
    elif main_net_yi is not None and main_net_yi <= 0:
        why_zj = f"主力净流出 {main_net_yi:+.2f} 亿"
    elif mv_yi is None and not allow_missing_mv:
        why_zj = "缺市值数据（无法判定是否中军，不猜）"
    elif mv_yi is not None and mv_yi < ZJ_MIN_MV_YI:
        why_zj = f"市值 {mv_yi:.0f} 亿 < {ZJ_MIN_MV_YI:g} 亿（不是中军）"
    else:
        # ``mv_yi is None and allow_missing_mv`` → 回测的「候选通道」（D15-06）。
        # 这不是「假装有市值」：Setup 会打 ``mv_missing=True``，
        # 报告必须据此标注「该臂未过滤市值」。
        # 止损：当日最低价与「现价 - STOP_PCT%」取**更远**的那个。
        #
        # 为什么取更远而不是更近：取 ``max``（更近）会让「日内振幅很小」的票
        # 得到一个贴着现价的止损 → 风险只有零点几个点 → 盈亏比虚高到 5~10，
        # 而真实交易里这种止损几乎必然被日内噪音打掉。风险必须至少覆盖
        # STOP_PCT% 的波动，才谈得上「够格的赔率」（实测踩到：low 离现价
        # 0.35 时 RR 算成 1.43，看起来是把好机会误杀了，实际是止损口径错了）。
        stop_floor = round(close * (1 - STOP_PCT / 100), 2)
        low = _f(row.get("low"))
        stop = round(min(stop_floor, low), 2) if low > 0 else stop_floor
        if stop >= close:
            stop = stop_floor
        target = _resistance(row, close, lu if lu_known else 0.0)
        rr = _rr(close, stop, target)
        if rr >= MIN_RR:
            # 资金分只有在真取到主力净流入时才参与；缺数据该项记 0 分而不是
            # 假装「中性 0.5」——少给分是保守的，给中性分等于替缺失数据背书。
            if main_net_yi is None:
                fund_s = 0.0
            else:
                net_pct = main_net_yi / max(amount_yi, 1e-9) * 100
                fund_s = max(0.0, min(1.0, (net_pct + 8) / 16))
            vol_s = max(0.0, min(1.0, 1 - abs(vol_ratio - 1.8) / 1.2))
            mv_s = max(0.0, min(1.0, (mv_yi or 0.0) / 300.0))
            base_score = (0.40 * fund_s + 0.35 * vol_s + 0.25 * mv_s) * 100
            score, iv_txt = _with_iv_evidence(base_score, iv_evidence)
            is_hi = _f(row.get("high_20d")) == target and target > 0
            fund_txt = ("主力资金缺数据（不参与打分）" if main_net_yi is None
                        else f"主力净流入 {main_net_yi:+.2f} 亿")
            setups.append((
                Setup(
                    code=code, name=name, kind=ZHONGJUN, chg=chg, close=round(close, 2),
                    amount_yi=round(amount_yi, 2), vol_ratio=round(vol_ratio, 2),
                    main_net_yi=(None if main_net_yi is None else round(main_net_yi, 2)),
                    entry=round(close, 2),
                    stop=stop, target=round(target, 2), risk_reward=rr, score=score,
                    parts={"fund": round(fund_s, 3), "volume": round(vol_s, 3),
                           "mv": round(mv_s, 3),
                           "fund_missing": main_net_yi is None,
                           "iv_score": (iv_evidence or {}).get("score")},
                    mv_missing=(mv_yi is None),
                    reasons=[
                        (f"主线中军：市值 {mv_yi:.0f} 亿、当日 {chg:+.2f}% 未涨停"
                         if mv_yi is not None else
                         f"主线中军：**市值缺数据（未过滤）**、当日 {chg:+.2f}% 未涨停"),
                        f"放量承接：量比 {vol_ratio:.2f}、{fund_txt}",
                        f"止损 {stop:.2f}（{STOP_PCT:g}% 或当日最低）、"
                        f"目标 {target:.2f}（{'前高' if is_hi else '涨停价'}）",
                        f"盈亏比 {rr:.2f} ≥ {MIN_RR:g}",
                    ] + ([iv_txt] if iv_txt else []),
                ), rr,
            ))
        else:
            why_zj = f"盈亏比 {rr:.2f} < {MIN_RR:g}（剩余空间不够）"

    # ---------------- ② 回踩确认 ----------------
    why_pb = ""
    dd = row.get("dd_20d")
    if dd is None:
        why_pb = "缺 20 日高点数据（回踩幅度无法计算，不猜）"
    else:
        dd = _f(dd)
        if dd < PB_MIN_DD:
            # dd < 0 是**创新高**，不是「快回踩了」——两者报同一句话会让用户
            # 以为「再跌一点就能买」，实际它正在往上走（DECISIONS D13-09 已点明）。
            why_pb = (f"仍是新高（现价高于 20 日高点 {-dd:.1f}%），不是回踩"
                      if dd < 0 else
                      f"距 20 日高点仅回撤 {dd:.1f}% < {PB_MIN_DD:g}%（还没回踩）")
        elif dd > PB_MAX_DD:
            why_pb = f"回撤 {dd:.1f}% > {PB_MAX_DD:g}%（破位，不是回踩）"
        elif chg < PB_MIN_CHG:
            why_pb = f"当日 {chg:+.2f}% < {PB_MIN_CHG:g}%（暴跌是出货不是回踩）"
        elif vol_ratio > PB_MAX_VOL_RATIO:
            why_pb = f"量比 {vol_ratio:.2f} > {PB_MAX_VOL_RATIO:g}（放量下跌，不是缩量回踩）"
        else:
            # 止损口径：当日最低与 PB_STOP_PCT% 取更远的那个。
            # 回踩用更紧的 3%——它的止损位本来就是「破前低」这么近；
            # 用 6% 会让 2R 目标超出回踩上限（见 PB_STOP_PCT 注释）。
            stop_floor = round(close * (1 - PB_STOP_PCT / 100), 2)
            low = _f(row.get("low"))
            stop = round(min(stop_floor, low), 2) if low > 0 else stop_floor
            if stop <= 0 or stop >= close:
                stop = stop_floor
            target = _f(row.get("high_20d"))
            rr = _rr(close, stop, target)
            if rr >= MIN_RR:
                shrink = max(0.0, min(1.0, (PB_MAX_VOL_RATIO - vol_ratio) / PB_MAX_VOL_RATIO))
                dd_s = max(0.0, min(1.0, 1 - abs(dd - 6.0) / 6.0))
                score, iv_txt = _with_iv_evidence(
                    (0.55 * shrink + 0.45 * dd_s) * 100, iv_evidence)
                setups.append((
                    Setup(
                        code=code, name=name, kind=PULLBACK, chg=chg, close=round(close, 2),
                        amount_yi=round(amount_yi, 2), vol_ratio=round(vol_ratio, 2),
                        main_net_yi=(None if main_net_yi is None
                                     else round(main_net_yi, 2)),
                        entry=round(close, 2),
                        stop=stop, target=round(target, 2), risk_reward=rr, score=score,
                        parts={"shrink": round(shrink, 3), "dd": round(dd_s, 3),
                               "iv_score": (iv_evidence or {}).get("score")},
                        reasons=[
                            f"回踩确认：距 20 日高点回撤 {dd:.1f}%",
                            f"缩量：量比 {vol_ratio:.2f} ≤ {PB_MAX_VOL_RATIO:g}",
                            f"止损 {stop:.2f}（当日最低）、目标 {target:.2f}（20 日高点）",
                            f"盈亏比 {rr:.2f} ≥ {MIN_RR:g}",
                        ] + ([iv_txt] if iv_txt else []),
                    ), rr,
                ))
            else:
                why_pb = f"盈亏比 {rr:.2f} < {MIN_RR:g}（剩余空间不够）"

    if not setups:
        msg = "；".join(x for x in (why_zj, why_pb) if x) or "不匹配任何入场模板"
        return None, msg

    # 同时命中两类时取盈亏比高的那个（赔率优先）
    best, _rr_best = max(setups, key=lambda t: (t[1], t[0].score))
    if sector_limit_ups:
        best.reasons.append(f"所属板块涨停 {sector_limit_ups} 家（主线仍在）")
    return best, ""


def rank(setups: list[Setup], limit: int = 5) -> list[Setup]:
    """按「跨模板可比」的口径排序并去重。

    ## 为什么不能直接按 ``risk_reward`` 排序（P0-1b 实测的坑）

    两类模板的止损幅度是**不同**的（中军 6% / 回踩 3%）。
    RR = 空间 / 止损，止损越小 RR 天然越大——实测同一天里：

    | 模板 | 典型 RR | 得分 |
    |---|---|---|
    | 回踩确认（3% 止损） | **4.62** | 5.7 |
    | 中军蓄势（6% 止损） | 2.91 | 40.9 |

    按 RR 降序排，回踩会**稳定挤占**全部 ``top_n`` 名额，
    即使它的得分只有 5.7 分。实测后果：508 笔里 505 笔是回踩、
    3 笔是中军，整体胜率从 46.9% 掉到 38.8%。

    **跨模板比较 RR 本身没有意义**——它可比的只有同模板内部。
    正确的比较口径是「**每单位风险的期望收益**」，而两份模板的胜率
    先验都是同一个（``kelly.PRIOR_WIN_RATE``），此时 RR 的差别只代表
    「止损紧不紧」，不代表「机会更好」。

    所以排序改为：
    1. 先按**得分**（模板内部的证据强度，0~100，同尺度）；
    2. 同分再按 RR 降序（同模板内仍然有意义）。
    """
    seen: set[str] = set()
    out: list[Setup] = []
    for s in sorted(setups, key=lambda x: (-x.score, -x.risk_reward)):
        if s.code in seen:
            continue
        seen.add(s.code)
        out.append(s)
        if len(out) >= limit:
            break
    return out


__all__ = ["ZHONGJUN", "PULLBACK", "Setup", "evaluate_setup", "rank",
           "limit_up_price_of", "enrich_with_kline", "cheap_setup_candidate",
           "MIN_RR"]


def enrich_with_kline(row: dict, kline: list[dict], *, lookback: int = 20,
                      today: str = "") -> dict:
    """用日 K 补上模板需要、但板块成分接口不返回的字段。

    补的是：``high_20d``（近 N 日最高价）与 ``dd_20d``（现价距该高点的回撤 %）。
    回踩模板**必须有** ``dd_20d`` 才能判断「回踩了多少」，缺就如实淘汰；
    所以这里取不到就**不写这两个键**（保持"缺数据"语义），不填 0 假装没回撤。

    :param kline: 日线（**升序**，旧→新）。同时接受两种字段命名：

        | 来源 | 日期键 | 最高价键 |
        |---|---|---|
        | ``stock_kline``（实盘） | ``datetime`` / ``date`` | ``high`` |
        | 历史数据集 ``history_dataset``（回测） | ``d`` | ``h`` |

        ⚠️ 曾只认实盘那套命名，导致**回测里 ``dd_20d`` 恒为 None**，
        回踩确认模板在 257 个交易日里命中 0 只（P0-1b 实测）。
        这不是模板的问题，是"同一份数据两种字段名"没人对齐。
    :param today: 当日日期 ``YYYY-MM-DD``。给出时把**当天那根**从「前高」里排除；
        不给时按「最后一根是今日」处理。

    为什么要排除今日：``dd_20d`` 的定义是「现价距过去高点回撤了多少」。
    若把今日算进去，today 创新高时 ``high_20d`` 就等于今日最高价，
    ``dd_20d`` 恒为负（实测：石头科技当日 +4.72%，dd 却是 -2.76%），
    回踩模板因此永远判「还没回踩」。
    """
    out = dict(row)
    bars = [k for k in (kline or []) if _bar_high(k) > 0]
    if len(bars) < 2:
        return out
    if today:
        prev = [k for k in bars
                if _bar_date(k)[:10] != today]
        prev = prev[-lookback:]
    else:
        prev = bars[:-1][-lookback:]
    if not prev:
        return out
    hi = max(_bar_high(k) for k in prev)
    close = _f(out.get("close"))
    if hi <= 0 or close <= 0:
        return out
    out["high_20d"] = round(hi, 2)
    out["dd_20d"] = round((hi - close) / hi * 100, 2)
    return out
