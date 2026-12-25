"""历史分时覆盖自检（融合方案 B1）。

目标 G1：Kagent 启动时判断「近 N 个交易日的历史分时是否足量」。
不足 → 交给 :mod:`kagent.ivchannel.backfill` **静默回补**。

判定口径（只按**全市场覆盖率**，不按单只）：

1. 取「截至今日（不含今日）的最近 N 个交易日」作为期望集合 ``required``；
2. 检查每个交易日是否有可用的分时数据文件；
3. 某个交易日的文件存在、可读、且覆盖的标的数据 >= ``min_symbols`` 记为已覆盖；
4. ``status``：
   - ``ok``：``required`` 全部覆盖；
   - ``backfilling``：存在缺口且回补线程正在跑；
   - ``insufficient``：存在缺口且没有回补在跑。

**停牌股不算缺口**：停牌股当天本来就没有成交，按单只判定会永远缺。
所以这里只按「该日文件的标的数是否达标」判断。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from kagent.contracts.iv import CoverageReport

# 期望历史日数（同时点基线 N=20，见 scanner docs/04 PLAN T1.9）
DEFAULT_HDAYS_REQUIRED = int(os.environ.get("IV_HDAYS_REQUIRED", "20"))

# 某个交易日文件至少覆盖多少只才算「已覆盖」。
# 全 A 约 5500–5600 只；取 5000 留出停牌与新股余量，但不至于把半截文件当完整。
DEFAULT_MIN_SYMBOLS = int(os.environ.get("IV_MIN_SYMBOLS", "5000"))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]  # …/Kagent


def intraday_dir() -> Path:
    """分时日文件目录。

    统一由 :func:`kagent.paths.intraday_dir` 解析（``IV_INTRADAY_DIR`` 或
    ``<repo>/data/intraday``），与扫描计算层、回补、快照**同源**。
    """
    from kagent import paths

    return paths.intraday_dir()


def expected_hdays(n: int = DEFAULT_HDAYS_REQUIRED, *, today: date | None = None) -> list[str]:
    """截至今日（不含今日）的最近 n 个交易日，升序。

    不含今日：当天分时尚未走完，不能作为基线样本。
    """
    from kagent.data.calendar import prev_trading_day

    anchor = (today or date.today()).strftime("%Y-%m-%d")
    out: list[str] = []
    cursor = anchor
    for _ in range(n):
        cursor = prev_trading_day(cursor)
        out.append(cursor)
    return sorted(set(out))


def _day_symbol_count(hday: str, base: Path) -> int:
    """某交易日的标的数；文件不存在或不可读返回 -1。

    只读 ``symbol_key`` 一列（pyarrow 列裁剪），全文件约 1.34M 行，实测
    远低于 1 秒——启动自检可以承受。
    """
    if base is None:
        # 2026-12-24：生产默认走迁入的 tdxview canonical（DataService）。
        from kagent.data import api as market_data

        return market_data.day_symbol_count(hday)
    p = base / f"{hday}.parquet"
    if not p.exists():
        return -1
    try:
        import pyarrow.parquet as pq

        t = pq.read_table(p, columns=["symbol_key"])
        return int(t.column("symbol_key").to_pandas().nunique())
    except Exception:  # noqa: BLE001 - 读失败等价于「不可用」
        return -1


def check_coverage(
    *,
    n_required: int = DEFAULT_HDAYS_REQUIRED,
    min_symbols: int = DEFAULT_MIN_SYMBOLS,
    base: Path | None = None,
    today: date | None = None,
    backfill_running: bool = False,
    in_progress: str | None = None,
) -> CoverageReport:
    """执行自检。**纯读**，不启动任何回补（回补由调用方决定）。

    ``in_progress``：回补当前正在写的交易日。它**不算缺口**（还在写），
    也不算已覆盖——单独归入 ``missing`` 但在状态上不影响 ``backfilling`` 判定。
    不传时按普通缺口处理。
    """
    required = expected_hdays(n_required, today=today)
    covered: list[str] = []
    missing: list[str] = []
    for hday in required:
        n = _day_symbol_count(hday, base)
        if n >= min_symbols:
            covered.append(hday)
        elif hday == in_progress:
            # 正在写：既不算覆盖，也不该让 overall status 判成「不足」
            missing.append(hday)
        else:
            missing.append(hday)

    available = len(covered)
    ratio = available / len(required) if required else 0.0
    effective_missing = [m for m in missing if m != in_progress]
    if not required or not effective_missing:
        # 只剩「正在写」的那一天 → 不是缺口，是进行中
        status = "ok" if not missing else ("backfilling" if backfill_running else "insufficient")
    elif backfill_running:
        status = "backfilling"
    else:
        status = "insufficient"

    return CoverageReport(
        hdays_required=len(required),
        hdays_available=available,
        coverage_ratio=round(ratio, 4),
        recent_hdays=covered,
        missing_hdays=missing,
        status=status,
    )


def missing_symbols(hday: str, symbols: Iterable[str], base: Path | None = None) -> list[str]:
    """某交易日缺哪些标的的分时（用于断点续补与日志，不参与覆盖判定）。"""
    if base is None:
        from kagent.data import api as market_data

        return market_data.missing_symbols(hday, symbols)
    p = base / f"{hday}.parquet"
    if not p.exists():
        return list(symbols)
    try:
        import pyarrow.parquet as pq

        have = set(pq.read_table(p, columns=["symbol_key"]).column("symbol_key").to_pylist())
    except Exception:  # noqa: BLE001
        return list(symbols)
    return [s for s in symbols if s not in have]


def coverage_to_json(rep: CoverageReport) -> str:
    return json.dumps(rep.model_dump(), ensure_ascii=False)
