/**
 * 盘中时间线（分钟复盘中间件）：复盘报告里的「过程层」。
 *
 * 数据来自 /api/v2/minute-review/{date}：分钟事件（首封/炸板/回封/跌停/翘板/
 * 翻红/冲高回落，带事件 ID）+ 题材强度时序 + 规则叙事。
 * 只展示事实与规则，不给交易指令；没有产物时明确显示「尚未生成」并允许重算。
 *
 * 信息层级：整块默认折叠为一行摘要（分钟数 / 主线数 / 事件数 / 质量提示）；
 * 展开后才渲染题材 tab、叙事与事件流。证据不占默认首屏。
 */

import { useEffect, useState } from 'react'
import { api, type MinuteEvent, type MinuteReview } from '../api'

function pct(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || v !== v) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function timeText(e: MinuteEvent): string {
  const raw = e.text || `${e.time} ${e.name || e.code}${e.label || e.type}`
  return raw.replace(/^\d{2}:\d{2}\s+/, '')
}

function toneOf(type: string): 'up' | 'down' | 'flat' {
  if (type.includes('limit_up') || type === 'turn_red') return 'up'
  if (type.includes('limit_down') || type === 'fade_from_high') return 'down'
  return 'flat'
}

export function MinuteReview({ date }: { date: string }) {
  const [doc, setDoc] = useState<MinuteReview | null>(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [building, setBuilding] = useState(false)
  const [theme, setTheme] = useState('all')
  const [expanded, setExpanded] = useState(false)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    setTheme('all')
    setExpanded(false)
    setOpen(false)
    api.minuteReview(date)
      .then((r) => { if (alive) setDoc(r) })
      .catch((e: unknown) => { if (alive) setErr(String(e)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [date])

  const build = () => {
    setBuilding(true)
    setErr('')
    api.minuteReviewBuild(date)
      .then((r) => setDoc(r))
      .catch((e: unknown) => setErr(String(e)))
      .finally(() => setBuilding(false))
  }

  if (loading) {
    return (
      <section className="cf-fold mnr" aria-label="盘中时间线">
        <div className="cf-fold-sum static">
          <span className="cf-fold-title">盘中时间线</span>
          <span className="cf-fold-meta">加载中…</span>
        </div>
      </section>
    )
  }

  if (err) {
    return (
      <section className="cf-fold mnr" aria-label="盘中时间线">
        <div className="cf-fold-sum static">
          <span className="cf-fold-title">盘中时间线</span>
          <span className="down">加载失败：{err}</span>
        </div>
      </section>
    )
  }

  if (!doc?.available) {
    return (
      <section className="cf-fold mnr" aria-label="盘中时间线">
        <div className="cf-fold-sum static">
          <span className="cf-fold-title">盘中时间线</span>
          <span className="cf-fold-meta">未生成 · {doc?.reason || '该日分钟线尚未入库'}</span>
          <span className="grow" />
          <button type="button" className="mnr-build" disabled={building} onClick={build}>
            {building ? '生成中…' : '生成分钟复盘'}
          </button>
        </div>
      </section>
    )
  }

  const cov = (doc.coverage || {}) as Record<string, unknown>
  const themes = doc.themes || []
  const allEvents = doc.key_events || doc.events || []
  const evs = theme === 'all' ? allEvents : allEvents.filter((e) => (e.themes || []).includes(theme))
  const visible = expanded ? evs : evs.slice(0, 18)
  const activeTheme = themes.find((t) => t.name === theme)
  const narr = (doc.narrative || []).find((n) => n.theme === theme)
  const stats = activeTheme?.stats
  const warn = doc.quality === 'warn' ? (doc.warnings || [])[0] : ''

  return (
    <section className={`cf-fold mnr${open ? ' is-open' : ''}`} aria-label="盘中时间线">
      <button
        type="button"
        className="cf-fold-sum"
        aria-expanded={open}
        aria-controls={`mnr-body-${date}`}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="cf-fold-title">盘中时间线</span>
        <span className="cf-fold-meta">分钟事件 · 题材强度 · 每条可回溯</span>
        {warn && <span className="mnr-warn" title={(doc.warnings || []).join('；')}>质量提示：{warn}</span>}
        <span className="grow" />
        <span className="cf-fold-stats">
          {String(cov.minutes ?? '—')} 分钟 · {themes.length} 主线 · {allEvents.length} 条事件
        </span>
        <span className="cf-fold-chev" aria-hidden="true">{open ? '收起' : '展开'}</span>
      </button>

      {open && (
        <div id={`mnr-body-${date}`} className="cf-fold-body mnr-body">
          <div className="mnr-meta">
            <span>{String(cov.minutes ?? '—')} 分钟</span>
            <span>{String(cov.intraday_symbols ?? '—')} 只</span>
            <span>{String(cov.first_limit_up ?? '—')} 只首封</span>
            <span>{String(cov.limit_up_sealed ?? '—')} 只封住</span>
            <span>{String(cov.limit_up_failed ?? '—')} 只炸板</span>
            <span>{allEvents.length} 条关键事件</span>
          </div>

          <div className="mnr-themes" role="tablist" aria-label="按方向过滤">
            <button
              type="button"
              role="tab"
              aria-selected={theme === 'all'}
              className={`mnr-theme${theme === 'all' ? ' on' : ''}`}
              onClick={() => { setTheme('all'); setExpanded(false) }}
            >
              <span className="mnr-theme-name">全部方向</span>
              <span className="mnr-theme-sub">{themes.length} 条主线</span>
            </button>
            {themes.slice(0, 8).map((t) => {
              const s = t.stats
              return (
                <button
                  key={t.name}
                  type="button"
                  role="tab"
                  aria-selected={theme === t.name}
                  className={`mnr-theme${theme === t.name ? ' on' : ''}`}
                  onClick={() => { setTheme(t.name); setExpanded(false) }}
                >
                  <span className="mnr-theme-name">{t.name}</span>
                  <span className="mnr-theme-sub">
                    {s?.peak_avg_chg ? `峰值 ${pct(s.peak_avg_chg.value)}` : '—'}
                    {s?.peak_sealed ? ` · 封板 ${s.peak_sealed.value}` : ''}
                    {s?.break_total ? ` · 炸板 ${s.break_total}` : ''}
                  </span>
                </button>
              )
            })}
          </div>

          {theme !== 'all' && stats && (
            <div className="mnr-note">
              <div className="mnr-note-line">
                <span className="mnr-k">首封</span>{stats.first_limit_up_time || '—'}
                <span className="mnr-k">峰值涨幅</span>{pct(stats.peak_avg_chg?.value)}（{stats.peak_avg_chg?.time || '—'}）
                <span className="mnr-k">最高封板</span>{stats.peak_sealed?.value ?? '—'}（{stats.peak_sealed?.time || '—'}）
                <span className="mnr-k">炸板/回封</span>{stats.break_total ?? 0} / {stats.reseal_total ?? 0}
                <span className="mnr-k">收盘</span>{pct(stats.close_avg_chg)} · 封住 {stats.close_sealed ?? '—'}
              </div>
              {narr?.stats && <p className="mnr-dir-sum">{narr.stats}</p>}
              {narr?.sentence && (
                <p className="mnr-narr" title={narr.event_ids.join(' ')}>
                  {narr.sentence}{narr.more > 0 ? `…另 ${narr.more} 条` : ''}
                </p>
              )}
            </div>
          )}

          {theme === 'all' && (doc.narrative || []).slice(0, 3).map((n) => (
            <div className="mnr-dir" key={n.theme}>
              <div className="mnr-dir-h">
                <b>{n.theme}</b>
                {n.stats && <span>{n.stats}</span>}
              </div>
              <p className="mnr-narr" title={n.event_ids.join(' ')}>
                {n.sentence || '—'}{n.more > 0 ? `…另 ${n.more} 条` : ''}
              </p>
            </div>
          ))}

          <ol className="mnr-events">
            {visible.map((e) => (
              <li key={e.id} className={`mnr-ev ${toneOf(e.type)}`} title={e.id}>
                <time className="mnr-time">{e.time}</time>
                <span className={`mnr-tag ${toneOf(e.type)}`}>{e.label}</span>
                <span className="mnr-text">{timeText(e)}</span>
                <span className="mnr-pct">{pct(e.pct)}</span>
              </li>
            ))}
            {visible.length === 0 && <li className="mnr-empty">该方向暂无关键事件</li>}
          </ol>

          {evs.length > 18 && (
            <button type="button" className="rv-more" onClick={() => setExpanded((v) => !v)}>
              {expanded ? '收起事件流' : `展开全部 ${evs.length} 条关键事件`}
            </button>
          )}
          <div className="mnr-foot">
            事件 ID 以 EVT- 开头，取自分钟末成交价状态机；分钟内的开合不可见。质量提示不代表判定。
          </div>
        </div>
      )}
    </section>
  )
}
