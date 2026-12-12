/**
 * 概念线预热提示：首屏那一刻概念线可能还没算出来。
 *
 * 后端把概念内聚类放在后台线程（约 26s 冷启动），快照构建路径只读缓存。
 * 于是开头几十秒 `concept_stats.warming` 为 true、概念线为空 ——
 * 用户看到"只有大盘结构线"会以为功能坏了。
 *
 * 这个小组件只在 warming 时出现，算完自动消失。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'

export function ConceptWarmChip() {
  const [warming, setWarming] = useState(false)
  const [n, setN] = useState(0)

  useEffect(() => {
    let alive = true
    const tick = async () => {
      try {
        const r = (await api.bootstrap()) as unknown as {
          market?: { theme_lines?: { concept_stats?: { warming?: boolean }; lines?: unknown[] } }
        }
        if (!alive) return
        const cs = r.market?.theme_lines?.concept_stats
        const lines = r.market?.theme_lines?.lines ?? []
        const conceptN = (lines as Array<{ kind?: string }>).filter((l) => l?.kind === 'concept').length
        setN(conceptN)
        setWarming(Boolean(cs?.warming) || conceptN === 0)
      } catch {
        /* 忽略：只是提示 */
      }
    }
    void tick()
    const t = window.setInterval(tick, 8000)
    return () => {
      alive = false
      window.clearInterval(t)
    }
  }, [])

  if (!warming) return null

  return (
    <span className="bfchip warming" title="概念内聚类在后台计算（约 20–30 秒），完成后题材线自动出现">
      <span className="dot" />
      {n === 0 ? '概念线预热中…' : `概念线 ${n} 条 · 预热中`}
    </span>
  )
}