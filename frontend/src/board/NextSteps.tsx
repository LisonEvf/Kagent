/**
 * 验证与观察：下一验证 + 两张观察名单 + 持仓处置。
 *
 * D16-03（docs/UI_DECISION_CLARITY_PLAN.md）：
 *   - A. 盘中重点盯（bootstrap.focus）：不封板；只看强度，不买
 *   - B. 计划观察（action.plans）：研究模式 / 不可执行时写「只看 · 不买」；
 *        已封死涨停的只讲「不追一字，只看开板回踩」；不再写「只做竞价确认」
 *   - 验证要点以各判断的 falsify / confirm 为准（唯一口径）；旧 verification.stages 不进场
 *   - 证据仍是被动的：点「依据」/「验证要点」→ evidence layer；点行看个股
 */

import { useMemo, useRef } from 'react'
import type { Bootstrap, TradePlan, HoldingPlan, Judgement, FocusItem } from '../types'
import { useStore } from '../store/useStore'
import { useFocus } from './useFocus'
import { pct, toneOf } from '../format'
import { useEvidenceLayer } from './EvidenceLayer'

function nextText(s?: string | null): string {
  if (!s) return '—'
  return s.length >= 16 && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(5, 16) : s
}

/** 验证要点：只列各判断的次日证伪/确认，不再引用旧 verification 的冲突阈值。 */
export function VerificationEvidence({ judgements }: { judgements: Judgement[] }) {
  const js = [...judgements].sort((a, b) => a.seq - b.seq)
  return (
    <div className="evp evp-verify">
      <div className="evp-top">
        <span className="cf-status reference"><i aria-hidden="true">◇</i>下一验证</span>
        <span className="evp-src">以每条判断的证伪 / 确认条件为准</span>
      </div>
      <div className="evp-title">下一验证 · 各判断的证伪与确认</div>
      <div className="evp-verify-list">
        {js.map((j) => (
          <div className="evp-verify-item" key={j.id}>
            <div className="evp-verify-h">
              <b>{j.title}</b>
              <span>{nextText(j.next_check)}</span>
            </div>
            {(j.falsify ?? []).map((f) => (
              <div className="evp-verify-line falsify" key={`f-${f}`}><em>证伪</em><span>{f}</span></div>
            ))}
            {(j.confirm ?? []).map((c) => (
              <div className="evp-verify-line confirm" key={`c-${c}`}><em>确认</em><span>{c}</span></div>
            ))}
          </div>
        ))}
      </div>
      <div className="evp-boundary">
        规则验证清单（旧口径）与判断卡阈值可能不同，已从主区移除；完整输入、规则命中与验证记录在对应判断的证据链里。
      </div>
      <div className="evp-foot">
        <span>共 {js.reduce((n, j) => n + (j.falsify?.length ?? 0) + (j.confirm?.length ?? 0), 0)} 条证伪/确认</span>
        <span className="grow" />
        <span>Esc 或点击外部关闭</span>
      </div>
    </div>
  )
}

function PlanEvidence({ p, canOpen, actionabilityLabel }: { p: TradePlan; canOpen: boolean; actionabilityLabel?: string }) {
  const act = p.actionability
  const actionable = canOpen && act?.tradable !== false
  const intentWord = actionable ? p.stance : (act?.level === 'SEALED' ? (act.label || '已封死涨停') : '不买')
  return (
    <div className="evp evp-plan">
      <div className="evp-top">
        <span className="cf-status reference"><i aria-hidden="true">◇</i>{actionable ? '明日计划' : canOpen ? '建仓观察' : '只看 · 不买'}</span>
        <span className="evp-score">{intentWord}</span>
        <span className="grow" />
        <span className="evp-src">{p.name} {p.code}</span>
      </div>
      <div className="evp-title">{p.name} · {intentWord}</div>
      {p.stance_reason && <p className="evp-claim">{p.stance_reason}</p>}
      {act?.next_day_note && <div className="evp-sec"><span className="evp-k">可买性</span><p>{act.next_day_note}</p></div>}
      {actionabilityLabel && <div className="evp-note">{actionabilityLabel}</div>}
      <div className="evp-sec">
        <span className="evp-k">{actionable ? '入场' : '观察参数'}</span>
        <p>
          {actionable ? '买点' : '回踩观察区'} {p.entry?.zone?.join('–') ?? '—'} · {p.entry?.trigger ?? '—'}<br />{p.entry?.basis ?? ''}
        </p>
      </div>
      <div className="evp-sec">
        <span className="evp-k">{actionable ? '止损 / 目标' : '失效位 / 目标参考'}</span>
        <p>
          {actionable ? '止损' : '失效位'} {p.stop?.price ?? '—'}（{p.stop?.basis ?? '—'}）<br />
          {actionable ? '目标' : '目标参考'} {p.target?.t1 ?? '—'} / {p.target?.t2 ?? '—'}（{p.target?.basis ?? '—'}）
        </p>
      </div>
      {(p.falsify ?? []).length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">证伪 / 放弃</span>
          <span className="evp-chips">{p.falsify.slice(0, 4).map((f) => <em key={f}>{f}</em>)}</span>
        </div>
      )}
      {(p.evidence ?? []).length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">证据</span>
          <span className="evp-chips">{p.evidence.slice(0, 6).map((x) => <em key={x}>{x}</em>)}</span>
        </div>
      )}
      {(p.gaps ?? []).length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">缺口</span>
          <span className="evp-chips">{p.gaps.slice(0, 3).map((x) => <em key={x}>{x}</em>)}</span>
        </div>
      )}
      <div className="evp-boundary">
        {actionable
          ? '计划只是预案，不是买入指令；是否可买以执行日门控与顶栏主结论为准。点击行可看个股分时。'
          : '当前不可执行：只看，不买。计划参数仅用于研究观察，不是买入指令。点击行可看个股分时。'}
      </div>
      <div className="evp-foot">
        <span>{actionable ? '计划观察 · 仅作预案' : '只看 · 不买 · 仅作观察'}</span>
        <span className="grow" />
        <span>Esc 或点击外部关闭</span>
      </div>
    </div>
  )
}

function PlanRow({ p, canOpen }: { p: TradePlan; canOpen: boolean }) {
  const layer = useEvidenceLayer()
  const btnRef = useRef<HTMLButtonElement>(null)
  const act = p.actionability
  const actionable = canOpen && act?.tradable !== false
  const badge = actionable ? '建仓建议' : canOpen ? '建仓观察' : '只看 · 不买'
  const toneCls = actionable ? 'up' : 'amber'
  const intentLabel = actionable ? p.stance : (act?.level === 'SEALED' ? (act.label || '已封死涨停') : '不买')
  const zoneText = p.entry?.zone?.join('–') ?? '—'
  const id = `plan-${p.code}`
  const active = layer.activeId === id
  const pinned = active && layer.activeMode === 'pinned'
  const content = (
    <PlanEvidence
      p={p}
      canOpen={canOpen}
      actionabilityLabel={act ? `${act.label}${act.entry_unreachable ? ' · 入场不可达' : ''}` : undefined}
    />
  )
  const label = `计划依据：${p.name}`

  return (
    <li className="cf-plan" data-plan-code={p.code}>
      <button
        type="button"
        className="cf-plan-main"
        aria-label={`${badge} ${intentLabel}。${p.name} ${p.code}，${pct(p.chg)}。${actionable ? '买点' : '回踩观察区'} ${zoneText}，${actionable ? '止损' : '失效位'} ${p.stop?.price ?? '—'}，${actionable ? '目标' : '目标参考'} ${p.target?.t1 ?? '—'}/${p.target?.t2 ?? '—'}。点击看个股。`}
        onClick={() => useFocus.getState().openStock(p.code, p.name)}
      >
        <span className={`cf-plan-badge ${toneCls}`}>{badge}</span>
        <span className="cf-plan-stance">{intentLabel}</span>
        <span className="cf-plan-name">{p.name}<code>{p.code}</code></span>
        <span className={`cf-plan-chg ${toneOf(p.chg)}`}>{pct(p.chg)}</span>
        <span className="cf-plan-levels">
          <span><i>{actionable ? '买点' : '回踩观察区'}</i><b>{zoneText}</b></span>
          <span><i>{actionable ? '止损' : '失效位'}</i><b className="down">{p.stop?.price ?? '—'}</b></span>
          <span><i>{actionable ? '目标' : '目标参考'}</i><b>{p.target?.t1 ?? '—'}/{p.target?.t2 ?? '—'}</b></span>
          <span><i>{actionable ? '盈亏比' : '参考盈亏比'}</i><b>{p.rr != null ? p.rr.toFixed(1) : '—'}</b></span>
        </span>
      </button>
      <button
        type="button"
        ref={btnRef}
        className="cf-plan-ev"
        aria-label={`固定「${p.name}」的计划依据`}
        aria-expanded={pinned}
        aria-controls={active ? `ev-pop-${id}` : undefined}
        onClick={() => { if (btnRef.current) layer.togglePin(id, btnRef.current, content, label, 'below', btnRef.current) }}
        onMouseEnter={() => { if (btnRef.current) layer.hoverEnter(id, btnRef.current, content, label, 'below') }}
        onMouseLeave={() => layer.hoverLeave(id)}
      >
        依据
      </button>
    </li>
  )
}

function FocusRow({ f }: { f: FocusItem }) {
  const labels = (f.signal_labels ?? []).filter(Boolean)
  return (
    <li className="cf-plan cf-focus-row" data-focus-code={f.code}>
      <button
        type="button"
        className="cf-plan-main"
        aria-label={`盘中重点盯 ${f.name} ${f.code}，${pct(f.chg)}，${labels.join(' · ') || '聚焦观察'}。只看，不买。点击看个股。`}
        title={(f.why ?? []).join('\n') || undefined}
        onClick={() => useFocus.getState().openStock(f.code, f.name)}
      >
        <span className="cf-plan-badge amber">重点</span>
        <span className="cf-plan-stance">{labels.join(' · ') || '聚焦观察'}</span>
        <span className="cf-plan-name">{f.name}<code>{f.code}</code></span>
        <span className={`cf-plan-chg ${toneOf(f.chg)}`}>{pct(f.chg)}</span>
      </button>
    </li>
  )
}

function HoldingRow({ h }: { h: HoldingPlan }) {
  const a = h.action || '持有'
  const bearish = a.includes('止损')
  const weak = a.includes('减')
  const word = bearish ? '持仓看空 · 止损离场' : weak ? '持仓转弱 · 减半观察' : a.includes('上移') ? '持仓持有 · 止损上移' : '持仓持有'
  const tone = bearish ? 'down' : weak ? 'amber' : 'cyan'
  return (
    <li className={`cf-hold ${tone}`} onClick={() => useFocus.getState().openStock(h.code, h.name)} role="button" tabIndex={0}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); useFocus.getState().openStock(h.code, h.name) } }}>
      <span className={`cf-plan-badge ${tone}`}>{word}</span>
      <span className="cf-plan-name">{h.name}<code>{h.code}</code></span>
      <span className={`cf-plan-chg ${toneOf(h.pnl_pct)}`}>{pct(h.pnl_pct)}</span>
      <span className="cf-hold-levels"><i>现价</i>{h.close?.toFixed(2) ?? '—'} · <i>成本</i>{h.cost?.toFixed(2) ?? '—'} · <i>止损</i><b className="down">{h.stop?.toFixed(2) ?? '—'}</b> · <i>MA20</i>{h.ma20?.toFixed(2) ?? '—'}</span>
      {h.reason && <span className="cf-hold-note" title={h.reason}>{h.reason}</span>}
    </li>
  )
}

export function NextSteps({ data }: { data: Bootstrap }) {
  const action = useStore((s) => s.action)
  const layer = useEvidenceLayer()
  const verifyBtn = useRef<HTMLButtonElement>(null)
  const pb = action?.playbook
  const canOpen = pb ? (pb.can_open_new !== false && (pb.max_total ?? 0) > 0) : false
  const plans = action?.plans ?? []
  const holdings = action?.holdings ?? []
  const focus = data.focus?.items ?? []
  const nextCheck = data.verification?.next_check || data.phase?.next_check
  const firstStage = data.verification?.stages?.[0]?.label
  const nextLabel = firstStage ? `${nextText(nextCheck)} · ${firstStage}` : nextText(nextCheck)
  const verifyId = 'next-verify'
  const verifyActive = layer.activeId === verifyId
  const verifyPinned = verifyActive && layer.activeMode === 'pinned'
  const verifyContent = <VerificationEvidence judgements={data.judgements} />
  const count = useMemo(
    () => data.judgements.reduce((n, j) => n + (j.falsify?.length ?? 0) + (j.confirm?.length ?? 0), 0),
    [data.judgements],
  )
  const allSealed = plans.length > 0 && plans.every((p) => p.actionability?.level === 'SEALED' || p.actionability?.tradable === false)
  const planSub = canOpen
    ? '按计划分批；单笔不超过上限'
    : allSealed
      ? '均已封死涨停 · 不追一字，只看开板回踩'
      : '只看 · 不买 · 不追高开'

  return (
    <section className="cf-next" aria-label="验证与观察">
      <div className="cf-next-head">
        <b>验证与观察</b>
        <span className="cf-next-time">下一验证 <strong>{nextLabel}</strong></span>
        <button
          ref={verifyBtn}
          type="button"
          className="cf-next-verify"
          aria-expanded={verifyPinned}
          aria-controls={verifyActive ? `ev-pop-${verifyId}` : undefined}
          onClick={() => { if (verifyBtn.current) layer.togglePin(verifyId, verifyBtn.current, verifyContent, '下一验证要点', 'below', verifyBtn.current) }}
          onMouseEnter={() => { if (verifyBtn.current) layer.hoverEnter(verifyId, verifyBtn.current, verifyContent, '下一验证要点', 'below') }}
          onMouseLeave={() => layer.hoverLeave(verifyId)}
        >
          验证要点 {count} 条 <span aria-hidden="true">ⓘ</span>
        </button>
        <span className="grow" />
        <span className="cf-next-notbuy">不是买入清单</span>
      </div>

      {holdings.length > 0 && (
        <div className="cf-next-block">
          <div className="cf-next-sub"><b>持仓处置</b><span>{holdings.length} 笔</span></div>
          <ul className="cf-plans"><HoldingRow h={holdings[0]} key={holdings[0].code} />{holdings.slice(1).map((h) => <HoldingRow key={h.code} h={h} />)}</ul>
        </div>
      )}

      {focus.length > 0 && (
        <div className="cf-next-block cf-watch-focus">
          <div className="cf-next-sub">
            <b>盘中重点盯</b>
            <span>{focus.length} 只</span>
            <em>不封板 · 只看强度，不买</em>
          </div>
          <ul className="cf-plans">{focus.map((f) => <FocusRow key={f.code} f={f} />)}</ul>
          {data.focus?.note && <div className="cf-watch-note">{data.focus.note}</div>}
        </div>
      )}

      {plans.length > 0 && (
        <div className="cf-next-block cf-watch-plans">
          <div className="cf-next-sub">
            <b>{canOpen ? '明日计划' : '计划观察'}</b>
            <span>{plans.length} 只</span>
            <em>{planSub}</em>
          </div>
          <ul className="cf-plans">
            {plans.slice(0, 4).map((p) => <PlanRow key={p.code} p={p} canOpen={canOpen} />)}
          </ul>
        </div>
      )}

      {plans.length === 0 && holdings.length === 0 && focus.length === 0 && (
        <div className="cf-next-empty faint">此刻没有持仓、观察名单或计划；按上方执行边界执行。</div>
      )}
    </section>
  )
}
