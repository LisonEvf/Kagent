/**
 * 个股取数缓存：同一只票的 `StockDetail` 只拉一次，多个面板共用。
 *
 * ## 为什么要单独一份
 *
 * 主图区（看板模式要对比 4 条线）、个股模式页头、筹码右栏、判断锚点都要
 * 同一只票的 `kline / intraday / chip`。若各组件自己 `api.stock()`，
 * 一张看板会打十几次同样的请求，还会因为返回顺序不同而出现"同一块屏上
 * 现价不一致"的闪动。
 *
 * 这里做三件事：**去重（inflight 合并）**、**短期缓存（15s）**、**批量预热**。
 * 不引入新的状态管理：组件用 `useStock(code)` 订阅，失败静默（图表空态兜底）。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { StockDetail } from '../types'

const TTL_MS = 15_000
const cache = new Map<string, { at: number; detail: StockDetail }>()
const inflight = new Map<string, Promise<StockDetail | null>>()
const listeners = new Set<() => void>()

function emit() { listeners.forEach((fn) => fn()) }

export async function prefetchStock(code: string, window = 120): Promise<StockDetail | null> {
  if (!code) return null
  const key = `${code}|${window}`
  const hit = cache.get(key)
  if (hit && Date.now() - hit.at < TTL_MS) return hit.detail
  const running = inflight.get(key)
  if (running) return running
  const p = api.stock(code, window)
    .then((detail) => {
      cache.set(key, { at: Date.now(), detail })
      emit()
      return detail
    })
    .catch(() => cache.get(key)?.detail ?? null)
    .finally(() => { inflight.delete(key) })
  inflight.set(key, p)
  return p
}

/** 批量预热（看板对比一组 4–6 只票时用） */
export function prefetchStocks(codes: string[]) {
  for (const c of codes) void prefetchStock(c)
}

export function useStock(code: string | undefined, window = 120): StockDetail | null {
  const key = code ? `${code}|${window}` : ''
  const [detail, setDetail] = useState<StockDetail | null>(() => (key ? cache.get(key)?.detail ?? null : null))

  useEffect(() => {
    if (!code) { setDetail(null); return }
    let alive = true
    const sync = () => {
      if (!alive) return
      const hit = cache.get(key)
      if (hit) setDetail(hit.detail)
    }
    listeners.add(sync)
    // 键（代码+窗口）变化时先清空：否则会短暂显示上一个窗口的筹码/现价
    setDetail(cache.get(key)?.detail ?? null)
    void prefetchStock(code, window).then(sync)
    return () => { alive = false; listeners.delete(sync) }
  }, [code, window, key])

  return detail
}