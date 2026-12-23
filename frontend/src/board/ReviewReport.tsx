/**
 * 复盘报告（盘后）：结论优先，证据被动。
 *
 * 结构（docs/UI_DECISION_CLARITY_PLAN.md / UI_CONCLUSION_FIRST_PLAN.md）：
 *   日头（日期 + 结构 + 较上日 + 复盘审计）
 *   → 执行边界（slot_conclusion 的 do / avoid；不重复 verdict / headline）
 *   → 为什么这样判断（5 条判断按倾向分组；状态做行徽章；默认全部收起）
 *   → 验证与观察（下一验证 + 盘中重点盯 / 计划观察 / 持仓）
 *   → 证据与过程（默认折叠：盘中时间线 / 历史结算 / 自评校准 / 较上日变化）
 *
 * 主结论只在顶栏「决策条」；主区不再输出第二套 verdict / headline。
 * 不再出现：rv-tiles、rv-insight 平铺、rv-audit 平铺、WindowChecklist、PlansPanel、
 * VerifyPanel 与 pjudge 的重复计划行。
 */

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type ReviewResult, type ReviewSettlement } from '../api'
import type { Bootstrap, Judgement } from '../types'
import { yi } from '../format'
import { JudgementLedger } from './JudgementLedger'
import { NextSteps } from './NextSteps'
import { MinuteReview } from './MinuteReview'
import { EvidenceFold } from './EvidenceFold'
import { SlotConclusionCard } from './SlotConclusion'
import { SelfImprovementPanel } from '../components/SelfImprovementPanel'
import { useStore } from '../store/useStore'
import { useEvidenceLayer } from './EvidenceLayer'
import { reliabilityOf } from './judgeWords'
import {
  getOversoldRebound,
  oversoldReboundLine,
  oversoldReboundTitle,
} from './oversoldRebound'

const VERDICT_LABEL: Record<string, string> = {
  hit: '复盘成立', miss: '复盘错了', changed: '市场变了', partly: '部分偏差', unknown: '待结算',
}
const VERDICT_TONE: Record<string, string> = {
  hit: 'up', miss: 'down', changed: 'cyan', partly: 'amber', unknown: 'flat',
}

const WEEKDAY = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function weekdayOf(date: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  if (!m) return ''
  return WEEKDAY[new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))).getUTCDay()] ?? ''
}

function changeValue(c: { dim: string; prev?: unknown; now?: unknown }): string {
  const fmt = (v: unknown): string => {
    if (Array.isArray(v)) return v.slice(0, 2).join('、') || '—'
    if (typeof v === 'number' && c.dim === 'confidence') return v.toFixed(2)
    return String(v ?? '—')
  }
  return `${fmt(c.prev)}→${fmt(c.now)}`
}

/** 一个可 hover / 点击的 ⓘ 入口，打开 evidence layer 的摘要卡。 */
function InfoTrigger({
  id, label, content, className, children,
}: {
  id: string
  label: string
  content: ReactNode
  className?: string
  children: ReactNode
}) {
  const layer = useEvidenceLayer()
  const ref = useRef<HTMLButtonElement>(null)
  const active = layer.activeId === id
  const pinned = active && layer.activeMode === 'pinned'
  return (
    <button
      ref={ref}
      type="button"
      className={className}
      aria-expanded={pinned}
      aria-controls={active ? `ev-pop-${id}` : undefined}
      aria-label={label}
      onClick={() => { if (ref.current) layer.togglePin(id, ref.current, content, label, 'below', ref.current) }}
      onMouseEnter={() => { if (ref.current) layer.hoverEnter(id, ref.current, content, label, 'below') }}
      onMouseLeave={() => layer.hoverLeave(id)}
    >
      {children}
    </button>
  )
}

type StructureInfo = {
  type?: string
  reasons?: string[]
  decided_by?: string
  evidence_strength?: number
  missing_inputs?: string[]
  reference_only?: boolean
}

function StructureEvidence({ m }: { m: Bootstrap['market'] }) {
  const st = m.structure as unknown as StructureInfo
  return (
    <div className="evp evp-structure">
      <div className="evp-top">
        <span className="cf-status reference"><i aria-hidden="true">◇</i>结构参考</span>
        <span className="evp-score">证据分 <b>{typeof st.evidence_strength === 'number' ? st.evidence_strength.toFixed(2) : '—'}</b><em>非概率</em></span>
        <span className="grow" />
        <span className="evp-src">规则引擎</span>
      </div>
      <div className="evp-title">结构参考 · {st.type || '—'}</div>
      <div className="evp-sec">
        <span className="evp-k">命中理由</span>
        <p>{(st.reasons ?? []).join('；') || '—'}</p>
      </div>
      <div className="evp-sec">
        <span className="evp-k">口径</span>
        <p>{st.decided_by || '—'} · {st.reference_only ? 'reference_only（参考，不是动作）' : '规则判定'}{st.missing_inputs?.length ? ` · 缺失输入：${st.missing_inputs.join('、')}` : ''}</p>
      </div>
      <div className="evp-boundary">
        结构是规则引擎给出的参考标签，不是交易动作；下一交易日动作看顶栏决策条与下方执行边界。
        评分是证据打分，不是概率；完整输入与规则命中见证据链。
      </div>
      <div className="evp-foot">
        <span>市场 {m.date}</span>
        <span className="grow" />
        <span>Esc 或点击外部关闭</span>
      </div>
    </div>
  )
}

function AuditEvidence({
  data, review, loading, err, avgConf,
}: {
  data: Bootstrap
  review: ReviewResult | null
  loading: boolean
  err: string
  avgConf: number | null
}) {
  const m = data.market
  const b = m.breadth
  const stats = review?.settlement_stats
  const orbRef = getOversoldRebound(m.market_read)
  const acc = stats?.accuracy != null ? `${Math.round(stats.accuracy * 100)}%` : '—'
  return (
    <div className="evp evp-audit">
      <div className="evp-top">
        <span className="cf-status reference"><i aria-hidden="true">◇</i>复盘审计</span>
        <span className="evp-src">口径 / 历史 / 数据快照</span>
      </div>
      <div className="evp-title">复盘审计 · 口径与历史</div>

      {review?.audit?.summary && <p className="evp-claim">{review.audit.summary}</p>}
      {err && <div className="down">加载失败：{err}</div>}

      <div className="evp-audit-grid">
        <div><i>已结算</i><b>{stats ? `${stats.total} 天` : loading ? '…' : '—'}</b></div>
        <div><i>严格命中</i><b>{acc}</b></div>
        <div><i>成立 / 错 / 换挡</i><b>{stats ? `${stats.hit} / ${stats.miss} / ${stats.changed}` : '—'}</b></div>
        <div><i>部分偏差</i><b>{stats ? (stats.partly ?? stats.by_verdict?.partly ?? 0) : '—'}</b></div>
        <div><i>平均证据分</i><b>{avgConf != null ? avgConf.toFixed(2) : '—'}</b></div>
        <div><i>炸板率</i><b>{b.fail_rate != null ? `${Math.round(b.fail_rate * 100)}%` : '—'} <em>{b.fail_limit ?? '—'}/{b.touched_limit ?? '—'}</em></b></div>
        <div><i>两市成交</i><b>{yi(b.amount_yi ?? m.liquidity?.amount_yi)} <em>{m.liquidity?.ratio?.toFixed(2)}x</em></b></div>
        <div><i>上涨占比</i><b>{Math.round((b.up_ratio ?? 0) * 100)}% <em>{b.up}/{b.n}</em></b></div>
      </div>

      <div className="evp-boundary">
        严格命中率 = 成立 ÷（成立 + 部分偏差 + 错），换挡单列不计入。
        可用日、严格命中与「成立/错/换挡」取自复盘结算审计；历史样本不足时只作审计，不做卡片级可靠度背书。
        校准样本与旧盘前/盘中口径见下方「系统自评 · 校准」。
        「已采信」只表示当日验证点全中，不等于次日已验证。
      </div>

      {orbRef && (
        <div className="evp-insight" title={oversoldReboundTitle(orbRef)}>
          <b>超跌反弹参考（仅参考）</b>：{oversoldReboundLine(orbRef)}
        </div>
      )}

      <div className="evp-foot">
        <span>数据日 {data.meta.trade_date}</span>
        <span className="grow" />
        <span>Esc 或点击外部关闭</span>
      </div>
    </div>
  )
}

export function ReviewReport({
  data, onEvidence,
}: {
  data: Bootstrap
  onEvidence: (j: Judgement, tab?: import('../types').EvidenceTab) => void
}) {
  const [review, setReview] = useState<ReviewResult | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [showAllSettles, setShowAllSettles] = useState(false)
  const action = useStore((s) => s.action)

  useEffect(() => {
    let alive = true
    setLoading(true)
    api.review()
      .then((r) => { if (alive) { setReview(r); setErr('') } })
      .catch((e: unknown) => { if (alive) setErr(String(e)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [])

  const m = data.market
  const stats = review?.settlement_stats
  const settles = (review?.settlements ?? []).slice().reverse()
  const changes = review?.comparison?.changes ?? []
  const changed = changes.filter((c) => c.changed)
  const incomparable = changes.filter((c) => c.incomparable || !c.changed)
  const avgConf = typeof review?.today?.avg_confidence === 'number' ? review.today.avg_confidence as number : null
  const activeId = 'review-audit-' + data.meta.trade_date
  const structId = 'structure-' + data.meta.trade_date
  const visibleSettles = settles.slice(0, showAllSettles ? settles.length : 3)
  const weekday = weekdayOf(data.meta.trade_date)

  const auditContent = (
    <AuditEvidence data={data} review={review} loading={loading} err={err} avgConf={avgConf} />
  )
  const structContent = <StructureEvidence m={m} />

  const settleSummary = stats
    ? `已结算 ${stats.total} 天 · 成立 ${stats.hit} · 错 ${stats.miss} · 换挡 ${stats.changed} · 严格命中 ${stats.accuracy != null ? Math.round(stats.accuracy * 100) + '%' : '—'}`
    : loading ? '加载中…' : err ? '加载失败' : '无结算数据'

  const changeSummary = changed.length > 0
    ? `${changed.length} 项有效变化${incomparable.length ? ` · ${incomparable.length} 项不可比` : ''}`
    : `${changes.length} 项变化 · 均不可比`

  const settleBody = (
    <>
      {settles.length === 0 && <div className="cmp-empty">{loading ? '加载中…' : err ? `加载失败：${err}` : '暂无历史结算'}</div>}
      <div className="rv-settles">
        {visibleSettles.map((s: ReviewSettlement) => (
          <div className="rv-settle" key={`${s.as_of}-${s.next_day}`}>
            <div className="rv-settle-head">
              <span className="rv-sd">{s.as_of?.slice(5)} → {s.next_day?.slice(5)}</span>
              <span className={`rv-vd ${VERDICT_TONE[s.verdict] ?? 'flat'}`}>{VERDICT_LABEL[s.verdict] ?? s.verdict}</span>
              <span className="faint rv-sum">{s.summary}</span>
            </div>
            <div className="rv-dims">
              {(s.dims ?? []).map((d) => (
                <span className={`rv-dim ${d.verdict}`} key={d.dim} title={d.note}>
                  <i>{d.label ?? d.dim}</i>
                  <b>{String(d.expected ?? '—')} → {String(d.actual ?? '—')}</b>
                  <em>{VERDICT_LABEL[d.verdict] ?? d.verdict}</em>
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>
      {settles.length > 3 && (
        <button
          type="button"
          className="rv-more"
          aria-expanded={showAllSettles}
          onClick={() => setShowAllSettles((v) => !v)}
        >
          {showAllSettles ? '收起较早记录' : `展开全部 ${settles.length} 条`}
        </button>
      )}
      <div className="cf-foot-note">
        只读 · 严格命中率不含换挡；可用日 / 原始命中 / 校准口径见上方「复盘审计」与「系统自评 · 校准」。
      </div>
    </>
  )

  const changesBody = (
    <>
      <div className="rv-changes">
        {changes.map((c) => (
          <div className={`rv-change${c.changed ? ' on' : ''}${c.incomparable ? ' incomparable' : ''}`} key={c.dim}>
            <span className="k">{c.dim === 'confidence' ? '平均证据分' : (c.label ?? c.dim)}</span>
            <span className="v">
              {Array.isArray(c.prev) ? (c.prev as unknown[]).slice(0, 2).join('、') || '—' : String(c.prev ?? '—')}
              {' → '}
              {Array.isArray(c.now) ? (c.now as unknown[]).slice(0, 2).join('、') || '—' : String(c.now ?? '—')}
            </span>
            <em>{c.incomparable ? '不可比' : c.note}</em>
          </div>
        ))}
      </div>
      {(review?.comparison?.insights ?? []).slice(0, 3).map((x) => (
        <div className="rv-insight" key={x}>· {x}</div>
      ))}
    </>
  )

  return (
    <div className="rvrep cf-report">
      <div className="cf-head rv-head">
        <div className="rv-date-wrap">
          <b className="rv-date">{data.meta.trade_date}</b>
          {weekday && <span className="rv-weekday">{weekday}</span>}
        </div>
        <InfoTrigger
          id={structId}
          label="结构参考的依据"
          content={structContent}
          className="rv-struct cf-struct-btn"
        >
          结构参考 <b>{m.structure?.type || '—'}</b> <span aria-hidden="true">ⓘ</span>
        </InfoTrigger>
        {changed.length > 0 && (
            <span
              className="cf-head-change"
              title={changed.map((c) => `${c.dim === 'confidence' ? '平均证据分' : (c.label ?? c.dim)} ${changeValue(c)}`).join(' · ')}
            >
              较上日：{changed.map((c) => `${c.dim === 'confidence' ? '证据分' : (c.label === '市场结构' ? '结构' : (c.label ?? c.dim))} ${changeValue(c)}`).join(' · ')}
            </span>
        )}
        <span className="grow" />
        <InfoTrigger
          id={activeId}
          label="复盘审计：口径、历史与数据快照"
          content={auditContent}
          className="cf-audit-btn"
        >
          复盘审计 <span aria-hidden="true">ⓘ</span>
        </InfoTrigger>
      </div>

      {action?.slot_conclusion && <SlotConclusionCard conclusion={action.slot_conclusion} boundary />}

      <section className="cf-block cf-claims-block" aria-label="为什么这样判断">
        <div className="cf-block-h">
          <h3>为什么这样判断</h3>
          <span className="cf-block-sub">
            {data.judgements.length} 条判断 · {data.judgements.filter((j) => reliabilityOf(j.status).group === 'confirmed').length} 条已采信 / {data.judgements.filter((j) => reliabilityOf(j.status).group === 'pending').length} 条待验证 · 按倾向分组 · 悬停 / 聚焦看摘要，点击看证据链
          </span>
        </div>
        <JudgementLedger judgements={data.judgements} onOpen={(j) => onEvidence(j, 'input')} />
      </section>

      <NextSteps data={data} />

      <div className="cf-evidence" aria-label="证据与过程">
        <div className="cf-block-h cf-evidence-h">
          <h3>证据与过程</h3>
          <span className="cf-block-sub">默认收起 · 需要时展开；每一块的数字仍可回查</span>
        </div>

        <MinuteReview date={data.meta.trade_date} />

        <EvidenceFold title="历史复盘结算" summary={settleSummary} tone="flat">
          {settleBody}
        </EvidenceFold>

        <EvidenceFold
          title="系统自评 · 校准"
          summary="只读 · n<30 只写证据不足 · 旧 eod 不计成绩"
          tone="flat"
        >
          <SelfImprovementPanel embedded />
        </EvidenceFold>

        {changes.length > 0 && (
          <EvidenceFold title="较上一有效复盘的变化" summary={changeSummary} tone="flat">
            {changesBody}
          </EvidenceFold>
        )}

        <div className="cf-foot-note">
          本报告为只读派生：规则结构、判断卡、门控与计划各守边界；证据分不是概率，已采信不等于次日已验证。
        </div>
      </div>
    </div>
  )
}
