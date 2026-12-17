/**
 * 历史记忆（HistoryPage）：回顾每一个交易日的「市场 + 判断 + 计划 + 兑现」。
 *
 * 三块内容：
 *   ① 统计条：成交胜率 / 计划回放胜率 / 凯利当前用的是哪套数据（RSI 的训练资料）
 *   ② 交易日时间线：每日一行摘要（结构、状态、动作、判断采信/证伪、计划与成交）
 *   ③ 单日档案：市场段 + 策略段 + 判断表 + 计划表 + T+1/T+3/T+5 兑现
 *
 * 数据全部来自 /api/v2/history*，后端已用日 K 回放好兑现结果，前端不做计算。
 */

import { useEffect, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api } from '../api'
import type { HistoryDayDetail, HistoryStats, HistoryTimeline } from '../types'
import { pct, pctRaw, toneOf, yi } from '../format'
import { PaperAccount } from './PaperAccount'
import { StockSearch } from './StockSearch'
import type { StockTab } from '../board/useFocus'

const STATUS_ICON: Record<string, string> = {
  CONFIRMED: '✅',
  FALSIFIED: '❌',
  SUSPENDED: '⏳',
  REVISED: '🔁',
}

const OUTCOME_LABEL: Record<string, string> = {
  filled: '已成交',
  not_filled: '未成交',
  skipped: '不可执行',
  pending: '待回放',
  done: '已回放',
}

const REGIME_LABEL: Record<string, string> = {
  STRUCTURE: '结构市',
  ROTATION: '无主线轮动',
  TREND: '震荡',
  DEFENSE: '防御',
  DATA_MISSING: '证据不足',
}

const ACTION_LABEL: Record<string, string> = {
  OPEN: '开仓',
  SMALL: '小仓试错',
  CONFIRM_ONLY: '只做确认',
  HOLD_ONLY: '只处理持仓',
  NO_TRADE: '不开新仓',
}

export function HistoryPage({
  onClose,
  onOpenStock,
}: {
  onClose: () => void
  /** 从搜索/存档打开某只票的核验面板（回顾历史分析） */
  onOpenStock?: (code: string, name: string, tab?: StockTab) => void
}) {
  const [timeline, setTimeline] = useState<HistoryTimeline | null>(null)
  const [showPaper, setShowPaper] = useState(false)
  // 点击遮罩空白处 / 按 Esc 先退出纸面子视图，再关闭整个历史记忆。
  const overlayRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, () => {
    if (showPaper) setShowPaper(false)
    else onClose()
  })
  // BoardApp 也有全局 Escape（无条件关历史层）。纸面账户打开时，
  // 在捕获阶段先吞掉 Escape，让返回历史发生一次，而不是直接丢掉整层。
  useEffect(() => {
    if (!showPaper) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopImmediatePropagation()
      setShowPaper(false)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [showPaper])
  // 打开历史层时把焦点领进面板并在内部循环；关闭时回到打开前的控件。
  useEffect(() => {
    const el = panelRef.current
    if (!el) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    el.focus({ preventScroll: true })
    const focusables = () => Array.from(el.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )).filter((node) => node.getClientRects().length > 0)
    const onTab = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return
      const items = focusables()
      if (items.length === 0) { e.preventDefault(); return }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      const idx = active instanceof HTMLElement ? items.indexOf(active) : -1
      if (idx === -1) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
      } else if (e.shiftKey && idx === 0) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && idx === items.length - 1) {
        e.preventDefault()
        first.focus()
      }
    }
    el.addEventListener('keydown', onTab)
    return () => {
      el.removeEventListener('keydown', onTab)
      if (previous?.isConnected) previous.focus({ preventScroll: true })
    }
  }, [])
  const [stats, setStats] = useState<HistoryStats | null>(null)
  const [detail, setDetail] = useState<HistoryDayDetail | null>(null)
  const [date, setDate] = useState<string>('')
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    let alive = true
    setLoading(true)
    api.history(60)
      .then((t) => {
        if (!alive) return
        setTimeline(t)
        setStats(t.stats)
        const first = t.items[0]?.date
        if (first) setDate(first)
      })
      .catch((e: unknown) => alive && setErr(String(e instanceof Error ? e.message : e)))
      .finally(() => alive && setLoading(false))
    return () => { alive = false }
  }, [])

  useEffect(() => {
    if (!date) return
    let alive = true
    setDetail(null)
    api.historyDay(date)
      .then((d) => alive && setDetail(d))
      .catch((e: unknown) => alive && setErr(String(e instanceof Error ? e.message : e)))
    return () => { alive = false }
  }, [date])

  const reloadStats = () => {
    api.historyStats().then(setStats).catch(() => undefined)
  }

  return (
    <div ref={overlayRef} className="hist-overlay" role="dialog" aria-modal="true" aria-label="历史记忆">
      <div ref={panelRef} className={`hist-panel${showPaper ? ' show-paper' : ''}`} tabIndex={-1}>
        <header className="hist-head">
          <div>
            <h3>历史记忆</h3>
            <span className="hint">
              {showPaper
                ? '正在查看纸面账户：系统按剧本自动模拟，不接券商；再点一次「纸面账户与教训」返回历史档案'
                : '每个交易日的市场 / 判断 / 计划 / 兑现都在这里；点击左侧日期查看当天档案'}
            </span>
          </div>
          <div className="hist-head-right">
            <button className={`sb-btn ${showPaper ? 'primary' : ''}`}
              onClick={() => setShowPaper((v) => !v)}
              aria-expanded={showPaper}
              aria-controls={showPaper ? 'history-paper-panel' : undefined}>
              纸面账户与教训
            </button>
            {!showPaper && <button className="sb-btn" onClick={reloadStats}>刷新统计</button>}
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {showPaper && (
          <div className="hist-paper" id="history-paper-panel">
            <PaperAccount onClose={() => setShowPaper(false)} />
          </div>
        )}

        {err && <div className="hist-err">{err}</div>}

        {stats && <StatsBar stats={stats} />}

        {/* 搜索分析过的标的：忘了代码也能找回来，并可直接再分析 */}
        <StockSearch
          onOpenStock={(code, name) => { onOpenStock?.(code, name) }}
          onRerun={(code, name) => {
            onOpenStock?.(code, name, 'analysis')
          }}
        />

        <div className="hist-body">
          <aside className="hist-list">
            {loading && <div className="hist-empty">加载中…</div>}
            {!loading && !timeline?.items.length && (
              <div className="hist-empty">
                暂无历史。系统每生成一次快照就会落一份当日档案；连续运行几天后这里会自动出现记录。
              </div>
            )}
            {timeline?.items.map((it) => (
              <button
                key={it.date}
                className={`hist-row ${it.date === date ? 'on' : ''}`}
                onClick={() => setDate(it.date)}
              >
                <span className="d mono">{it.date.slice(5)}</span>
                <span className="tags">
                  {it.regime && <i className={`tg rg-${it.regime}`}>{REGIME_LABEL[it.regime] ?? it.regime}</i>}
                  {it.structure && <i className="tg">{it.structure}</i>}
                  {it.action && <i className={`tg act-${it.action}`}>{ACTION_LABEL[it.action] ?? it.action}</i>}
                  {it.market_source === 'bars_derived' && <i className="tg derived">指数反推</i>}
                </span>
                <span className="nums mono">
                  {it.limit_up !== null ? `涨停 ${it.limit_up}` : '—'}
                  {it.up_ratio !== null ? ` · 涨 ${pctRaw(it.up_ratio, 0)}` : ''}
                </span>
                <span className="jd">
                  {it.judgements_n > 0
                    ? `判断 ${it.judgements_n} · ✅${it.confirmed} ❌${it.falsified}`
                    : '无判断'}
                  {it.plans_n > 0 ? ` · 计划 ${it.plans_n}` : ''}
                  {it.trades_n > 0 ? ` · 成交 ${it.trades_n}` : ''}
                </span>
              </button>
            ))}
          </aside>

          <section className="hist-detail">
            {!detail && <div className="hist-empty">选择左侧日期查看当日档案</div>}
            {detail && <DayDetail d={detail} />}
          </section>
        </div>
      </div>
    </div>
  )
}

function StatsBar({ stats }: { stats: HistoryStats }) {
  const t = stats.trade
  const s = stats.strategy
  const chosen = stats.kelly_inputs.chosen
  const srcText = chosen === 'ledger' ? '计划回放样本' : chosen === 'fills' ? '成交回单样本' : '保守先验（样本不足）'
  return (
    <div className="hist-stats">
      <div className="hs">
        <span className="k">成交胜率（FIFO 配对）</span>
        <b className={t.win_rate === null ? '' : toneOf((t.win_rate ?? 0) - 0.5)}>
          {t.win_rate === null ? '—' : pctRaw(t.win_rate, 0)}
        </b>
        <span className="s">
          {t.paired} 笔已平仓{t.paired < t.min_paired ? `（<${t.min_paired}，结论不采信）` : ''}
          {t.open_buys > 0 ? ` · ${t.open_buys} 笔未平` : ''}
        </span>
      </div>
      <div className="hs">
        <span className="k">平均盈亏 / 盈亏比</span>
        <b>
          {t.avg_win_pct === null ? '—' : pct(t.avg_win_pct)}
          {' / '}
          {t.avg_loss_pct === null ? '—' : pct(t.avg_loss_pct)}
          {t.payoff_b !== null && <i className="b">b={t.payoff_b.toFixed(2)}</i>}
        </b>
        <span className="s">赢的单子平均 / 输的单子平均</span>
      </div>
      <div className="hs">
        <span className="k">计划回放命中</span>
        <b className={s.win_rate === null ? '' : toneOf((s.win_rate ?? 0) - 0.5)}>
          {s.win_rate === null ? '—' : pctRaw(s.win_rate, 0)}
        </b>
        <span className="s">
          冻结 {s.plans_frozen} 条 · 成交 {s.filled} · 跳过 {s.skipped}
          {s.sufficient ? ' · 样本足够' : `（<${s.min_paired}）`}
        </span>
      </div>
      <div className={`hs ${chosen === 'prior' ? 'warn' : ''}`}>
        <span className="k">凯利当前口径</span>
        <b>{srcText}</b>
        <span className="s">
          {stats.kelly_inputs.from_ledger.samples > 0
            ? `回放 ${stats.kelly_inputs.from_ledger.samples} 笔`
            : '回放 0 笔'}
          {' · '}
          回单 {stats.kelly_inputs.from_fills.samples} 笔
        </span>
      </div>
    </div>
  )
}

function DayDetail({ d }: { d: HistoryDayDetail }) {
  const m = d.market
  const b = m.breadth
  const idxEntries = Object.entries(m.indices ?? {})
  const planOutcomes = d.outcomes.filter((o) => o.kind === 'plan')
  const cardOutcomes = d.outcomes.filter((o) => o.kind === 'card')

  return (
    <div className="dd">
      <div className="dd-head">
        <h4>{d.date}</h4>
        {d.strategy?.regime && (
          <span className={`pill rg-${d.strategy.regime}`}>
            {REGIME_LABEL[d.strategy.regime] ?? d.strategy.regime}
          </span>
        )}
        {d.strategy?.action && (
          <span className="pill">{ACTION_LABEL[d.strategy.action] ?? d.strategy.action}</span>
        )}
        {d.strategy?.max_total !== undefined && (
          <span className="pill mono">总仓 ≤{Math.round((d.strategy.max_total ?? 0) * 100)}%</span>
        )}
        {m.source !== 'snapshot' && <span className="pill derived">市场段：{m.source === 'bars_derived' ? '指数反推' : '缺失'}</span>}
      </div>

      {m.note && <div className="dd-note">{m.note}</div>}

      {/* 市场 */}
      <div className="dd-sec">
        <div className="dd-sec-t">市场</div>
        <div className="dd-indices">
          {idxEntries.map(([k, v]) => (
            <div className="dd-idx" key={k}>
              <span>{v.name ?? k}</span>
              <b className={`mono ${v.chg === null ? '' : toneOf(v.chg)}`}>
                {v.chg === null ? '—' : pct(v.chg)}
              </b>
            </div>
          ))}
        </div>
        {b && (b.limit_up !== null || b.up_ratio !== null) && (
          <div className="dd-facts">
            {b.limit_up !== null && <span>涨停 <b>{b.limit_up}</b></span>}
            {b.limit_down !== null && <span>跌停 <b>{b.limit_down}</b></span>}
            {b.up_ratio !== null && <span>上涨占比 <b>{pctRaw(b.up_ratio, 1)}</b></span>}
            {m.liquidity?.amount_yi != null && <span>成交 <b>{yi(m.liquidity.amount_yi, 0)}</b></span>}
            {m.liquidity?.ratio != null && <span>量能 <b>{m.liquidity.ratio.toFixed(2)}x</b></span>}
            {m.size_bias?.spread != null && <span>小盘−大盘 <b>{pct(m.size_bias.spread)}</b></span>}
          </div>
        )}
        {m.hot_concepts && m.hot_concepts.length > 0 && (
          <div className="dd-concepts">热概念：{m.hot_concepts.join(' · ')}</div>
        )}
      </div>

      {/* 判断 */}
      <div className="dd-sec">
        <div className="dd-sec-t">判断（{d.judgements.length}）</div>
        {d.judgements.length === 0 && <div className="dd-empty">该日无判断卡</div>}
        <table className="dd-table">
          {d.judgements.length > 0 && (
            <thead>
              <tr><th>主题</th><th>结论</th><th>立场</th><th>证据分</th><th>徽章</th></tr>
            </thead>
          )}
          <tbody>
            {d.judgements.map((j) => (
              <tr key={j.id}>
                <td>{j.theme ?? j.id}</td>
                <td className="title">{j.title}</td>
                <td className={`mono st-${j.stance}`}>{j.stance}</td>
                <td className="mono">{j.confidence === null ? '—' : j.confidence.toFixed(2)}</td>
                <td>{STATUS_ICON[j.status ?? ''] ?? ''} {j.status ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 计划与兑现 */}
      {d.plans.length > 0 && (
        <div className="dd-sec">
          <div className="dd-sec-t">计划与兑现（{d.plans.length}）</div>
          <table className="dd-table">
            <thead>
              <tr><th>标的</th><th>买点</th><th>止损</th><th>可执行</th><th>T+1</th><th>T+3</th><th>T+5</th></tr>
            </thead>
            <tbody>
              {d.plans.map((p) => {
                const o = planOutcomes.find((x) => x.ref_id === `${p.code}:${d.date}`)
                return (
                  <tr key={p.code}>
                    <td>{p.name}<span className="faint mono"> {p.code}</span></td>
                    <td className="mono">{p.zone ? `${p.zone[0].toFixed(2)}–${p.zone[1].toFixed(2)}` : '—'}</td>
                    <td className="mono">{p.stop !== null ? p.stop.toFixed(2) : '—'}</td>
                    <td className={p.tradable ? 'up' : 'down'}>
                      {p.tradable ? '可买' : (p.exec_level === 'SEALED' ? '封死涨停' : p.exec_level ?? '—')}
                    </td>
                    <td className="mono">{o ? fmtRet(o.returns['1']) : '—'}</td>
                    <td className="mono">{o ? fmtRet(o.returns['3']) : '—'}</td>
                    <td className="mono">{o ? fmtRet(o.returns['5']) : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          <div className="dd-outcomes">
            {d.outcomes.map((o) => (
              <div className="dd-out" key={`${o.kind}:${o.ref_id}`}>
                <span className={`st ${o.status}`}>{OUTCOME_LABEL[o.status] ?? o.status}</span>
                <span className="rid mono">{o.ref_id}</span>
                {o.entry_price !== null && <span className="mono">成交 {o.entry_price.toFixed(2)}</span>}
                {Object.entries(o.returns).map(([k, v]) => (
                  <span key={k} className={`mono ${toneOf(v)}`}>T+{k} {v.toFixed(1)}%</span>
                ))}
                {o.note && <span className="faint">{o.note}</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {cardOutcomes.length > 0 && (
        <div className="dd-sec">
          <div className="dd-sec-t">判断兑现（绑定标的的卡片）</div>
          <table className="dd-table">
            <thead><tr><th>卡</th><th>状态</th><th>T+1</th><th>T+3</th><th>方向命中</th></tr></thead>
            <tbody>
              {cardOutcomes.map((o) => (
                <tr key={o.ref_id}>
                  <td className="mono">{o.ref_id}</td>
                  <td>{OUTCOME_LABEL[o.status] ?? o.status}</td>
                  <td className="mono">{fmtRet(o.returns['1'])}</td>
                  <td className="mono">{fmtRet(o.returns['3'])}</td>
                  <td>{o.win === null ? '—' : o.win ? '✅' : '❌'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* 盘中轨迹（D12-04）：回答「盘中剧变时，判断到底变了没有」 */}
      {d.trail && d.trail.length > 0 && (
        <div className="dd-sec">
          <div className="dd-sec-t">
            盘中轨迹 <span className="faint">
              只记录姿态/证据分有可见变化的时刻（门槛 0.05）
            </span>
          </div>
          <div className="dd-trail">
            {d.trail.map((t) => {
              const base = t.baseline
              const first = base ?? t.first
              const last = t.last
              const drop = (first.confidence ?? 0) - (last.confidence ?? 0)
              return (
                <div className="trail-row" key={t.card_id}>
                  <span className="cid mono">{t.card_id}</span>
                  <span className="path">
                    <i className="mono">{first.at}</i>
                    <b>{first.stance ?? '—'}</b>
                    <span className="mono">{fmt2(first.confidence)}</span>
                    <span className="arrow">→</span>
                    <i className="mono">{last.at}</i>
                    <b>{last.stance ?? '—'}</b>
                    <span className={`mono ${drop > 0 ? 'down' : drop < 0 ? 'up' : ''}`}>
                      {fmt2(last.confidence)}
                    </span>
                  </span>
                  {t.conf_swing !== null && (
                    <span className={`swing mono ${drop > 0 ? 'down' : 'up'}`}>
                      摆动 {t.conf_swing.toFixed(2)}
                    </span>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}

      {d.signals && Object.keys(d.signals).length > 0 && (
        <div className="dd-sec">
          <div className="dd-sec-t">当日交易信号</div>
          <div className="dd-signals">
            {Object.entries(d.signals).map(([k, v]) => (
              <span className="sig" key={k}>
                {k} ×{v.n}{v.names.length > 0 ? `（${v.names.join('、')}）` : ''}
              </span>
            ))}
          </div>
        </div>
      )}

      {d.trades?.n ? (
        <div className="dd-sec">
          <div className="dd-sec-t">成交</div>
          <div className="dd-facts">
            <span>共 <b>{d.trades.n}</b> 笔</span>
            <span>买 <b>{(d.trades.buy_amount ?? 0).toLocaleString('zh-CN')}</b> 元</span>
            <span>卖 <b>{(d.trades.sell_amount ?? 0).toLocaleString('zh-CN')}</b> 元</span>
          </div>
        </div>
      ) : null}

      {d.warnings.length > 0 && (
        <div className="dd-warn">{d.warnings.map((w) => <div key={w}>⚠ {w}</div>)}</div>
      )}
    </div>
  )
}

function fmtRet(v: number | undefined): string {
  if (v === undefined || v === null || Number.isNaN(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`
}

function fmt2(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return v.toFixed(2)
}
