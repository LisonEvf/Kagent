/**
 * 复盘调权面板：把「复盘归因」变成「权重建议」，由人拍板后生效。
 *
 * ## 为什么建议不自动生效
 *
 * 自动调权会让系统在几次判断错之后越来越自信地错下去，而且没有人能追责——
 * "为什么今天仓位是 30%" 会变成一句"模型自己调的"。所以这里：
 *
 * - **只给建议**，并把依据摆出来（哪个因子对了几次、错了几次）；
 * - 点「采纳建议」才生效，且必须写在案；
 * - 每次变更进**审计史**，可一键回滚到任意版本。
 *
 * ## 三条护栏（在界面上显式提示）
 *
 * 1. 每个权重只能落在 `基线 × [0.5, 2.0]` 内；
 * 2. 单次调整幅度 ≤ 当前值的 25%；
 * 3. 可靠归因样本 < 20 条时**不允许调整**（几次判断错就调权等于拟合噪声）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import {
  api,
  type WeightAudit,
  type WeightReview,
  type WeightState,
} from '../api'

const BARS = 10

function Bar({ v, lo, hi, baseline }: { v: number; lo: number; hi: number; baseline: number }) {
  const span = hi - lo || 1
  const pos = (x: number) => `${Math.max(0, Math.min(1, (x - lo) / span)) * 100}%`
  const cells = Array.from({ length: BARS }, (_, i) => {
    const segLo = lo + (span * i) / BARS
    const segHi = lo + (span * (i + 1)) / BARS
    const on = v >= segLo && (v < segHi || i === BARS - 1)
    return (
      <i key={i} className={`wbar-cell${on ? ' on' : ''}`}
        style={on ? { width: `${100 / BARS}%` } : { width: `${100 / BARS}%` }} />
    )
  })
  return (
    <div className="wbar" title={`当前 ${v.toFixed(3)} ，允许 ${lo.toFixed(3)} ~ ${hi.toFixed(3)}`}>
      <span className="wbar-base" style={{ left: pos(baseline) }} title={`基线 ${baseline.toFixed(3)}`} />
      {cells}
    </div>
  )
}

export function WeightPanel({ onClose }: { onClose: () => void }) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [state, setState] = useState<WeightState | null>(null)
  const [review, setReview] = useState<WeightReview | null>(null)
  const [history, setHistory] = useState<WeightAudit[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    setBusy(true)
    try {
      const [s, r, h] = await Promise.all([
        api.weights(), api.weightReview(), api.weightHistory(),
      ])
      setState(s)
      setReview(r)
      setHistory(h.items ?? [])
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const doApply = async () => {
    setBusy(true)
    try {
      const r = await api.weightApply()
      setMsg(r.applied ? '建议已生效，变更已记入审计史' : (r.reason ?? '无需调整'))
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const doReset = async () => {
    setBusy(true)
    try {
      await api.weightReset()
      setMsg('已回滚到基线权重')
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const doRollback = async (index: number) => {
    setBusy(true)
    try {
      await api.weightRollback(index, `回滚到 #${index}`)
      setMsg(`已回滚到第 ${index + 1} 版`)
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const pf = review?.per_factor ?? {}
  const labels = state?.labels ?? {}

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="复盘调权">
      <div className="vl-panel wp-panel">
        <header className="vl-head">
          <div>
            <h3>复盘调权</h3>
            <span className="hint">
              从证伪档案归因 → 建议权重 → **你确认后才生效** · 全部留痕可回滚
            </span>
          </div>
          <div className="vl-head-right">
            <button className="sb-btn" onClick={() => void load()}>刷新</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}
        {msg && <div className="wp-msg">{msg}</div>}

        <div className="vl-body">
          <section className="vl-pending">
            <div className="vl-sec-head">
              <b>当前权重</b>
              <span className="faint">
                样本 {review?.samples ?? 0} / 门槛 {review?.min_samples ?? 20}
                {review && !review.can_apply && ' · 样本不足，不建议调整'}
              </span>
            </div>

            {Object.entries(state?.current ?? {}).map(([k, v]) => {
              const b = state?.bounds?.[k] ?? [0, 1]
              const item = pf[k]
              return (
                <div className="wp-row" key={k}>
                  <div className="wp-name">{labels[k] ?? k}</div>
                  <Bar v={v} lo={b[0]} hi={b[1]} baseline={state?.baseline?.[k] ?? v} />
                  <div className="wp-nums mono">
                    <span className="wp-cur">{v.toFixed(3)}</span>
                    {item && Math.abs(item.suggested - v) > 1e-4 && (
                      <span className="wp-sug">→ {item.suggested.toFixed(3)}</span>
                    )}
                  </div>
                  <div className="wp-stat faint">
                    对 {item?.hits ?? 0} · 错 {item?.misses ?? 0}
                  </div>
                </div>
              )
            })}

            <div className="wp-actions">
              <button className="vl-btn ok" disabled={busy || !review?.can_apply || !review?.changed}
                onClick={() => void doApply()}
                title={!review?.can_apply ? (review?.reason || '样本不足') :
                  (!review?.changed ? '建议与当前一致' : '采纳建议并记入审计')}>
                采纳建议
              </button>
              <button className="vl-btn" disabled={busy} onClick={() => void doReset()}>
                回滚到基线
              </button>
              <span className="faint wp-guard">
                护栏：区间 基线×[0.5,2] · 单次 ≤25% · 样本 ≥{review?.min_samples ?? 20}
              </span>
            </div>

            {(review?.explanation?.length ?? 0) > 0 && (
              <div className="wp-explain">
                <div className="vl-sec-head"><b>建议依据</b></div>
                {review!.explanation.map((t, i) => <div key={i} className="wp-line">· {t}</div>)}
              </div>
            )}
            {(review?.ignored_causes?.length ?? 0) > 0 && (
              <div className="wp-ignored faint">
                未参与调权的归因：{review!.ignored_causes.join('、')}
                （被走势欺骗/执行偏差/数据缺失/模式内亏损 —— 改权重解决不了这些）
              </div>
            )}
          </section>

          <aside className="vl-stats">
            <div className="vl-sec-head"><b>变更史</b></div>
            {history.length === 0 ? (
              <div className="vl-empty">还没有任何调整。建议先积累样本。</div>
            ) : (
              [...history].reverse().map((h) => (
                <div className="wp-hist" key={h.index}>
                  <div className="wp-hist-head">
                    <span className={`wp-act ${h.action}`}>{h.action === 'apply' ? '调整' : h.action === 'reset' ? '重置' : h.action}</span>
                    <span className="faint mono">#{h.index + 1}</span>
                    <button className="vl-btn" disabled={busy}
                      onClick={() => void doRollback(h.index)}>回到此版</button>
                  </div>
                  <div className="wp-hist-reason">{h.reason}</div>
                  <div className="faint wp-hist-meta">
                    {String(h.at).slice(0, 16)}{h.samples ? ` · 样本 ${h.samples}` : ''}
                  </div>
                </div>
              ))
            )}
          </aside>
        </div>
      </div>
    </div>
  )
}
