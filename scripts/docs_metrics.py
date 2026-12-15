"""从真实产物生成 README 里所有可核验数字（P1-2）。

## 为什么必须生成

README 里曾同时存在 **7 个互斥的测试数字**（1754 / 1889 / 1921 / 1930 / 1996 / 2035 / 2045），
以及无法复现的「22,869 条规则命中」。**手写的数字会随代码失真，而失真的数字比没有数字更糟**
——它让读者（包括作者自己）相信了错误的事。

所以：README 里的数字由本脚本生成，写进

    <!--METRICS:START-->  …  <!--METRICS:END-->

`--check` 用于 CI/门禁：与 README 不一致即退出码 1。

## 我们只报能复现的

每个数字都注明了**来源**（哪次运行、哪个文件），无法复现的一律不写。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
START = "<!--METRICS:START-->"
END = "<!--METRICS:END-->"


def _pytest_counts() -> tuple[int | None, int | None]:
    """跑一次 collect-only 拿用例数（不执行，快）。"""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:faulthandler"],
            cwd=ROOT, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        return None, None
    text = out.stdout + out.stderr
    m = re.search(r"(\d+)\s*/\s*(\d+)\s*tests collected", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)\s+tests collected", text)
    if m:
        return int(m.group(1)), None
    return None, None


def _iv_stats() -> dict:
    """区间扫描的真实落盘统计（只读 var/iv/*.parquet 或 meta）。"""
    out: dict = {"days": 0, "rows_total": 0, "per_day": {}}
    iv_dir = ROOT / "var" / "iv"
    if not iv_dir.exists():
        return out
    try:
        import pandas as pd
    except ImportError:
        return out
    for f in sorted(iv_dir.glob("*.parquet")):
        if "_meta" in f.name:
            continue
        try:
            df = pd.read_parquet(f)
        except Exception:  # noqa: BLE001
            continue
        n = len(df)
        if n == 0:
            continue
        out["days"] += 1
        out["rows_total"] += n
        out["per_day"][f.stem] = n
    return out


def _backtest() -> dict:
    """读取回测报告里的口径与关键数字。"""
    out: dict = {}
    for name, path in (
        ("judgement", ROOT / "var" / "backtest_judgement.json"),
        ("proxy_cost", ROOT / "var" / "backtest_proxy_open_cost.json"),
    ):
        if not path.exists():
            continue
        try:
            s = json.loads(path.read_text("utf-8")).get("summary") or {}
        except (OSError, json.JSONDecodeError):
            continue
        out[name] = {
            "n": s.get("filled_n"),
            "n_judged": s.get("n_judged"),
            "win_rate": s.get("win_rate"),
            "net_win_rate": s.get("net_win_rate"),
            "r_gross": s.get("expectancy_r"),
            "r_net": s.get("expectancy_r_net"),
            "weighted_r_net": s.get("expectancy_weighted_r_net"),
            "source": (s.get("plan_source") or {}).get("kind"),
            "cost_model": (s.get("plan_source") or {}).get("cost_model"),
        }
    return out


def _judged() -> dict:
    """**已结案**判断条数（复盘里最关键的那个数）。

    ⚠️ 口径：``judgement_history.jsonl`` 里同时有两种行：

    - ``mode="trail"`` —— 盘中轨迹（结论变化就落一行，**不是结案**）；
    - ``mode="eod"`` —— 日终快照，**这才是结案**；
    - ``mode`` **缺失** —— 早期格式的日终行（每天 5 张卡、无 mode 字段），
      **按结案计**（实测 25 条，形如 ``{as_of, at, card_id, status, ...}``）。

    第一版脚本把 trail 也算进去了，得出"686 条已结案"——
    真实值只有 **51 条**（trail 635 + eod 26 + 早期 25）。
    **把轨迹当结案，等于把「说了 635 次」当成「判对/判错 686 次」**
    ——这正是复盘里批评的那类自欺。
    """
    out = {"eod": 0, "trail": 0, "legacy": 0, "total": 0,
           "suspended": 0, "concluded": 0}
    p = ROOT / "data" / "memory" / "judgement_history.jsonl"
    if not p.exists():
        return out
    try:
        rows = [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]
    except (OSError, json.JSONDecodeError):
        return out
    for r in rows:
        m = r.get("mode")
        if m == "trail":
            out["trail"] += 1
            continue
        if m == "eod":
            out["eod"] += 1
        else:
            out["legacy"] += 1       # 早期日终行（无 mode 字段）
        out["total"] += 1
        st = str(r.get("status") or "").upper()
        if st == "SUSPENDED":
            out["suspended"] += 1
        elif st in ("CONFIRMED", "FALSIFIED"):
            out["concluded"] += 1
    return out


def _calib() -> int | None:
    p = ROOT / "data" / "calibration.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    n = 0
    for v in (d.get("samples") or {}).values():
        if isinstance(v, list):
            n += len(v)
    return n


def collect() -> dict:
    collected, total = _pytest_counts()
    return {
        "tests": {"collected": collected, "total": total},
        "iv": _iv_stats(),
        "backtest": _backtest(),
        "judged": _judged(),
        "calib_n": _calib(),
    }


def render(m: dict) -> str:
    t = m["tests"]
    iv = m["iv"]
    jd = m["judged"]
    lines = ["", "> **本区块由 `python -m scripts.docs_metrics` 生成，请勿手改。**", "",
             "| 数字 | 值 | 来源 |", "|---|---|---|"]
    if t.get("total") or t.get("collected"):
        lines.append(f"| 自动化测试 | **{t.get('collected')} 项收集**"
                     f"（`pytest --collect-only`） | 本次生成时实测 |")
    lines.append(f"| 区间扫描落盘 | **{iv['rows_total']:,} 行 / {iv['days']} 个交易日** | "
                 f"`var/iv/*.parquet` 实读 |")
    bt = m["backtest"]
    if "judgement" in bt:
        b = bt["judgement"]
        rn = b.get("r_net")
        nwr = b.get("net_win_rate")
        lines.append(
            f"| 决策口径回测 | {b.get('n')} 笔（计划 {b.get('n_judged')}）· 毛胜率 "
            f"{(b.get('win_rate') or 0):.1%}"
            + (f" / 净胜率 {nwr:.1%}" if nwr is not None else "")
            + f" · **逐笔 R** 毛 {b.get('r_gross'):+.4f} / 净 {rn:+.4f}"
            f"（组合贡献净 {b.get('weighted_r_net')}） | "
            f"`var/backtest_judgement.json`（{b.get('cost_model')}） |")
    if "proxy_cost" in bt:
        b = bt["proxy_cost"]
        lines.append(
            f"| 代理口径回测（**不能用于评价系统**） | {b.get('n')} 笔，毛胜率 "
            f"{(b.get('win_rate') or 0):.1%}，逐笔 R 净 {b.get('r_net')} | "
            f"`var/backtest_proxy_open_cost.json` |")
    # D15-16：**盘中轨迹条数不进这个门禁校验的块** —— 后端在跑时它每轮都在变
    # （681→685），会让「README 数字一致」这项在 100 秒的 pytest 里随机变红。
    # 只留稳定的日终行 / SUSPENDED / 有结论 三个。
    lines.append(f"| 日终判断行 | **{jd['total']} 条**（其中 **SUSPENDED {jd.get('suspended', 0)}**"
                 f" / 有结论 {jd.get('concluded', 0)}；盘中轨迹不计入） | "
                 f"`data/memory/judgement_history.jsonl` |")
    if m.get("calib_n") is not None:
        n = m["calib_n"]
        flag = "（**低于 30，不足以校准**）" if n < 30 else ""
        lines.append(f"| 置信度校准样本 | {n} 条{flag} | `data/calibration.json` |")
    lines.append("")
    return "\n".join(lines)


def _splice(text: str, block: str) -> str:
    pat = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
    body = f"{START}{block}{END}"
    if pat.search(text):
        return pat.sub(lambda _: body, text)
    return text


def main() -> None:
    ap = argparse.ArgumentParser(description="生成/校验 README 的可核验数字")
    ap.add_argument("--check", action="store_true", help="只校验，不一致则退出码 1")
    ap.add_argument("--show", action="store_true", help="只打印，不写文件")
    args = ap.parse_args()

    m = collect()
    block = render(m)
    if args.show:
        print(block)
        return
    text = README.read_text("utf-8")
    new = _splice(text, block)
    if args.check:
        if new != text:
            print("README 的数字区块已过期，请运行：python -m scripts.docs_metrics")
            raise SystemExit(1)
        print("README 数字区块与实测一致")
        return
    if new == text:
        print("无需更新")
        return
    README.write_text(new, encoding="utf-8")
    print("已更新 README 的数字区块")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    main()
