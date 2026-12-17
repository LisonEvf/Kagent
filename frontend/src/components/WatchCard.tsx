/**
 * 关注卡片：聚焦关注 / 该时段的关注名单 / 关注档案快照 三处共用。
 *
 * 整卡可点 → 进入个股详情（调用方传 onClick；看板里走 useFocus.openStock）。
 * 键盘可达：role=button + Enter/Space。
 *
 * 设计约束：
 *  - 卡片只放「一眼能决定要不要点进去」的信息：名字/代码/涨跌/标签/前两条理由；
 *  - 完整理由放 title（hover 可看）；更多细节点进个股页看。
 */

import type { KeyboardEvent } from 'react'

const FOCUS_SHORT: Record<string, string> = {
  accel: '加速',
  lead: '引领',
}

export const KIND_LABEL: Record<string, string> = {
  plan: '计划',
  hold: '持仓',
  candidate: '模板候选',
  pool: '观察池',
}

export function kindsLabel(kinds?: string[] | null): string[] {
  return (kinds ?? []).map((k) => KIND_LABEL[k] ?? k)
}

export function focusShort(signals?: string[] | null): string {
  return (signals ?? []).map((s) => FOCUS_SHORT[s] ?? s).join('/')
}

/**
 * 「等待回踩确认」：回踩确认模板的候选，或已高于买点区（等回踩）的候选。
 * 常几十只 → 在名单里折叠成一组，默认收起。
 */
export function isPullbackWaiting(it: { label?: string; facts?: Record<string, unknown> }): boolean {
  return it.label === '回踩确认' || it.facts?.zone_state === 'above_zone'
}

export interface WatchCardProps {
  code: string
  name: string
  /** 主标签：如 建仓观察 / 回踩确认 / 中军蓄势 / 龙头 */
  label?: string
  /** 来源 kinds（已翻译，如 「计划 · 观察池」） */
  kinds?: string[]
  chg?: number | null
  why?: string[]
  focus?: boolean
  focusSignals?: string[]
  score?: number | null
  /** 之后已退出（档案条目） */
  gone?: string | null
  /** 点击 → 个股详情 */
  onClick?: () => void
}

export function WatchCard({
  code, name, label, kinds, chg, why, focus, focusSignals, score, gone, onClick,
}: WatchCardProps) {
  const bullets = (why ?? []).slice(0, 2)
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onClick?.()
    }
  }
  return (
    <article
      className={`wcard${focus ? ' is-focus' : ''}${onClick ? ' is-clickable' : ''}`}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onClick={onClick}
      onKeyDown={onClick ? onKey : undefined}
      aria-label={onClick ? `${name} ${code}，点击进入个股详情` : undefined}
      title={`${name} ${code}${onClick ? ' · 点击进入个股详情' : ''}`}
    >
      <div className="wcard-top">
        {label && <span className="wa-kind">{label}</span>}
        {focus && <span className="wa-focus-tag">聚焦 · {focusShort(focusSignals)}</span>}
        {score != null && <span className="wcard-score faint">分 {Math.round(score)}</span>}
      </div>
      <div className="wcard-title">
        <b>{name}</b>
        <code className="wa-code">{code}</code>
        {typeof chg === 'number' && Number.isFinite(chg) && (
          <span className={`wcard-chg ${chg >= 0 ? 'up' : 'down'}`}>
            {chg >= 0 ? '+' : ''}{chg.toFixed(2)}%
          </span>
        )}
      </div>
      {bullets.length > 0 && (
        <ul className="wcard-why">
          {bullets.map((w, i) => <li key={i} title={w}>{w}</li>)}
        </ul>
      )}
      <div className="wcard-foot">
        <span className="faint wcard-kinds">{(kinds ?? []).join(' · ')}</span>
        {gone && <span className="wa-gone">{gone}</span>}
        {onClick && <span className="wcard-go">看详情 →</span>}
      </div>
    </article>
  )
}
