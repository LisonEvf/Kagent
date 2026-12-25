/**
 * 聚焦关注卡片的「关键线段」。
 *
 * 关注理由由后端 focus_watch 按日级字段算出；分时图不能伪造一条直接参与
 * 该公式的线段。这里用公开、可复核的分时规则给出一条辅助证据：
 *   - 加速信号：看最近 90 个分时点，找涨幅最大的 20 点连续上行段；
 *   - 引领信号：在全日找涨幅最大的 20 点连续上行段。
 * 只返回起止点，不改变后端关注结论，也不构成买卖建议。
 */

import type { IntradayPoint } from '../types'

export interface FocusKeySegment {
  start: string
  end: string
  gainPct: number
  label: string
  method: string
}

export function findFocusSegment(
  points: IntradayPoint[],
  signals: string[],
): FocusKeySegment | null {
  const data = (points ?? []).filter((p) => Number.isFinite(p.p) && p.p > 0)
  const n = data.length
  if (n < 4) return null

  const windowSize = Math.min(20, n - 1)
  const isAccel = (signals ?? []).includes('accel')
  const firstStart = isAccel ? Math.max(0, n - 90) : 0
  let bestStart = -1
  let bestGain = 0
  let bestVolume = -1

  for (let start = firstStart; start + windowSize < n; start += 1) {
    const end = start + windowSize
    const from = data[start].p
    const to = data[end].p
    const gain = (to / from - 1) * 100
    if (!Number.isFinite(gain) || gain <= 0) continue
    let volume = 0
    for (let i = start; i <= end; i += 1) {
      volume += Number.isFinite(data[i].v) ? data[i].v : 0
    }
    // 涨幅优先；同涨幅时选成交更密的一段，避免挑到无量的巧合低点。
    if (gain > bestGain + 1e-9 || (Math.abs(gain - bestGain) <= 1e-9 && volume > bestVolume)) {
      bestStart = start
      bestGain = gain
      bestVolume = volume
    }
  }

  if (bestStart < 0) return null
  const end = bestStart + windowSize
  return {
    start: data[bestStart].t,
    end: data[end].t,
    gainPct: Math.round(bestGain * 100) / 100,
    label: isAccel ? '近期加速段' : '日内引领段',
    method: isAccel
      ? `近 90 点内 · ${windowSize} 点窗口最大涨幅`
      : `全日 · ${windowSize} 点窗口最大涨幅`,
  }
}
