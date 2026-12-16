/**
 * 时间轴（看板第三行）：当日闭环节点 + 下一验证倒计时。
 *
 * 从页脚搬到顶栏下第三行，原因：
 *   1. 页脚 50px 一直占着，但一天里真正"要看时间"的时刻只有几个；
 *   2. 搬上来以后它和顶栏、持仓带连成一条 96px 的"状态带"，
 *      主舞台从 650px 涨到 750px（1366 下也能一次看到更多图）；
 *   3. PR3 会在这里接 **点击回看**：点节点 → 进入该时段回顾模式。
 *
 * PR1 只做骨架与状态渲染，点击暂时无行为（`onPick` 留好口子）。
 */

import { useEffect, useState } from 'react'
import type { TimelineNode } from '../types'

function until(target: string): string {
  const t = new Date(target.replace(' ', 'T'))
  if (Number.isNaN(t.getTime())) return '—'
  const diff = t.getTime() - Date.now()
  if (diff <= 0) return '已到点'
  const h = Math.floor(diff / 3600000)
  const m = Math.floor((diff % 3600000) / 60000)
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`
  return `${h}h ${String(m).padStart(2, '0')}m`
}

export function TimelineBar({
  nodes,
  nextCheck,
  onPick,
  reviewId,
}: {
  nodes: TimelineNode[]
  nextCheck: string
  onPick?: (node: TimelineNode) => void
  /** 正在回看的节点 id（高亮） */
  reviewId?: string
}) {
  const [, setTick] = useState(0)
  useEffect(() => {
    const t = window.setInterval(() => setTick((v) => v + 1), 30_000)
    return () => window.clearInterval(t)
  }, [])

  return (
    <div className="timeline3" role="group" aria-label="当日时间轴">
      {nodes.map((n) => (
        <button
          key={n.id}
          className={`tl3 ${n.state}${reviewId === n.id ? ' review' : ''}`}
          onClick={() => onPick?.(n)}
          aria-current={reviewId === n.id ? 'true' : undefined}
          title={`${n.time} ${n.label}${n.focus ? ` — ${n.focus}` : ''}`}
        >
          <span className="t">{n.time}</span>
          <span className="l">{n.label}</span>
          {n.state === 'now' && <span className="nw">此刻</span>}
        </button>
      ))}
      <div className="tlcount3">
        <span>下一验证</span>
        <b>{nextCheck}</b>
        <span>还有 {until(nextCheck)}</span>
      </div>
    </div>
  )
}
