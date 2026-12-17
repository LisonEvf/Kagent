/**
 * 看板模式（中图默认形态）：板块对比 / 大盘 / 资金流。
 *
 * 这一块回答的问题是"**今天谁在带头、谁在掉队、钱往哪去**"，不是"某只票现在多少"。
 * 后者交给个股模式（点一下就原位切过去）。
 *
 *   sector  → 一条题材线里 4 只票的归一化走势（龙头粗线），外加板块指数 0% 参考
 *   index   → 上证 / 深证 / 创业板 / 科创50 四条指数归一化对比 + 宽度条
 *   flow    → 第 1 行：主图对比；第 2 行：各票主力净流入条形
 *
 * 数据全部来自已有的 `api.stock()`（含 250 根日K）与 `market.theme_lines`，
 * 缓存走 `useStockCache`（同屏多处引用同一只票不会重复请求）。
 */

import { useEffect, useMemo, useState } from 'react'
import type { Bootstrap } from '../types'
import { pct, toneOf, yi } from '../format'
import { CompareChart, type Series } from './CompareChart'
import { prefetchStocks, useStock } from './useStockCache'
import { useFocus } from './useFocus'
import { MemberList } from './MemberList'
import { FlowBoard } from './FlowBoard'
import { HeatSpark } from './HeatSpark'
import { DayComparePanel } from './DayComparePanel'
import { useStore } from '../store/useStore'
import { AnchorLayer, pickAnchors, type AnchorSpec } from './AnchorLayer'

const SERIES_COLORS = ['#f6465d', '#f5a524', '#3fa9ff', '#b57bff', '#22c9a0', '#94a3b8']

const ROLE_WEIGHT: Record<string, number> = { 龙头: 0, 先锋: 1, 中军: 2, 跟风: 3 }

/**
 * ThemeRole 里没有「主力净额」（后端只给了涨跌 / 成交额 / 板数），
 * 所以下方的资金条先按**涨跌幅**示意强弱，标题里注明口径，不冒充资金流。
 * 真正的资金流在看板「资金流」模式里由 `/api/v2/stock` 的 flow 给出。
 */
function netOf(m: { chg: number }): number {
  return Number.isFinite(m.chg) ? m.chg : 0
}


/**
 * 结论条：这一屏除了"谁强"，还要回答"现在该做什么"。
 *
 * 数据全部来自已有字段：`action.playbook`（动作词/仓位上限/能否开新仓）
 * 与 `judgements`（挂起数、最近的下一个验证时点）。不新造任何规则。
 */
export function ActionBanner({ data }: { data: Bootstrap }) {
  const pb = useStore((s) => s.action)?.playbook
  const suspended = data.judgements.filter((j) => j.status === 'SUSPENDED')
  const nextCheck = [...suspended].map((j) => j.next_check).filter(Boolean).sort()[0] ?? data.phase.next_check
  const action = pb?.action_label ?? '等待判断'
  const tone = pb?.action === 'OPEN'
    ? 'up'
    : pb?.action === 'NO_TRADE' || pb?.action === 'HOLD_ONLY'
      ? 'down'
      : 'amber'
  return (
    <div className={`actbanner ${tone}`}>
      <span className="tag">今日动作</span>
      <b>{action}</b>
      {pb && (
        <>
          <span className="kv">总仓 ≤{Math.round(pb.max_total * 100)}%</span>
          <span className="kv">单票 ≤{Math.round(pb.new_positions.single_pct * 100)}%</span>
          <span className="kv">{pb.can_open_new ? `可开新仓 ${pb.new_positions.count} 只` : '不新开'}</span>
        </>
      )}
      <span className="grow" />
      <span className="kv">挂起 {suspended.length}</span>
      <span className="kv">下一验证 {nextCheck.slice(5, 16)}</span>
    </div>
  )
}

function useLineMembers(data: Bootstrap, lineId: string, linkedConcepts: string[] = []) {
  return useMemo(() => {
    const tl = data.market.theme_lines
    const lines = (tl?.available ? tl.lines : []) || []

    // ① 判断联动优先：按概念名找线（判断带 concepts、题材线按成员命名）
    if (linkedConcepts.length > 0) {
      const byName = lines.find((l) => linkedConcepts.some((c) => (l.name ?? '').includes(c)))
      if (byName) {
        const roles = [...(byName.roles ?? [])].sort(
          (a, b) => (ROLE_WEIGHT[a.role] ?? 9) - (ROLE_WEIGHT[b.role] ?? 9),
        )
        return { line: byName, members: roles.slice(0, 4), allLines: lines, linked: true }
      }
      // ② 退路：观察池里属于这些概念的票，拼成临时线（否则点了完全没反馈）
      const pool = (data.watchlist.L2 ?? []).filter((w) => w.sector && linkedConcepts.includes(w.sector))
      if (pool.length > 0) {
        const fake = {
          line_id: `concept:${linkedConcepts[0]}`,
          name: `${linkedConcepts[0]}（观察池 ${pool.length} 只）`,
          chg: pool.reduce((a, b) => a + (b.chg ?? 0), 0) / pool.length,
          limit_up_n: 0,
          amount_yi: pool.reduce((a, b) => a + (b.amount_yi ?? 0), 0),
          cohesion: 0,
          stability: 1,
          stability_note: '来自观察池的概念成员（题材线未切出该概念）',
          roles: pool.slice(0, 4).map((w, i) => ({
            code: w.code,
            name: w.name,
            role: (i === 0 ? '龙头' : i === 1 ? '先锋' : '跟风') as '龙头' | '先锋' | '中军' | '跟风',
            chg: w.chg ?? 0,
            amount_yi: w.amount_yi ?? 0,
            boards: 0,
            is_limit_up: false,
            mv_yi: 0,
            first_seal: '',
            reason: `观察池 · ${w.sector}`,
          })),
          leader: null,
        }
        return { line: fake as never, members: fake.roles, allLines: lines, linked: true }
      }
    }

    const line = lines.find((l) => l.line_id === lineId)
      ?? [...lines].sort((a, b) => b.limit_up_n - a.limit_up_n || b.chg - a.chg)[0]
    const roles = [...(line?.roles ?? [])].sort(
      (a, b) => (ROLE_WEIGHT[a.role] ?? 9) - (ROLE_WEIGHT[b.role] ?? 9),
    )
    return { line, members: roles.slice(0, 4), allLines: lines, linked: false }
  }, [data.market.theme_lines, data.watchlist.L2, lineId, linkedConcepts])
}

export function SectorBoard({ data, onDecide, onEvidence, decisions }: {
  data: Bootstrap
  onDecide: (j: Parameters<typeof pickAnchors>[0]["judgements"][number], a: "accept" | "doubt") => void
  onEvidence: (j: Parameters<typeof pickAnchors>[0]["judgements"][number]) => void
  decisions: Record<string, string>
}) {
  const { lineId, range } = useFocus()
  const linkedConcepts = useFocus((s) => s.linkedConcepts)
  const { line, members, allLines, linked } = useLineMembers(data, lineId, linkedConcepts)
  const setLine = useFocus((s) => s.setLine)
  const setRange = useFocus((s) => s.setRange)

  const codes = members.map((m) => m.code).join(',')
  // 预取整条线的日K（4 只）：进页面就发起，图表按到的先后依次点亮
  useEffect(() => { prefetchStocks(members.map((m) => m.code)) }, [codes])

  /**
   * ⚠ 这里**必须**以固定次数调用 hook。
   * 之前是 `members.map((m) => useStock(m.code))` —— 成员数一变（判断联动会从
   * 4 只题材线成员换成 3 只概念成员）hook 数量就变，React 直接抛
   * "Rendered more hooks than during the previous render"，整块看板白屏。
   * 现在固定 4 次，再用下标与 members 对齐。
   */
  const s0 = useStock(members[0]?.code)
  const s1 = useStock(members[1]?.code)
  const s2 = useStock(members[2]?.code)
  const s3 = useStock(members[3]?.code)
  const details = [s0, s1, s2, s3]
  // 成员 chip 悬停 → 对应曲线加粗、其它压暗
  const [hoverCode, setHoverCode] = useState<string | null>(null)
  // 概念线层级：默认只列每个概念的主组，子群按需展开
  const [showSubgroups, setShowSubgroups] = useState(false)
  const conceptLines = allLines.filter((l) => l.kind === 'concept')
  const marketLines = allLines.filter((l) => l.kind !== 'concept')
  const visibleConcept = useMemo(
    () => (showSubgroups ? conceptLines : conceptLines.filter((l) => l.primary !== false)),
    [conceptLines, showSubgroups],
  )
  const conceptCount = conceptLines.length

  const series: Series[] = members
    .map((m, i) => {
      const kline = details[i]?.kline ?? []
      return {
        key: m.code,
        label: m.role === '龙头' ? `${m.name}（龙头）` : `${m.name}（${m.role}）`,
        color: SERIES_COLORS[i % SERIES_COLORS.length],
        emphasis: hoverCode ? hoverCode === m.code : m.role === '龙头',
        // 子群成员用虚线：选择器里分开了主组/子群，图上也要能看出来
        dashed: Boolean(line?.sibling_of),
        faded: Boolean(hoverCode && hoverCode !== m.code),
        points: kline.slice(-30).map((k) => ({ d: k.d, v: k.c })),
      } satisfies Series
    })
    .filter((s) => s.points.length > 1)
  void codes

  const maxFlow = Math.max(
    1,
    ...members.map((m) => Math.abs(netOf(m))),
  )

  return (
    <>
      <div className="board-head">
        <span className="title">{line?.name ?? '主线'} · 个股对比</span>
        {line?.kind === 'concept' && (
          <span className="tag3 concept" title={`概念内共动线：${line.concept?.name ?? ''} 的成员在残差收益上聚类得出`}>
            概念
          </span>
        )}
        {linked && <span className="tag3" title="由判断卡关联的概念自动切换">判断联动</span>}
        <span className="faint">{members.length} 只 · 近 30 日归一</span>
        {line && (
          <>
            <span className={`mono ${toneOf(line.chg)}`}>{pct(line.chg)}</span>
            <span className="faint">涨停 {line.limit_up_n}</span>
            <span className="faint">凝聚 {line.cohesion.toFixed(2)}</span>
            <span className="faint">额 {yi(line.amount_yi)}</span>
            {line.heat != null && (
              <span
                className={`heat ${line.heat_trend ?? ''}`}
                title={line.heat_delta != null
                  ? `热度 ${line.heat.toFixed(1)}（较上次 ${line.heat_delta > 0 ? '+' : ''}${line.heat_delta}）`
                  : `热度 ${line.heat.toFixed(1)}（首次采样）`}
              >
                热度 {line.heat.toFixed(0)}
                {line.heat_trend === 'up' && <b>↑{Math.abs(line.heat_delta ?? 0).toFixed(0)}</b>}
                {line.heat_trend === 'down' && <b>↓{Math.abs(line.heat_delta ?? 0).toFixed(0)}</b>}
                {line.heat_hist && line.heat_hist.length > 2 && <HeatSpark values={line.heat_hist} />}
              </span>
            )}
            {line.low_confidence && <span className="tag3 warn">低凝聚</span>}
            {(line.stability ?? 0) < 0.5 && <span className="tag3 warn">题材待确认</span>}
          </>
        )}
        <span className="grow" />
        {allLines.length > 1 && (
          <>
            {line?.kind === 'concept' && <DayComparePanel date={useFocus.getState().reviewDay || data.meta.trade_date} />}
            {conceptCount > 0 && (
              <button
                className={`wp-toggle${showSubgroups ? ' on' : ''}`}
                onClick={() => setShowSubgroups((v) => !v)}
                title={showSubgroups ? '只显示每个概念的主组' : '展开每个概念下的子群'}
              >
                {showSubgroups ? '含子群' : '只看主组'}
              </button>
            )}
            <select
              className="line-sel"
              value={line?.line_id ?? ''}
              onChange={(e) => { setLine(e.target.value); useFocus.getState().setFilterLine(e.target.value) }}
              title="切换对比的题材线"
            >
              <optgroup label={`概念线（${visibleConcept.length}/${conceptCount}）`}>
                {visibleConcept.map((l) => (
                  <option key={l.line_id} value={l.line_id}>
                    {l.name}（{l.members?.length ?? l.codes?.length ?? 0} 只 · 涨停 {l.limit_up_n}
                    {l.heat != null ? ` · 热度 ${l.heat.toFixed(0)}` : ''}）
                  </option>
                ))}
              </optgroup>
              <optgroup label={`大盘结构（${marketLines.length}）`}>
                {marketLines.map((l) => (
                  <option key={l.line_id} value={l.line_id}>
                    {l.name}（涨停 {l.limit_up_n}）
                  </option>
                ))}
              </optgroup>
            </select>
          </>
        )}
      </div>

      <div className="chart-main">
        <AnchorOverlay data={data} members={members} onDecide={onDecide} onEvidence={onEvidence} decisions={decisions} />
        <CompareChart
          series={series}
          range={range}
          onRange={setRange}
          asOf={useFocus.getState().reviewDay || undefined}
          onSeriesHover={setHoverCode}
          empty="该题材线暂无可用日线数据"
          onPick={(code) => {
            const m = members.find((x) => x.code === code)
            if (m) useFocus.getState().openStock(m.code, m.name)
          }}
        />
      </div>

      {/* 成员清单：曲线只画 4 条，成员在这里看全 */}
      <MemberList
        roles={line?.members ?? members}
        total={line?.members?.length ?? members.length}
        onHover={setHoverCode}
        highlightCode={hoverCode}
      />

      <div className="flow-strip">
        <div className="fs-head">
          <span>个股强弱（涨跌幅%）</span>
          <span className="faint">点击条形切到该票</span>
        </div>
        <div className="fs-bars">
          {members.map((m) => (
            <div
              className="fs-row"
              key={m.code}
              onClick={() => useFocus.getState().openStock(m.code, m.name)}
              title={`${m.role} · 成交 ${yi(m.amount_yi)} · 涨跌 ${m.chg >= 0 ? '+' : ''}${m.chg.toFixed(2)}%`}
            >
              <span className="n">{m.name}</span>
              <span className="track">
                <i
                  className={netOf(m) >= 0 ? 'up' : 'down'}
                  style={{ width: `${(Math.abs(netOf(m)) / maxFlow) * 100}%` }}
                />
              </span>
              <b className={toneOf(netOf(m))}>
                {netOf(m) >= 0 ? '+' : ''}{netOf(m).toFixed(2)}
              </b>
            </div>
          ))}
        </div>
      </div>
    </>
  )
}

export function IndexBoard({ data }: { data: Bootstrap }) {
  const range = useFocus((s) => s.range)
  const setRange = useFocus((s) => s.setRange)
  const idx = data.market.indexes.slice(0, 4)
  const b = data.market.breadth
  const total = Math.max(1, b.up + b.down + b.flat)

  const series: Series[] = idx
    .filter((ix) => (ix.spark?.length ?? 0) > 1)
    .map((ix, i) => ({
      key: ix.code,
      label: ix.name,
      color: SERIES_COLORS[i % SERIES_COLORS.length],
      emphasis: i === 0,
      points: (ix.spark ?? []).map((v, j) => ({ d: `d${j}`, v })),
    }))

  return (
    <>
      <div className="board-head">
        <span className="title">大盘 · 指数对比</span>
        <span className="faint">近 20 日归一</span>
        <span className="grow" />
        <span className="faint">涨 {b.up} / 跌 {b.down} / 平 {b.flat}</span>
      </div>

      <div className="chart-main">
        <CompareChart series={series} range={range} onRange={setRange} empty="指数迷你走势不可用" />
      </div>

      <div className="flow-strip">
        <div className="fs-head"><span>市场宽度</span></div>
        <div className="breadth-bar">
          <i className="up" style={{ width: `${(b.up / total) * 100}%` }} />
          <i className="flat" style={{ width: `${(b.flat / total) * 100}%` }} />
          <i className="down" style={{ width: `${(b.down / total) * 100}%` }} />
        </div>
        <div className="breadth-kv">
          <span>上涨 <b className="up">{b.up}</b>（{Math.round((b.up / total) * 100)}%）</span>
          <span>涨停 <b className="up">{b.limit_up}</b></span>
          <span>跌停 <b className="down">{b.limit_down}</b></span>
          <span>中位 <b className={toneOf(b.median)}>{pct(b.median)}</b></span>
          <span className="grow" />
          <span>两市 <b>{yi(data.market.liquidity?.amount_yi)}</b> · {data.market.liquidity?.ratio?.toFixed(2)}x</span>
        </div>
      </div>
    </>
  )
}

/**
 * 看板模式的判断锚点：按题材线成员的强弱，把「准备动手 / 准备撤退」挂到最强的两个位置上。
 *
 * 位置是**示意图**而非价格坐标：个股对比图是归一化的多线图，判断本身又是"板块级"的，
 * 精确锚到某个价位是假精度。所以锚点固定在图的上半区（动手）/ 下半区（撤退），
 * 横向按成员顺序均分，并且**不遮挡图例与刻度**。
 */
function AnchorOverlay({
  data, members, onDecide, onEvidence, decisions,
}: {
  data: import('../types').Bootstrap
  members: Array<{ code: string; name: string; chg: number }>
  onDecide: (j: import('../types').Judgement, a: 'accept' | 'doubt') => void
  onEvidence: (j: import('../types').Judgement) => void
  decisions: Record<string, string>
}) {
  const n = Math.max(1, members.length)
  const slots = members.map((m, i) => ({ code: m.code, chg: m.chg, left: 30 + (i / n) * 40 }))
  const rated = data.judgements.filter((j) => j.status === 'SUSPENDED')

  // ① 方向明确的判断（ATTACK/DEFEND）→ 挂到最强的成员上（上方 / 下方半区）
  const up = pickAnchors(data, 'up', slots.map((s) => ({ ...s, top: 20 })))
  const down = pickAnchors(data, 'down', slots.map((s) => ({ ...s, top: 62 })))
  const used = new Set([...up, ...down].map((a) => a.j.id))

  // ② 其余挂起判断（现实里绝大多数是 OBSERVE）→ 按下一个验证时间排到图的上沿，
  //    只做"提醒"，不假装它锚在某个价位上。
  const rest: AnchorSpec[] = rated
    .filter((j) => !used.has(j.id))
    .sort((a, b) => (a.next_check ?? '').localeCompare(b.next_check ?? ''))
    .slice(0, 3)
    .map((j, i) => ({ j, left: 30 + (i / Math.max(1, Math.min(3, rated.length - used.size))) * 40, top: 10 }))

  const anchors: AnchorSpec[] = [...up, ...down, ...rest]
  if (!anchors.length) return null
  return (
    <AnchorLayer anchors={anchors} decisions={decisions} onDecide={onDecide} onEvidence={onEvidence} />
  )
}

/** 指数条：5 个指数一行带涨跌，替代原来的独立「大盘」页签 */
export function IndexStrip({ data }: { data: Bootstrap }) {
  const idx = data.market.indexes ?? []
  return (
    <div className="idxstrip">
      {idx.map((ix) => {
        const chg = ix.chg
        return (
          <span className="ixc" key={ix.code} title={`${ix.name} ${ix.code}${ix.no_quote ? ' · 暂无报价' : ''}`}>
            <span className="n">{ix.name}</span>
            <b className={chg == null ? 'na' : chg > 0 ? 'up' : chg < 0 ? 'down' : ''}>
              {chg == null ? '待开盘' : `${chg > 0 ? '+' : ''}${chg.toFixed(2)}%`}
            </b>
          </span>
        )
      })}
    </div>
  )
}

/** 合并视图：指数条 + 题材线成员曲线（原「大盘」「板块对比」两个页签的内容） */
export function CompareBoard({
  data, onDecide, onEvidence, decisions,
}: {
  data: Bootstrap
  onDecide: (j: import('../types').Judgement, a: import('../types').DecisionAction) => void
  onEvidence: (j: import('../types').Judgement) => void
  decisions: Record<string, import('../types').DecisionAction>
}) {
  return (
    <div className="cmpwrap">
      <IndexStrip data={data} />
      <SectorBoard data={data} onDecide={onDecide} onEvidence={onEvidence} decisions={decisions} />
      {/* 资金流（题材聚合）：页签删掉后挂在这里，默认收起，不抢图的面积 */}
      <FlowSection data={data} />
    </div>
  )
}

/** 折叠的「题材资金流」：原来在独立页签里，页签去掉后并入对比视图底部 */
function FlowSection({ data }: { data: Bootstrap }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="flowsec">
      <button className="flowsec-head" onClick={() => setOpen((v) => !v)}>
        <span className="caret">{open ? '▾' : '▸'}</span>
        <b>题材资金流</b>
        <span className="faint">按题材聚合的主力净额（点开看成员明细）</span>
      </button>
      {open && (
        <div className="flowsec-body">
          <FlowBoard data={data} />
        </div>
      )}
    </div>
  )
}
