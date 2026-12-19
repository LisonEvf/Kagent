/**
 * 个股搜索（v2）：全市场。
 *
 * 旧版只搜「观察池 / 题材线 / 涨跌榜 / 龙头 / 分析存档」——
 * 输入「中际」「银行」都是 0 条，因为这两类票不在观察池里。
 *
 * 新版直接调 `/api/v2/search`（后端用快照里全 A 5579 只的 code/name 匹配），
 * 200ms 防抖；↑↓ 选择、Enter 打开首条、Esc 关闭。
 *
 * 光标不在输入框时直接在页面上敲数字，也会唤起本浮层（BoardApp 全局监听）：
 * 敲下的首字经 initialQuery 带入，输入框自动聚焦，后续数字照常敲进来。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { pct, toneOf } from '../format'
import { useDismiss } from '../useDismiss'
import { IconSearch } from './Icons'

interface Hit {
  code: string
  name: string
  chg: number | null
  close: number | null
  amount_yi: number | null
  is_limit_up: boolean
  sector: string
  kind?: 'stock' | 'etf'
}

export function StockSearch({ initialQuery = '', onPick, onClose }: {
  /** 无焦点直接敲数字时带进来的首字（光标停在末尾，继续敲即可） */
  initialQuery?: string
  onPick: (code: string, name: string) => void
  onClose: () => void
}) {
  const [q, setQ] = useState(initialQuery)
  const [hits, setHits] = useState<Hit[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [active, setActive] = useState(0)
  const [err, setErr] = useState('')
  const inputRef = useRef<HTMLInputElement | null>(null)
  const panelRef = useRef<HTMLDivElement | null>(null)
  useDismiss(panelRef, onClose)

  useEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.focus()
    // 带进来的数字是「已经敲下的那一个字」，光标必须接在它后面
    if (el.value) el.setSelectionRange(el.value.length, el.value.length)
  }, [])

  // 200ms 防抖查询（每次输入都打接口会抖）
  useEffect(() => {
    const kw = q.trim()
    if (!kw) { setHits([]); setTotal(0); setErr(''); return }
    let alive = true
    setLoading(true)
    const t = window.setTimeout(() => {
      api.searchSymbols(kw, 20)
        .then((r) => {
          if (!alive) return
          setHits(r.items ?? [])
          setTotal(r.total ?? 0)
          setActive(0)
          setErr('')
        })
        .catch((e) => { if (alive) { setHits([]); setErr(String(e instanceof Error ? e.message : e)) } })
        .finally(() => { if (alive) setLoading(false) })
    }, 200)
    return () => { alive = false; window.clearTimeout(t) }
  }, [q])

  const pick = useCallback((h: Hit) => { onPick(h.code, h.name) }, [onPick])

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((i) => Math.min(hits.length - 1, i + 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((i) => Math.max(0, i - 1)) }
    else if (e.key === 'Enter') { e.preventDefault(); const h = hits[active]; if (h) pick(h) }
  }

  return (
    <div ref={panelRef} className="searchwrap" role="dialog" aria-modal="true" aria-label="搜索标的">
        <div className="searchbar">
          <span className="mag"><IconSearch size={16} /></span>
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="代码或名称，如 300308 / 中际 / 沪深300ETF"
            aria-label="搜索标的"
          />
          {loading && <span className="faint">查询中…</span>}
          {!loading && q && <span className="faint">{total} 条</span>}
          <button className="icobtn" onClick={onClose} title="关闭（Esc）">×</button>
        </div>

        <div className="hitlist">
          {!q && <div className="cmp-empty">输入代码或名称即可搜索全市场 A 股 + ETF（↑↓ 选择，Enter 打开）</div>}
          {q && !loading && hits.length === 0 && <div className="cmp-empty">没有匹配「{q}」的标的</div>}
          {err && <div className="cmp-empty">搜索失败：{err}</div>}
          {hits.map((h, i) => (
            <button
              key={h.code}
              className={`hit${i === active ? ' on' : ''}`}
              onMouseEnter={() => setActive(i)}
              onClick={() => pick(h)}
            >
              <span className="cd mono">{h.code}</span>
              <span className="nm">{h.name}</span>
              <span className={`ch mono ${toneOf(h.chg ?? 0)}`}>
                {h.chg == null ? '待开盘' : pct(h.chg)}
              </span>
              {h.kind === 'etf'
                ? <span className="lu etf">ETF</span>
                : h.is_limit_up && <span className="lu">涨停</span>}
              {h.sector && <span className="sec">{h.sector}</span>}
              <span className="amt faint">{h.amount_yi != null ? `${h.amount_yi.toFixed(1)}亿` : ''}</span>
            </button>
          ))}
        </div>
    </div>
  )
}
