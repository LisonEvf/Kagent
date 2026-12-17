/**
 * 行动台：把「看什么」变成「做什么」。
 * 左→右：时段清单（看什么/做什么/不做什么/缺什么）→ 标的计划（买点/止损/目标/仓位/盈亏比）→ 持仓卖出侧。
 * 只做多、只输出建议；仓位按「单笔风险 1%」估算，不接账户、不下单。
 */

import { useEffect, useMemo, useState } from 'react'
import type { ActionPayload, AuctionPayload, DecisionAction, FillsAnalysis, PositionState, TradePlan } from '../types'
import { pct, toneOf } from '../format'
import { api, type FillRow } from '../api'
import { useStore } from '../store/useStore'
import { AuctionPanel } from './AuctionPanel'
import type { ActionWindow } from '../types'

/** 建仓状态徽章（T+1 门控，D7-17） */
export function PositionBadge({ pos }: { pos?: PositionState | null }) {
  if (!pos) return null
  const cls = pos.state === 'today' ? 'today' : pos.state === 'earlier' ? 'earlier'
    : pos.state === 'unknown' ? 'unknown' : 'none'
  const title = pos.note || pos.label
  return <span className={`pos-badge ${cls}`} title={title}>{pos.label}</span>
}

/** 竞价窗口：用真实竞价数据覆盖「待采集」读数 */
function lookOf(win: ActionWindow, auction: AuctionPayload | null): ActionWindow['look'] {
  if (win.id !== 'auction' || !auction) return win.look
  const board = auction.boards[0]
  // W3：竞价窗口的高开验证只认市场情绪龙头，不能拿成交额活跃股首项冒充。
  const lead = (auction.market_emotion_leaders ?? [])[0]
  return win.look.map((l, i) => {
    if (i === 0 && board) {
      return { ...l, v: `${(board.stats.ratio * 100).toFixed(1)}%（${board.name}）`, state: 'live' as const }
    }
    if (i === 1 && lead) {
      return { ...l, v: `${lead.auction.open_pct >= 0 ? '+' : ''}${lead.auction.open_pct.toFixed(2)}%`, state: 'live' as const }
    }
    if (i === 2 && auction.premium) {
      const p = auction.premium
      return { ...l, v: `${p.avg_open >= 0 ? '+' : ''}${p.avg_open.toFixed(2)}%`, state: 'live' as const }
    }
    return l
  })
}

const STATE_LABEL: Record<string, string> = {
  done: '已完成',
  now: '正在进行',
  next: '下一节点',
  later: '待执行',
}

export function ActionDesk({
  action,
  auction,
  onOpenStock,
  onDecide,
  decisions,
}: {
  action: ActionPayload | null
  auction: AuctionPayload | null
  onOpenStock: (code: string, name: string, tab?: 'intraday' | 'daily' | 'chip') => void
  onDecide: (target: string, action: DecisionAction) => void
  decisions: Record<string, DecisionAction>
}) {
  const addHolding = useStore((s) => s.addHolding)
  const removeHolding = useStore((s) => s.removeHolding)
  const fills = useStore((s) => s.fills)
  const fillsPreview = useStore((s) => s.fillsPreview)
  const fillsBusy = useStore((s) => s.fillsBusy)
  const previewFills = useStore((s) => s.previewFills)
  const importFills = useStore((s) => s.importFills)
  const clearFills = useStore((s) => s.clearFills)
  // 初始不预设任何面板：等 action 到了再由下面的 effect 按"当前时点"选中。
  // 曾经默认 'auction' —— 盘前/盘后没有任何节点是 now，于是一直停在竞价面板，
  // 显示的是**昨天的竞价数据**，看起来像"没开盘却进了竞价阶段"。
  const [winId, setWinId] = useState('')
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ code: '', cost: '', shares: '', bought_at: '' })
  const [fillsOpen, setFillsOpen] = useState(false)
  const [csv, setCsv] = useState('')

  useEffect(() => {
    if (!action) return
    const wins = action.windows ?? []
    if (wins.length === 0) return
    // 选中优先级：
    //   ① 当前时点（state === 'now'）—— 盘中唯一正确答案；
    //   ② 没有 now 时（盘前/盘后/午休），选**下一个待执行**的节点（state='next'）；
    //   ③ 都没有（今天已全部走完），选最后一个已完成的节点（收盘日志）。
    // 这样盘前打开看到的是"竞价（待执行）"，收盘后看到的是"收盘日志"，
    // 而不是永远停在竞价面板上显示昨天的数据。
    const nowWin = wins.find((w) => w.state === 'now')
    const nextWin = wins.find((w) => w.state === 'next')
    const lastDone = [...wins].reverse().find((w) => w.state === 'done')
    const pick = nowWin ?? nextWin ?? lastDone ?? wins[0]
    setWinId((prev) => {
      // 已经手动选过且仍然有效时不要覆盖：用户在翻看历史节点时，
      // 每 25s 的轮询不应该把他弹回"当前时点"。
      if (prev && wins.some((w) => w.id === prev) && !nowWin) return prev
      return pick.id
    })
  }, [action])

  const win = useMemo(
    () => action?.windows.find((w) => w.id === winId) ?? action?.windows[0],
    [action, winId],
  )

  if (!action || !win) return null

  const submitHolding = async () => {
    const cost = Number(form.cost)
    const shares = Number(form.shares)
    if (!/^\d{6}$/.test(form.code) || !(cost > 0) || !(shares > 0)) return
    await addHolding({
      code: form.code, cost, shares: Math.round(shares),
      bought_at: form.bought_at || undefined,
    })
    setForm({ code: '', cost: '', shares: '', bought_at: '' })
    setAdding(false)
  }

  return (
    <section className="panel actiondesk">
      <div className="panel-head">
        <h4>今日行动台</h4>
        <span className="hint">
          下一交易日 {action.next_trading_day} · {action.summary.stance} · 最多新开 {action.summary.max_new_positions} 只
        </span>
      </div>

      <div className="action-body">
        <p className="action-headline">{action.summary.headline}</p>

        <div className="action-windows">
          {action.windows.map((w) => (
            <button key={w.id}
              className={`awin ${w.state} ${winId === w.id ? 'on' : ''}`}
              onClick={() => setWinId(w.id)}>
              <span className="lab">{w.label}</span>
              <span className="tm">{w.time}</span>
              <span className="st">{STATE_LABEL[w.state] ?? w.state}</span>
            </button>
          ))}
        </div>

        <div className="action-win-body">
          <div className="aw-goal">{win.goal}</div>
          <div className="aw-look">
            {lookOf(win, auction).map((l) => (
              <div className={`look ${l.state}`} key={l.k}>
                <span className="k">{l.k}</span>
                <span className="v">{l.v}</span>
                <span className="t">{l.target}</span>
                <span className="badge">
                  {l.state === 'pending' ? '缺实时' : l.state === 'baseline' ? '今日' : '实时'}
                </span>
              </div>
            ))}
          </div>
          <div className="aw-cols">
            <div>
              <div className="aw-col-t do">做什么</div>
              <ul>{win.do.map((d) => <li key={d}>{d}</li>)}</ul>
            </div>
            <div>
              <div className="aw-col-t avoid">不做什么</div>
              <ul>{win.avoid.map((d) => <li key={d}>{d}</li>)}</ul>
            </div>
          </div>
          {win.gaps.length > 0 && (
            <div className="aw-gap">缺数据：{win.gaps.join('；')}</div>
          )}
        </div>

        {/* 竞价明细只在**竞价时点**有意义：盘前/盘中的竞价数据是昨天的历史值，
        放在这里会被误读成"今天正在竞价"。所只在 state==='now' 时展示。 */}
        {win.id === 'auction' && auction && win.state === 'now' && (
          <AuctionPanel data={auction} />
        )}
        {win.id === 'auction' && auction && win.state !== 'now' && (
          <div className="aw-gap">
            竞价明细仅在 09:15–09:25 实时展示；当前为
            {win.state === 'next' ? '待执行' : '历史'}节点，
            {auction.as_of ? `${auction.as_of} 的竞价数据` : '历史竞价数据'}已保留在历史记忆中。
          </div>
        )}

        <div className="action-sec-title">
          标的计划 <span>{action.plans.length} 只 · 只做多</span>
          <span className="lim">
            总仓 ≤{Math.round(action.limits.total_cap * 100)}% · 单票 ≤
            {Math.round(action.limits.single_cap * 100)}% · 单笔风险 {Math.round(action.limits.risk_per_trade * 100)}%
          </span>
        </div>

        <div className="plans">
          {action.plans.map((p) => (
            <PlanCard key={p.code} p={p} onOpenStock={onOpenStock}
              decided={decisions[`${p.code}:plan`]}
              onDecide={() => onDecide(`${p.code}:plan`, 'accept')} />
          ))}
          {action.plans.length === 0 && <div className="wp-empty">今日无可计划标的</div>}
        </div>

        <div className="action-sec-title">
          持仓与卖出 <span>{action.holdings.length} 笔</span>
          <button className="jlink" onClick={() => setAdding((v) => !v)}>
            {adding ? '取消' : '+ 录入持仓'}
          </button>
        </div>

        {adding && (
          <div className="hold-form">
            <input className="inp" placeholder="代码 6 位" value={form.code}
              onChange={(e) => setForm({ ...form, code: e.target.value.trim() })} />
            <input className="inp" placeholder="成本价" type="number" value={form.cost}
              onChange={(e) => setForm({ ...form, cost: e.target.value })} />
            <input className="inp" placeholder="股数" type="number" value={form.shares}
              onChange={(e) => setForm({ ...form, shares: e.target.value })} />
            <label className="faint" style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 4 }}>
              建仓日
              <input className="inp" type="date" value={form.bought_at}
                onChange={(e) => setForm({ ...form, bought_at: e.target.value })} />
            </label>
            <button className="sb-btn primary" onClick={() => void submitHolding()}>保存</button>
            <span className="faint" style={{ fontSize: 12 }}>
              仅本地（data/settings/holdings.json），不同步券商；建仓日用于 T+1 门控（当日建仓今日不可卖）
            </span>
          </div>
        )}

        {action.holdings.length === 0 ? (
          <div className="wp-empty">
            空仓：没有卖出侧决策。录入持仓后，这里会给出浮盈、止损距离与动作（持有/减半/止损/做T）。
          </div>
        ) : (
          <div className="holdings">
            {action.holdings.map((h) => (
              <div className="hold" key={h.code}>
                <div className="hold-head">
                  <b>{h.name}</b>
                  <span className="cd">{h.code}</span>
                  <span className={`pnl ${toneOf(h.pnl_pct)}`}>{pct(h.pnl_pct)}</span>
                  <PositionBadge pos={h.position} />
                  <span className="faint mono">
                    {h.shares} 股 · 成本 {h.cost.toFixed(2)} · 市值 {h.value.toLocaleString('zh-CN')} 元
                    {h.bought_at ? ` · 建仓 ${h.bought_at}` : ''}
                  </span>
                </div>
                <div className="hold-rows">
                  <div><span>现价</span><b className="mono">{h.close.toFixed(2)}</b></div>
                  <div><span>浮动盈亏</span><b className={`mono ${toneOf(h.pnl_pct)}`}>
                    {h.pnl_amount >= 0 ? '+' : ''}{h.pnl_amount.toLocaleString('zh-CN')} 元
                  </b></div>
                  <div><span>止损</span><b className="mono">{h.stop.toFixed(2)}</b></div>
                  <div><span>MA20</span><b className="mono">{h.ma20.toFixed(2)}</b></div>
                </div>
                {(h.t1 || h.t2) && (
                  <div className="plan-evo">
                    {h.t1 && <div>· {h.t1}</div>}
                    {h.t2 && <div>· {h.t2}</div>}
                  </div>
                )}
                <div className="hold-act">
                  <span className={`act ${h.action.includes('止损') ? 'stop' : h.action.includes('减') ? 'cut' : 'hold'}`}>
                    {h.action}
                  </span>
                  <span className="why">{h.reason}</span>
                </div>
                <div className="hold-btns">
                  <button className="jbtn" onClick={() => onOpenStock(h.code, h.name, 'intraday')}>看分时</button>
                  <button className="jbtn" onClick={() => void removeHolding(h.code)}>删除</button>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="action-sec-title">
          成交回单 <span>{fills?.summary.n ?? 0} 笔</span>
          {fills && !fills.summary.clean && <span className="lim bad">有偏差</span>}
          <button className="jlink" onClick={() => setFillsOpen((v) => !v)}>
            {fillsOpen ? '收起' : '+ 导入回单'}
          </button>
        </div>

        {fillsOpen && (
          <div className="fills-form">
            <textarea
              className="decision-input"
              placeholder={'粘贴券商成交回单 CSV，例如：\n日期,代码,方向,价格,数量\n2026-11-27,300308,买入,513.57,100'}
              value={csv}
              onChange={(e) => setCsv(e.target.value)}
            />
            <div className="fills-btns">
              <button className="jbtn" onClick={() => {
                const p = action.plans[0]
                const h = action.holdings[0]
                const rows = ['日期,代码,方向,价格,数量']
                if (p) rows.push(`${action.as_of},${p.code},买入,${p.entry.zone[0]},100`)
                if (h) rows.push(`${action.as_of},${h.code},卖出,${h.close},100`)
                setCsv(rows.join('\n'))
              }}>填入示例</button>
              <button className="jbtn" disabled={fillsBusy || !csv.trim()}
                onClick={() => void previewFills(csv)}>解析预览</button>
              <button className="jbtn accept" disabled={fillsBusy || !csv.trim()}
                onClick={() => void importFills(csv)}>导入并算偏差</button>
              {fills && <button className="jbtn" onClick={() => void clearFills()}>清空回单</button>}
            </div>
          </div>
        )}

        {(fillsPreview?.analysis || fills) && (
          <FillsView analysis={(fillsPreview?.analysis ?? fills)!}
            errors={fillsPreview?.parsed.errors ?? []} />
        )}

        <div className="action-gaps">
          {action.gaps.map((g) => <span key={g}>{g}</span>)}
        </div>
      </div>
    </section>
  )
}

function PlanCard({
  p,
  onOpenStock,
  onDecide,
  decided,
}: {
  p: TradePlan
  onOpenStock: (code: string, name: string, tab?: 'intraday' | 'daily' | 'chip') => void
  onDecide: () => void
  decided?: DecisionAction
}) {
  const [showEvidence, setShowEvidence] = useState(false)
  return (
    <article className={`plan stance-${p.stance.includes('只做') ? 'OBSERVE' : p.stance.includes('观察') ? 'DEFEND' : 'ATTACK'}`}>
      <div className="plan-head">
        <b>{p.name}</b>
        <span className="cd">{p.code}</span>
        <span className={`mono ${toneOf(p.chg)}`}>{pct(p.chg)}</span>
        <span className="plan-stance">{p.stance}</span>
        {p.execution?.status === 'executed' && (
          <span className="plan-exec">已执行 {p.execution.fills_n} 笔 @{p.execution.avg_price?.toFixed(2)}</span>
        )}
        <PositionBadge pos={p.position} />
      </div>
      <div className="plan-rows">
        <div><span>买点</span>
          <b className="mono">{p.entry.zone[0].toFixed(2)} – {p.entry.zone[1].toFixed(2)}</b></div>
        <div><span>第二买点</span>
          <b className="mono">{p.add.zone[0].toFixed(2)} – {p.add.zone[1].toFixed(2)}</b></div>
        <div><span>止损</span>
          <b className="mono down">{p.stop.price.toFixed(2)}（{p.stop.pct.toFixed(1)}%）</b></div>
        <div><span>目标</span>
          <b className="mono up">{p.target.t1.toFixed(2)} / {p.target.t2.toFixed(2)}</b></div>
        <div><span>仓位</span><b className="mono">{Math.round(p.size.pct * 100)}%</b></div>
        <div><span>盈亏比</span><b className="mono">{p.rr.toFixed(1)}</b></div>
        {p.chase_max !== undefined && (
          <div><span>溢价被吃线</span>
            <b className="mono">高开 &gt;{p.chase_max}%{p.board ? `（${p.board}）` : ''}</b></div>
        )}
        {p.actionability && (
          <div><span>今天能不能买</span>
            <b className={`mono ${p.actionability.tradable ? 'up' : 'down'}`}>
              {p.actionability.label}
            </b></div>
        )}
        {p.kelly && (
          <div><span>凯利仓位</span>
            <b className="mono">
              {p.kelly.pct > 0 ? `${Math.round(p.kelly.pct * 100)}%` : '0%（不做）'}
              <span className="faint"> · 全凯利 {Math.round(p.kelly.kelly_raw * 100)}%</span>
            </b></div>
        )}
      </div>
      {/* 可执行性说明：为什么今天买不到 / 为什么这个仓位 */}
      {(p.actionability || p.kelly) && (
        <div className="plan-actionability">
          {p.actionability && (
            <div className={`pa-line ${p.actionability.tradable ? '' : 'bad'}`}>
              {p.actionability.reasons.slice(0, 2).join('；')}
            </div>
          )}
          {p.actionability?.next_day_note && (
            <div className="pa-note">{p.actionability.next_day_note}</div>
          )}
          {p.kelly && p.kelly.reasons.length > 0 && (
            <div className="pa-kelly">
              仓位：{p.kelly.reasons[p.kelly.reasons.length - 1]}
              {p.kelly.sample !== 'history' && ' · 无足够历史胜率样本，按先验处理'}
            </div>
          )}
        </div>
      )}
      <div className="plan-why">{p.stance_reason}</div>
      {(p.t1 || p.t2) && (
        <div className="plan-evo">
          {p.t1 && <div>· {p.t1}</div>}
          {p.t2 && <div>· {p.t2}</div>}
        </div>
      )}
      <div className="plan-falsify">
        {p.falsify.map((f) => <span key={f}>{f}</span>)}
      </div>
      {showEvidence && (
        <div className="plan-ev">
          {p.evidence.map((e) => <div key={e}>· {e}</div>)}
          <div className="faint">买点依据：{p.entry.basis}</div>
          <div className="faint">止损依据：{p.stop.basis}</div>
          <div className="faint">仓位依据：{p.size.basis}</div>
          {p.gaps.map((g) => <div key={g} className="warnline">缺：{g}</div>)}
        </div>
      )}
      <div className="plan-btns">
        <button className="jbtn" onClick={() => setShowEvidence((v) => !v)}>
          {showEvidence ? '收起依据' : '看依据'}
        </button>
        <button className="jbtn" onClick={() => onOpenStock(p.code, p.name, 'daily')}>看 K 线</button>
        <button className={`jbtn accept ${decided ? 'done' : ''}`} onClick={onDecide}>
          {decided ? '已加入执行' : '按此执行'}
        </button>
      </div>
    </article>
  )
}


function FillsView({ analysis, errors }: { analysis: FillsAnalysis; errors: Array<{ line: number; reason: string }> }) {
  const s = analysis.summary
  const [fillsList, setFillsList] = useState<FillRow[]>([])
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState<FillRow | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  // 偏差分析的 rows 不带回单 key（key 是内容哈希），这里取原始回单做对齐，
  // 才能对每一行给出「改 / 删」。取不到时只读展示，不会误删。
  useEffect(() => {
    api.fills().then((r) => setFillsList(r.items ?? [])).catch(() => setFillsList([]))
  }, [analysis])

  const findFillKey = (r: { date: string; code: string; side: string; price: number; shares: number; time?: string }) =>
    fillsList.find((f) =>
      f.code === r.code && f.date === r.date && f.side === (r.side === 'sell' ? 'sell' : 'buy') &&
      Math.abs(Number(f.price) - Number(r.price)) < 1e-6 &&
      Number(f.shares) === Number(r.shares) &&
      (r.time ? f.time === r.time : true),
    )?.key

  const reload = () => {
    api.fills().then((r) => setFillsList(r.items ?? [])).catch(() => undefined)
  }

  const save = async () => {
    if (!draft?.key) return
    setBusy(true)
    try {
      await api.fillUpdateOne(draft.key, {
        date: draft.date, code: draft.code, side: draft.side,
        price: Number(draft.price), shares: Number(draft.shares),
        time: draft.time, name: draft.name, note: draft.note,
      })
      setEditing(null)
      setDraft(null)
      setMsg('已修改')
      reload()
      window.setTimeout(() => window.location.reload(), 400)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const del = async (key?: string) => {
    if (!key) return
    setBusy(true)
    try {
      await api.fillDeleteOne(key)
      setMsg('已删除')
      reload()
      window.setTimeout(() => window.location.reload(), 400)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fills-view">
      <div className="fv-sum">
        <span>回单 <b>{s.n}</b></span>
        <span>买入 <b>{s.buy_amount.toLocaleString('zh-CN')}</b> 元</span>
        <span>卖出 <b>{s.sell_amount.toLocaleString('zh-CN')}</b> 元</span>
        <span>净现金 <b className={s.net_cash >= 0 ? 'up' : 'down'}>{s.net_cash.toLocaleString('zh-CN')}</b> 元</span>
        <span className={s.off_plan ? 'bad' : ''}>预案外 <b>{s.off_plan}</b></span>
        <span className={s.chase ? 'bad' : ''}>追高 <b>{s.chase}</b></span>
        <span className={s.below_stop ? 'bad' : ''}>买在止损下 <b>{s.below_stop}</b></span>
        <span className={s.not_executed ? 'bad' : ''}>未执行 <b>{s.not_executed}</b></span>
        {s.clean && <span className="ok">执行干净</span>}
        {msg && <span className="faint">{msg}</span>}
      </div>

      <table className="fills-table">
        <thead>
          <tr><th>日期</th><th>代码</th><th>名称</th><th>方向</th><th>价格</th><th>数量</th><th>金额</th><th>偏差 / 备注</th><th /></tr>
        </thead>
        <tbody>
          {analysis.rows.map((r, i) => {
            // analysis.rows 来自偏差分析，不带 key；回单的 key 是内容哈希，
            // 直接由 fills 列表对齐（同 date+code+price+shares+time 即同一条）
            const key = findFillKey(r)
            const isEdit = key && editing === key
            if (isEdit && draft) {
              return (
                <tr key={key} className="fv-editing">
                  <td><input className="fv-in" type="date" value={draft.date}
                    onChange={(e) => setDraft({ ...draft, date: e.target.value })} /></td>
                  <td><input className="fv-in mono" value={draft.code}
                    onChange={(e) => setDraft({ ...draft, code: e.target.value })} /></td>
                  <td className="faint">—</td>
                  <td>
                    <select className="fv-in" value={draft.side === 'sell' ? 'sell' : 'buy'}
                      onChange={(e) => setDraft({ ...draft, side: e.target.value })}>
                      <option value="buy">买</option>
                      <option value="sell">卖</option>
                    </select>
                  </td>
                  <td><input className="fv-in mono" value={draft.price}
                    onChange={(e) => setDraft({ ...draft, price: e.target.value as never })} /></td>
                  <td><input className="fv-in mono" value={draft.shares}
                    onChange={(e) => setDraft({ ...draft, shares: e.target.value as never })} /></td>
                  <td className="faint">—</td>
                  <td colSpan={2} className="fv-ops">
                    <button className="jbtn accept" disabled={busy} onClick={() => void save()}>保存</button>
                    <button className="jbtn" disabled={busy}
                      onClick={() => { setEditing(null); setDraft(null) }}>取消</button>
                  </td>
                </tr>
              )
            }
            return (
              <tr key={`${r.code}-${r.time}-${i}`}>
                <td className="mono">{r.date.slice(5)}</td>
                <td className="mono">{r.code}</td>
                <td>{r.name || r.plan || '—'}</td>
                <td className={r.side === 'buy' ? 'up' : 'down'}>{r.side === 'buy' ? '买' : '卖'}</td>
                <td className="mono">{r.price.toFixed(2)}</td>
                <td className="mono">{r.shares}</td>
                <td className="mono">{Math.round(r.amount).toLocaleString('zh-CN')}</td>
                <td>
                  {r.issues.length === 0
                    ? <span className="faint">按计划</span>
                    : r.issues.map((x) => <span className="fv-issue" key={x.code} title={x.code}>{x.text}</span>)}
                </td>
                <td className="fv-ops">
                  {key ? (
                    <>
                      <button className="jlink" disabled={busy}
                        onClick={() => {
                          setEditing(key)
                          setDraft({
                            key, date: r.date, code: r.code,
                            side: r.side, price: r.price as never,
                            shares: r.shares as never, time: r.time,
                            name: r.name || undefined,
                          })
                        }}>改</button>
                      <button className="jlink bad" disabled={busy}
                        onClick={() => void del(key)}>删</button>
                    </>
                  ) : <span className="faint">—</span>}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>

      {analysis.not_executed.length > 0 && (
        <div className="fv-missing">
          计划未执行：{analysis.not_executed.map((m) => `${m.name}（${m.zone[0]}–${m.zone[1]}）`).join('、')}
        </div>
      )}
      {errors.length > 0 && (
        <div className="fv-errors">
          解析失败 {errors.length} 行：{errors.slice(0, 3).map((e) => `第${e.line}行 ${e.reason}`).join('；')}
        </div>
      )}
    </div>
  )
}
