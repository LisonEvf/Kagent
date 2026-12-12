"""
概念线算完了，但快照还在用旧缓存 → 最多要等 5 分钟才出现在界面上。

## 现象

夜间 `phase=IDLE`，快照 TTL 是 `max(ttl_s, 300)` = 5 分钟。
后台预热线程把 20 条概念线算好放进 `_CONCEPT_CACHE`，但 `/api/v2/bootstrap`
仍返回 5 分钟前那份**没有概念线**的快照，界面上「概念线预热中…」一直挂着。

## 修法

概念线刷新成功后，**主动让快照内存缓存失效**，下次请求就会重建并带上概念线。

只清内存、不删磁盘（磁盘缓存负责离线降级，5 分钟内重建一次不算浪费）。

新增 `LiveMarketService.invalidate_snapshot()`，在 `refresh_concept_lines`
成功后调用；用 `getattr` 防御，避免 model 层依赖 service 的私有实现。
"""

import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVC = os.path.join(ROOT, 'kagent', 'live', 'service.py')
SRC = os.path.join(ROOT, 'kagent', 'live', 'theme_lines_source.py')


def patch_service() -> None:
    s = io.open(SVC, encoding='utf-8').read()
    if 'def invalidate_snapshot' in s:
        print('service already patched')
        return
    old = '''    def snapshot_peek(self) -> dict | None:'''
    new = '''    def invalidate_snapshot(self) -> None:
        """让内存快照失效，下次请求重建。

        用于"某个增强块（如概念线）后算好了，但快照里还是旧版本"的场景：
        IDLE 阶段快照 TTL 是 5 分钟，不失效就要等满 5 分钟才看得到新数据。
        **只清内存，不动磁盘**——磁盘缓存负责离线降级。
        """
        with self._lock:
            self._mem.pop("market_snapshot", None)

    def snapshot_peek(self) -> dict | None:'''
    if old not in s:
        print('  WARN snapshot_peek not found')
        return
    s = s.replace(old, new, 1)
    io.open(SVC, 'w', encoding='utf-8').write(s)
    print('patched service.invalidate_snapshot')


def patch_source() -> None:
    s = io.open(SRC, encoding='utf-8').read()
    old = '''        _apply_heat_trend(data.get("lines") or [])
        with _CONCEPT_LOCK:
            _CONCEPT_CACHE.update({
                "lines": data.get("lines") or [],
                "stats": data.get("stats") or {},
                "at": time.time(),
                "warming": False,
            })'''
    new = '''        _apply_heat_trend(data.get("lines") or [])
        with _CONCEPT_LOCK:
            _CONCEPT_CACHE.update({
                "lines": data.get("lines") or [],
                "stats": data.get("stats") or {},
                "at": time.time(),
                "warming": False,
            })
        # 快照里还是"没有概念线"的旧版本 → 主动失效，让下次请求重建时带上
        try:
            drop = getattr(svc, "invalidate_snapshot", None)
            if callable(drop):
                drop()
        except Exception:  # noqa: BLE001 - 失效失败不影响概念线本身
            pass'''
    if old not in s:
        print('  WARN concept cache update not found')
        return
    s = s.replace(old, new, 1)
    io.open(SRC, 'w', encoding='utf-8').write(s)
    print('patched refresh to invalidate snapshot')


def main() -> int:
    patch_service()
    patch_source()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())