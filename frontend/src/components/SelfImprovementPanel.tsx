/**
 * 系统自评（只读）：把“有没有变好”的证据放进项目内部，而不是只在审计目录。
 *
 * 口径：只认 15:05 后的最终 eod、唯一 (as_of, card_id)、排除 invalid；
 * n<30 只显示“证据不足”，不显示“提升”。
 */

import { useEffect, useState } from 'react'
import { api, type OutcomeMetrics } from '../api'

function pct(v: number | null | undefined): string {
  return v == null ? '—' : `${Math.round(v * 100)}%`
}

export function SelfImprovementPanel() {
  const [m, setM] = useState<OutcomeMetrics | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let alive = true
    api.outcomeMetrics()
      .then((r) => { if (alive) setM(r) })
      .catch((e) => { if (alive) setErr(String(e instanceof Error ? e.message : e)) })
    return () => { alive = false }
  }, [])

  if (err) {
    return (
      <div className="rv-block">
        <div className="rv-bh"><b>系统自评 · 自我提升</b><span className="faint">只读</span></div>
        <div className="iv-dim">自评暂不可用（需重启后端以加载 /api/v2/context/outcome）：{err}</div>
      </div>
    )
  }
  if (!m) {
    return (
      <div className="rv-block">
        <div className="rv-bh"><b>系统自评 · 自我提升</b><span className="faint">只读</span></div>
        <div className="iv-dim">自评加载中…</div>
      </div>
    )
  }
  const c = m.canonical
  const leg = m.diagnostics.legacy_preclose_eod
  const cal = m.gates.calibration
  const w = m.gates.weights
  const h = m.gates.human_decisions
  const r = m.gates.review
  return (
    <div className="rv-block">
      <div className="rv-bh">
        <b>系统自评 · 自我提升</b>
        <span className="faint">只读 · 有效日终 = 15:05 后 eod · 排除 invalid · n&lt;{c.min_required} 不判断提升</span>
      </div>
      <div className="rv-insight">
        <b>结论：</b>{c.verdict}
      </div>
      <div className="iv-dim">
        有效日终已决 <b>{c.n_decided}</b> / 需 {c.min_required} 张
        {c.hit_rate != null && (
          <> · 命中率 {pct(c.hit_rate)}（{c.confirmed} 确认 / {c.falsified} 证伪
            {c.wilson_95 ? `，95%CI ${pct(c.wilson_95[0])}–${pct(c.wilson_95[1])}` : ''}）
            · Brier {c.brier ?? '—'} · ECE {c.ece ?? '—'}（n 不足，不做趋势结论）</>
        )}
      </div>
      <div className="iv-dim">
        旧盘前/盘中 eod（只作审计，不计成绩）：已决 {leg.n_decided} · 命中 {pct(leg.hit_rate)} · ECE {leg.ece ?? '—'}
        {' '}· 已排除 invalid {m.diagnostics.invalid_ids} 个 ID
      </div>
      <div className="iv-dim">
        校准 n={cal?.n ?? '—'}/{cal?.min_required ?? '—'}（{cal?.sufficient ? '样本足够' : '不足'} · {cal?.affects_gating ? '影响 gating' : '仅展示'}）
        {' '}· 调权 samples={w?.samples ?? '—'}/{w?.min_required ?? '—'}（{w?.can_apply ? '可应用' : '不能应用'} · 当前权重=基线：{w?.current_equals_baseline ? '是' : '否'}）
      </div>
      <div className="iv-dim">
        复盘可用日 {r?.usable_days ?? '—'}/{r?.all_days ?? '—'} · 原始严格命中 {pct(r?.raw_accuracy)}（仅审计）
        {' '}· 人工决策 {h?.n ?? '—'} 条（accept {h?.accept ?? '—'} / ignore {h?.ignore ?? '—'}；{h?.feeds_learning ? '已进学习' : '只审计'}）
      </div>
      <div className="iv-dim">{m.note}</div>
    </div>
  )
}
