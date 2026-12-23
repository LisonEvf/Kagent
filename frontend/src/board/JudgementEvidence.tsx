/**
 * 判断的「证据摘要」——只用在 EvidencLayer 的 hover / pin popover 里。
 *
 * 它回答的是"凭什么"，而不是"结论是什么"：
 *   结论/标题在行内；这里放判断原文（保留推测语气）、why、metrics、证伪/确认、
 *   关键证据的字段/来源/quality，以及证据分非概率的边界。
 * 完整证据链仍在 EvidenceDrawer（点击行进入）。
 */

import type { Judgement } from '../types'
import { evidenceScore, reliabilityOf, soWhatOf, tendencyOf } from './judgeWords'

type Calibration = {
  raw?: number
  calibrated?: number | null
  delta?: number | null
  n?: number
  sufficient?: boolean
  note?: string
}

function shortTime(v?: string | null): string {
  if (!v) return ''
  const s = String(v).replace('T', ' ')
  return s.length >= 16 ? s.slice(5, 16) : s
}

export function JudgementEvidence({ j }: { j: Judgement }) {
  const r = reliabilityOf(j.status)
  const t = tendencyOf(j.stance)
  const soWhat = soWhatOf(j)
  const falsified = j.status === 'FALSIFIED'
  const score = evidenceScore(j)
  const evidence = j.evidence ?? []
  const ok = evidence.filter((e) => e.quality === 'ok').length
  const cal = (j as Judgement & { confidence_calibration?: Calibration | null }).confidence_calibration
  const shownEvidence = evidence.slice(0, 4)

  return (
    <div className="evp">
      <div className="evp-top">
        <span className={`cf-status ${r.tone}`}><i aria-hidden="true">{r.icon}</i>{r.label}</span>
        {!falsified && <span className={`evp-tend tend-${t.tone}`}>{t.label}</span>}
        <span className="evp-score">证据分 <b>{score.toFixed(2)}</b><em>非概率</em></span>
        <span className="grow" />
        <span className="evp-src">{j.agent_role || j.agent} · {j.agent}</span>
      </div>

      <div className="evp-title">{j.title}</div>
      <p className={`evp-so${falsified ? ' muted' : ` tend-${t.tone}`}`}>
        <em>{falsified ? '不采用' : '所以'}</em>
        {falsified ? '已证伪，不作为依据。' : soWhat}
      </p>
      <p className="evp-claim">{j.claim}</p>

      {j.why?.text && (
        <div className="evp-sec">
          <span className="evp-k">为什么</span>
          <p>{j.why.text}</p>
        </div>
      )}

      {(j.metrics ?? []).length > 0 && (
        <div className="evp-metrics" aria-label="关键指标">
          {j.metrics.slice(0, 6).map((m) => (
            <span className="evp-m" key={m.label}>
              <i>{m.label}</i>
              <b className={m.tone}>{m.value}</b>
            </span>
          ))}
        </div>
      )}

      {(j.falsify ?? []).length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">证伪</span>
          <span className="evp-chips">
            {j.falsify.slice(0, 3).map((f) => <em key={f}>{f}</em>)}
          </span>
        </div>
      )}

      {(j.confirm ?? []).length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">确认</span>
          <span className="evp-chips">
            {j.confirm.slice(0, 3).map((c) => <em key={c}>{c}</em>)}
          </span>
        </div>
      )}

      {shownEvidence.length > 0 && (
        <div className="evp-sec">
          <span className="evp-k">关键证据</span>
          <div className="evp-evlist">
            {shownEvidence.map((e) => (
              <div className="evp-ev" key={e.field}>
                <span className="evp-ev-label">{e.label}</span>
                <b className="evp-ev-val">{e.value}</b>
                <span className="evp-ev-meta">
                  {e.source} · {shortTime(e.when)}{e.derived ? ' · 派生' : ''} · quality:{e.quality}
                </span>
              </div>
            ))}
            <div className="evp-note">
              共 {evidence.length} 条证据 · quality ok {ok}/{evidence.length} · 来源与采集时间以证据链为准
            </div>
          </div>
        </div>
      )}

      <div className="evp-boundary">
        证据分 {score.toFixed(2)} 是规则化的证据打分，不是概率/胜率；
        {cal
          ? `当前校准 n=${cal.n ?? '—'}${cal.sufficient ? '（已足够）' : '，样本不足、未校准'}。`
          : '当前未校准。'}
        已采信只表示当日验证点全中，不等于次日已验证。
      </div>

      <div className="evp-foot">
        <span>下一验证 {shortTime(j.next_check) || j.next_check || '—'}</span>
        <span className="grow" />
        <span>点击该行查看完整证据链 →</span>
      </div>
    </div>
  )
}
