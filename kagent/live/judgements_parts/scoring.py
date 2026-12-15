"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations

from typing import Callable



SUSPENDED = "SUSPENDED"
STATUS_LABEL = {
    SUSPENDED: "挂起 · 待验证",
    "CONFIRMED": "已采信",
    "FALSIFIED": "已证伪",
    "REVISED": "已修正",
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _n(x: float, lo: float, hi: float) -> float:
    """线性归一到 0~1（超出边界截断）。

    ⚠️ 单向口径：**分不清「不动」和「暴跌」**（两者都截断到 0）。
    仅保留给「越大越好」的量（如涨停家数）；方向性指标请用 ``_signed``。
    """
    if hi <= lo:
        return 0.0
    return _clamp((x - lo) / (hi - lo))


def _signed(x: float | None, zero_at: float, span: float) -> float:
    """**有符号**归一：``zero_at`` 是中性点，``span`` 是满幅距离，输出 −1~+1。

    与 ``_n`` 的区别是保留了方向：x 低于中性点时返回负值，于是
    「科技 −3.8%」与「科技 0%」不再得到同一个分数（A1，D7-23）。

    :param zero_at: 中性点（如 0 涨跌幅、1.0x 量能倍数）
    :param span: 距中性点多远算满幅（如 12 个百分点、0.7x）
    """
    if span <= 0:
        return 0.0
    # ``x`` 可能是 None（取数失败 / 盘前无报价）。``None - 0.0`` 会抛 TypeError，
    # 把整张卡打挂。工具函数在底层兜住，比在每个调用点写 ``if x is not None``
    # 更可靠 —— 实测有 6 个调用点，逐个加防护漏掉一个就前功尽弃。
    if x is None:
        return 0.0
    return max(-1.0, min(1.0, (x - zero_at) / span))


def _blend(pairs: list[tuple[float, float]]) -> float:
    """加权合成有符号打分 → −1~+1（用于「方向一致性」而非置信度）。"""
    return max(-1.0, min(1.0, sum(w * s for w, s in pairs)))


def _stance_of(direction: float, conf: float | None = None,
               weak_at: float = 0.42, strong_at: float = 0.62) -> str:
    """由**方向分**推导立场，不再写死（A1，D7-23）。

    旧实现把 ``stance="ATTACK"`` 钉在 J1 上，哪怕科技暴跌、置信度塌到下限，
    卡片仍高喊「主线上涨」。现在立场只跟方向分走：
    显著为负 → DEFEND；显著为正且置信度够 → ATTACK；其余 OBSERVE。

    :param direction: −1~+1 的有符号方向分（``_blend`` 的输出）
    :param conf: 置信度（可选）；给出时，正向也要够确定才给 ATTACK
    """
    if direction <= -0.15:
        return "DEFEND"
    if direction >= 0.15:
        if conf is not None and conf < strong_at:
            return "OBSERVE"
        return "ATTACK"
    return "OBSERVE"


def _pct(x: float | None, sign: bool = True) -> str:
    """百分比格式化：``None`` 表示"此刻没有行情"（盘前指数/个股无成交），
    显示「待开盘」而不是崩掉或显示 -100%。"""
    if x is None:
        return "待开盘"
    return f"{x:+.2f}%" if sign else f"{x:.2f}%"


def _yi(x: float) -> str:
    return f"{x:,.0f} 亿"


def _tone(x: float | None) -> str:
    """涨跌色调：取不到值（``None``）时为 ``flat``，**绝不当成下跌**。

    ``cards.py`` 里曾直接写 ``"up" if kc["chg"] > 0 else "down"``，
    遇到 ``chg=None`` 时抛 ``TypeError``，把整张判断卡打挂
    （实测：一个缺字段的测试夹具就让 ``/action`` 500）。
    「取不到」和「在跌」是两件事，不能混。
    """
    if x is None:
        return "flat"
    return "up" if x > 0 else "down"


def _fmt_signed(x: float | None, digits: int = 2, unit: str = "") -> str:
    """带符号数字格式化；``None`` → 「数据不足」。

    ``{None:+.2f}`` 会抛 TypeError。而 ``tech``（科技强度）在科创50/创业板
    两个指数都取不到时**按设计就是 None**，所以每个格式化点都必须防。
    """
    if x is None:
        return "数据不足"
    return f"{x:+.{digits}f}{unit}"


def _num(x: float | None, digits: int = 2) -> str:
    """普通数字格式化；``None`` → 「数据不足」（``{None:.2f}`` 会抛 TypeError）。"""
    if x is None:
        return "数据不足"
    return f"{x:.{digits}f}"


def _card_confidence(scores: list[tuple[float, float]]) -> float:
    """加权打分 → 置信度（A1，D7-23）。

    **置信度衡量「这条判断有多确定」，不是「有多看多」。**
    传入的分值可以是 −1~+1 的有符号值：取绝对值合成为「证据强度」，
    因此科技 −4%、量能 0.59x 同样能推出高置信度——只是结论方向相反
    （``_stance_of`` 负责给方向）。

    旧实现把「幅度」直接当置信度，暴跌日因为截断到 0 而恒得 0.30，
    与「不温不火日」无法区分；现在改为 ``|加权分|`` 映射到 [0.30, 0.90]，
    既保留高确定性，又让「没方向」的日子自然落到 0.30 附近。
    """
    raw = sum(w * s for w, s in scores)
    strength = min(1.0, abs(max(-1.0, min(1.0, raw))))
    return round(0.30 + 0.60 * strength, 3)


def _calibrated_confidence(raw: float, name: str = "structure") -> dict:
    """公式置信度 vs 校准后概率（P3-1 的展示层）。

    ## 为什么只是"展示"而不是"替换"

    计划原文是「样本 ≥30 后，把 ``_card_confidence`` 从公式分改为校准后概率」。
    目前真实样本量是 **5 条**（``data/calibration.json``），远不到 30。

    用 5 个样本拟合出一条映射再拿去指导决策，正是复盘里点名批评的
    「准确地学会一个错误的策略」。所以这里：

    - 样本够（≥30）→ 同时给出两者与差值，供人判断公式是否需要修正；
    - 样本不够 → ``calibrated=None``，并在 ``note`` 里**明确写出来**，
      而不是悄悄返回没校准过的原值（那样界面上看起来"已校准"）。

    返回 ``{raw, calibrated, delta, n, sufficient, note}``——
    前端要同时显示 `raw` 与 `calibrated`（计划要求），
    而 ``note`` 必须能解释「为什么没有校准值」。
    """
    out = {"raw": round(float(raw), 3), "calibrated": None, "delta": None,
           "n": 0, "sufficient": False, "note": ""}
    try:
        from kagent.config import settings
        from kagent.metrics.calibration import MIN_SAMPLES
        from kagent.metrics.calibration import CalibrationStore

        # D15-14：``CalibrationStore()`` 不传 path 时是**空内存库**（__init__ 仅在
        # path 存在时才 _load），于是展示层永远报 n=0 —— 而 data/calibration.json
        # 里明明有 5 条样本。必须与 review.py / sentinel.py 同源读同一个路径。
        store = CalibrationStore(settings.calibration_store_path)
        n = int(store.n_samples(name) or 0)
        out["n"] = n
        out["sufficient"] = n >= MIN_SAMPLES
        if out["sufficient"]:
            cal = round(float(store.calibrate(name, raw)), 3)
            out["calibrated"] = cal
            out["delta"] = round(cal - out["raw"], 3)
            out["note"] = f"校准样本 n={n}"
        else:
            out["note"] = f"校准样本 n={n}（需 ≥{MIN_SAMPLES}，暂不校准）"
    except Exception as exc:  # noqa: BLE001 - 校准失败不影响卡片生成
        out["note"] = f"校准不可用（{type(exc).__name__}）"
    return out


def _history(daily: list[dict], fn: Callable[[dict], float], why: Callable[[dict], str],
             label: str) -> list[dict]:
    """按日重算置信度（同一公式，历史日真实数据）。"""
    out = []
    for row in daily[-6:]:
        v = round(fn(row), 3)
        out.append({"t": row["d"][5:], "v": v, "why": why(row), "label": label})
    return out
