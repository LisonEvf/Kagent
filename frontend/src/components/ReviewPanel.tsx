/**
 * 历史复盘：先复核历史数据，再看「今天相对昨天是延续还是变化」。
 *
 * ## 为什么复核要放最前面
 *
 * 复盘的全部价值都建立在"历史可信"上。实测这套档案确实有不可比的问题：
 *
 * - **结构字段全空**（落盘时没带上当日结构判定）→ "结构变没变"无从判断；
 * - **口径断层**：11-27 平均证据分 0.83，12-03 之后稳定在 0.5 →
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
  { id: 'settle', label: '复盘对错结算' },
  { id: 'audit', label: '档案完好度' },
] as const

/** 结算结论 → 中文与配色。**绝不把"市场变了"说成"复盘错了"。** */
const VERDICT_LABEL: Record<string, { text: string; cls: string }> = {
  hit: { text: '复盘成立', cls: 'ok' },
  miss: { text: '复盘错了', cls: 'bad' },
  changed: { text: '市场变了', cls: 'chg' },
  partly: { text: '部分偏差', cls: 'warn' },
  unknown: { text: '待结算', cls: 'dim' },
}

const DIM_VERDICT: Record<string, string> = {
  hit: '延续',
  miss: '复盘偏了',
  changed: '换挡',
  unknown: '缺数据',
}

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
  const [tab, setTab] = useState<'compare' | 'settle' | 'audit'>('compare')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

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

  const settleNow = async () => {
    setBusy(true)
    try {
      const r = await api.reviewSettle()
      setMsg(r.settled.length
        ? `已结算 ${r.settled.length} 天`
        : (r.skipped.length ? `无新增（${r.pending} 天待次日数据）` : '已是最新'))
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const cmp = data?.comparison
  const audit = data?.audit

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="历史复盘">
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
            <button className="sb-btn" onClick={() => void settleNow()} disabled={busy}
              title="把「有复盘、有次日实际、还没结算」的日子全部补算">立即结算</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}
        {msg && <div className="wp-msg">{msg}</div>}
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

          {tab === 'settle' && audit && (
            <>
              <div className="rv-summary">
                用**次日实际走势**检验每日复盘：复盘说 X，次日走成 Y。
                分清「复盘错了」与「市场变了」——后者不是复盘的锅。
              </div>

              {data?.settlement_stats && (
                <div className="rv-acc">
                  <span>已结算 <b>{data.settlement_stats.total}</b> 天</span>
                  <span className="ok">复盘成立 <b>{data.settlement_stats.hit}</b></span>
                  <span className="bad">复盘错 <b>{data.settlement_stats.miss}</b></span>
                  <span className="chg">市场变了 <b>{data.settlement_stats.changed}</b></span>
                  {data.settlement_stats.accuracy !== null && (
                    <span className="rv-acc-rate">
                      复盘准确率 <b>{Math.round(data.settlement_stats.accuracy * 100)}%</b>
                      <span className="faint">（只算成立/错，换挡不计入）</span>
                    </span>
                  )}
                </div>
              )}

              {(data?.settlements ?? []).length === 0 && (
                <div className="vl-empty">
                  还没有结算记录。收盘后（15:05 之后）会自动用次日走势结算；
                  若当时未运行，下次启动会补算断档的日子。
                </div>
              )}

              {(data?.settlements ?? []).map((s) => {
                const v = VERDICT_LABEL[s.verdict] ?? VERDICT_LABEL.unknown
                return (
                  <div className="rv-set" key={s.as_of}>
                    <div className="rv-set-head">
                      <span className="mono">{s.as_of}</span>
                      <span className="faint">→ {s.next_day} 实际</span>
                      <span className={`rv-vd ${v.cls}`}>{v.text}</span>
                    </div>
                    <div className="rv-set-sum">{s.summary}</div>
                    <table className="rv-set-table">
                      <tbody>
                        {s.dims.map((d) => (
                          <tr key={d.dim}>
                            <td className="faint">{d.label}</td>
                            <td className="mono">{String(d.expected ?? '—')}</td>
                            <td className="faint">→</td>
                            <td className="mono">{String(d.actual ?? '—')}</td>
                            <td>
                              <span className={`rv-dv ${d.verdict}`}>
                                {DIM_VERDICT[d.verdict] ?? d.verdict}
                              </span>
                            </td>
                            <td className="rv-dv-note">{d.note}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )
              })}

              {audit.pending_days.length > 0 && (
                <div className="rv-pending faint">
                  待结算（等次日实际数据）：{audit.pending_days.join('、')}
                </div>
              )}
            </>
          )}

          {tab === 'audit' && audit && (
            <>
              <div className="rv-summary">{audit.summary}</div>

              {audit.regime_breaks.length > 0 && (
                <div className="rv-breaks">
                  <div className="vl-sec-head"><b>证据分断层（仅供排查）</b></div>
                  {audit.regime_breaks.map((b, i) => (
                    <div className="rv-break" key={i}>
                      {b.from}（{b.from_avg}）→ {b.to}（{b.to_avg}）：{b.note}
                    </div>
                  ))}
                </div>
              )}

              <div className="vl-sec-head"><b>逐日档案</b></div>
              {audit.days.map((d) => {
                const v = VERDICT_LABEL[d.verdict] ?? VERDICT_LABEL.unknown
                return (
                  <div className="rv-day" key={d.as_of}>
                    <div className="rv-day-head">
                      <span className="rv-day-date mono">{d.as_of}</span>
                      <span className={`rv-vd ${v.cls}`}>{v.text}</span>
                      <span className="faint">
                        卡 {d.cards} · 结构 {d.structure || '空'} · 证据分 {d.avg_confidence ?? '—'}
                        {d.confidence_drift > 0 && ` · 日内漂移 ${d.confidence_drift}`}
                      </span>
                    </div>
                    <div className="rv-day-issue">{d.summary}</div>
                    {(d.data_issues ?? []).map((i, k) => (
                      <div className="rv-day-issue faint" key={k}>· {i}</div>
                    ))}
                  </div>
                )
              })}

              <div className="rv-legend faint">
                档案完好度只影响「拿什么数据去结算」，不决定复盘对错；
                对错一律以次日实际走势结算为准。
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
