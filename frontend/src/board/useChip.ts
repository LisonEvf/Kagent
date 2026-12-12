/**
 * 筹码口径解析（三个来源统一成一个 ChipData 形状）。
 *
 * | window | 口径 | 数据 |
 * |---|---|---|
 * | `0`  | 当日实时筹码 | `/api/v2/iv/chip?days=1`（分钟成交 + 换手衰减） |
 * | `-5` | 5 日分时筹码 | `/api/v2/iv/chip?days=5`（5 个交易日分钟成交合并，**不是 5 根日线**） |
 * | `>0` | 日线筹码     | `/api/v2/stock?chip_window=N`（换手衰减 + 三角核） |
 *
 * 这样"分时页看当日筹码、5 分页看 5 日分时筹码、日K 页看 60 日筹码"是**真的两套算法**，
 * 不是同一个数字换标签。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { ChipData } from '../types'
import { useStock } from './useStockCache'

export interface ChipResult {
  chip: ChipData | null
  /** 人读的口径名：当日分时 / 5日分时 / 60日 */
  label: string
  loading: boolean
  basis?: 'absolute' | 'relative'
}

export function useChip(code: string, window: number): ChipResult {
  const isIntraday = window <= 0
  const daysN = window === 0 ? 1 : Math.abs(window)
  const [intraChip, setIntraChip] = useState<ChipData | null>(null)
  const [loading, setLoading] = useState(false)
  const [basis, setBasis] = useState<'absolute' | 'relative' | undefined>(undefined)

  // 日线口径：沿用 stock 接口（同时提供现价/日K等其他数据用不上时也安全）
  const stock = useStock(code, window > 0 ? window : 60)

  useEffect(() => {
    if (!isIntraday || !code) { setIntraChip(null); return }
    let alive = true
    setLoading(true)
    api.ivChipIntraday(code, daysN)
      .then((r) => {
        if (!alive) return
        if (!r.available) { setIntraChip(null); return }
        setIntraChip({
          bins: r.bins.map((b) => ({ price: b.price, weight: b.weight, profit: b.profit })),
          avg_cost: r.avg_cost,
          profit_ratio: r.profit_ratio,
          range90: r.range90,
          peak: r.peak,
          last_close: r.last_close,
          bars_used: r.bars_used,
          method: r.method,
          derived: r.derived,
        })
        setBasis(r.basis)
      })
      .catch(() => { if (alive) setIntraChip(null) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [code, daysN, isIntraday])

  if (isIntraday) {
    return {
      chip: intraChip,
      label: daysN === 1 ? '当日分时' : `${daysN}日分时`,
      loading,
      basis,
    }
  }
  return {
    chip: stock?.chip ?? null,
    label: `${stock?.chip?.bars_used ?? window} 日`,
    loading: false,
  }
}
