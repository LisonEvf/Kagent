/** 时间轴：当日闭环 + 下一验证节点倒计时（判断挂起的时间锚点）。 */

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

export function Timeline({
  nodes,
  nextCheck,
}: {
  nodes: TimelineNode[]
  nextCheck: string
}) {
  const [, setTick] = useState(0)
  useEffect(() => {
    const t = window.setInterval(() => setTick((v) => v + 1), 30000)
    return () => window.clearInterval(t)
  }, [])

  return (
    <footer className="timeline">
      {nodes.map((n, i) => (
        <div className={`tl-node ${n.state}`} key={n.id}>
          {i > 0 && <span className="line" />}
          <span className="tm">{n.time}</span>
          <span className="lb">{n.label}</span>
        </div>
      ))}
      <div className="tl-count">
        <span>下一验证节点</span>
        <b>{nextCheck}</b>
        <span>还有 {until(nextCheck)}</span>
      </div>
    </footer>
  )
}
