/**
 * 分析存档搜索：找回「分析过但忘了是哪只」的标的。
 *
 * ## 解决什么
 *
 * 原来的读口全是**按代码查**——记得代码就能翻到，忘了就没有入口。而实际使用中
 * 「想不起来是哪只」才是常态：你只记得「上次有只光模块的票我说过要等回踩」。
 *
 * 所以这里提供跨维度搜索：代码 / 名称 / 结论措辞 / 证伪条件 / 动作 / 日期区间，
 * 并且**同时给两个视图**：
 *   - 按票（默认）：每只票只留最近一次 → 直接点「再分析」或打开核验面板；
 *   - 按记录：保留每次分析的摘要 → 回看「当时我具体怎么说」。
 *
 * ## 交互取舍
 *
 * - 输入防抖 250ms：边打边搜，但不会每敲一个字就发一次请求；
 * - 空关键字也搜索：等价于「最近分析过的票」，这本身就是个有用的默认视图；
 * - 结果点击直接回调 onOpenStock，由上层打开核验面板（与观察池同一入口）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type AnalysisSearchCode, type AnalysisSearchResult } from '../api'
import type { AnalysisSummary } from '../types'

const ACTIONS = [
  { id: '', label: '全部动作' },
  { id: 'buy', label: '买入' },
  { id: 'watch', label: '观察' },
  { id: 'avoid', label: '回避' },
  { id: 'sell', label: '卖出' },
]

const ACTION_COLOR: Record<string, string> = {
  buy: 'var(--up)',
  sell: 'var(--down)',
  avoid: 'var(--falsified)',
  watch: 'var(--dim)',
}

const DEBOUNCE_MS = 250

export function StockSearch({
  onOpenStock,
  onRerun,
}: {
  /** 打开核验面板（回顾） */
  onOpenStock: (code: string, name: string) => void
  /** 强制再分析 */
  onRerun: (code: string, name: string) => void
}) {
  const [q, setQ] = useState('')
  const [action, setAction] = useState('')
  const [onlyAction, setOnlyAction] = useState(false)
  const [mode, setMode] = useState<'codes' | 'records'>('codes')
  const [res, setRes] = useState<AnalysisSearchResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const seq = useRef(0)

  const run = useCallback(async () => {
    const my = ++seq.current
    setBusy(true)
    try {
      const r = await api.analysisSearch({
        q: q.trim(),
        action,
        only_with_action: onlyAction,
        limit: 200,
      })
      if (my === seq.current) {
        setRes(r)
        setErr('')
      }
    } catch (e) {
      if (my === seq.current) setErr(String(e instanceof Error ? e.message : e))
    } finally {
      if (my === seq.current) setBusy(false)
    }
  }, [q, action, onlyAction])

  // 防抖：输入停下 250ms 再发请求（边打边搜但不刷接口）
  useEffect(() => {
    const t = window.setTimeout(() => void run(), DEBOUNCE_MS)
    return () => window.clearTimeout(t)
  }, [run])

  const codes: AnalysisSearchCode[] = res?.codes ?? []
  const items: AnalysisSummary[] = res?.items ?? []

  return (
    <section className="stock-search">
      <div className="ss-bar">
        <input
          className="ss-input"
          placeholder="搜索分析过的标的：代码 / 名称 / 结论里的词（如「光模块」「等回踩」）"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="搜索分析存档"
        />
        <select className="ss-select" value={action} onChange={(e) => setAction(e.target.value)}
          aria-label="按动作筛选">
          {ACTIONS.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
        </select>
        <label className="ss-check">
          <input type="checkbox" checked={onlyAction}
            onChange={(e) => setOnlyAction(e.target.checked)} />
          只看有动作的
        </label>
        <div className="ss-tabs">
          <button className={mode === 'codes' ? 'on' : ''} onClick={() => setMode('codes')}>
            按票 {codes.length}
          </button>
          <button className={mode === 'records' ? 'on' : ''} onClick={() => setMode('records')}>
            按记录 {res?.total ?? 0}
          </button>
        </div>
        {busy && <span className="ss-busy">搜索中…</span>}
      </div>

      {err && <div className="ss-err">搜索失败：{err}</div>}

      {!busy && res && res.total === 0 && (
        <div className="ss-empty">没有匹配的分析记录。换个关键字试试，或清空搜索看最近分析过的票。</div>
      )}

      {mode === 'codes' && codes.length > 0 && (
        <div className="ss-list">
          {codes.map((c) => (
            <div className="ss-row" key={c.code}>
              <button className="ss-name" onClick={() => onOpenStock(c.code, c.name)}>
                <b>{c.name}</b>
                <span className="mono faint">{c.code}</span>
              </button>
              <span className="ss-act" style={{ color: ACTION_COLOR[c.last_action] ?? 'var(--dim)' }}>
                {c.last_action}
                {typeof c.last_confidence === 'number' && ` ${c.last_confidence.toFixed(2)}`}
              </span>
              <span className="ss-verdict" title={c.last_verdict}>{c.last_verdict}</span>
              <span className="ss-meta faint">
                {c.last_as_of} · 共 {c.n_analyses} 次
                {c.last_source === 'rules' && ' · 规则兜底'}
              </span>
              <span className="ss-ops">
                <button onClick={() => onOpenStock(c.code, c.name)} title="回顾历史分析">回顾</button>
                <button className="primary" onClick={() => onRerun(c.code, c.name)} title="立即再分析">
                  再分析
                </button>
              </span>
            </div>
          ))}
        </div>
      )}

      {mode === 'records' && items.length > 0 && (
        <div className="ss-list">
          {items.map((r) => (
            <div className="ss-row" key={r.id}>
              <button className="ss-name" onClick={() => onOpenStock(r.code, r.name)}>
                <b>{r.name}</b>
                <span className="mono faint">{r.code}</span>
              </button>
              <span className="ss-act" style={{ color: ACTION_COLOR[r.action] ?? 'var(--dim)' }}>
                {r.action}
                {typeof r.confidence === 'number' && ` ${r.confidence.toFixed(2)}`}
              </span>
              <span className="ss-verdict" title={r.verdict}>{r.verdict}</span>
              <span className="ss-meta faint">
                {String(r.at || '').slice(0, 16)}
                {r.source === 'rules' && ' · 规则兜底'}
              </span>
              <span className="ss-ops">
                <button onClick={() => onOpenStock(r.code, r.name)}>打开</button>
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}