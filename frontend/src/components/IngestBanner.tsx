/**
 * 空库 / 自动落库状态条。
 *
 * canonical Parquet 不存在时，后端 runtime_ingest 会在后台拉取最近已收盘交易日；
 * 这里轮询 /api/v2/ingest/status：显示进度、错误与手动重试；完成后刷新页面。
 */
import { useEffect, useRef, useState } from 'react'
import { api, type IngestStatus } from '../api'

const PHASE_TEXT: Record<string, string> = {
  idle: '等待自动落库',
  waiting: '等待自动落库',
  probing: '检查数据源…',
  universe: '获取全 A 股票池…',
  ingesting: '落库中…',
  minutes: '拉取全市场分钟线…',
  daily: '拉取全市场日线…',
  writing: '写入并刷新视图…',
  done: '落库完成',
  skipped: '已是最新交易日',
  error: '落库失败',
}

export function IngestBanner() {
  const [st, setSt] = useState<IngestStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const hadEmpty = useRef(false)

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    const poll = async () => {
      try {
        const s = await api.ingestStatus()
        if (!alive) return
        setSt(s)
        if (!s.hasHistory) hadEmpty.current = true
        else if (hadEmpty.current) {
          hadEmpty.current = false
          window.setTimeout(() => window.location.reload(), 500)
        }
        timer = window.setTimeout(poll, s.running || !s.hasHistory ? 2500 : 30000)
      } catch {
        if (alive) timer = window.setTimeout(poll, 15000)
      }
    }
    void poll()
    return () => {
      alive = false
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [])

  if (!st) return null
  if (st.hasHistory && !st.running && !st.error) return null

  const retry = async () => {
    if (busy) return
    setBusy(true)
    try {
      const s = await api.ingestRun()
      setSt(s)
    } catch {
      /* 下一次轮询会带出错误/状态 */
    } finally {
      setBusy(false)
    }
  }

  const phase = PHASE_TEXT[st.phase] || st.phase
  const target = st.targetDate || st.lastRun?.targetDate || ''
  const detail = st.error || st.message || ''
  const showRetry = !st.running && (!st.enabled || Boolean(st.error) || !st.hasHistory)

  return (
    <div className="ingest-banner" role="status" aria-live="polite">
      <div className="ingest-banner__dot" aria-hidden="true" />
      <div className="ingest-banner__body">
        <strong>{st.hasHistory ? '行情自动落库' : '本地暂无历史行情数据'}</strong>
        <span>
          {phase}{target ? ` · ${target}` : ''}
          {st.daysTotal && st.daysTotal > 1
            ? ` · ${st.daysDone ?? 0}/${st.daysTotal} 日${st.currentDay ? `（${st.currentDay}）` : ''}`
            : ''}
          {st.symbols ? ` · ${st.symbols} 只` : ''}
          {st.running ? ' · 后台运行中' : ''}
        </span>
        {detail && <small>{detail}</small>}
      </div>
      {showRetry && (
        <button className="ingest-banner__btn" onClick={() => void retry()} disabled={busy}>
          {busy ? '提交中…' : st.error ? '重试' : '开始落库'}
        </button>
      )}
    </div>
  )
}
