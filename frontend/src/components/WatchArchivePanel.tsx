/**
 * 阶段关注档案（Watch Archive）回看面板。
 *
 * ## 它解决什么
 *
 * 看板上的「现在盯这些标的」「建仓观察 / 建仓建议」「入场模板候选」都是
 * **实时** 的：现在点回到上午的时段，看到的仍是此刻的名单。
 * 这个面板读的是 `watch_archive` 的分时段**冻结快照**：
 *
 * - 每个时间段的关注名单在时段结束时冻结（之后的新观察改不动它）；
 * - 每只曾经进过名单的票都留了「为什么纳入」「为什么退出」；
 * - 当前时段（live）标「进行中」，已冻结的标「已冻结 · 时间」。
 *
 * 只读：不改变任何判定，也不产生买卖建议。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api } from '../api'
import type { SlotConclusionDay, WatchArchiveDay, WatchArchiveItem, WatchArchiveSlot, WatchArchiveSnapshotItem } from '../types'
import { WatchCard, KIND_LABEL, kindsLabel, isPullbackWaiting } from './WatchCard'
import { SlotConclusionCard } from '../board/SlotConclusion'
import { useFocus } from '../board/useFocus'

const STATE_LABEL: Record<string, string> = {
  live: '进行中',
  frozen: '已冻结',
  unobserved: '未观测',
}

const FROZEN_REASON: Record<string, string> = {
  slot_changed: '时段切换冻结',
  slot_expired: '时段到点冻结',
  manual: '手动冻结',
  day_rollover: '跨日冻结',
}

function hhmm(iso?: string | null): string {
  if (!iso) return '—'
  const m = iso.match(/T(\d{2}:\d{2})/)
  if (m) return m[1]
  const m2 = iso.match(/(\d{2}:\d{2})/)
  return m2 ? m2[1] : iso
}

/** 旧档案的计划 stance「只做竞价确认」按新词表显示；不改存档本身。 */
function plainWhy(w: string): string {
  return String(w).replace(/只做竞价确认/g, '只看 · 不买')
}

function slotById(day: WatchArchiveDay | null, id: string): WatchArchiveSlot | null {
  if (!day) return null
  return day.slots?.[id] ?? null
}

export function WatchArchivePanel({ onClose, onOpenStock }: {
  onClose: () => void
  /** 点击卡片 → 进入个股详情（未传则直接 useFocus.openStock） */
  onOpenStock?: (code: string, name: string) => void
}) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [dates, setDates] = useState<string[]>([])
  const [date, setDate] = useState('')
  const [day, setDay] = useState<WatchArchiveDay | null>(null)
  /** 同一日的时段结论档案（各时段「当时做什么 / 不做什么」的冻结结论）。 */
  const [cday, setCday] = useState<SlotConclusionDay | null>(null)
  const [slot, setSlot] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [onlyFocus, setOnlyFocus] = useState(false)

  const loadDay = useCallback(async (d: string) => {
    setBusy(true)
    try {
      const data = await api.watchArchive(d || undefined)
      setDay(data)
      setDate(data.date)
      // 时段结论档案同一天：失败不拦关注名单（只是少一块结论）
      api.slotConclusion(data.date).then(setCday).catch(() => setCday(null))
      setSlot((prev) => {
        const opts = data.slot_status || []
        const stillThere = prev && opts.some((s) => s.id === prev && s.state !== 'unobserved')
        if (stillThere) return prev
        if (data.current_slot) return data.current_slot
        const observed = opts.filter((s) => s.state !== 'unobserved')
        return observed.length ? observed[observed.length - 1].id : (opts[0]?.id || '')
      })
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.watchArchiveDates()
        setDates(r.dates || [])
        await loadDay(r.latest || '')
      } catch (e) {
        setErr(String(e instanceof Error ? e.message : e))
      }
    })()
  }, [loadDay])

  const rec = slotById(day, slot)
  const cSlot = cday?.slots?.[slot]
  const status = day?.slot_status?.find((s) => s.id === slot)
  const state = rec?.state ?? status?.state ?? 'unobserved'
  // 分组：聚焦（加速/引领）→ 其他关注 → 回踩确认（等待回踩确认，常几十只 → 折叠）
  const allItems = rec?.items ?? []
  const focusItems = allItems.filter((it) => it.focus)
  const restItems = allItems.filter((it) => !it.focus)
  const pullbackItems = restItems.filter((it) => isPullbackWaiting(it))
  const otherItems = restItems.filter((it) => !isPullbackWaiting(it))
  const nFocus = focusItems.length
  const slotMeta = { label: status?.label ?? rec?.label ?? slot, time: status?.time ?? rec?.time ?? '' }

  const ledger = useMemo<Array<[string, WatchArchiveItem]>>(() => {
    const entries = Object.entries(day?.items ?? {})
    entries.sort((a, b) => {
      const sa = a[1].still_watched ? 0 : 1
      const sb = b[1].still_watched ? 0 : 1
      if (sa !== sb) return sa - sb
      return String(b[1].last_seen_at || '').localeCompare(String(a[1].last_seen_at || ''))
    })
    return entries
  }, [day?.items])

  const summary = day?.summary

  const openCard = (code: string, name: string) => {
    if (onOpenStock) onOpenStock(code, name)
    else useFocus.getState().openStock(code, name)
  }
  const renderCard = (it: WatchArchiveSnapshotItem) => {
    const lrec = day?.items?.[it.code]
    const lastEp = lrec?.episodes?.[lrec.episodes.length - 1]
    const gone = lrec && lrec.still_watched === false
      ? `此后已退出${lastEp?.exited_at ? ` · ${hhmm(lastEp.exited_at)}` : ''}`
      : null
    const rawChg = it.facts?.chg
    return (
      <WatchCard
        key={it.code}
        code={it.code}
        name={it.name}
        label={it.label}
        kinds={kindsLabel(it.kinds ?? [it.kind])}
        chg={typeof rawChg === 'number' ? rawChg : null}
        why={(it.focus && it.focus_why?.length ? it.focus_why : it.why)?.map(plainWhy)}
        focus={it.focus}
        focusSignals={it.focus_signals}
        score={it.focus_score}
        gone={gone}
        onClick={() => openCard(it.code, it.name)}
      />
    )
  }

  return (
      <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="关注档案">
      <div className="vl-panel wa-panel">
        <header className="vl-head">
          <div>
            <h3>关注档案</h3>
            <span className="hint">
              每个时间段的「关注标的」在时段结束后冻结 · 为什么纳入、为什么退出都留在这里 · 仅供回看，不是买入建议
            </span>
          </div>
          <div className="vl-head-right">
            {busy && <span className="faint">载入中…</span>}
            <select
              className="wa-date"
              value={date}
              aria-label="选择交易日"
              onChange={(e) => void loadDay(e.target.value)}
            >
              {dates.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
              {date && !dates.includes(date) && <option value={date}>{date}</option>}
              {!date && <option value="">—</option>}
            </select>
            <button className="sb-btn" onClick={() => void loadDay(date)}>刷新</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}

        <div className="wa-slots" role="tablist" aria-label="时间段">
          {(day?.slot_status ?? []).map((s) => (
            <button
              key={s.id}
              type="button"
              role="tab"
              aria-selected={s.id === slot}
              className={`wa-slotbtn ${s.id === slot ? 'on' : ''} ${s.state}`}
              onClick={() => setSlot(s.id)}
              title={STATE_LABEL[s.state] ?? s.state}
            >
              <b>{s.label}</b>
              <em>{s.time}</em>
              <span className="wa-slot-st">{STATE_LABEL[s.state] ?? s.state}{s.state !== 'unobserved' ? ` · ${s.n}` : ''}</span>
            </button>
          ))}
        </div>

        <div className="wa-body">
          {/* ── 左：选中时段的关注名单（冻结快照 / 进行中） ── */}
          <section className="wa-slotview" aria-label={`${slotMeta.label}的关注名单`}>
            <div className="wa-slot-head">
              <h4>
                {slotMeta.label}
                <span className="faint wa-slot-time">{slotMeta.time}</span>
                <span className={`wa-state ${state}`}>{STATE_LABEL[state] ?? state}</span>
              </h4>
              <span className="faint wa-slot-meta">
                {state === 'unobserved'
                  ? '这个时段没有任何观察记录'
                  : state === 'frozen'
              ? `冻结于 ${hhmm(rec?.frozen_at)}${rec?.frozen_reason ? ` · ${FROZEN_REASON[rec.frozen_reason] ?? rec.frozen_reason}` : ''} · 观察 ${rec?.observations ?? 0} 次 · ${allItems.length} 只`
                    : `进行中 · 已观察 ${rec?.observations ?? 0} 次 · ${allItems.length} 只 · 时段结束后自动冻结`}
              </span>
            </div>

            {cSlot?.conclusion && (
              <div className="wa-concl">
                <SlotConclusionCard conclusion={cSlot.conclusion} archive={cSlot} review />
              </div>
            )}
            {cday && state !== 'unobserved' && !cSlot?.conclusion && (
              <div className="faint wa-concl-miss">该时段没有存档结论（当时没被观测 / 早于「时段结论」上线）。</div>
            )}

            {state === 'unobserved' && (
              <div className="wa-empty">
                这个时段没有观察记录 —— 可能是当时系统没在运行，或者这段时间没有数据。
                <br />
                <span className="faint">「没观测」不是「没有关注标的」：系统不会把没跑过的时段伪造成空名单。</span>
              </div>
            )}

            {state !== 'unobserved' && allItems.length === 0 && (
              <div className="wa-empty">这个时段观察过了，关注名单为空（当时没有计划 / 候选 / 观察池标的）。</div>
            )}

            {allItems.length > 0 && (
              <>
                <div className="wa-count faint">
                  {(() => {
                    const c: Record<string, number> = {}
                    for (const it of allItems) for (const k of (it.kinds ?? [it.kind])) c[k] = (c[k] ?? 0) + 1
                    return Object.entries(c).map(([k, n]) => `${KIND_LABEL[k] ?? k} ${n}`).join(' · ')
                  })()}
                  {state === 'frozen' ? ' · 以下名单已冻结，不随新的观察变化' : ' · 当前仍在更新'}
                  <button
                    type="button"
                    className={`wa-focus-toggle${onlyFocus ? ' on' : ''}`}
                    onClick={() => setOnlyFocus((v) => !v)}
                    title="只看「加速上涨 / 题材线引领」的聚焦标的（封死涨停不在其中）"
                  >
                    {onlyFocus ? '只看聚焦 ✓' : `只看聚焦 (${nFocus})`}
                  </button>
                  <span className="faint wa-tip"> · 点卡片 → 个股详情</span>
                </div>
                {onlyFocus ? (
                  focusItems.length === 0
                    ? <div className="wa-empty">该时段没有命中聚焦的标的（封死涨停不进聚焦；其余未达「加速 / 引领」条件）。</div>
                    : <div className="wcards">{focusItems.map(renderCard)}</div>
                ) : (
                  <div className="wa-rev-groups">
                    {focusItems.length > 0 && (
                      <>
                        <div className="wa-rev-sub faint">聚焦 · 加速 / 题材线引领 {focusItems.length} 只</div>
                        <div className="wcards">{focusItems.map(renderCard)}</div>
                      </>
                    )}
                    {otherItems.length > 0 && (
                      <>
                        <div className="wa-rev-sub faint">其他关注 {otherItems.length} 只</div>
                        <div className="wcards">{otherItems.map(renderCard)}</div>
                      </>
                    )}
                    {pullbackItems.length > 0 && (
                      <details className="wa-fold">
                        <summary>
                          回踩确认（等待回踩确认）· {pullbackItems.length} 只
                          <span className="faint"> · 点击展开/收起</span>
                        </summary>
                        <div className="wcards">{pullbackItems.map(renderCard)}</div>
                      </details>
                    )}
                  </div>
                )}
              </>
            )}
          </section>

          {/* ── 右：当日曾经关注过的（含进退原因） ── */}
          <aside className="wa-ledger" aria-label="当日曾经关注过">
            <div className="wa-ledger-head">
              <b>当日曾经关注过</b>
              <span className="faint">
                {summary?.n_items ?? 0} 只 · 仍在关注 {summary?.n_still_watched ?? 0} · 已退出 {summary?.n_exited ?? 0}
              </span>
            </div>

            <div className="wa-exit-reasons">
              {Object.entries(summary?.exit_reason_counts ?? {}).map(([k, n]) => (
                <span className="wa-exit-chip" key={k}>{k} × {n}</span>
              ))}
            </div>

            {!day?.exists && (
              <div className="wa-empty">
                这一天还没有关注档案（系统当天没有跑过脉冲，或者尚未到第一个观察时段）。
              </div>
            )}

            {ledger.map(([code, r]) => (
              <details className="wa-led" key={code}>
                <summary>
                  <span className={`wa-led-dot ${r.still_watched ? 'on' : 'off'}`} />
                  <b>{r.name}</b>
                  <code className="wa-code">{code}</code>
                  <span className={`wa-led-state ${r.still_watched ? 'on' : 'off'}`}>
                    {r.still_watched ? '仍在关注' : '已退出'}
                  </span>
                  <span className="faint wa-led-last">last {hhmm(r.last_seen_at)}</span>
                </summary>
                <div className="wa-led-body">
                  {(r.episodes ?? []).map((ep, i) => (
                    <div className="wa-ep" key={i}>
                      <div className="wa-ep-line">
                        <span className="wa-ep-tag in">进入</span>
                        {hhmm(ep.entered_at)} · {ep.entered_slot} · <b>{ep.entered_label}</b>
                      </div>
                      <ul className="wa-why">
                        {(ep.entered_why ?? []).map((w, j) => <li key={j}>{plainWhy(w)}</li>)}
                      </ul>
                      {ep.exited_at ? (
                        <div className="wa-ep-line">
                          <span className="wa-ep-tag out">退出</span>
                          {hhmm(ep.exited_at)} · {ep.exited_slot} · <b>{ep.exit_reason || '不再关注'}</b>
                          {ep.exit_reason_code && <code className="wa-code">{ep.exit_reason_code}</code>}
                        </div>
                      ) : (
                        <div className="wa-ep-line faint">目前仍在关注中（尚未退出）</div>
                      )}
                    </div>
                  ))}
                </div>
              </details>
            ))}
          </aside>
        </div>

        <footer className="wa-foot faint">
          {summary?.note}
        </footer>
      </div>
    </div>
  )
}
