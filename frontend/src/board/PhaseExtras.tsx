/**
 * 时段专属块（v4）：竞价全景 / 持仓处置 / 明日计划 / 验证要点。
 *
 * 设计原则：**重复是允许的**。
 * 用户要的是"这个时段该看的东西都在这一屏"，而不是"每个数据只出现一次"。
 * 所以持仓既在顶栏持仓带，也在这里给处置建议；计划既在动作条，也在这里展开。
 *
 * 全部数据来自已有接口：`/api/v2/auction`、`/api/v2/action`（plans/holdings/playbook）、
 * `/api/v2/bootstrap`（verification）。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { ActionPayload, AuctionPayload, Bootstrap } from '../types'
import { pct, toneOf, yi } from '../format'
import { useStore } from '../store/useStore'
import type { PhaseKey } from './usePhaseRecipe'
import { SetupCandidates } from './SetupCandidates'

function Card({ title, hint, children, tone }: {
  title: string
  hint?: string
  tone?: 'up' | 'down' | 'amber' | 'cyan'
  children: React.ReactNode
}) {
  return (
    <section className={`xcard${tone ? ` ${tone}` : ''}`}>
      <header>
        <b>{title}</b>
        {hint && <span className="faint">{hint}</span>}
      </header>
      <div className="xbody">{children}</div>
    </section>
  )
}

export function PhaseExtras({ data, phase }: { data: Bootstrap; phase: PhaseKey }) {
  const action = useStore((s) => s.action)
  const [auction, setAuction] = useState<AuctionPayload | null>(null)

  useEffect(() => {
    if (phase !== 'auction') return
    let alive = true
    api.auction().then((r) => { if (alive) setAuction(r) }).catch(() => setAuction(null))
    return () => { alive = false }
  }, [phase])

  if (phase === 'auction') return <AuctionPanel auction={auction} action={action} />
  if (phase === 'tail') return (
    <div className="xrow">
      <WindowChecklist action={action} phase={phase} />
      <HoldingsPanel action={action} tail />
    </div>
  )
  if (phase === 'close' || phase === 'offhours') {
    return (
      <div className="xrow">
        <WindowChecklist action={action} phase={phase} />
        <PlansPanel action={action} />
        <VerifyPanel data={data} />
      </div>
    )
  }
  // 开盘 / 盘中
  return (
    <div className="xrow">
      <WindowChecklist action={action} phase={phase} />
      <HoldingsPanel action={action} />
      <VerifyPanel data={data} />
    </div>
  )
}

function AuctionPanel({ auction, action }: { auction: AuctionPayload | null; action: ActionPayload | null }) {
  const m = auction?.market
  return (
    <div className="xrow">
      <Card title="竞价全景" hint={auction ? `${auction.as_of} · 全市场 ${m?.n ?? 0} 只` : '取数中…'} tone="amber">
        {!auction ? (
          <div className="cmp-empty">竞价数据不可用</div>
        ) : (
          <>
            <div className="kvrow">
              <span>高开家数 <b>{m?.open_up ?? 0}</b> / {m?.open_n ?? 0}</span>
              <span>高开占比 <b className={toneOf((m?.open_ratio ?? 0) - 0.5)}>{Math.round((m?.open_ratio ?? 0) * 100)}%</b></span>
              <span>判定 <b>{auction.verdict?.text ?? '—'}</b></span>
            </div>
            <div className="chklist">
              {(auction.verdict?.checks ?? []).slice(0, 5).map((c) => (
                <div className={`chk ${c.ok ? 'ok' : 'no'}`} key={c.k}>
                  <span className="dot" />
                  <span className="k">{c.k}</span>
                  <span className="v">{c.value}</span>
                </div>
              ))}
            </div>
            {auction.premium && (
              <div className="kvrow">
                <span>昨涨停溢价 <b className={toneOf(auction.premium.avg_close)}>{pct(auction.premium.avg_close)}</b></span>
                <span className="faint">样本 {auction.premium.matched_n} 只</span>
              </div>
            )}
          </>
        )}
      </Card>

      <Card title="计划标的竞价" hint="开盘能不能买，先看这几只">
        {(action?.plans ?? []).slice(0, 5).map((p) => (
          <div className="planline" key={p.code}>
            <span className="n">{p.name}</span>
            <span className={`c ${toneOf(p.chg)}`}>{pct(p.chg)}</span>
            <span className="faint">买点 {p.entry.zone[0]}–{p.entry.zone[1]}</span>
            <span className="stop">止损 {p.stop.price}</span>
            <span className="tt" title={p.target?.basis ?? ''}>目标 {p.target?.t1}／{p.target?.t2}</span>
          </div>
        ))}
        {(action?.plans ?? []).length === 0 && <div className="cmp-empty">今日无计划标的</div>}
      </Card>
    </div>
  )
}

function HoldingsPanel({ action, tail }: { action: ActionPayload | null; tail?: boolean }) {
  const hs = action?.holdings ?? []
  return (
    <Card title={tail ? '持仓处置（尾盘）' : '持仓'} hint={hs.length ? `${hs.length} 笔` : '空仓'} tone={hs.some((h) => h.close <= (h.stop ?? 0)) ? 'down' : undefined}>
      {hs.length === 0 ? (
        <div className="cmp-empty">空仓 · 无持仓风险暴露</div>
      ) : (
        hs.map((h) => {
          const broken = h.close <= (h.stop ?? 0)
          const near = !broken && ((h.close - (h.stop ?? 0)) / Math.max(h.stop ?? 1, 0.01)) <= 0.02
          return (
            <div className={`holdline ${broken ? 'broken' : near ? 'near' : ''}`} key={h.code}>
              <span className="n">{h.name}</span>
              <span className={`c ${toneOf(h.pnl_pct)}`}>{pct(h.pnl_pct)}</span>
              <span className="p">现 {h.close?.toFixed(2)} · 止 {h.stop?.toFixed(2)}</span>
              <span className={`act ${broken ? 'stop' : near ? 'near' : 'hold'}`}>{broken ? '已破止损' : near ? '接近止损' : h.action}</span>
            </div>
          )
        })
      )}
    </Card>
  )
}

/** 时段检查清单：做什么 / 不做什么（旧 ActionDesk 左栏的能力，改造时丢了） */
function WindowChecklist({ action, phase }: { action: ActionPayload | null; phase: PhaseKey }) {
  const wins = action?.windows ?? []
  if (!wins.length) return null

  // 当前时段对应的窗口：优先按 phase 匹配 id，否则取第一个未完成的
  const PHASE_TO_WIN: Record<string, string> = {
    auction: 'auction',
    open30: 'open30',
    intraday: 'intraday',
    tail: 'tail',
    close: 'close',
    offhours: 'close',
  }
  const want = PHASE_TO_WIN[phase] ?? ''
  const win = wins.find((w) => w.id === want)
    ?? wins.find((w) => w.state === 'now')
    ?? wins[0]

  return (
    <Card
      title={`${win.label || win.id} · 该做什么`}
      hint={win.goal ? `${win.time} · ${win.goal}` : win.time}
      tone={win.do.length ? undefined : 'amber'}
    >
      <div className="wchk">
        <div className="wchk-col">
          <div className="wchk-t do">做什么</div>
          <ul>{win.do.slice(0, 4).map((d) => <li key={d}>{d}</li>)}</ul>
        </div>
        <div className="wchk-col">
          <div className="wchk-t avoid">不做什么</div>
          <ul>{win.avoid.slice(0, 4).map((d) => <li key={d}>{d}</li>)}</ul>
        </div>
      </div>
      {win.avoid.length === 0 && win.do.length === 0 && (
        <div className="cmp-empty">该时段没有额外动作要求</div>
      )}
    </Card>
  )
}

function PlansPanel({ action }: { action: ActionPayload | null }) {
  const plans = action?.plans ?? []
  // 动作条说"不能开新仓"时，计划只能是观察位，不能摆成买入指令
  // 未知/加载中按“不可开仓”，不能让 NO_TRADE 的观察位显示成明日计划。
  const canOpenNow = action?.playbook?.can_open_new === true
  return (
    <Card
      title={canOpenNow ? '明日计划' : '明日观察位'}
      hint={`${action?.next_trading_day ?? ''}${canOpenNow ? '' : ' · 当前结构不允许开新仓'}`}
      tone={canOpenNow ? undefined : 'amber'}
    >
      {plans.length === 0 && <div className="cmp-empty">今日无可计划标的</div>}
      {plans.slice(0, 4).map((p) => (
        <div className="planline" key={p.code}>
          <span className="n">{p.name}</span>
          <span className={`c ${toneOf(p.chg)}`}>{pct(p.chg)}</span>
          <span className="faint">买点 {p.entry.zone[0]}–{p.entry.zone[1]}</span>
          <span className="stop">止损 {p.stop.price}</span>
          <span className="tt" title={p.target?.basis ?? ''}>目标 {p.target?.t1}／{p.target?.t2}</span>
          <span className={`rr${(p.rr ?? 0) >= 2 ? ' good' : (p.rr ?? 0) < 1.5 ? ' bad' : ''}`}
            title="盈亏比 =（目标−买点中值）/（买点中值−止损），低于 1.5 不值得做">
            {p.rr != null ? p.rr.toFixed(1) : '—'}
          </span>
          {canOpenNow
            ? <span className="faint">仓 {Math.round((p.size?.pct ?? 0) * 100)}%</span>
            : <span className="tag3 warn" title="动作条判定不可开新仓，这里只是回调观察位">仅观察</span>}
        </div>
      ))}
      {!canOpenNow && plans.length > 0 && (
        <div className="planline-note">
          上面是可关注的回调价位，不是买入指令：今日动作条判定不开新仓，
          真要动手需等结构转好且判断卡被证实。
        </div>
      )}
      {(action?.playbook?.blocked ?? []).slice(0, 3).map((b) => (
        <div className="planline blocked" key={b.code}>
          <span className="n">{b.name}</span>
          <span className="tag3 warn">{b.label}</span>
          <span className="faint">{b.reason}</span>
        </div>
      ))}
      {/* D15-30：入场模板命中 + 同主线候选（此前前端根本没展示） */}
      <SetupCandidates action={action} limit={6} />
    </Card>
  )
}

function VerifyPanel({ data }: { data: Bootstrap }) {
  const plan = data.verification
  const stages = plan?.stages ?? []
  return (
    <Card title="验证要点" hint={plan?.next_check ? `下一节点 ${plan.next_check}` : ''}>
      {stages.map((st) => (
        <div className="vstage4" key={st.stage}>
          <span className="sn">{st.label}</span>
          {st.points.slice(0, 3).map((p) => (
            <span className="vp" key={p.text} title={p.text}>{p.text}</span>
          ))}
        </div>
      ))}
      {stages.length === 0 && <div className="cmp-empty">暂无验证清单</div>}
      <div className="kvrow">
        <span className="faint">两市 {yi(data.market.liquidity?.amount_yi)} · {data.market.liquidity?.ratio?.toFixed(2)}x</span>
      </div>
    </Card>
  )
}
