/**
 * 顾问面板：按市场风格挂载**预置**参数包。
 *
 * ## 为什么是封闭集合
 *
 * 这里能选的顾问是固定的四个（题材接力 / 趋势 / 超跌反弹 / 中性），
 * 不存在"让模型现场造一个新 Agent"的入口。理由是可追责：
 * 如果逻辑能动态生成，"今天为什么压到 20% 仓位"就无法回答——
 * 它可能来自一段昨天才写出来、没人读过的代码。
 *
 * 从预置集合里选一个，选错了可以归因、可以改回去、可以查哪天谁挂的、为什么。
 *
 * ## 主 Agent 的改造能力
 *
 * 「挂载」就是主 Agent 改造判断体系的动作。它**必须写原因**（进审计），
 * 并且每次挂载都能在右侧变更史里回看。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api, type AdvisorInfo, type AdvisorState } from '../api'

export function AdvisorPanel({ onClose }: { onClose: () => void }) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [state, setState] = useState<AdvisorState | null>(null)
  const [all, setAll] = useState<AdvisorInfo[]>([])
  const [rec, setRec] = useState<{ regime_state: string; regime_label: string; recommended: AdvisorInfo; same: boolean } | null>(null)
  const [history, setHistory] = useState<AdvisorAuditRow[]>([])
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    setBusy(true)
    try {
      const [s, a, h] = await Promise.all([api.advisor(), api.advisorAll(), api.advisorHistory()])
      setState(s)
      setAll(a.items ?? [])
      setHistory((h.items ?? []) as unknown as AdvisorAuditRow[])
      try {
        const r = await api.advisorRecommend()
        setRec(r)
      } catch {
        setRec(null)     // 推荐依赖快照，取不到不影响手动挂载
      }
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const mount = async (id: string) => {
    if (!reason.trim()) {
      setErr('请先写一句挂载原因（会记入审计，事后能回答"为什么用这套参数"）')
      return
    }
    setBusy(true)
    try {
      await api.advisorMount(id, reason.trim())
      setMsg(`已挂载「${all.find((x) => x.id === id)?.name ?? id}」`)
      setReason('')
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const unmount = async () => {
    setBusy(true)
    try {
      await api.advisorUnmount()
      setMsg('已卸载，回到默认配置')
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const cur = state?.advisor?.id ?? ''

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="顾问">
      <div className="vl-panel wp-panel">
        <header className="vl-head">
          <div>
            <h3>顾问</h3>
            <span className="hint">
              按市场风格挂载**预置**参数包 · 不生成代码 · 挂载需写原因并留痕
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
            {rec && (
              <div className="adv-rec">
                <span className="adv-rec-label">当前市场：{rec.regime_label || rec.regime_state || '—'}</span>
                <span className="faint">
                  推荐「{rec.recommended.name}」
                  {rec.same ? '（已在用）' : ''}
                </span>
              </div>
            )}

            <div className="vl-sec-head">
              <b>预置顾问</b>
              <span className="faint">{all.length} 个 · 挂载后偏好会叠加到复盘学到的权重上</span>
            </div>

            {all.map((a) => (
              <div className={`adv-card${a.id === cur ? ' on' : ''}`} key={a.id}>
                <div className="adv-head">
                  <b>{a.name}</b>
                  {a.id === cur && <span className="adv-cur">当前</span>}
                  {rec?.recommended.id === a.id && <span className="adv-sug">推荐</span>}
                  <span className="faint adv-fit">
                    适配：{a.regime_fit.join(' / ')}
                  </span>
                </div>
                <p className="adv-sum">{a.summary}</p>
                <div className="adv-params">
                  <span>仓位系数 <b>{a.position_factor.toFixed(2)}</b></span>
                  <span>建仓松紧 <b>{a.entry_tightness.toFixed(2)}</b></span>
                  <span className="faint">
                    权重偏好：{Object.keys(a.weight_bias).length === 0 ? '基线' :
                      Object.entries(a.weight_bias).map(([k, v]) => `${k}×${v}`).join(' ')}
                  </span>
                </div>
                {a.notes.length > 0 && (
                  <ul className="adv-notes">
                    {a.notes.map((n, i) => <li key={i}>{n}</li>)}
                  </ul>
                )}
                {a.id !== cur && (
                  <button className="vl-btn ok" disabled={busy} onClick={() => void mount(a.id)}>
                    挂载
                  </button>
                )}
              </div>
            ))}

            <div className="adv-reason">
              <input
                className="vl-note"
                placeholder="挂载原因（必填）：如「有梯队、连板成型，用题材接力型」"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              {cur && (
                <button className="vl-btn bad" disabled={busy} onClick={() => void unmount()}>
                  卸载
                </button>
              )}
            </div>
          </section>

          <aside className="vl-stats">
            <div className="vl-sec-head"><b>当前生效参数</b></div>
            {state && (
              <>
                <div className="vl-stat-row">
                  <span>顾问</span><b>{state.advisor.name}</b>
                </div>
                <div className="vl-stat-row">
                  <span>已挂载</span><b>{state.mounted ? '是' : '否（默认）'}</b>
                </div>
                {Object.entries(state.effective_weights).map(([k, v]) => (
                  <div className="vl-stat-row" key={k}>
                    <span>{k}</span>
                    <b className="mono">
                      {v.toFixed(3)}
                      {Math.abs(v - (state.base_weights[k] ?? v)) > 1e-4 && (
                        <span className="faint"> ← {state.base_weights[k]?.toFixed(3)}</span>
                      )}
                    </b>
                  </div>
                ))}
              </>
            )}

            <div className="vl-sec-head" style={{ marginTop: 10 }}><b>挂载史</b></div>
            {history.length === 0 ? (
              <div className="vl-empty">还没有挂载记录。</div>
            ) : (
              [...history].reverse().map((h) => (
                <div className="wp-hist" key={h.index}>
                  <div className="wp-hist-head">
                    <span className={`wp-act ${h.action}`}>
                      {h.action === 'mount' ? '挂载' : '卸载'}
                    </span>
                    <span className="mono faint">
                      {h.from ? `${h.from} → ${h.to || '默认'}` : h.to || '默认'}
                    </span>
                  </div>
                  <div className="wp-hist-reason">{h.reason}</div>
                  <div className="wp-hist-meta faint">{String(h.at).slice(0, 16)}</div>
                </div>
              ))
            )}
          </aside>
        </div>
      </div>
    </div>
  )
}

interface AdvisorAuditRow {
  index: number
  action: string
  at: string
  from?: string
  to?: string
  reason: string
}
