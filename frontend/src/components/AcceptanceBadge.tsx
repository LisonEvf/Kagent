/** 采信徽章 §8.6：5 态 + 验证时间 + event_id；点击跳验证记录。动画仅状态变更脉冲一次。 */
import { useEffect, useState } from 'react'
import { BADGE_GLYPH, BADGE_LABEL } from '../types'
import type { BadgeState } from '../types'

export function AcceptanceBadge({
  state,
  eventId,
  onClick,
}: {
  state: BadgeState | null
  eventId?: string
  onClick?: () => void
}) {
  const [pulse, setPulse] = useState(false)
  useEffect(() => {
    if (!state) return
    setPulse(true)
    const t = window.setTimeout(() => setPulse(false), 320)
    return () => clearTimeout(t)
  }, [state])

  if (!state) return null
  return (
    <span
      className={`card-badge ${badgeCls(state)} ${pulse ? 'badge-pulse' : ''}`}
      title={eventId ? `event_id: ${eventId}` : undefined}
      onClick={onClick}
      style={{ cursor: onClick ? 'pointer' : 'default' }}
    >
      {BADGE_GLYPH[state]} {BADGE_LABEL[state]}
    </span>
  )
}

function badgeCls(state: BadgeState): string {
  switch (state) {
    case 'confirmed':
    case 'accepted':
      return 'ok'
    case 'pending':
      return 'warn'
    case 'falsified':
      return 'block'
    case 'recompute':
      return 'gray'
    default:
      return ''
  }
}
