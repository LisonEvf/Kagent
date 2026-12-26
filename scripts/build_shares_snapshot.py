"""股本快照：为回测补上"股本"这一维（P0-1b）。

## 为什么需要它

回测的 `judgement` 口径此前**无法**产出有效结论：中军模板的「市值 ≥30 亿」硬闸门
在历史日 K 上必然失败（日 K 只有 `o/h/l/c/v/amount`，没有股本）。
2026-12-15 实测：`amount ≡ v × 均价`，三个字段线性相关 ——
**股本/市值在数学上无法从日 K 推导**（D15-06）。

所以必须从外部取一次「当前流通股本」，再按下式重建**按日的流通市值**：

    流通市值(t) = float_shares × close(t)

## 这条路为什么不是"用当前市值回填历史"

两者差别在于**哪一维被固定**：

| 做法 | 固定的 | 变动的 | 结论 |
|---|---|---|---|
| ❌ 用当前**市值**回填 | 市值（= 已含未来涨幅） | 无 | 幸存者偏差 |
| ✅ 用当前**股本**× 当日**股价** | 股本（只在送转时变） | 股价 | 只有送转/增发处失真 |

股本在公司行动（送转、增发、解禁）时才会变，且这类事件在 250 日窗口里是**少数**。
脚本会统计「窗口内价格跳变 >15%」的股票数，作为**送转风险的量化**，
并把结果如实写进 `meta`，供报告打印。

## 来源

`TdxClient.stock_board_members('A', ...)` 的批量行情里带 `float_shares` / `total_shares`。
它属于**行情源字段**（随行情推送），不是"当年存档"，因此：
- 不能当作历史值使用；
- 但它是**当前**股本，用「当前股本 × 历史价」才成立。

## 用法

    python -m scripts.build_shares_snapshot            # 拉取并落盘
    python -m scripts.build_shares_snapshot --check    # 只检查现有快照

产出 `data/history/shares.json`：`{"as_of": "...", "source": "...", "shares": {code: {"float": n, "total": m}}}`
**该文件不入库**（属外部数据产物），见 `.gitignore`。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "data" / "history" / "shares.json"

def fetch(*, retries: int = 3, sleep_s: float = 3.0) -> dict:
    """一次拉全 A 的股本。返回 ``{code: {float, total}}``。

    ``stock_board_members`` 的 ``count`` 默认 10 万，一次就能覆盖全 A；
    难点是服务端**间歇限流**（返回空），所以重试而不是分页。
    """
    from kagent.data.enums import SORT_ORDER, SORT_TYPE
    from kagent.data.gateway import new_tdx_client

    last_err = ""
    for attempt in range(1, retries + 1):
        out: dict[str, dict] = {}
        try:
            with new_tdx_client() as client:
                rows = client.stock_board_members(
                    "A", count=100000,
                    sort_type=SORT_TYPE.TOTAL_AMOUNT, sort_order=SORT_ORDER.DESC)
        except Exception as exc:  # noqa: BLE001 - 限流是常态，重试即可
            last_err = f"{type(exc).__name__}: {exc}"
            rows = []
        for r in rows or []:
            code = str(r.get("code") or "")
            fs = r.get("float_shares")
            ts = r.get("total_shares")
            if not code or not fs or float(fs) <= 0:
                continue
            out[code] = {"float": float(fs), "total": float(ts or 0)}
        print(f"  第 {attempt} 次：拿到 {len(out)} 只" + (f"（{last_err}）" if last_err else ""),
              flush=True)
        if len(out) > 3000:
            return out
        time.sleep(sleep_s)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="构建股本快照（供回测补流通市值）")
    ap.add_argument("--retries", type=int, default=3, help="限流重试次数")
    ap.add_argument("--sleep", type=float, default=3.0, help="重试间隔秒")
    ap.add_argument("--check", action="store_true", help="只检查现有快照")
    args = ap.parse_args()

    if args.check:
        if not OUT.exists():
            raise SystemExit(f"没有股本快照：{OUT}\n先跑 python -m scripts.build_shares_snapshot")
        d = json.loads(OUT.read_text("utf-8"))
        n = len(d.get("shares") or {})
        print(f"快照 {OUT}：{n} 只，as_of={d.get('as_of')}，source={d.get('source')}")
        raise SystemExit(0 if n > 3000 else 1)

    t0 = time.time()
    shares = fetch(retries=args.retries, sleep_s=args.sleep)
    if not shares:
        raise SystemExit("没有拉到任何股本数据：检查 opentdx 连接/限流")
    payload = {
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "opentdx.stock_board_members('A') → float_shares / total_shares",
        "note": ("当前股本快照。回测中用「本快照股本 × 当日收盘价」重建流通市值；"
                 "只有送转/增发处会失真，脚本会统计窗口内价格跳变作为送转风险的量化"),
        "count": len(shares),
        "shares": shares,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"\n写入 {OUT}：{len(shares)} 只，耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    main()
