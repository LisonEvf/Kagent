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
import type { ActionPayload, Bootstrap, IndexQuote, IndexTickResponse, TradePlan } from '../types'
import { pct, toneOf, yi } from '../format'
import { useStore } from '../store/useStore'
import { useStock } from './useStockCache'
import { Sparkline } from './Sparkline'
import { PhaseExtras } from './PhaseExtras'
import { SetupCandidates } from './SetupCandidates'
import { RECIPES, type PhaseKey } from './usePhaseRecipe'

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
function TargetCard({ code, kind, plan, hold, canOpenNow = true }: {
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

  return (
    <div className={`tcard ${kind}`}>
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
          <span className={`tc-badge ${canOpenNow && plan?.actionability?.tradable ? 'up' : 'amber'}`}>
            {canOpenNow ? (plan?.actionability?.label ?? plan?.stance ?? '计划') : '观察位'}
          </span>
        )}
      </div>

      <div className="tc-body">
        <Sparkline values={values} baseline={(q?.pre_close ?? plan?.close) ?? null} avg={avg} width={132} height={44} />
        <div className="tc-levels">
          {kind === 'plan' && plan && (
            <>
              {plan.entry?.zone && (
                <span className="lv"><i className="k">买点</i><b>{plan.entry.zone[0]}–{plan.entry.zone[1]}</b></span>
              )}
              {plan.stop?.price != null && (
                <span className="lv"><i className="k">止损</i><b className="down">{plan.stop.price}</b></span>
              )}
              {plan.target?.t1 != null && (
                <span className="lv"><i className="k">目标</i><b>{plan.target.t1} / {plan.target.t2 ?? '—'}</b></span>
              )}
              {plan.rr != null && (
                <span className="lv"><i className="k">盈亏比</i><b>{plan.rr.toFixed(1)}</b></span>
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
            <span>{plan.stance}{plan.stance_reason ? ` · ${plan.stance_reason}` : ''}</span>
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
  const b = data.market.breadth
  const liq = data.market.liquidity
  const win = (action?.windows ?? []).find((w) => w.id === PHASE_WIN[phase]) ?? action?.windows?.[0]
  const plans = action?.plans ?? []
  const holdings = action?.holdings ?? []
  const pb = action?.playbook
  // 剧本不允许开仓（HOLD_ONLY / 预算 0）时，计划只能标「观察位」——
  // 不能继续拿 actionability 的「可买」当买入信号（D15-30）。
  const canOpenNow = pb ? (pb.can_open_new !== false && (pb.max_total ?? 0) > 0) : true
  const label = RECIPES[phase]?.label ?? phase
  const indexes = data.market.indexes ?? []
  // 没有计划/持仓时：从观察池 L2 + 龙头里取几只当「现在盯这些」
  const fallback = [...(data.watchlist.L2 ?? []), ...(data.market.leaders ?? [])]
    .filter((x, i, a) => x.code && a.findIndex((y) => y.code === x.code) === i)
    .slice(0, 4)

  return (
    <div className="phrep">
      <div className="phrep-head">
        <span className="phrep-tag">{label} · 阶段报告</span>
        <b className="phrep-goal">{win?.goal ?? data.phase.note}</b>
        <span className="faint">{win?.time}</span>
        <span className="grow" />
        <span className="phrep-kv">涨 <b className="up">{b.up}</b> / 跌 <b className="down">{b.down}</b></span>
        <span className="phrep-kv">涨停 <b className="up">{b.limit_up}</b> · 跌停 <b className="down">{b.limit_down}</b></span>
        <span className="phrep-kv">成交 <b>{yi(liq?.amount_yi)}</b> · {liq?.ratio?.toFixed(2)}x</span>
      </div>

      <div className="phrep-cols">
        <div className="phrep-do">
          <h5><i className="pdot do" />现在做什么</h5>
          <ul>{(win?.do ?? []).map((d) => <li key={d}>{d}</li>)}</ul>
          <h5><i className="pdot no" />现在不做什么</h5>
          <ul className="avoid">{(win?.avoid ?? []).map((d) => <li key={d}>{d}</li>)}</ul>
        </div>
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
        </div>
      </div>

      {(holdings.length > 0 || plans.length > 0 || fallback.length > 0) && (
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

      {/* D15-30：入场模板命中 / 同主线候选（所有时段可见；仅候选，待盘中确认） */}
      <SetupCandidates action={action} limit={6} />

      <div className="phrep-index">
        <h5>大盘分时 <span className="faint">点击板块/个股区看个股分时；指数缩略图 60s 刷新</span></h5>
        <div className="phrep-idx">
          {indexes.map((ix) => <IndexMini key={ix.code} ix={ix} tick={tick} />)}
        </div>
      </div>

      {phase === 'auction' && <PhaseExtras data={data} phase={phase} />}
    </div>
  )
}
