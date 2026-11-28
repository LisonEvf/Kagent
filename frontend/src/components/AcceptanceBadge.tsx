/** 采信徽章 §8.6：5 态 + 验证时间 + event_id；点击跳验证记录。动画仅状态变更脉冲一次。 */
import { useEffect, useState } from 'react'
import { BADGE_GLYPH, BADGE_LABEL } from '../types'
import type { BadgeState } from '../types'

export function AcceptanceBadge({
  state,
  eventId,
  verifiedAt,
  onClick,
}: {
  state: BadgeState | null
  eventId?: string
  verifiedAt?: string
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
  // 鲁棒性：未注册的 state 兜底 pending，避免 BADGE_GLYPH[state] 读取 undefined。
  const glyph = BADGE_GLYPH[state] ?? BADGE_GLYPH.pending
  const label = BADGE_LABEL[state] ?? BADGE_LABEL.pending
  const titleParts = [
    eventId ? `event_id: ${eventId}` : undefined,
    verifiedAt ? `核验时间: ${verifiedAt}` : undefined,
  ].filter(Boolean)
  return (
    <span
      className={`card-badge ${badgeCls(state)} ${pulse ? 'badge-pulse' : ''}`}
      title={titleParts.join(' · ') || undefined}
      onClick={onClick}
      style={{ cursor: onClick ? 'pointer' : 'default' }}
    >
      {glyph} {label}
      {verifiedAt ? <span className="verified-at">· {verifiedAt}</span> : null}
    </span>
  )
}

function badgeCls(state: BadgeState): string {
  switch (state) {
    case 'confirmed':
      return 'ok'
    case 'warning':
      return 'warn'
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
