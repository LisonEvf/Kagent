/**
 * 单票分析结果卡（v4：层次化，重点前置）。
 *
 * 用户反馈「分析结论有点杂乱，重点不明确」。实测一条分析有：
 *   正文 2178 字符 + 多空因素各 6 条 + 不该做 6 条 + 证伪 4 条 + 事实 40 条
 * 全部平铺必然杂乱。所以按「阅读优先级」重排：
 *
 *   ① 一句话结论（verdict）+ 动作徽章 + 证据分   ← 只看这一行也够
 *   ② 关键数字条（目标/止损/盈亏比/仓位）        ← 最常被问的四个数
 *   ③ 操作清单（不该做的事）                     ← 行动建议，红色醒目
 *   ④ 多空权衡（折叠，默认开）                   ← 为什么这么判断
 *   ⑤ 结构细节（折叠，默认关）                   ← 按需深读
 *   ⑥ 证伪条件（折叠，默认关）                   ← 事后验证用
 *   ⑦ 历史对照（折叠，默认关）
 */

import { useState } from 'react'
import { palette } from '../theme'
import type { AnalysisSummary, StockAction, StockAnalysis } from '../types'

const ACTION_META: Record<StockAction, { label: string; color: string; hint: string }> = {
  buy: { label: '可考虑', color: palette.up, hint: '条件满足可动手' },
  sell: { label: '减仓/离场', color: palette.block, hint: '持仓应考虑退出' },
  avoid: { label: '回避', color: palette.block, hint: '现在不要买' },
  watch: { label: '继续观察', color: palette.pending, hint: '还没到动手时候' },
}

/** 持仓票的同一 action 读法完全不同：avoid = 不加仓（不是卖掉），buy = 加仓。 */
const ACTION_META_HELD: Record<StockAction, { label: string; color: string; hint: string }> = {
  buy: { label: '加仓', color: palette.up, hint: '右侧确认后加仓' },
  sell: { label: '减仓/离场', color: palette.block, hint: '手里这笔应当退出' },
  avoid: { label: '不加仓', color: palette.block, hint: '维持原仓，不加不减' },
  watch: { label: '持有观察', color: palette.pending, hint: '继续拿着，按止损管理' },
}

const STANCE_COLOR: Record<string, string> = {
  hold: palette.up,
  tighten: palette.pending,
  exit: palette.block,
  locked: palette.dim,
  none: palette.dim,
}

const TRIGGER_LABEL: Record<string, string> = {
  manual: '你触发的',
  watch: '自选定时复算',
  pulse_alert: '异动触发',
  schedule: '定时兜底',
}

const actionMeta = (a: string, held = false) => {
  const table = held ? ACTION_META_HELD : ACTION_META
  return table[a as StockAction] ?? { label: a, color: palette.dim, hint: '' }
}

/** 可折叠小节 */
function Fold({
  title, count, children, defaultOpen = false, tone = '',
}: {
  title: string
  count?: number
  children: React.ReactNode
  defaultOpen?: boolean
  tone?: string
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className={`sa-fold ${tone}`}>
      <button className="sa-fold-head" onClick={() => setOpen(!open)}>
        <span className="arrow">{open ? '▾' : '▸'}</span>
        <span className="t">{title}</span>
        {count !== undefined && <span className="cnt">{count}</span>}
      </button>
      {open && <div className="sa-fold-body">{children}</div>}
    </div>
  )
}

export function StockAnalysisCard({
  analysis,
  running,
  error,
  onEvidence,
  onOpenArchive,
}: {
  analysis: StockAnalysis | null
  running: boolean
  error: string | null
  onEvidence?: (a: StockAnalysis) => void
  onOpenArchive?: () => void
}) {
  if (running && !analysis) {
    return (
      <div className="sa-card working">
        <div className="sa-run"><span className="spin" />正在分析…（含结构推算与按需取数，约 10–40 秒）</div>
      </div>
    )
  }
  if (error && !analysis) {
    return <div className="sa-card"><div className="sa-err">{error}</div></div>
  }
  if (!analysis) {
    return (
      <div className="sa-card empty">
        还没有分析记录。点上面的「一键分析」让模型给出缠论结构、资金意图与具体建议。
      </div>
    )
  }

  const meta = actionMeta(analysis.action, !!analysis.holding?.held)
  const held = analysis.holding
  const stance = held?.stance ?? 'none'
  const stanceColor = STANCE_COLOR[stance] ?? palette.dim
  const degraded = analysis.source !== 'llm'
  const plan = analysis.plan
  const hasPlan = plan && (plan.target_price > 0 || plan.stop_loss > 0 || plan.entry)

  return (
    <div className={`sa-card ${degraded ? 'degraded' : ''}`}>
      {/* ① 结论区：动作 + 一句话 */}
      <div className="sa-lead" style={{ borderLeftColor: meta.color }}>
        <div className="sa-lead-top">
          <span className="sa-action" style={{ color: meta.color, borderColor: meta.color }}>
            {meta.label}
          </span>
          <span className="sa-lead-hint" style={{ color: meta.color }}>{meta.hint}</span>
          <span className="sa-conf num">证据分 {analysis.confidence.toFixed(2)}</span>
          {analysis.p_bull > 0 && (
            <span className="sa-conf num" title="模型主观估计，未校准；不是胜率">
              模型多头 {analysis.p_bull.toFixed(2)}（未校准）
            </span>
          )}
          <span className={`sa-src ${degraded ? 'bad' : 'ok'}`}
                title={degraded ? '规则模板降级' : 'LLM 研究观点，不是规则结论，不进入纸面账户'}>
            {degraded ? '规则兜底' : 'AI 研判 · 非规则'}
          </span>
        </div>
        <div className="sa-verdict">{analysis.verdict || analysis.reason}</div>
        <div className="sa-lead-meta">
          {TRIGGER_LABEL[analysis.trigger] ?? analysis.trigger} · {analysis.at.replace('T', ' ').slice(5, 16)}
          {analysis.latency_ms ? ` · ${(analysis.latency_ms / 1000).toFixed(1)}s` : ''}
          {analysis.model ? ` · ${analysis.model}` : ''}
          <span className="sa-lead-actions">
            {onEvidence && analysis.facts.length > 0 && (
              <button className="sa-link" onClick={() => onEvidence(analysis)}>证据 {analysis.facts.length}</button>
            )}
            {onOpenArchive && <button className="sa-link" onClick={onOpenArchive}>存档</button>}
          </span>
        </div>
      </div>

      {degraded && analysis.failed_checks.length > 0 && (
        <div className="sa-fail">
          <b>这不是模型结论</b>：{analysis.failed_checks[0]}
        </div>
      )}

      {/* ②-pre 持仓条：持有这笔仓位时，最重要的四个数先给出来 */}
      {held?.held && (
        <div className="sa-position" style={{ borderLeftColor: stanceColor }}>
          <div className="sa-pos-top">
            <span className="sa-pos-tag" style={{ color: stanceColor, borderColor: stanceColor }}>
              {held.stance_label ?? '持仓'}
            </span>
            {held.t1_label && <span className="sa-pos-t1">{held.t1_label}</span>}
            {held.sellable === false && (
              <span className="sa-pos-lock">T+1 今日不可卖</span>
            )}
            {held.trail_armed && <span className="sa-pos-trail">浮盈已过止盈线</span>}
          </div>
          <div className="sa-kpis">
            <div className="sa-kpi">
              <i>成本</i><b className="num">{held.cost != null ? held.cost.toFixed(3) : '—'}</b>
            </div>
            <div className="sa-kpi">
              <i>浮盈</i>
              <b className={`num ${(held.pnl_pct ?? 0) >= 0 ? 'up' : 'down'}`}>
                {held.pnl_pct != null ? `${held.pnl_pct > 0 ? '+' : ''}${held.pnl_pct.toFixed(2)}%` : '—'}
              </b>
            </div>
            <div className="sa-kpi">
              <i>规则止损</i>
              <b className="num down">{held.stop != null ? held.stop.toFixed(2) : '—'}</b>
            </div>
            <div className="sa-kpi">
              <i>距止损</i>
              <b className={`num ${(held.dist_stop_pct ?? 0) <= 1 ? 'down' : ''}`}>
                {held.dist_stop_pct != null
                  ? `${held.dist_stop_pct > 0 ? '+' : ''}${held.dist_stop_pct.toFixed(2)}%`
                  : '—'}
              </b>
            </div>
          </div>
        </div>
      )}

      {/* ②-pre2 调仓落地：把 action 翻译成「对你这个仓位意味着什么」 */}
      {(analysis.position_view?.length ?? 0) > 0 && (
        <div className="sa-position-view">
          <div className="h">对你这笔仓位</div>
          {analysis.position_view!.map((v) => <div className="pv" key={v}>{v}</div>)}
        </div>
      )}

      {/* ② 关键数字：最常被问的四个数，永远可见 */}
      {hasPlan && (
        <div className="sa-kpis">
          {plan.entry && (
            <div className="sa-kpi wide">
              <i>入场条件</i><b>{plan.entry}</b>
            </div>
          )}
          {plan.target_price > 0 && (
            <div className="sa-kpi"><i>目标</i><b className="num up">{plan.target_price.toFixed(2)}</b></div>
          )}
          {plan.stop_loss > 0 && (
            <div className="sa-kpi"><i>止损</i><b className="num down">{plan.stop_loss.toFixed(2)}</b></div>
          )}
          {plan.rrr > 0 && (
            <div className="sa-kpi"><i>盈亏比</i><b className="num">{plan.rrr.toFixed(2)}</b></div>
          )}
          {plan.kelly_pct > 0 && (
            <div className="sa-kpi" title="旧记录遗留的模型自报值：未校准、未生效">
              <i>模型自报仓位（未生效）</i><b className="num">{plan.kelly_pct.toFixed(0)}%</b>
            </div>
          )}
        </div>
      )}

      {/* ③ 不该做的事：行动建议优先于解释 */}
      {analysis.dont_do.length > 0 && (
        <div className="sa-dontdo">
          <div className="h">现在不要做</div>
          <div className="list">
            {analysis.dont_do.map((d) => <div className="di" key={d}>{d}</div>)}
          </div>
        </div>
      )}

      {/* ④ 多空权衡：解释层，默认展开（这是"为什么"） */}
      {(analysis.judgement || analysis.bull_factors.length > 0) && (
        <Fold title="多空权衡" defaultOpen>
          {analysis.judgement && <div className="sa-judgement-text">{analysis.judgement}</div>}
          {(analysis.bull_factors.length > 0 || analysis.bear_factors.length > 0) && (
            <div className="sa-factors">
              <div className="sa-fcol bull">
                <div className="h">多头 {analysis.bull_factors.length}</div>
                {analysis.bull_factors.map((f) => <div className="fi" key={f}>{f}</div>)}
              </div>
              <div className="sa-fcol bear">
                <div className="h">空头 {analysis.bear_factors.length}</div>
                {analysis.bear_factors.map((f) => <div className="fi" key={f}>{f}</div>)}
              </div>
            </div>
          )}
          {plan.size_reason && <div className="sa-size-reason">仓位理由：{plan.size_reason}</div>}
        </Fold>
      )}

      {/* ⑤ 结构细节：按需深读，默认收起 */}
      <Fold
        title="结构与资金细节"
        count={[analysis.structure, analysis.divergence, analysis.buy_sell_point,
                analysis.sentiment, analysis.money, analysis.pattern].filter(Boolean).length}
      >
        {analysis.pattern && <div className="sa-sec"><span className="k">形态</span><span className="v">{analysis.pattern}</span></div>}
        {analysis.structure && <div className="sa-sec"><span className="k">结构</span><span className="v">{analysis.structure}</span></div>}
        {analysis.buy_sell_point && <div className="sa-sec"><span className="k">买卖点</span><span className="v">{analysis.buy_sell_point}</span></div>}
        {analysis.divergence && <div className="sa-sec"><span className="k">背驰</span><span className="v">{analysis.divergence}</span></div>}
        {analysis.money && <div className="sa-sec"><span className="k">资金</span><span className="v">{analysis.money}</span></div>}
        {analysis.sentiment && <div className="sa-sec"><span className="k">情绪</span><span className="v">{analysis.sentiment}</span></div>}
      </Fold>

      {/* ⑥ 证伪条件：事后验证用 */}
      {analysis.falsify.length > 0 && (
        <Fold title="证伪条件" count={analysis.falsify.length} tone="warn">
          {analysis.falsify.map((f) => <div className="sa-falsify-row" key={f}>{f}</div>)}
        </Fold>
      )}

      {/* ⑦ 历史对照 */}
      {analysis.history_used.length > 0 && (
        <Fold title="历史对照（来自 .hermes 会话存档）" count={analysis.history_used.length}>
          {analysis.history_used.map((h) => (
            <div className="sa-history-row" key={h.date + h.text}>
              <span className="d">{h.date}</span><span className="t">{h.text}</span>
            </div>
          ))}
        </Fold>
      )}

      {analysis.plan_notes.length > 0 && (
        <div className="sa-notes">
          {analysis.plan_notes.map((n) => <div key={n}>⚙ {n}</div>)}
        </div>
      )}

      <div className="sa-foot">结论仅供参考，不构成交易指令；本系统不接券商、不下单。</div>
    </div>
  )
}

/** 「分析存档」：同一只票的历次分析（新→旧）。 */
export function AnalysisTimeline({
  items,
  onOpen,
}: {
  items: AnalysisSummary[]
  onOpen?: (id: string) => void
}) {
  if (!items.length) {
    return <div className="sa-card empty">暂无历史分析存档。每次分析都会自动归档，可随时回顾。</div>
  }
  return (
    <div className="sa-timeline">
      {items.map((a) => {
        const meta = actionMeta(a.action)
        return (
          <div
            className={`sa-tl-item ${onOpen ? 'clickable' : ''}`}
            key={a.id}
            onClick={() => onOpen?.(a.id)}
          >
            <div className="sa-tl-head">
              <span className="sa-action sm" style={{ color: meta.color, borderColor: meta.color }}>
                {meta.label}
              </span>
              <span className="num">{a.confidence?.toFixed(2) ?? '—'}</span>
              <span className={`sa-src ${a.source === 'llm' ? 'ok' : 'bad'}`}>
                {a.source === 'llm' ? 'LLM' : '规则'}
              </span>
              <span className="sa-meta">
                {String(a.at).replace('T', ' ').slice(5, 16)}
              </span>
              {a.target_price > 0 && (
                <span className="sa-meta num">止 {a.stop_loss} / 目标 {a.target_price}</span>
              )}
            </div>
            <div className="sa-tl-body">{a.verdict || a.pattern || a.reason}</div>
          </div>
        )
      })}
    </div>
  )
}
