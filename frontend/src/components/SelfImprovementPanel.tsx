/**
 * 系统自评（只读）：把“有没有变好”的证据放进项目内部，而不是只在审计目录。
 *
 * 口径：只认 15:05 后的最终 eod、唯一 (as_of, card_id)、排除 invalid；
 * n<30 只显示“证据不足”，不显示“提升”。
 *
 * 信息层级：现在作为「复盘审计」折叠区里的内容，由 parent 提供标题；
 * 不再自己占一块 .rv-block 的标题行。
 */

import { useEffect, useState } from 'react'
import { api, type OutcomeMetrics } from '../api'

function pct(v: number | null | undefined): string {
  return v == null ? '—' : `${Math.round(v * 100)}%`
}

export function SelfImprovementPanel({ embedded = false }: { embedded?: boolean } = {}) {
  const [m, setM] = useState<OutcomeMetrics | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let alive = true
    api.outcomeMetrics()
      .then((r) => { if (alive) setM(r) })
      .catch((e) => { if (alive) setErr(String(e instanceof Error ? e.message : e)) })
    return () => { alive = false }
  }, [])

  const body = err ? (
    <div className="iv-dim">自评暂不可用（需重启后端以加载 /api/v2/context/outcome）：{err}</div>
  ) : !m ? (
    <div className="iv-dim">自评加载中…</div>
  ) : (
    <SelfBody m={m} />
  )

  if (embedded) return <div className="cf-self">{body}</div>
  return (
    <div className="rv-block">
      <div className="rv-bh">
        <b>系统自评 · 自我提升</b>
        <span className="faint">只读 · 有效日终 = 15:05 后 eod · 排除 invalid · n&lt;30 不判断提升</span>
      </div>
      {body}
    </div>
  )
}

function SelfBody({ m }: { m: OutcomeMetrics }) {
  const c = m.canonical
  const leg = m.diagnostics.legacy_preclose_eod
  const cal = m.gates.calibration
  const w = m.gates.weights
  const h = m.gates.human_decisions
  const r = m.gates.review
  return (
    <>
      <div className="cf-self-verdict">
        <span className={`cf-status ${c.sufficient ? 'confirmed' : 'pending'}`}>
          <i aria-hidden="true">{c.sufficient ? '✓' : '○'}</i>
          {c.sufficient ? '样本足够' : '证据不足'}
        </span>
        <span>{c.verdict}</span>
      </div>
      <div className="cf-self-grid">
        <div>
          <span className="k">判断校准</span>
          <b>n={c.n_decided}/{c.min_required}</b>
          {c.hit_rate != null && c.sufficient && (
            <em>命中 {pct(c.hit_rate)}（{c.confirmed} 确认 / {c.falsified} 证伪）
              {c.wilson_95 ? `，95%CI ${pct(c.wilson_95[0])}–${pct(c.wilson_95[1])}` : ''}
              · Brier {c.brier ?? '—'} · ECE {c.ece ?? '—'}</em>
          )}
          {c.hit_rate != null && !c.sufficient && (
            <em>命中 {pct(c.hit_rate)} 仅作原始记录（n 不足，不能当趋势结论）</em>
          )}
        </div>
        <div>
          <span className="k">复盘可用日</span>
          <b>{r?.usable_days ?? '—'}/{r?.all_days ?? '—'}</b>
          <em>原始严格命中 {pct(r?.raw_accuracy)}（仅审计）· changed 已计入分母，不因幅度免责</em>
        </div>
        <div>
          <span className="k">校准 / 调权</span>
          <b>n={cal?.n ?? '—'}/{cal?.min_required ?? '—'}</b>
          <em>{cal?.sufficient ? '样本足够' : '不足'} · {cal?.affects_gating ? '影响 gating' : '仅展示'} ·
            调权 samples {w?.samples ?? '—'}/{w?.min_required ?? '—'}（{w?.can_apply ? '可应用' : '不能应用'}）</em>
        </div>
        <div>
          <span className="k">人工决策</span>
          <b>{h?.n ?? '—'} 条</b>
          <em>accept {h?.accept ?? '—'} / ignore {h?.ignore ?? '—'} · {h?.feeds_learning ? '已进学习' : '只审计'}</em>
        </div>
      </div>
      <div className="cf-self-note">
        旧可变形 eod（只作迁移审计，不计成绩）：已决 {leg.n_decided} · 命中 {pct(leg.hit_rate)} · ECE {leg.ece ?? '—'} · 已排除 invalid {m.diagnostics.invalid_ids} 个 ID。
        {m.note}
      </div>
    </>
  )
}
