/**
 * 时段报告（D15-26）：把「这个时段该做什么、不该做什么」结合当时情况说清楚。
 *
 * 解决用户第 2 条：「各个阶段的差异内容几乎等于没有，特别是开盘、盘中、午后，
 * 做什么不做什么应当直接给结合当时情况的报告，比如直接给需要关注的标的的分时
 * 缩略图、关键点位」。
 *
 * 数据全部来自已有接口：
 *   - `action.windows`  → 该时段的 goal / look / do / avoid（做什么、不做什么、关键读数）
 *   - `action.plans`    → 建仓计划：买点区间 / 止损 / 目标 / 盈亏比 / 仓位 / 可买性
 *   - `action.holdings` → 持仓：成本 / 现价 / 止损 / MA20 / 当前动作
 *   - `api.stock(code)` → 分时序列（缩略图）+ 现价（走 useStockCache 去重缓存）
 *   - `api.indexTick()` → 6 个大盘指数的当日分时（快照里的 spark 是 20 日**日线**，不是分时）
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { ActionPayload, Bootstrap, IndexQuote, IndexTickResponse, SlotConclusionDay, TradePlan, WatchArchiveSlot, WatchArchiveSnapshotItem } from '../types'
import { pct, toneOf, yi } from '../format'
import { useStore } from '../store/useStore'
import { useStock } from './useStockCache'
import { Sparkline } from './Sparkline'
import { PhaseExtras } from './PhaseExtras'
import { SetupCandidates } from './SetupCandidates'
import { RECIPES, type PhaseKey } from './usePhaseRecipe'
import { useFocus } from './useFocus'
import { WatchCard, kindsLabel, isPullbackWaiting } from '../components/WatchCard'
import { SlotConclusionCard } from './SlotConclusion'
import {
  getOversoldRebound,
  oversoldReboundLine,
  oversoldReboundTitle,
} from './oversoldRebound'

/** 回看节点 id → 时段标签（与 watch_archive 的时段一致） */
const REVIEW_LABEL: Record<string, string> = {
  premarket: '盘前归因', auction: '竞价验证', open30: '开盘 30 分钟',
  intraday: '盘中监控', t_window: '尾盘', close: '收盘复盘',
}

/** 回看时各时段的一句话目的（不拿 close 的 goal 去套盘前） */
const REVIEW_GOAL: Record<string, string> = {
  premarket: '盘前定调：看隔夜消息与竞价前的预案',
  auction: '竞价验证：决定今天开不开仓、开多大',
  open30: '开盘 30 分钟：验证抱团是否延续，决定加仓还是撤退',
  intraday: '盘中监控：盯风格切换与持仓止损',
  t_window: '尾盘收尾：决定留不留过夜',
  close: '收盘复盘：复盘今天，改进明天',
}

/** phase → action.windows 的 id（offhours 归到 close） */
const PHASE_WIN: Record<string, string> = {
  auction: 'auction', open30: 'open30', intraday: 'intraday', tail: 'tail',
  close: 'close', offhours: 'close',
}

/** 指数分时（60s 刷新；取不到时静默回退到「分时待开盘」） */
function useIndexTick() {
  const [tick, setTick] = useState<IndexTickResponse | null>(null)
  useEffect(() => {
    let alive = true
    const load = () => {
      api.indexTick().then((r) => { if (alive) setTick(r) }).catch(() => { /* 缩略图缺失不拦页面 */ })
    }
    void load()
    const t = window.setInterval(load, 60_000)
    return () => { alive = false; window.clearInterval(t) }
  }, [])
  return tick
}

function IndexMini({ ix, tick }: { ix: IndexQuote; tick: IndexTickResponse | null }) {
  const pts = tick?.items?.[ix.code]?.points ?? []
  const values = pts.map((p) => p.p)
  const avg = pts.map((p) => p.avg)
  return (
    <div className="imini" title={`${ix.name} 现 ${ix.close ?? '—'} · 高 ${ix.high ?? '—'} 低 ${ix.low ?? '—'}`}>
      <div className="imini-top">
        <span className="n">{ix.name}</span>
        <b className={ix.chg == null ? 'flat' : toneOf(ix.chg)}>{ix.chg == null ? '待开盘' : pct(ix.chg)}</b>
      </div>
      <Sparkline values={values} baseline={ix.pre_close} avg={avg} width={112} height={30} />
      <div className="imini-bot">
        <span className="mono">{ix.close ? ix.close.toFixed(2) : '—'}</span>
        <span className="faint">高 {ix.high?.toFixed(2) ?? '—'} · 低 {ix.low?.toFixed(2) ?? '—'}</span>
      </div>
    </div>
  )
}

/** 需要关注的标的卡：分时缩略图 + 关键点位 */
function TargetCard({ code, kind, plan, hold, canOpenNow = false }: {
  code: string
  kind: 'plan' | 'hold'
  plan?: TradePlan
  canOpenNow?: boolean
  hold?: {
    name: string; action: string; reason: string; cost: number; close: number
    stop: number; ma20: number; pnl_pct: number; t1?: string; t2?: string
  }
}) {
  const detail = useStock(code)
  const q = detail?.quote
  const pts = detail?.intraday ?? []
  const values = pts.map((p) => p.p)
  const avg = pts.map((p) => p.avg)
  const name = plan?.name ?? hold?.name ?? detail?.name ?? code
  const chg = plan?.chg ?? (q ? q.chg : undefined)
  const tradable = canOpenNow && plan?.actionability?.tradable !== false
  const planIntent = tradable
    ? (plan?.stance ?? '计划')
    : (plan?.actionability?.level === 'SEALED' ? (plan.actionability.label || '已封死涨停') : '只看 · 不买')
  const openDetail = () => useFocus.getState().openStock(code, name)

  return (
    <div
      className={`tcard ${kind}`}
      role="button"
      tabIndex={0}
      onClick={openDetail}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openDetail() }
      }}
      title={`${name} ${code} · 点击进入个股详情`}
    >
      <div className="tc-head">
        <span className="tc-name">{name}</span>
        <span className="tc-code">{code}</span>
        {chg != null && <b className={toneOf(chg)}>{pct(chg)}</b>}
        <span className="grow" />
        {kind === 'hold' ? (
          <span className={`tc-badge ${hold?.action?.includes('止损') ? 'down' : hold?.action?.includes('减') ? 'amber' : 'cyan'}`}>
            持仓 · {hold?.action}
          </span>
        ) : (
          <span className={`tc-badge ${tradable ? 'up' : 'amber'}`}>
            {tradable ? (plan?.actionability?.label ?? plan?.stance ?? '计划') : '只看 · 不买'}
          </span>
        )}
      </div>

      <div className="tc-body">
        <Sparkline values={values} baseline={(q?.pre_close ?? plan?.close) ?? null} avg={avg} width={132} height={44} />
        <div className="tc-levels">
          {kind === 'plan' && plan && (
            <>
              {plan.entry?.zone && (
                <span className="lv"><i className="k">{tradable ? '买点' : '回踩观察区'}</i><b>{plan.entry.zone[0]}–{plan.entry.zone[1]}</b></span>
              )}
              {plan.stop?.price != null && (
                <span className="lv"><i className="k">{tradable ? '止损' : '失效位'}</i><b className="down">{plan.stop.price}</b></span>
              )}
              {plan.target?.t1 != null && (
                <span className="lv"><i className="k">{tradable ? '目标' : '目标参考'}</i><b>{plan.target.t1} / {plan.target.t2 ?? '—'}</b></span>
              )}
              {plan.rr != null && (
                <span className="lv"><i className="k">{tradable ? '盈亏比' : '参考盈亏比'}</i><b>{plan.rr.toFixed(1)}</b></span>
              )}
            </>
          )}
          {kind === 'hold' && hold && (
            <>
              <span className="lv"><i className="k">成本</i><b>{hold.cost.toFixed(2)}</b></span>
              <span className="lv"><i className="k">止损</i><b className="down">{hold.stop.toFixed(2)}</b></span>
              <span className="lv"><i className="k">MA20</i><b>{hold.ma20.toFixed(2)}</b></span>
              <span className="lv"><i className="k">浮盈</i><b className={toneOf(hold.pnl_pct)}>{pct(hold.pnl_pct)}</b></span>
            </>
          )}
        </div>
      </div>

      <div className="tc-note">
        {kind === 'plan' && plan && (
          <>
            <span>{planIntent}{plan.stance_reason ? ` · ${plan.stance_reason}` : ''}</span>
            {plan.actionability && !plan.actionability.tradable && (
              <span className="warn"> · {plan.actionability.next_day_note ?? ''}</span>
            )}
          </>
        )}
        {kind === 'hold' && hold && <span>{hold.reason}</span>}
      </div>
    </div>
  )
}

export function PhaseReport({ data, phase }: { data: Bootstrap; phase: PhaseKey }) {
  const action: ActionPayload | null = useStore((s) => s.action)
  const tick = useIndexTick()
  const reviewKey = useFocus((s) => s.reviewKey)
  const reviewDay = useFocus((s) => s.reviewDay)
  /** 回看模式：该时段冻结的关注档案（而不是此刻的实时名单）。 */
  const [archSlot, setArchSlot] = useState<WatchArchiveSlot | null | undefined>(undefined)
  useEffect(() => {
    if (!reviewKey) { setArchSlot(undefined); return }
    let alive = true
    setArchSlot(undefined)
    api.watchArchive(reviewDay || data.meta.trade_date)
      .then((d) => { if (alive) setArchSlot(d.slots?.[reviewKey] ?? null) })
      .catch(() => { if (alive) setArchSlot(null) })
    return () => { alive = false }
  }, [reviewKey, reviewDay, data.meta.trade_date])
  /** 回看模式：该时段冻结的结论档案（不是此刻的 slot_conclusion）。 */
  const [archConcl, setArchConcl] = useState<SlotConclusionDay | null | undefined>(undefined)
  useEffect(() => {
    if (!reviewKey) { setArchConcl(undefined); return }
    let alive = true
    setArchConcl(undefined)
    api.slotConclusion(reviewDay || data.meta.trade_date)
      .then((d) => { if (alive) setArchConcl(d) })
      .catch(() => { if (alive) setArchConcl(null) })
    return () => { alive = false }
  }, [reviewKey, reviewDay, data.meta.trade_date])
  const b = data.market.breadth
  const liq = data.market.liquidity
  const orbRef = getOversoldRebound(data.market.market_read)
  const win = (action?.windows ?? []).find((w) => w.id === PHASE_WIN[phase]) ?? action?.windows?.[0]
  const plans = action?.plans ?? []
  const holdings = action?.holdings ?? []
  const pb = action?.playbook
  // 剧本不允许开仓（HOLD_ONLY / 预算 0）时，计划只能标「观察位」——
  // 不能继续拿 actionability 的「可买」当买入信号（D15-30）。
  // 行动台还没回来时不能默认“可以开仓”：旧默认 true 会在加载窗里把
  // 观察位/建仓建议混在一起。未知一律按“不可开仓/等待数据”渲染。
  const canOpenNow = pb ? (pb.can_open_new !== false && (pb.max_total ?? 0) > 0) : false
  const label = (reviewKey ? REVIEW_LABEL[reviewKey] : undefined) ?? RECIPES[phase]?.label ?? phase
  const indexes = data.market.indexes ?? []
  // 没有计划/持仓时：从观察池 L2 + 市场情绪龙头 + 成交额活跃股里取几只当「现在盯这些」
  const fallback = [
    ...(data.watchlist.L2 ?? []),
    ...(data.market.market_emotion_leaders ?? []),
    ...(data.market.active_amount_leaders ?? data.market.leaders ?? []),
  ]
    .filter((x, i, a) => x.code && a.findIndex((y) => y.code === x.code) === i)
    .slice(0, 4)
  // 回看档案：聚焦排最前；「回踩确认」是等回踩的模板候选（常几十只）→ 折叠成一组，
  // 其余标签照常以卡片展示。全部卡片可点 → 个股详情（openStock 会自动清掉回看态）。
  const revItems = archSlot?.items ?? []
  const revFocus = revItems.filter((it) => it.focus)
  const revRest = revItems.filter((it) => !it.focus)
  const revPullback = revRest.filter((it) => isPullbackWaiting(it))
  const revOther = revRest.filter((it) => !isPullbackWaiting(it))
  const archiveCard = (it: WatchArchiveSnapshotItem) => {
    const rawChg = it.facts?.chg
    return (
      <WatchCard
        key={it.code}
        code={it.code}
        name={it.name}
        label={it.label}
        kinds={kindsLabel(it.kinds)}
        chg={typeof rawChg === 'number' ? rawChg : null}
        why={it.focus && it.focus_why?.length ? it.focus_why : it.why}
        focus={it.focus}
        focusSignals={it.focus_signals}
        score={it.focus_score}
        onClick={() => useFocus.getState().openStock(it.code, it.name)}
      />
    )
  }

  // 时段结论：实时读 action.slot_conclusion；回看读该时段冻结的存档（当时的那份）。
  // 「三档预案」节点没有对应的时段档案，不套用这套结论。
  const isSlotReview = !!reviewKey && reviewKey in REVIEW_LABEL
  const liveConcl = reviewKey ? null : (action?.slot_conclusion ?? null)
  const archSlotConcl = isSlotReview ? archConcl?.slots?.[reviewKey] : undefined
  const shownConcl = isSlotReview ? (archSlotConcl?.conclusion ?? null) : liveConcl
  // 回看时的目的 / 时间取该时段自己的（盘前映射 offhours 时不能套 close 的 goal/time）
  const goalText = reviewKey
    ? (REVIEW_GOAL[reviewKey] ?? win?.goal ?? data.phase.note)
    : (win?.goal ?? data.phase.note)
  const timeText = reviewKey
    ? (archSlot?.time ?? archConcl?.slots?.[reviewKey]?.time ?? win?.time)
    : win?.time

  return (
    <div className="phrep">
      <div className="phrep-head">
        <span className="phrep-tag">{label} · 阶段报告</span>
        <b className="phrep-goal">{goalText}</b>
        <span className="faint">{timeText}</span>
        <span className="grow" />
        {!reviewKey && (
          <>
            <span className="phrep-kv">涨 <b className="up">{b.up}</b> / 跌 <b className="down">{b.down}</b></span>
            <span className="phrep-kv">涨停 <b className="up">{b.limit_up}</b> · 跌停 <b className="down">{b.limit_down}</b></span>
            <span className="phrep-kv">成交 <b>{yi(liq?.amount_yi)}</b> · {liq?.ratio?.toFixed(2)}x</span>
          </>
        )}
        {reviewKey && shownConcl?.numbers && (
          <>
            <span className="phrep-kv">当时 涨 <b className="up">{shownConcl.numbers.up ?? '—'}</b> / 跌 <b className="down">{shownConcl.numbers.down ?? '—'}</b></span>
            <span className="phrep-kv">涨停 <b className="up">{shownConcl.numbers.limit_up ?? '—'}</b> · 跌停 <b className="down">{shownConcl.numbers.limit_down ?? '—'}</b></span>
            <span className="phrep-kv">
              成交 <b>{shownConcl.numbers.liquidity_amount_yi != null ? yi(Number(shownConcl.numbers.liquidity_amount_yi)) : '—'}</b>
              {' · '}{shownConcl.numbers.liquidity_ratio != null ? Number(shownConcl.numbers.liquidity_ratio).toFixed(2) : '—'}x
            </span>
          </>
        )}
      </div>

      {/* 时段结论：结合当下 playbook / 门控 / 结构·情绪·量能 的「现在做什么/不做什么」。
          回看时只显示该时段冻结的结论，不回退到此刻的实时结论。 */}
      {shownConcl && (
        <SlotConclusionCard
          conclusion={shownConcl}
          archive={archSlotConcl ?? null}
          review={!!reviewKey}
        />
      )}
      {reviewKey === 'plan' && (
        <div className="sc-empty faint">
          16:30 · 三档预案：当前后端尚未产出结构化的「超预期 / 符合预期 / 低于预期」三档。
          下面显示同一份 playbook 的明日观察位与验证清单，不拿它们冒充三档。
        </div>
      )}
      {isSlotReview && archConcl === undefined && (
        <div className="sc-empty faint">读取该时段结论档案…</div>
      )}
      {isSlotReview && archConcl === null && (
        <div className="sc-empty faint">该日没有时段结论档案（或读取失败）——不会用此刻的结论代替当时。</div>
      )}
      {isSlotReview && archConcl && !archConcl.exists && (
        <div className="sc-empty faint">该日没有时段结论档案（当天没有被观测 / 早于「时段结论」上线）。</div>
      )}
      {isSlotReview && archConcl && archConcl.exists && !shownConcl && (
        <div className="sc-empty faint">
          该时段没有存档结论：当时这个时段没有被观测（或早于「时段结论」上线）。不会用「此刻」的结论冒充当时。
        </div>
      )}

      {/* 先给此刻该盯的：持仓处置 / 计划标的（分时缩略图 + 关键位） */}
      {!reviewKey && (holdings.length > 0 || plans.length > 0 || fallback.length > 0) && (
        <div className="phrep-targets">
          <h5>现在盯这些标的 <span className="faint">分时缩略图 + 关键点位</span></h5>
          <div className="phrep-grid">
            {holdings.map((h) => (
              <TargetCard key={`h-${h.code}`} code={h.code} kind="hold"
                hold={{ name: h.name, action: h.action, reason: h.reason, cost: h.cost, close: h.close,
                  stop: h.stop, ma20: h.ma20, pnl_pct: h.pnl_pct }} />
            ))}
            {plans.slice(0, 4).map((p) => (
              <TargetCard key={`p-${p.code}`} code={p.code} kind="plan" plan={p} canOpenNow={canOpenNow} />
            ))}
            {holdings.length === 0 && plans.length === 0 && fallback.map((w) => (
              <TargetCard key={`f-${w.code}`} code={w.code} kind="plan"
                plan={{ name: w.name, chg: (w as { chg?: number }).chg ?? 0, close: 0,
                  stance: '观察', stance_reason: (w as { sector?: string }).sector ?? '观察池' } as unknown as TradePlan} />
            ))}
          </div>
        </div>
      )}

      {!reviewKey && (
        <div className="phrep-cols">
          <details className="phrep-do sc-rules">
            <summary>
              时段规则底稿 <span className="faint">· 通用阈值清单，仅对照（按上面的结论执行）</span>
            </summary>
            <h5><i className="pdot do" />规则清单 · 该做什么</h5>
            <ul>{(win?.do ?? []).map((d) => <li key={d}>{d}</li>)}</ul>
            <h5><i className="pdot no" />规则清单 · 不做什么</h5>
            <ul className="avoid">{(win?.avoid ?? []).map((d) => <li key={d}>{d}</li>)}</ul>
          </details>
          <div className="phrep-look">
            <h5>关键读数 · 对照目标</h5>
            {(win?.look ?? []).map((l) => (
              <div className="lookrow" key={l.k}>
                <span className="lk">{l.k}</span>
                <b className="lv">{l.v}</b>
                <span className="lt">{l.target}</span>
              </div>
            ))}
            {(!win || (win.look ?? []).length === 0) && <div className="cmp-empty">该时段暂无关键读数</div>}
            <div className="lookrow faint">
              <span className="lk">宽度</span>
              <b className="lv">上涨 {Math.round((b.up_ratio ?? 0) * 100)}% · 中位 {pct(b.median)}</b>
              <span className="lt">炸板率 {b.fail_rate != null ? `${Math.round(b.fail_rate * 100)}%` : '—'}</span>
            </div>
            {orbRef && (
              <div className="lookrow faint" title={oversoldReboundTitle(orbRef)}>
                <span className="lk">超跌反弹参考</span>
                <b className="lv">{oversoldReboundLine(orbRef)}</b>
                <span className="lt">仅参考，不进评分/仓位</span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 聚焦观察：剔除封死涨停，只看加速上涨 / 题材线引领的标的（只读派生） */}
      {!reviewKey && data.focus && (
        <div className="phrep-targets wa-focus" aria-label="聚焦关注">
          <h5>
            聚焦关注
            <span className="faint">封死涨停不进聚焦 · 只看加速上涨 / 题材线引领</span>
          </h5>
          <div className="wa-focus-note faint">
            观察名单 {data.focus.summary?.n_scanned ?? 0} 只 · 封死涨停剔除{' '}
            {data.focus.summary?.n_sealed_excluded ?? 0} 只 · 聚焦 {data.focus.summary?.n ?? 0} 只
            （加速 {data.focus.summary?.n_accel ?? 0} · 引领 {data.focus.summary?.n_lead ?? 0}）
          </div>
          {(data.focus.items?.length ?? 0) === 0 ? (
            <div className="cmp-empty">此刻没有满足「加速上涨 / 题材线引领」的观察标的。</div>
          ) : (
            <div className="wcards">
              {data.focus.items.map((f) => (
                <WatchCard
                  key={f.code}
                  code={f.code}
                  name={f.name}
                  chg={f.chg}
                  why={f.why}
                  focus
                  focusSignals={f.signals}
                  score={f.score}
                  onClick={() => useFocus.getState().openStock(f.code, f.name)}
                />
              ))}
            </div>
          )}
          <div className="faint wa-focus-note">{data.focus.note}</div>
        </div>
      )}

      {reviewKey && reviewKey !== 'plan' && (
        <div className="phrep-targets wa-rev-arch" aria-label="该时段冻结的关注名单">
          <h5>
            该时段的关注名单
            <span className="faint">
              {archSlot === undefined
                ? '读取关注档案…'
                : archSlot === null
                  ? '该时段没有关注档案'
                  : archSlot.state === 'frozen'
                    ? `已冻结 ${archSlot.frozen_at ? String(archSlot.frozen_at).slice(11, 16) : ''} · ${archSlot.items?.length ?? 0} 只 · 当时冻结的那一份`
                    : `进行中 · 尚未冻结 · ${archSlot.items?.length ?? 0} 只 · 时段结束后自动固定`}
            </span>
          </h5>
          {archSlot && (
            <div className="wa-rev-note faint">
              {archSlot.state === 'frozen'
                ? <>回看用<b>冻结快照</b>，不随新观察变化。实时名单请点「返回实时」。</>
                : <>当前时段还在进行：这份名单<b>尚未冻结</b>，会随观察更新；时段结束后固定。</>}
            </div>
          )}
          {archSlot && (archSlot.items?.length ?? 0) === 0 && (
            <div className="cmp-empty">这个时段当时没有关注标的。</div>
          )}
          {archSlot && (archSlot.items?.length ?? 0) > 0 && (
            <div className="wa-rev-groups">
              {revFocus.length > 0 && (
                <>
                  <div className="wa-rev-sub faint">聚焦 · 加速 / 题材线引领 {revFocus.length} 只</div>
                  <div className="wcards">{revFocus.map(archiveCard)}</div>
                </>
              )}
              {revOther.length > 0 && (
                <>
                  <div className="wa-rev-sub faint">其他关注 {revOther.length} 只</div>
                  <div className="wcards">{revOther.map(archiveCard)}</div>
                </>
              )}
              {revPullback.length > 0 && (
                <details className="wa-fold" key={`pb-${reviewKey}`}>
                  <summary>
                    回踩确认（等待回踩确认）· {revPullback.length} 只
                    <span className="faint"> · 点击展开/收起</span>
                  </summary>
                  <div className="wcards">{revPullback.map(archiveCard)}</div>
                </details>
              )}
            </div>
          )}
          {archSlot === null && (
            <div className="cmp-empty">该时段没有被观测过，所以没有保留下来的关注名单（没观测 ≠ 没有关注标的）。</div>
          )}
        </div>
      )}

      {reviewKey === 'plan' && (
        <div className="phrep-targets">
          {(action?.playbook?.next_day_plan?.length ?? 0) > 0 && (
            <section className="xcard">
              <header><b>明日预案原文</b><span className="faint">来自 playbook.next_day_plan</span></header>
              <div className="xbody">
                {action?.playbook?.next_day_plan?.map((line) => (
                  <div className="planline-note" key={line}>{line.replace(/\*\*/g, '')}</div>
                ))}
              </div>
            </section>
          )}
          <PhaseExtras data={data} phase="offhours" />
        </div>
      )}

      {/* D15-30：入场模板命中 / 同主线候选（所有时段可见；仅候选，待盘中确认） */}
      {!reviewKey && <SetupCandidates action={action} limit={6} />}

      <div className="phrep-index">
        <h5>大盘分时 <span className="faint">点击板块/个股区看个股分时；指数缩略图 60s 刷新</span></h5>
        <div className="phrep-idx">
          {indexes.map((ix) => <IndexMini key={ix.code} ix={ix} tick={tick} />)}
        </div>
      </div>

      {!reviewKey && phase === 'auction' && <PhaseExtras data={data} phase={phase} />}
    </div>
  )
}
