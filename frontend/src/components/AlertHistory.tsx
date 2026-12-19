/**
 * 告警历史：可回顾的完整告警列表。
 *
 * ## 解决什么
 *
 * 旧实现里「🔔 实时」按钮只打开 `liveAlerts` 的**最后一条**，而且 `liveAlerts`
 * 一刷新就清空——于是多条告警同时来的时候，只能看到最后一条，之前的永远找不回。
 *
 * 现在告警历史持久化到 localStorage（跨刷新保留，最多 200 条），
 * 这个面板按时间倒序列出，可逐条打开看详情。
 *
 * 未读标记（`popped`）也是跨刷新累计的：刷新页面不会把"未读"清零。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { clearHistory, loadHistory, markPopped, type AlertHistoryItem } from '../alertStore'

const LEVEL_LABEL: Record<string, string> = {
  danger: '危险',
  warn: '警告',
  info: '提示',
}

const KIND_LABEL: Record<string, string> = {
  premium_gone: '溢价被吃',
  limit_up_lost: '涨停丢失',
  volume_dry: '缩量',
  structure_broken: '结构走坏',
  price_break: '破位',
  main_flow_flip: '主力转向',
  stale: '数据陈旧',
  CANDIDATE_NEW: '候选新进',
  CANDIDATE_ENTER_ZONE: '候选进买点',
}

function fmt(ts: number, createdAt?: string): string {
  const d = createdAt ? new Date(createdAt) : new Date(ts)
  if (Number.isNaN(d.getTime())) return new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
  return d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function AlertHistory({
  onOpen,
  onClose,
}: {
  onOpen: (item: AlertHistoryItem) => void
  onClose: () => void
}) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [items, setItems] = useState<AlertHistoryItem[]>([])
  const [filter, setFilter] = useState<'all' | 'unread' | 'danger'>('all')

  const load = useCallback(() => {
    setItems([...loadHistory()].reverse())
  }, [])

  useEffect(() => { load() }, [load])

  const shown = items.filter((it) => {
    if (filter === 'unread') return !it.popped
    if (filter === 'danger') return it.level === 'danger'
    return true
  })

  const unread = items.filter((it) => !it.popped).length

  const open = (it: AlertHistoryItem) => {
    markPopped([it.id])
    load()
    onOpen(it)
  }

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="告警历史">
      <div className="vl-panel ah-panel">
        <header className="vl-head">
          <div>
            <h3>告警历史</h3>
            <span className="hint">
              最多保留 200 条 · 跨刷新保留 · 未读 {unread} 条（刷新不会清零）
            </span>
          </div>
          <div className="vl-head-right">
            <div className="ss-tabs">
              <button className={filter === 'all' ? 'on' : ''} onClick={() => setFilter('all')}>
                全部 {items.length}
              </button>
              <button className={filter === 'unread' ? 'on' : ''} onClick={() => setFilter('unread')}>
                未读 {unread}
              </button>
              <button className={filter === 'danger' ? 'on' : ''} onClick={() => setFilter('danger')}>
                危险
              </button>
            </div>
            <button className="sb-btn" onClick={() => { clearHistory(); load() }}
              title="清空本地告警历史与已读标记">清空</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        <div className="ah-body">
          {shown.length === 0 ? (
            <div className="vl-empty">
              {items.length === 0
                ? '还没有告警。盘中出现异动时会自动记录在这里。'
                : '当前筛选下没有告警。'}
            </div>
          ) : (
            shown.map((it) => (
              <button className={`ah-row${it.popped ? '' : ' unread'}`} key={it.id}
                onClick={() => open(it)}>
                <span className={`ah-level ${it.level}`}>{LEVEL_LABEL[it.level] ?? it.level}</span>
                <span className="ah-main">
                  <span className="ah-title">
                    {!it.popped && <i className="ah-dot" />}
                    {it.title}
                  </span>
                  <span className="ah-sub faint">
                    {it.name && <b>{it.name}</b>}
                    {it.name && ' · '}
                    {KIND_LABEL[it.kind] ?? it.kind}
                    {it.subtitle ? ` · ${it.subtitle}` : ''}
                  </span>
                </span>
                <span className="ah-time mono faint">{fmt(it.seenAt, it.created_at)}</span>
                <span className="ah-op">查看 ›</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
