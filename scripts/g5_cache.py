"""
分时接口慢（实测 3.4–6.7 秒）：加短 TTL 缓存。

## 实测

打开个股 → `/api/v2/iv/chart/300308?period=1` 两次调用分别耗 **3412ms / 6750ms**。
这段时间界面显示「取数中…」，用户感受就是"分时加载不出来"。

耗时构成：读 parquet（240 行/票，全市场文件约 130 万行）+ 聚合 + 竞价 + 筹码。
同一只票在切页签、StrictMode 双跑时会重复付这个成本。

## 改法

进程内缓存，键 = (code, day, period)，TTL 分两档：
- 当日（is_today）：12 秒（盘中要新鲜）
- 历史日：10 分钟（数据不会变）

只缓存成功的响应；异常不缓存。
"""

import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(ROOT, 'kagent', 'live', 'api_iv_chart.py')


def main() -> int:
    s = io.open(P, encoding='utf-8').read()
    if '_CHART_CACHE' in s:
        print('already patched')
        return 0

    old = '''    target = day or date.today().strftime("%Y-%m-%d")
    is_today = target == date.today().strftime("%Y-%m-%d")
'''
    new = '''    target = day or date.today().strftime("%Y-%m-%d")
    is_today = target == date.today().strftime("%Y-%m-%d")

    # 缓存：单票单日单周期结果。当日 12s（要新鲜），历史 10 分钟（不会变）。
    ck = (code, target, period)
    now = time.time()
    with _CHART_LOCK:
        hit = _CHART_CACHE.get(ck)
        if hit and now - hit[0] < (12.0 if is_today else 600.0):
            return hit[1]
'''
    if old not in s:
        print('  WARN target block not found')
        return 1
    s = s.replace(old, new, 1)

    # 返回前写缓存
    old_ret = '''        log.info("[iv] 筹码计算失败 %s：%s", code, exc)
    return payload'''
    new_ret = '''        log.info("[iv] 筹码计算失败 %s：%s", code, exc)
    with _CHART_LOCK:
        _CHART_CACHE[ck] = (time.time(), payload)
        if len(_CHART_CACHE) > 400:          # 简单上限，避免无限增长
            for k in list(_CHART_CACHE)[:200]:
                _CHART_CACHE.pop(k, None)
    return payload'''
    if old_ret not in s:
        print('  WARN return block not found')
        return 1
    s = s.replace(old_ret, new_ret, 1)

    # 模块级缓存 + 锁
    anchor = 'PERIODS = (1, 5, 15, 30, 60)'
    if anchor in s:
        s = s.replace(anchor, anchor + '''

# 分时结果缓存：同一只票/同一天/同一周期只算一次（读 parquet 很贵）
_CHART_CACHE: dict = {}
_CHART_LOCK = threading.Lock()''', 1)
    else:
        print('  WARN PERIODS anchor not found')

    # 确保 import threading / time
    if 'import threading' not in s:
        s = s.replace('import os', 'import os\nimport threading', 1)
    if '\nimport time' not in s and 'import time' not in s.split('PERIODS')[0]:
        s = s.replace('import threading', 'import threading\nimport time', 1)
    io.open(P, 'w', encoding='utf-8').write(s)
    print('patched iv chart cache')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())