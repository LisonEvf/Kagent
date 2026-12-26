"""
分时图要包含集合竞价：`/iv/chart` 补 `auction_ticks`。

## 为什么

用户："分时需要有竞价"。

现在竞价数据只在右栏的小面板里（68 笔），分时图从 09:30 才开始画。
实际看盘时，**09:15–09:25 的竞价过程本身就是一段行情**：高开多少、
价格怎么被压/托、撮合量怎么堆——这些应该和分时连成一条线看。

## 做法

`GET /api/v2/iv/chart/{code}` 增加：
```json
"auction_ticks": [{"t":"09:15:00","price":395.0,"matched":538,"unmatched":4}, ...]
```

- 只在**当日**返回（历史日的竞价逐笔没有落盘，返回 `[]`，前端据此不画）；
- 取数失败不影响主图（返回 `[]`）；
- 复用 `stock_auction`，不新增行情调用。
"""

import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(ROOT, 'kagent', 'live', 'api_iv_chart.py')

OLD = '''    try:
        payload["chips"] = _chips(code, target)
    except Exception as exc:  # noqa: BLE001 - 筹码是派生数据，失败不影响主图
        log.info("[iv] 筹码计算失败 %s：%s", code, exc)'''

NEW = '''    try:
        payload["chips"] = _chips(code, target)
    except Exception as exc:  # noqa: BLE001 - 筹码是派生数据，失败不影响主图
        log.info("[iv] 筹码计算失败 %s：%s", code, exc)

    # 集合竞价逐笔（09:15–09:25）：只对当日提供，历史日没有落盘
    payload["auction_ticks"] = _auction_ticks(code) if is_today else []'''


HELPER = '''

def _auction_ticks(code: str) -> list[dict]:
    """当日集合竞价逐笔：价格 / 累计撮合量 / 未匹配量。

    失败返回空列表——竞价只是把分时前段补齐，取不到不该影响主图。
    """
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
            if t is None or not float(it.get("price") or 0):
                continue
            out.append({
                "t": t.strftime("%H:%M:%S") if hasattr(t, "strftime") else str(t)[:8],
                "price": round(float(it.get("price") or 0), 2),
                "matched": int(it.get("matched") or 0),
                "unmatched": int(it.get("unmatched") or 0),
            })
        return out
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] 竞价逐笔不可用 %s：%s", code, exc)
        return []
'''


def main() -> int:
    s = io.open(P, encoding='utf-8').read()
    if 'auction_ticks' in s:
        print('already patched')
        return 0
    if OLD not in s:
        print('WARN chips block not found')
        return 1
    s = s.replace(OLD, NEW, 1)

    # helper 插到 _auction 定义之后
    anchor = 'def _load_history('
    if anchor not in s:
        print('  WARN anchor not found')
        return 1
    s = s.replace(anchor, HELPER.strip() + '\n\n\n' + anchor, 1)
    io.open(P, 'w', encoding='utf-8').write(s)
    print('patched auction_ticks in iv chart')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())