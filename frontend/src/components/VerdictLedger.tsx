/**
 * 证伪档案面板：把「每天判了什么、后来怎样」逐条结案。
 *
 * ## 解决什么
 *
 * 系统每天生成 5 张判断卡，次日由三段验证打勾——但验证只覆盖**当前状态**：
 * 昨天的判断被证伪后，"我错在哪"这条信息会被下一次快照冲掉。
 * 而真正要积累的恰恰是这些：哪些判断反复错、错在哪一类。
 *
 * ## 交互
 *
 * - **待补录**：今天生成、还没结案的判断（自动显示到期日）。逐条点「采信 / 证伪」，
 *   并可选一个归因（判断本身错 / 被走势欺骗 / 执行偏差 / 数据缺失）。
 * - **已归档统计**：命中率 + 按主题分布——这是第 6 步"复盘调整权重"的直接输入。
 *
 * 结案是**只追加**的：判错了不能改，但可以追加修正（amend），历史链完整保留。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api, type VerdictPending, type VerdictStats } from '../api'

/** 归因选项：与后端 verdict_ledger.CAUSES 对齐。 */
const CAUSES: Array<{ id: string; label: string; hint: string }> = [
  { id: 'wrong_judgement', label: '判断本身错', hint: '证据看错了/逻辑有洞 —— 这类会进入权重调整' },
  { id: 'deception', label: '被走势欺骗', hint: '盘中诱多诱空，判据本身没错但被引到错误方向' },
  { id: 'execution', label: '执行偏差', hint: '判断对，但没按剧本做' },
  { id: 'data_missing', label: '数据缺失', hint: '取不到关键数据，无法真正判断' },
  { id: 'pattern_inside', label: '模式内亏损', hint: '按规则做、按规则止损 —— 这是策略成本，不该改规则' },
  { id: 'other', label: '其他', hint: '' },
]

const OUTCOME_LABEL: Record<string, string> = {
  confirmed: '判断对',
  falsified: '判断错',
  expired: '到期作废',
}

export function VerdictLedger({ onClose }: { onClose: () => void }) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [pending, setPending] = useState<VerdictPending[]>([])
  const [stats, setStats] = useState<VerdictStats | null>(null)
  const [asOf, setAsOf] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  /** 正在补录的卡：card_id -> { outcome, cause, note } */
  const [draft, setDraft] = useState<Record<string, { outcome: string; cause: string; note: string }>>({})

  const load = useCallback(async () => {
    setBusy(true)
    try {
      const [p, s] = await Promise.all([api.verdictPending(), api.verdictStats()])
      setPending(p.items ?? [])
      setAsOf(p.as_of)
      setStats(s)
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const sub = async (item: VerdictPending, outcome: 'confirmed' | 'falsified' | 'expired') => {
    const d = draft[item.card_id]
    setBusy(true)
    try {
      await api.verdictSeal({
        card_id: item.card_id,
        as_of: asOf,
        outcome,
        cause: d?.cause || '',
        note: d?.note || '',
      })
      setPending((prev) => prev.filter((x) => x.card_id !== item.card_id))
      await load()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const settled = stats?.settled ?? 0
  const hit = stats?.hit_rate

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="证伪档案">
      <div className="vl-panel">
        <header className="vl-head">
          <div>
            <h3>证伪档案</h3>
            <span className="hint">
              每条判断怎么结案的都留在这（只追加，可追加修正）· 当前交易日 {asOf || '—'}
            </span>
          </div>
          <div className="vl-head-right">
            {settled > 0 && hit !== null && (
              <span className="vl-hit" title={`已结案 ${settled} 条`}>
                命中率 <b>{Math.round((hit ?? 0) * 100)}%</b>（{settled} 条）
              </span>
            )}
            <button className="sb-btn" onClick={() => void load()}>刷新</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}

        <div className="vl-body">
          <section className="vl-pending">
            <div className="vl-sec-head">
              <b>待日终结案</b>
              <span className="faint">
                {pending.length > 0
                  ? `${pending.length} 条待结案 · 到期 ${pending[0]?.due ?? '—'} · 盘中徽章(如 CONFIRMED)只是 provisional，收盘后自动结案`
                  : '全部已结案'}
              </span>
            </div>
            {pending.length === 0 && !busy && (
              <div className="vl-empty">
                今天的判断都已结案。明天验证后再来补录，或者查看下方统计。
              </div>
            )}
            {pending.map((it) => {
              const d = draft[it.card_id] ?? { outcome: '', cause: '', note: '' }
              return (
                <div className="vl-item" key={it.card_id}>
                  <div className="vl-title">
                    <span className="vl-id mono faint">{it.card_id}</span>
                    <b>{it.title}</b>
                    <span className={`vl-cf ${it.status}`}>{it.status}</span>
                    {typeof it.confidence === 'number' && (
                      <span className="mono faint">证据分 {it.confidence.toFixed(2)}</span>
                    )}
                  </div>
                  <p className="vl-claim">{it.claim}</p>
                  <div className="vl-falsify">
                    <span className="lb">当时的证伪条件</span>
                    {it.falsify.length ? it.falsify.join('；') : '（未记录）'}
                  </div>
                  <div className="vl-actions">
                    <select
                      className="vl-select"
                      value={d.cause}
                      onChange={(e) => setDraft({
                        ...draft,
                        [it.card_id]: { ...d, cause: e.target.value },
                      })}
                      aria-label="归因"
                    >
                      <option value="">归因（可选，但强烈建议填）</option>
                      {CAUSES.map((c) => (
                        <option key={c.id} value={c.id} title={c.hint}>{c.label}</option>
                      ))}
                    </select>
                    <input
                      className="vl-note"
                      placeholder="补一句话：这次为什么对/为什么错"
                      value={d.note}
                      onChange={(e) => setDraft({
                        ...draft,
                        [it.card_id]: { ...d, note: e.target.value },
                      })}
                    />
                    <button className="vl-btn ok" disabled={busy}
                      onClick={() => void sub(it, 'confirmed')}>判断对</button>
                    <button className="vl-btn bad" disabled={busy}
                      onClick={() => void sub(it, 'falsified')}>判断错</button>
                    <button className="vl-btn" disabled={busy}
                      onClick={() => void sub(it, 'expired')} title="数据缺失或无从判断">作废</button>
                  </div>
                </div>
              )
            })}
          </section>

          <aside className="vl-stats">
            <div className="vl-sec-head"><b>累计统计</b></div>
            {!stats || stats.total === 0 ? (
              <div className="vl-empty">还没有结案记录。</div>
            ) : (
              <>
                <div className="vl-stat-row">
                  <span>已结案</span><b>{stats.settled}</b>
                </div>
                {Object.entries(stats.by_outcome).map(([k, v]) => (
                  <div className="vl-stat-row" key={k}>
                    <span>{OUTCOME_LABEL[k] ?? k}</span><b>{v}</b>
                  </div>
                ))}
                <div className="vl-sec-head" style={{ marginTop: 10 }}><b>按归因</b></div>
                {Object.keys(stats.by_cause).length === 0 ? (
                  <div className="vl-empty">还没有填归因的样本。</div>
                ) : (
                  Object.entries(stats.by_cause).map(([k, v]) => (
                    <div className="vl-stat-row" key={k}>
                      <span>{CAUSES.find((c) => c.id === k)?.label ?? k}</span><b>{v}</b>
                    </div>
                  ))
                )}
                <div className="vl-sec-head" style={{ marginTop: 10 }}><b>按主题</b></div>
                {Object.entries(stats.by_theme).map(([theme, m]) => (
                  <div className="vl-stat-row" key={theme}>
                    <span>主题 {theme}</span>
                    <b>
                      {Object.entries(m)
                        .map(([k, v]) => `${OUTCOME_LABEL[k] ?? k} ${v}`)
                        .join(' · ')}
                    </b>
                  </div>
                ))}
              </>
            )}
          </aside>
        </div>
      </div>
    </div>
  )
}
