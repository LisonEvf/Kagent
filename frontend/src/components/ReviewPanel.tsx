/**
 * 历史复盘：先复核历史数据，再看「今天相对昨天是延续还是变化」。
 *
 * ## 为什么复核要放最前面
 *
 * 复盘的全部价值都建立在"历史可信"上。实测这套档案确实有不可比的问题：
 *
 * - **结构字段全空**（落盘时没带上当日结构判定）→ "结构变没变"无从判断；
 * - **口径断层**：11-27 平均置信 0.83，12-03 之后稳定在 0.5 →
 *   这是评分尺子变了，不是市场更没方向了；
 * - **盘中轨迹与日终快照混存** → 不分清会把瞬时值当结论。
 *
 * 所以这个面板的顺序刻意是：**可信度 → 变化 → 结论**。
 * 不可比的维度会明确标出来，而不是让它看起来"没有变化"。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type ReviewChange, type ReviewResult } from '../api'
import { useDismiss } from '../useDismiss'

const TABS = [
  { id: 'compare', label: '今日 vs 历史' },
  { id: 'audit', label: '历史数据复核' },
] as const

function fmtVal(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (Array.isArray(v)) return v.length ? v.join('、') : '—'
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3)
  return String(v)
}

function ChangeRow({ c }: { c: ReviewChange }) {
  const cls = c.incomparable ? 'inc' : c.changed ? 'chg' : 'same'
  return (
    <div className={`rv-row ${cls}`}>
      <div className="rv-dim">
        <span className={`rv-tag ${cls}`}>
          {c.incomparable ? '不可比' : c.changed ? '变化' : '延续'}
        </span>
        {c.label}
      </div>
      <div className="rv-vals mono">
        <span className="faint">{fmtVal(c.prev)}</span>
        {!c.incomparable && <span className="rv-arrow">→</span>}
        <b>{fmtVal(c.now)}</b>
        {typeof c.delta === 'number' && !c.incomparable && (
          <span className={c.delta > 0 ? 'up' : 'down'}>
            {c.delta > 0 ? '+' : ''}{c.delta}{c.unit ?? ''}
          </span>
        )}
      </div>
      <div className="rv-note">{c.note}</div>
    </div>
  )
}

export function ReviewPanel({ onClose }: { onClose: () => void }) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [data, setData] = useState<ReviewResult | null>(null)
  const [tab, setTab] = useState<'compare' | 'audit'>('compare')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(async () => {
    setBusy(true)
    try {
      setData(await api.review())
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const cmp = data?.comparison
  const audit = data?.audit

  return (
    <div ref={overlayRef} className="vl-overlay" role="dialog" aria-label="历史复盘">
      <div className="vl-panel rv-panel">
        <header className="vl-head">
          <div>
            <h3>历史复盘</h3>
            <span className="hint">
              先复核历史数据是否可信，再判断今日是延续还是变化
            </span>
          </div>
          <div className="vl-head-right">
            <div className="ss-tabs">
              {TABS.map((t) => (
                <button key={t.id} className={tab === t.id ? 'on' : ''}
                  onClick={() => setTab(t.id)}>{t.label}</button>
              ))}
            </div>
            <button className="sb-btn" onClick={() => void load()}>刷新</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}
        {busy && !data && <div className="vl-empty" style={{ padding: 20 }}>复核中…</div>}

        <div className="rv-body">
          {tab === 'compare' && cmp && (
            <>
              <div className="rv-verdict">
                <span className="rv-verdict-label">判定</span>
                <b>{cmp.verdict}</b>
                {cmp.baseline && (
                  <span className="faint">基线 {cmp.baseline.as_of}</span>
                )}
              </div>

              <div className="rv-changes">
                {cmp.changes.map((c) => <ChangeRow key={c.dim} c={c} />)}
              </div>

              <div className="rv-insights">
                <div className="vl-sec-head"><b>从变化中能得出什么</b></div>
                {cmp.insights.map((t, i) => (
                  <div className="rv-insight" key={i}>· {t}</div>
                ))}
              </div>
            </>
          )}

          {tab === 'audit' && audit && (
            <>
              <div className="rv-summary">{audit.summary}</div>

              {audit.regime_breaks.length > 0 && (
                <div className="rv-breaks">
                  <div className="vl-sec-head"><b>口径断层（跨这段对比需谨慎）</b></div>
                  {audit.regime_breaks.map((b, i) => (
                    <div className="rv-break" key={i}>
                      {b.from}（{b.from_avg}）→ {b.to}（{b.to_avg}）：{b.note}
                    </div>
                  ))}
                </div>
              )}

              <div className="vl-sec-head"><b>逐日档案</b></div>
              {audit.days.map((d) => (
                <div className={`rv-day ${d.usable ? 'ok' : 'deg'}`} key={d.as_of}>
                  <div className="rv-day-head">
                    <span className="rv-day-date mono">{d.as_of}</span>
                    <span className="rv-day-badge">
                      {d.usable ? '完全通过' : '降级可用'}
                    </span>
                    <span className="faint">
                      卡 {d.cards} · 结构 {d.structure || '空'} · 置信 {d.avg_confidence ?? '—'}
                      {d.confidence_drift > 0 && ` · 日内漂移 ${d.confidence_drift}`}
                    </span>
                  </div>
                  {d.issues.map((i, k) => (
                    <div className="rv-day-issue" key={k}>· {i}</div>
                  ))}
                </div>
              ))}

              <div className="rv-legend faint">
                「完全通过」可放心用于严格对比；「降级可用」卡数与置信度可用，
                但缺结构或漂移偏大，结论需标注。
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}