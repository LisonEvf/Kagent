/**
 * 回补进度反馈：触发后能看到"在跑 / 跑到哪 / 完成还是失败"。
 *
 * 上一轮只加了「⟲ 回补更早」按钮，点下去只有一句"已启动"，
 * 之后到底跑没跑、跑到哪一天，界面上没有任何反馈。
 *
 * 后端 `/api/v2/iv/status` 的 `backfill` 已经给了：
 *   running / current / done_symbols / total_symbols / done_hdays / target_hdays
 *   / failed_symbols / last_error
 *
 * 这里做一个进度胶囊（只在有回补活动时出现）：
 *   · 运行中：`回补中 3/58 天 · 当前 2026-09-15 · 420/1200 只` + 进度条
 *   · 完成：`回补完成 58 天`，3 分钟后自动隐藏
 *   · 失败：把 last_error 原样显示
 */

import { useEffect, useRef, useState } from 'react'
import { api } from '../api'

interface BackfillState {
  running: boolean
  current: string | null
  done_symbols: number
  total_symbols: number
  done_hdays: string[]
  target_hdays: string[]
  failed_symbols: number
  last_error: string | null
  finished_at: string | null
}

export function BackfillChip() {
  const [st, setSt] = useState<BackfillState | null>(null)
  const [visible, setVisible] = useState(false)
  const hideTimer = useRef<number | null>(null)
  const wasRunning = useRef(false)

  useEffect(() => {
    let alive = true
    const poll = async () => {
      try {
        const r = (await api.ivStatus()) as unknown as { backfill?: BackfillState }
        if (!alive) return
        const b = r.backfill ?? null
        setSt(b)
        if (b?.running) {
          wasRunning.current = true
          setVisible(true)
          if (hideTimer.current) window.clearTimeout(hideTimer.current)
        } else if (wasRunning.current) {
          // 刚跑完：显示 3 分钟后自动隐藏
          setVisible(true)
          if (hideTimer.current) window.clearTimeout(hideTimer.current)
          hideTimer.current = window.setTimeout(() => setVisible(false), 180_000)
          wasRunning.current = false
        }
      } catch {
        /* 状态接口失败不影响主界面 */
      }
    }
    void poll()
    const t = window.setInterval(poll, 5000)
    return () => {
      alive = false
      window.clearInterval(t)
      if (hideTimer.current) window.clearTimeout(hideTimer.current)
    }
  }, [])

  if (!visible || !st) return null

  const totalDays = st.target_hdays.length || 1
  const doneDays = st.done_hdays.length
  const pct = Math.min(100, Math.round((doneDays / totalDays) * 100))
  const sym = st.total_symbols ? `${st.done_symbols}/${st.total_symbols} 只` : ''
  const fullText = st.running
    ? `回补中 ${doneDays}/${totalDays} 天${st.current ? ` · 当前 ${st.current}` : ''}${sym ? ` · ${sym}` : ''}`
    : st.last_error
      ? `回补失败：${st.last_error}`
      : `回补完成 ${doneDays} 天${st.failed_symbols ? ` · 失败 ${st.failed_symbols} 只` : ''}`

  return (
    <div className={`bfchip${st.running ? ' running' : st.last_error ? ' err' : ' done'}`} title={fullText}>
      <span className="dot" />
      {st.running ? (
        <>
          <span>回补中 {doneDays}/{totalDays} 天</span>
          {st.current && <span className="cur">· 当前 {st.current}</span>}
          {sym && <span className="sym">· {sym}</span>}
          <span className="bar"><i style={{ width: `${pct}%` }} /></span>
        </>
      ) : st.last_error ? (
        <span>回补失败：{st.last_error.slice(0, 60)}</span>
      ) : (
        <span>回补完成 {doneDays} 天{st.failed_symbols ? ` · 失败 ${st.failed_symbols} 只` : ''}</span>
      )}
    </div>
  )
}
