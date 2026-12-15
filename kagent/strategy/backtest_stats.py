"""回测统计与多重检验闸门（D15-16）。

## 为什么需要它

前沿的共识（Harvey-Liu-Zhu 2016；Harvey-Sancetta-Zhao NBER 2026；Bailey 等
"Probability of Backtest Overfitting"）是：金融里的「发现」必须按**试了多少次**
来折算。一个 t=2 的结果在试了 100 个配置之后几乎必然出现；有 505 笔、t=-2.90
的负期望，也必须在同一条标准下看（我们用它来做**否定**，不用它来自称发现）。

本模块只提供纯函数（无 IO、可复现、固定随机种子），供 `backtest.summarize()`
和测试调用：

- :func:`cluster_bootstrap_ci` —— **按日聚类** bootstrap（同日多笔同涨同跌，
  逐笔 IID 的 t 会低估方差）；
- :func:`t_stat` —— 见 :func:`mean_and_t`；
- :func:`required_n` —— 先算「要验出多大的效应，需要多少笔」（power）；
- :func:`deflated_sharpe_ratio` —— Bailey & López de Prado 2014，按试验数放缩；
- :func:`pbo_cscv` —— Bailey 等的 PBO（组合对称交叉验证，不需要 IID）。

约定：R 的单位是「逐笔 R」（`r_multiple_net`）。所有阈值都只是**报告**，
不做自动判定——判定由人写进 DECISIONS / 假设库。
"""

from __future__ import annotations

import math
import random
from statistics import NormalDist

__all__ = [
    "cluster_bootstrap_ci",
    "mean_and_t",
    "t_stat",
    "required_n",
    "deflated_sharpe_ratio",
    "pbo_cscv",
]

Z = NormalDist()
EULER = 0.5772156649015329


# ---------------------------------------------------------------- 聚类 bootstrap

def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def cluster_bootstrap_ci(by_day: dict[str, list[float]] | list[list[float]], *,
                         reps: int = 4000, seed: int = 42,
                         alpha: float = 0.05) -> dict:
    """按日聚类 bootstrap 的均值置信区间。

    ``by_day``：``{date: [逐笔值, ...]}``（只放有交易的日子）或 list of lists。
    每次重抽**整日**（连同该日全部交易），因此同一天的截面相关被保留。

    返回 ``{"lo","hi","mean","n","clusters","reps","alpha"}``；
    没有样本 → 各项 None（不假装）。
    """
    groups = ([list(v) for v in by_day.values()] if isinstance(by_day, dict)
              else [list(v) for v in by_day])
    groups = [g for g in groups if g]
    flat = [x for g in groups for x in g]
    if not flat:
        return {"lo": None, "hi": None, "mean": None, "n": 0,
                "clusters": 0, "reps": reps, "alpha": alpha}
    rng = random.Random(seed)
    k = len(groups)
    boots: list[float] = []
    for _ in range(int(reps)):
        pick = [rng.randrange(k) for _ in range(k)]
        total = 0.0
        cnt = 0
        for i in pick:
            g = groups[i]
            total += sum(g)
            cnt += len(g)
        boots.append(total / cnt if cnt else 0.0)
    boots.sort()
    lo_i = max(0, int(alpha / 2 * reps) - 1)
    hi_i = min(reps - 1, int((1 - alpha / 2) * reps))
    return {"lo": round(boots[lo_i], 4), "hi": round(boots[hi_i], 4),
            "mean": round(_mean(flat), 4), "n": len(flat),
            "clusters": k, "reps": int(reps), "alpha": alpha}


def mean_and_t(values: list[float]) -> dict:
    """均值 / 标准差 / t / n。样本不足（<2）→ 统计量为 None。"""
    n = len(values)
    if n < 2:
        return {"n": n, "mean": round(_mean(values), 4) if n else None,
                "sd": None, "t": None}
    mu = _mean(values)
    sd = math.sqrt(sum((x - mu) ** 2 for x in values) / (n - 1))
    t = mu / (sd / math.sqrt(n)) if sd > 0 else None
    return {"n": n, "mean": round(mu, 4), "sd": round(sd, 4),
            "t": round(t, 2) if t is not None else None}


def t_stat(values: list[float]) -> float | None:
    """单样本 t（均值是否偏离 0）。"""
    return mean_and_t(values).get("t")


# ---------------------------------------------------------------- 功效 / 样本量

def required_n(delta: float, sd: float, *, alpha: float = 0.05,
               power: float = 0.8, two_sided: bool = True) -> int:
    """要验出效应 ``delta``（单位同 sd），80% 功效需要多少笔（两样本近似）。

    ``n = (z_{1-a/2} + z_{power})^2 * sd^2 / delta^2``。
    用途：先算「值不值得测」——样本不够的假设不该进 OOS。
    """
    if delta <= 0 or sd <= 0:
        raise ValueError("delta 与 sd 必须为正")
    a = alpha / 2 if two_sided else alpha
    z_a = Z.inv_cdf(1 - a)
    z_b = Z.inv_cdf(power)
    return int(math.ceil(((z_a + z_b) ** 2) * (sd ** 2) / (delta ** 2)))


# ---------------------------------------------------------------- deflated Sharpe

def deflated_sharpe_ratio(returns: list[float], n_trials: int) -> dict:
    """Bailey & López de Prado (2014) 的 Deflated Sharpe Ratio。

    :param returns: 逐个周期的收益/得分序列（这里可传「逐日组合贡献 R」）
    :param n_trials: **试过多少个配置**（K）——不报 K 的 DSR 没有意义

    返回 ``{"sr","dsr","sr0","n_trials","n"}``：
    ``sr0`` = 在 K 次纯运气试验下预期能看到的最高 Sharpe；``dsr`` 是
    「真实 Sharpe > sr0」的概率（>0.95 才算过）。
    """
    n = len(returns)
    if n < 5 or n_trials < 1:
        return {"sr": None, "dsr": None, "sr0": None, "n_trials": n_trials, "n": n}
    mu = _mean(returns)
    sd = math.sqrt(sum((x - mu) ** 2 for x in returns) / (n - 1))
    if sd <= 0:
        return {"sr": None, "dsr": None, "sr0": None, "n_trials": n_trials, "n": n}
    sr = mu / sd

    # 高阶矩（非 Fisher：正态 kurtosis=3）
    m2 = sd ** 2
    skew = (sum((x - mu) ** 3 for x in returns) / n) / (m2 ** 1.5)
    kurt = (sum((x - mu) ** 4 for x in returns) / n) / (m2 ** 2)

    # K 次独立零假设试验的预期最大 Sharpe（Bailey-López de Prado 的 E[max]）
    if n_trials == 1:
        e_max_z = 0.0
    else:
        e_max_z = ((1 - EULER) * Z.inv_cdf(1 - 1.0 / n_trials)
                   + EULER * Z.inv_cdf(1 - 1.0 / (n_trials * math.e)))
    sr0 = math.sqrt(1.0 / (n - 1)) * e_max_z
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4.0 * sr * sr))
    z = (sr - sr0) * math.sqrt(n - 1) / denom
    return {"sr": round(sr, 4), "sr0": round(sr0, 4),
            "dsr": round(Z.cdf(z), 4), "z": round(z, 3),
            "skew": round(skew, 3), "kurtosis": round(kurt, 3),
            "n_trials": n_trials, "n": n}


# ---------------------------------------------------------------- PBO / CSCV

from itertools import combinations  # noqa: E402  (放在这里避免顶部噪音)


def _rank_of_best_oos(oos_means: list[float], best_idx: int) -> float:
    """最好 IS 配置在 OOS 的排名（1=最差，N=最好），并列取平均。"""
    v = oos_means[best_idx]
    less = sum(1 for x in oos_means if x < v)
    eq = sum(1 for x in oos_means if x == v)
    return less + (eq + 1) / 2.0


def pbo_cscv(matrix: list[list[float]], *, n_blocks: int = 8) -> dict:
    """Probability of Backtest Overfitting（组合对称交叉验证）。

    :param matrix: ``T×N``（T 个时段 × N 个候选配置）；值通常是每期收益。
    :param n_blocks: 把 T 切成偶数个等长块，枚举「一半做 IS、另一半做 OOS」。

    取每个 IS 上均值最高的配置，看它在 OOS 的排名分位 ω；λ = logit(ω)。
    **PBO = P(λ ≤ 0) = 最优 IS 配置在 OOS 落到中位数以下的频率**。
    >0.5 表示这套「选最优」的做法基本是过拟合。样本不够（T<N 块或 N<2）→ None。
    """
    n_cols = len(matrix[0]) if matrix else 0
    T = len(matrix)
    if n_cols < 2 or T < n_blocks * 2 or n_blocks % 2:
        return {"pbo": None, "n_configs": n_cols, "n_combinations": 0,
                "n_blocks": n_blocks}
    size = T // n_blocks
    blocks = [matrix[i * size:(i + 1) * size] for i in range(n_blocks)]
    combos = list(combinations(range(n_blocks), n_blocks // 2))
    below = 0
    lam: list[float] = []
    for is_idx in combos:
        oos_idx = [i for i in range(n_blocks) if i not in is_idx]
        is_rows = [r for i in is_idx for r in blocks[i]]
        oos_rows = [r for i in oos_idx for r in blocks[i]]
        is_means = [_mean([row[j] for row in is_rows]) for j in range(n_cols)]
        oos_means = [_mean([row[j] for row in oos_rows]) for j in range(n_cols)]
        best = max(range(n_cols), key=lambda j: is_means[j])
        omega = _rank_of_best_oos(oos_means, best) / (n_cols + 1.0)
        l = math.log(omega / (1 - omega))
        lam.append(l)
        if l <= 0:
            below += 1
    lam.sort()
    return {"pbo": round(below / len(combos), 4),
            "n_configs": n_cols, "n_combinations": len(combos),
            "n_blocks": n_blocks,
            "median_logit": round(lam[len(lam) // 2], 3)}


# ---------------------------------------------------------------- 小 CLI：给报告读 CI

if __name__ == "__main__":  # pragma: no cover - 手工查数用
    import argparse
    import json
    from pathlib import Path

    ap = argparse.ArgumentParser(description="给回测报告补 / 看统计闸门")
    ap.add_argument("report", nargs="?", default="var/backtest_judgement.json")
    ap.add_argument("--trials", type=int, default=1, help="试过多少个配置 (K)")
    a = ap.parse_args()
    doc = json.loads(Path(a.report).read_text(encoding="utf-8"))
    days = doc.get("per_day") or []
    by_day = {d.get("date") or str(i): [s["r_multiple_net"] for s in (d.get("signals") or [])
               if s.get("status") == "filled" and s.get("r_multiple_net") is not None]
              for i, d in enumerate(days)}
    by_day = {k: v for k, v in by_day.items() if v}
    ci = cluster_bootstrap_ci(by_day)
    print(json.dumps(ci, ensure_ascii=False))
    print(json.dumps(doc.get("summary", {}).get("robustness") or {}, ensure_ascii=False)[:400])
    print("power 0.10R ->", required_n(0.10, 0.794), "| 0.05R ->", required_n(0.05, 0.794))
    print("dsr(K) ->", json.dumps(deflated_sharpe_ratio(
        [s["r_multiple_net"] for d in days for s in (d.get("signals") or [])
         if s.get("status") == "filled" and s.get("r_multiple_net") is not None],
        a.trials), ensure_ascii=False))
