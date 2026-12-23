/**
 * 主图下方 · 当前时段的具体判断（D15-26）。
 *
 * 用户第 6 条：「判断条应该放整天整体判断（右栏 JudgeRail），主图下方的判断卡
 * 应当放**针对当前时间段的具体判断**，比如说持仓看空或者建仓建议」。
 *
 * 所以这里不再是「5 张通用判断卡」（那是整天层面的东西，挪到右栏），
 * 而是**此刻该动手/该防守的几条**，全部来自 action：
 *   - 持仓（`action.holdings`）：当前动作（持有 / 减半观察 / 止损离场 / 持有+止损上移）
 *     + 关键位（成本、现价、止损、MA20）
 *   - 计划（`action.plans`）：建仓建议（买点区间 / 止损 / 目标 / 盈亏比 / 仓位 / 可买性）
 *   - 该时段的操作约束（`action.windows[now].do` 的前两条）
 *
 * 标题里的「持仓看空 / 建仓建议」是把后端 action 翻成一眼能读的话；不改任何后端判定。
 */

import type { Bootstrap } from '../types'
import { useStore } from '../store/useStore'
import { useFocus } from './useFocus'
import { pct } from '../format'
import { RECIPES, type PhaseKey } from './usePhaseRecipe'

const PHASE_WIN: Record<string, string> = {
  auction: 'auction', open30: 'open30', intraday: 'intraday', tail: 'tail',
  close: 'close', offhours: 'close',
}

type Row = {
  key: string
  kind: 'hold' | 'plan'
  word: string
  tone: 'down' | 'amber' | 'cyan' | 'up'
  code: string
  name: string
  chg?: number
  levels: Array<{ k: string; v: string; tone?: string }>
  note: string
}

export function PhaseJudgement({ data, phase }: {
  data: Bootstrap
  phase: PhaseKey
}) {
  const action = useStore((s) => s.action)
  const label = RECIPES[phase]?.label ?? phase
  const win = (action?.windows ?? []).find((w) => w.id === PHASE_WIN[phase])
  const pb = action?.playbook
  const holdings = action?.holdings ?? []
  const plans = action?.plans ?? []
  // 剧本不允许开仓（HOLD_ONLY / 预算 0）时，计划只能叫「观察」，不能叫建仓建议。
  // action 未到时不能默认允许开仓；canOpenNow 未知按 false，避免把
  // “建仓建议/建仓观察 + 仓 N%”渲染在一个可能已被门控否决的时段里。
  const canOpen = pb ? (pb.can_open_new !== false && (pb.max_total ?? 0) > 0) : false

  const rows: Row[] = []
  for (const h of holdings) {
    const a = h.action || '持有'
    const bearish = a.includes('止损')
    const weak = a.includes('减')
    rows.push({
      key: `h-${h.code}`, kind: 'hold', code: h.code, name: h.name,
      word: bearish ? '持仓看空 · 止损离场' : weak ? '持仓转弱 · 减半观察' : a.includes('上移') ? '持仓持有 · 止损上移' : '持仓持有',
      tone: bearish ? 'down' : weak ? 'amber' : 'cyan',
      chg: h.pnl_pct,
      levels: [
        { k: '现价', v: h.close?.toFixed?.(2) ?? '—' },
        { k: '成本', v: h.cost?.toFixed?.(2) ?? '—' },
        { k: '止损', v: h.stop?.toFixed?.(2) ?? '—', tone: 'down' },
        { k: 'MA20', v: h.ma20?.toFixed?.(2) ?? '—' },
      ],
      note: h.reason || '',
    })
  }
  for (const p of plans) {
    const act = p.actionability
    const tradable = act?.tradable !== false
    const actionable = canOpen && tradable
    rows.push({
      key: `p-${p.code}`, kind: 'plan', code: p.code, name: p.name,
      word: `${actionable ? '建仓建议' : canOpen ? '建仓观察' : '计划观察'} · ${p.stance || '计划'}`,
      tone: actionable ? 'up' : 'amber',
      chg: p.chg,
      levels: [
        { k: '买点', v: `${p.entry.zone[0]}–${p.entry.zone[1]}` },
        { k: '止损', v: `${p.stop.price}`, tone: 'down' },
        { k: '目标', v: `${p.target.t1}/${p.target.t2}` },
        { k: '盈亏比', v: p.rr != null ? p.rr.toFixed(1) : '—' },
        ...(canOpen ? [{ k: '仓', v: `${Math.round((p.size?.pct ?? 0) * 100)}%` }] : []),
      ],
      note: [p.stance_reason, act && !tradable ? act.next_day_note : ''].filter(Boolean).join(' · '),
    })
  }

  // 时段结论（slot_conclusion）优先：它是结合当下 playbook / 门控 / 量能的结论，
  // 比 action.windows 的通用规则清单更贴近「此刻该做什么」。
  const constraint = (action?.slot_conclusion?.do ?? win?.do ?? []).slice(0, 2)

  return (
    <section className="pjudge">
      <header className="pj-head">
        <b>当前时段 · {label} 的具体判断</b>
        <span className="faint">
          {rows.length > 0
            ? `${rows.filter((r) => r.kind === 'hold').length} 条持仓处置 · ${rows.filter((r) => r.kind === 'plan').length} 条${canOpen ? '建仓建议' : '计划观察'}`
            : '此刻没有持仓/计划 · 按上面的时段约束执行'}
        </span>
        <span className="grow" />
        {pb && (
          <span className={`pj-pb ${canOpen ? 'up' : 'amber'}`}>
            今日动作：{pb.action_label || pb.action} · {canOpen ? `可开新仓 ${pb.new_positions?.count ?? 0} 只` : '不开新仓'}
          </span>
        )}
        <span className="faint">点一行看个股分时</span>
      </header>

      {rows.length > 0 ? (
        <div className="pj-list">
          {rows.map((r) => (
            <div
              key={r.key}
              className={`pj-row ${r.tone}`}
              role="button"
              tabIndex={0}
              title="打开该标的个股分时"
              onClick={() => useFocus.getState().openStock(r.code, r.name)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  useFocus.getState().openStock(r.code, r.name)
                }
              }}
            >
              <span className={`pj-word ${r.tone}`}>{r.word}</span>
              <span className="pj-name">{r.name}<em>{r.code}</em></span>
              {r.chg != null && (
                <span className={`pj-chg ${r.chg >= 0 ? 'up' : 'down'}`}>{pct(r.chg)}</span>
              )}
              <span className="pj-levels">
                {r.levels.map((l) => (
                  <span className="pj-lv" key={l.k}><i>{l.k}</i><b className={l.tone}>{l.v}</b></span>
                ))}
              </span>
              <span className="pj-note" title={r.note}>{r.note}</span>
            </div>
          ))}
        </div>
      ) : (
        <div className="pj-empty">
          {constraint.length > 0
            ? constraint.map((c) => <span key={c}>· {c}</span>)
            : <span>此刻没有持仓 / 计划，也没有额外的时段约束。</span>}
        </div>
      )}

      {rows.length > 0 && constraint.length > 0 && (
        <div className="pj-constraint">
          <span className="k">本时段结论</span>
          {constraint.map((c) => <span className="c" key={c}>· {c}</span>)}
        </div>
      )}
      {/* 观测数据兜底：data 只用于无行时给宽度参考 */}
      {rows.length === 0 && (
        <div className="pj-constraint faint">
          <span>涨 {data.market.breadth.up} / 跌 {data.market.breadth.down} · 涨停 {data.market.breadth.limit_up} · 跌停 {data.market.breadth.limit_down}</span>
        </div>
      )}
    </section>
  )
}
