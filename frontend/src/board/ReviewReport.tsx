/**
 * 复盘报告（D15-26）：收盘 / 盘后阶段的**唯一主内容**。
 *
 * 用户第 1 条：「当前复盘阶段并没有准确的复盘报告，复盘阶段判断卡没有意义，
 * 完全可以合并进复盘报告」。
 *
 * 所以盘后不再摆「判断卡 deck」+ 对比图，而是：
 *   ① 今日市场快照（结构 / 涨停跌停 / 上涨占比 / 成交 / 平均证据分）
 *   ② 今日复盘结论 —— 原判断卡**并入**报告，作为「复盘条目」逐条列（可点看证据）
 *   ③ 历史复盘结算（`/api/v2/review` 的 settlement_stats + 最近结算明细）
 *   ④ 对比上一有效复盘的变化
 *   ⑤ 明日计划 / 验证要点（沿用 PhaseExtras）
 */

import { useEffect, useState } from 'react'
import { api, type ReviewResult, type ReviewSettlement } from '../api'
import type { Bootstrap, Judgement } from '../types'
import { pct, yi } from '../format'
import { actionWord } from './judgeWords'
import { PhaseExtras } from './PhaseExtras'
import { MinuteReview } from './MinuteReview'
import { useStore } from '../store/useStore'
import { SlotConclusionCard } from './SlotConclusion'
import { SelfImprovementPanel } from '../components/SelfImprovementPanel'
import type { PhaseKey } from './usePhaseRecipe'
import {
  getOversoldRebound,
  oversoldReboundLine,
  oversoldReboundTitle,
} from './oversoldRebound'

const STATUS_LABEL: Record<string, string> = {
  SUSPENDED: '挂起', PENDING: '待定', REVISED: '已修正', CONFIRMED: '已采信', FALSIFIED: '已证伪',
}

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

export function ReviewReport({
  data, phase, onEvidence,
}: {
  data: Bootstrap
  phase: PhaseKey
  onEvidence: (j: Judgement, tab?: import('../types').EvidenceTab) => void
}) {
  const [review, setReview] = useState<ReviewResult | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  // 默认只展开第一条（当前主结论），其余先收成一行，避免 5 张判断卡把首屏撑满。
  // undefined = 还没手动点过（跟随数据第一条）；null = 用户把第一条也收起了。
  const [openId, setOpenId] = useState<string | null | undefined>(undefined)
  const [showAllSettles, setShowAllSettles] = useState(false)
  // 复盘阶段（收盘 / 盘前）的时段结论：同样是「现在做什么 / 不做什么」的结论化提示。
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

  const b = data.market.breadth
  const m = data.market
  const orbRef = getOversoldRebound(m.market_read)
  const stats = review?.settlement_stats
  const settles = (review?.settlements ?? []).slice().reverse()
  const changes = review?.comparison?.changes ?? []
  const avgConf = typeof review?.today?.avg_confidence === 'number' ? review.today.avg_confidence : null
  const js = [...data.judgements].sort((x, y) => x.seq - y.seq)
  const activeId = openId === undefined ? (js[0]?.id ?? null) : openId
  const visibleSettles = settles.slice(0, showAllSettles ? 6 : 3)
  const weekday = weekdayOf(data.meta.trade_date)

  return (
    <div className="rvrep">
      {/* ① 头部 + 今日快照 */}
      <div className="rv-head">
        <div className="rv-date-wrap">
          <b className="rv-date">{data.meta.trade_date}</b>
          {weekday && <span className="rv-weekday">{weekday}</span>}
        </div>
        <span className="rv-struct">结构参考 <b>{m.structure?.type || '—'}</b></span>
        <span className="grow" />
        {review?.audit?.summary && <span className="faint rv-audit">{review.audit.summary}</span>}
        {m.structure?.reasons?.length ? (
          <div className="rv-reasons">
            {m.structure.reasons.slice(0, 3).map((r) => <span className="rv-reason" key={r}>{r}</span>)}
          </div>
        ) : null}
      </div>

      {/* ①.2 时段结论：收盘 / 盘前的「现在做什么 / 不做什么」（实时结论，时段结束冻结） */}
      {action?.slot_conclusion && <SlotConclusionCard conclusion={action.slot_conclusion} />}

      <div className="rv-tiles">
        <div className="rv-tile"><span className="k">涨停 / 跌停</span><b><span className="up">{b.limit_up}</span> / <span className="down">{b.limit_down}</span></b></div>
        <div className="rv-tile"><span className="k">上涨占比</span><b>{Math.round((b.up_ratio ?? 0) * 100)}% <span className="faint">({b.up}/{b.n})</span></b></div>
        <div className="rv-tile"><span className="k">中位涨跌</span><b className={b.median > 0 ? 'up' : b.median < 0 ? 'down' : ''}>{pct(b.median)}</b></div>
        <div className="rv-tile"><span className="k">两市成交</span><b>{yi(b.amount_yi ?? m.liquidity?.amount_yi)}<span className="faint rv-tile-sub">{m.liquidity?.ratio?.toFixed(2)}x</span></b></div>
        <div className="rv-tile"><span className="k">炸板率</span><b>{b.fail_rate != null ? `${Math.round(b.fail_rate * 100)}%` : '—'} <span className="faint">{b.fail_limit ?? '—'}/{b.touched_limit ?? '—'}</span></b></div>
        <div className="rv-tile"><span className="k">平均证据分</span><b>{avgConf != null ? avgConf.toFixed(2) : '—'}</b></div>
      </div>

      {orbRef && (
        <div className="rv-insight" title={oversoldReboundTitle(orbRef)}>
          <b>超跌反弹参考（仅参考）</b>：{oversoldReboundLine(orbRef)}
        </div>
      )}

      {/* ①.5 盘中时间线：分钟事件 → 题材强度 → 可溯源叙事（分钟复盘中间件） */}
      <MinuteReview date={data.meta.trade_date} />

      {/* ② 今日复盘结论：判断卡并入报告 */}
      <div className="rv-block">
        <div className="rv-bh">
          <b>今日复盘结论</b>
          <span className="faint">原判断卡已并入报告 · {js.length} 条 · 点条目展开/收起</span>
        </div>
        <div className="rv-claims">
          {js.map((j) => {
            const w = actionWord(j)
            const isOpen = activeId === j.id
            return (
              <div className={`rv-claim ${w.tone}${isOpen ? ' open' : ''}`} key={j.id}>
                <button
                  className="rv-claim-main"
                  onClick={() => setOpenId(isOpen ? null : j.id)}
                  title={isOpen ? '收起这条判断' : '展开这条判断'}
                  aria-expanded={isOpen}
                >
                  <span className={`rv-st ${w.tone}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
                  <span className={`rv-act ${w.tone}`}>{w.text}</span>
                  <span className="rv-conf">{j.confidence.toFixed(2)}</span>
                  <span className="rv-title">{j.title}</span>
                  <span className="rv-next">下一验证 {j.next_check?.slice(5, 16) ?? '—'}</span>
                  <span className="rv-chev" aria-hidden="true">{isOpen ? '▴' : '▾'}</span>
                </button>
                {isOpen && (
                  <div className="rv-claim-body">
                    <p className="rv-claim-text">{j.claim}</p>
                    {j.falsify.length > 0 && (
                      <div className="rv-fal"><span className="k">证伪</span>{j.falsify.slice(0, 3).map((f) => <span className="rv-fi" key={f}>{f}</span>)}</div>
                    )}
                    <div className="rv-claim-foot">
                      <button className="rv-evlink" onClick={() => onEvidence(j, 'input')}>查看证据链 →</button>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
          {js.length === 0 && <div className="cmp-empty">今日暂无复盘条目</div>}
        </div>
      </div>

      {/* ③ 历史复盘结算 */}
      <div className="rv-block">
        <div className="rv-bh">
          <b>历史复盘结算</b>
          <span className="faint">
            {stats
              ? `已结算 ${stats.total} 天 · 成立 ${stats.hit} · 错 ${stats.miss} · 换挡 ${stats.changed} · 部分偏差 ${(stats.by_verdict?.partly ?? 0)}`
              : loading ? '加载中…' : '无结算数据'}
          </span>
          {stats?.accuracy != null && (
            <span className="rv-acc" title="严格命中率 = 成立 ÷（成立 + 部分偏差 + 错）；市场换挡单列，不计入">
              严格命中率 {Math.round(stats.accuracy * 100)}%（成立 {stats.hit}/已判定 {stats.resolved ?? (stats.hit + stats.miss + (stats.by_verdict?.partly ?? 0))}；不含换挡）
            </span>
          )}
          {stats?.sample_basis === 'only_usable_days' && stats.total === 0 && (
            <span className="rv-acc">
              0 天通过数据复核（结构/卡数/置信度漂移任一 issue 即不合格）；下方原始结算仅作审计，不进命中率
            </span>
          )}
          <span className="grow" />
          {err && <span className="down">加载失败：{err}</span>}
        </div>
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
          {settles.length === 0 && <div className="cmp-empty">{loading ? '加载中…' : '暂无历史结算'}</div>}
        </div>
        {settles.length > 3 && (
          <button
            type="button"
            className="rv-more"
            aria-expanded={showAllSettles}
            onClick={() => setShowAllSettles((v) => !v)}
          >
            {showAllSettles ? '收起较早记录' : `展开全部 ${Math.min(settles.length, 6)} 条`}
          </button>
        )}
      </div>

      {/* ③b 系统自评：把“有没有变好”的证据放进项目内部（只读、不调参） */}
      <SelfImprovementPanel />

      {/* ④ 对比上一有效复盘 */}
      {changes.length > 0 && (
        <div className="rv-block">
          <div className="rv-bh">
            <b>较上一有效复盘的变化</b>
            <span className="faint">{review?.comparison?.verdict ?? ''}</span>
          </div>
          <div className="rv-changes">
            {changes.map((c) => (
              <div className={`rv-change${c.changed ? ' on' : ''}`} key={c.dim}>
                <span className="k">{c.label ?? c.dim}</span>
                <span className="v">
                  {Array.isArray(c.prev) ? (c.prev as unknown[]).slice(0, 2).join('、') || '—' : String(c.prev ?? '—')}
                  {' → '}
                  {Array.isArray(c.now) ? (c.now as unknown[]).slice(0, 2).join('、') || '—' : String(c.now ?? '—')}
                </span>
                <em>{c.note}</em>
              </div>
            ))}
          </div>
          {(review?.comparison?.insights ?? []).slice(0, 3).map((x) => (
            <div className="rv-insight" key={x}>· {x}</div>
          ))}
        </div>
      )}

      {/* ⑤ 明日计划 / 验证要点 */}
      <PhaseExtras data={data} phase={phase} />
    </div>
  )
}
