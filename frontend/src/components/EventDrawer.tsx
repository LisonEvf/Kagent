/** 盘中事件抽屉（E5：折叠/角标/事件抽屉）。
 * 右侧滑入，展示一条未处理盘中事件；⏱ 3.2s 后自动收起（plan §E5）。
 * 底部「采纳 / 忽略」按钮可立即处理并关闭抽屉；处理时同步更新角标。 */
import { useEffect, useRef, useState } from 'react'
import type { IntradayEvent } from '../types'
import { useStore } from '../store/useStore'

// 事件类型 → 徽标色（前端本地，对齐后端 SignalEvent.kind）
const KIND_STYLE: Record<string, { bg: string; color: string; label: string }> = {
  intraday: { bg: 'var(--warn-bg)', color: 'var(--warn)', label: '盘中' },
  auction: { bg: 'var(--pass-bg)', color: 'var(--pass)', label: '竞价' },
  open30: { bg: 'var(--block-bg)', color: 'var(--block)', label: '开盘' },
  risk: { bg: 'var(--block-bg)', color: 'var(--block)', label: '风控' },
  human: { bg: 'var(--pass-bg)', color: 'var(--pass)', label: '人工' },
  plan: { bg: 'rgba(123,31,162,0.12)', color: '#7b1fa2', label: '预案' },
  custom: { bg: 'var(--surface-alt)', color: 'var(--ink-s)', label: '事件' },
}

const DURATION_MS = 3200

export function EventDrawer({ event }: { event: IntradayEvent }) {
  const [progress, setProgress] = useState(0)
  const startRef = useRef<number>(0)
  const frameRef = useRef<number>(0)

  // 进度条动画（3.2s 倒计时）
  useEffect(() => {
    setProgress(0)
    startRef.current = performance.now()
    const tick = (now: number) => {
      const p = Math.min(1, (now - startRef.current) / DURATION_MS)
      setProgress(p)
      if (p < 1) frameRef.current = requestAnimationFrame(tick)
    }
    frameRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frameRef.current)
  }, [event.id])

  const style = KIND_STYLE[event.kind] ?? KIND_STYLE.custom

  return (
    <>
      <div className="event-drawer-overlay" onClick={() => useStore.getState().closeEventDrawer()} />
      <div
        className="event-drawer"
        role="alert"
        aria-live="assertive"
        aria-label={`盘中事件：${event.label}`}
      >
        <div className="event-drawer-head">
          <span className={`event-kind event-kind-${event.kind}`} style={{ background: style.bg, color: style.color }}>
            {style.label}
          </span>
          <span className="event-agent">{event.agent}</span>
          <span className="event-conf">置信 {Math.round(event.confidence * 100)}%</span>
          <button
            className="event-close"
            onClick={() => useStore.getState().closeEventDrawer()}
            aria-label="关闭抽屉"
          >
            ×
          </button>
        </div>

        <div className="event-body">
          <div className="event-text">{event.text}</div>
          {event.target && <div className="event-target">标的：{event.target}</div>}
          {event.needConfirm && (
            <div className="event-need-confirm">⚠ 需人工确认后再决策</div>
          )}
        </div>

        <div className="event-actions">
          <button className="event-btn ignore" onClick={() => useStore.getState().handleEvent(event.id, 'ignore')}>
            忽略
          </button>
          <button className="event-btn accept" onClick={() => useStore.getState().handleEvent(event.id, 'accept')}>
            采纳
          </button>
        </div>

        {/* 倒计时进度条 */}
        <div className="event-progress" aria-hidden="true">
          <div className="event-progress-fill" style={{ width: `${(1 - progress) * 100}%` }} />
        </div>
      </div>
    </>
  )
}
