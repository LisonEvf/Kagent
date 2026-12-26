"""
竞价数据三个增强：
1. 历史日竞价：读 `auction/{date}.parquet`（结构与 intraday 相同，全市场逐笔）；
2. 竞价成交量：前端用累计撮合量算增量画柱；
3. 竞价分段：09:15–09:20 可撤单 / 09:20–09:25 不可撤单（前端绘制）。

## 历史数据的真实覆盖

`opentdx/db/data/auction/` 只有 **10 天**（2026-09-29 ~ 2026-10-19），
而 `intraday/` 有 33 天。所以历史回看时：
- 命中 auction 文件 → 返回真实逐笔
- 没有文件 → 返回 `[]`，并在 `auction_src="none"` 里说明，
  前端据此不画竞价段（而不是画一段假数据）

## 当日

优先读当日落盘（收盘后才有）；没有落盘就走实时 `stock_auction`（盘中）。
"""

import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(ROOT, 'kagent', 'live', 'api_iv_chart.py')

OLD_HELPER_START = 'def _auction_ticks(code: str) -> list[dict]:'
NEW = '''def _auction_ticks(code: str, day: str | None = None) -> tuple[list[dict], str]:
    """竞价逐笔：返回 ``(ticks, src)``，src ∈ {"local", "live", "none"}。

    优先级：
    1. 该交易日的落盘文件 `auction/{day}.parquet`（结构与 intraday 相同）；
    2. 当日且无落盘 → 实时 `stock_auction`；
    3. 其余 → 空（历史覆盖率有限，不拿别的日子冒充）。
    """
    import pyarrow.parquet as pq

    target = day or date.today().strftime("%Y-%m-%d")
    p = _data_root() / "auction" / f"{target}.parquet"
    if p.exists():
        try:
            t = pq.read_table(p, columns=["symbol_key", "time", "price", "matched", "unmatched"])
            df = t.to_pandas()
            key = f"SZ.{code}" if code.startswith(("0", "3")) else f"SH.{code}"
            sub = df[df["symbol_key"].astype(str) == key]
            if sub.empty:
                sub = df[df["symbol_key"].astype(str).str.endswith(code)]
            if not sub.empty:
                sub = sub.sort_values("time")
                out = []
                for _, r in sub.iterrows():
                    price = float(r["price"] or 0)
                    if price <= 0:
                        continue
                    out.append({
                        "t": str(r["time"])[:8],
                        "price": round(price, 2),
                        "matched": int(r["matched"] or 0),
                        "unmatched": int(r["unmatched"] or 0),
                    })
                return out, "local"
        except Exception as exc:  # noqa: BLE001 - 落盘读取失败退回实时
            log.info("[iv] 历史竞价读取失败 %s %s：%s", code, target, exc)

    if day and day != date.today().strftime("%Y-%m-%d"):
        return [], "none"

    try:
        from kagent.data.enums import MARKET

        from kagent.live.api import get_service
        from kagent.live.service import market_of

        svc = get_service()
        mk = MARKET.SH if market_of(code) == "SH" else MARKET.SZ
        raw = svc.client().stock_auction(mk, code) or {}
        out: list[dict] = []
        for it in (raw.get("items") or []):
            t = it.get("time")
            price = float(it.get("price") or 0)
            if t is None or price <= 0:
                continue
            out.append({
                "t": t.strftime("%H:%M:%S") if hasattr(t, "strftime") else str(t)[:8],
                "price": round(price, 2),
                "matched": int(it.get("matched") or 0),
                "unmatched": int(it.get("unmatched") or 0),
            })
        return out, ("live" if out else "none")
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] 竞价逐笔不可用 %s：%s", code, exc)
        return [], "none"
'''


def main() -> int:
    s = io.open(P, encoding='utf-8').read()
    if 'auction_src' in s:
        print('already patched')
        return 0

    a = s.find(OLD_HELPER_START)
    if a < 0:
        print('WARN helper not found')
        return 1
    # helper 结束：下一个顶层 def
    b = s.find('\ndef ', a + 10)
    s = s[:a] + NEW + '\n' + s[b + 1:]

    # 调用点
    old_call = '''    # 集合竞价逐笔（09:15–09:25）：只对当日提供，历史日没有落盘
    payload["auction_ticks"] = _auction_ticks(code) if is_today else []'''
    new_call = '''    # 集合竞价逐笔（09:15–09:25）：优先用该交易日落盘，其次当日实时
    payload["auction_ticks"], payload["auction_src"] = _auction_ticks(code, target)'''
    if old_call not in s:
        print('  WARN call site not found')
        return 1
    s = s.replace(old_call, new_call, 1)
    io.open(P, 'w', encoding='utf-8').write(s)
    print('patched auction_ticks with local history')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())