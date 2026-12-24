/**
 * 观察池（看板左栏，240px，常驻可收起）。
 *
 * ## 为什么重排
 *
 * 旧左栏 300px 里每只票占两行 22px + 子行 14px，一屏只放得下 11 条；
 * 而它承担的其实只有两个动作：**扫一眼强弱**、**点进去看分时/日K**。
 *
 * 重排原则：
 *   - 一行一票、两行 36px：`名称 [角色]  涨跌` / `代码 · 额 · 止损位`；
 *   - L2 题材线只展开「龙头 + 中军」（其余折叠成 `+n`），因为盯盘时真正
 *     要看的是"谁在带头、中军跟不跟"；
 *   - 宽度 240（≥1920 自动 280），点 `«` 可收起到 48px 图标条；
 *   - 点击整行 → 主舞台切到该票（PR2 接主图，PR1 先打开核验面板）。
 */

import { useEffect, useState } from 'react'
import type { Bootstrap, ThemeLine, WatchItem } from '../types'
import { pct, toneOf } from '../format'
import { WatchListCard } from '../components/WatchListCard'
import { prefetchStocks } from './useStockCache'

/**
 * 题材线的「待确认」提示（每线最多 1 枚，依据放 title，不在紧凑行里重复两枚标签）：
 *  - stability=null 是"历史不足/未算出"，不是 0 分 —— 不因此单独打「待确认」；
 *  - low_confidence（低凝聚）与 stability<0.5（稳定性不足）合并成一个提示；
 *  - 只有 low_confidence 成立 / 稳定性真的 <0.5 才显示，null 不再被 `?? 0` 误伤。
 */
function lineConfidenceHint(ln: ThemeLine): { label: string; title: string } | null {
  const lowCohesion = ln.low_confidence === true
  const weakStability = typeof ln.stability === 'number' && Number.isFinite(ln.stability) && ln.stability < 0.5
  if (!lowCohesion && !weakStability) return null
  const reasons: string[] = []
  if (lowCohesion) reasons.push(`低凝聚（凝聚 ${ln.cohesion.toFixed(2)}）`)
  if (weakStability) reasons.push(`稳定性不足（${ln.stability!.toFixed(2)}）`)
  else if (ln.stability == null) reasons.push('稳定性样本不足')
  const note = ln.stability_note?.trim()
  return {
    label: '待确认',
    title: `待确认：${reasons.join(' · ')}${note ? `。${note}` : ''}`,
  }
}

function Row({
  code, name, chg, chgLabel, sub, role, roleTone, active, onClick, title,
}: {
  code: string
  name: string
  chg?: number
  /** 行情字段缺失时的真实状态标签（例如涨停），不伪造 0.00% */
  chgLabel?: string
  sub?: React.ReactNode
  role?: string
  roleTone?: 'lu' | 'warn'
  active?: boolean
  onClick?: () => void
  title?: string
}) {
  const shownChg = chgLabel ?? (chg === undefined || chg === null ? '' : pct(chg))
  const chgTone = chgLabel === '涨停' ? 'up' : chg === undefined || chg === null || chgLabel ? '' : toneOf(chg)
  return (
    <button type="button" className={`wrow${active ? ' on' : ''}`} onClick={onClick} title={title}>
      <span className="l1">
        <span className="nm">{name}</span>
        {role && <span className={`role ${roleTone ?? ''}`}>{role}</span>}
      </span>
      <span className={`px ${chgTone}`}>
        {shownChg}
      </span>
      <span className="l2">
        <span>{code}</span>
        {sub}
      </span>
    </button>
  )
}

function GroupHead({ label, extra }: { label: string; extra?: string }) {
  return (
    <div className="grp-h">
      <b>{label}</b>
      <span className="ln" />
      {extra && <span className="grp-extra">{extra}</span>}
    </div>
  )
}

export function WatchPoolRail({
  data,
  watchItems,
  watchLimit,
  onOpenStock,
  onRemoveWatch,
  activeCode,
}: {
  data: Bootstrap
  watchItems: WatchItem[]
  watchLimit: number
  onOpenStock: (code: string, name: string) => void
  onRemoveWatch: (code: string) => void
  activeCode?: string
}) {
  const { watchlist, alerts } = data
  // L1 只画指数：涨跌停 / 两市成交是顶栏的读数，不在观察池里再念一遍
  // （兼容旧快照：仍带 kind=metric 的 breadth / amount 条目在 UI 侧过滤掉）。
  const l1 = watchlist.L1.filter((it) => it.kind === 'index')
  const alertCodes = new Set(alerts.filter((a) => a.code).map((a) => a.code))
  const tl = data.market.theme_lines
  const lines = (tl?.available ? tl.lines : []) || []
  // 只看龙头：线多的时候（>3 条）默认开启，一屏内保住自选与持仓
  const [onlyLeaders, setOnlyLeaders] = useState(() => lines.length > 3)
  const [sortBy, setSortBy] = useState<'hot' | 'chg' | 'stable'>('hot')
  // 排序只影响展示顺序：后端给的原始顺序仍作为并列时的次序
  const sortedLines = [...lines].sort((a, b) => {
    if (sortBy === 'chg') return b.chg - a.chg
    if (sortBy === 'stable') return (b.stability ?? 0) - (a.stability ?? 0)
    return b.limit_up_n - a.limit_up_n || b.chg - a.chg
  })
  /**
   * theme_lines.roles 的龙头行情在当前快照里可能是 0/0（与 members 里的真实涨幅矛盾）。
   * 同一份 bootstrap 的 members / market.leaders / watchlist.L2 带真实报价，按代码补全；
   * 补不到时显示「涨停」或「—」，绝不把缺失报价伪装成 +0.00%。
   */
  const quoteByCode = new Map<string, { chg: number; amount_yi?: number }>()
  const remember = (code: string, chg: number | null | undefined, amount?: number | null) => {
    if (!code || typeof chg !== 'number' || !Number.isFinite(chg) || chg === 0) return
    quoteByCode.set(code, { chg, amount_yi: typeof amount === 'number' ? amount : undefined })
  }
  for (const x of data.market.active_amount_leaders ?? data.market.leaders ?? []) {
    remember(x.code, x.chg, x.amount_yi)
  }
  for (const l of lines) for (const x of l.members ?? []) remember(x.code, x.chg, x.amount_yi)
  for (const x of watchlist.L2 ?? []) remember(x.code, x.chg, x.amount_yi)
  const [collapsedLines, setCollapsedLines] = useState<Record<string, boolean>>({})
  const toggleLine = (id: string) =>
    setCollapsedLines((prev) => ({ ...prev, [id]: !prev[id] }))
  // 观察池里露出的票（题材线龙头/中军）提前取日K：点进去就不用转圈
  const codes = lines.flatMap((l) => l.roles.filter((r) => r.role === '龙头' || r.role === '中军').map((r) => r.code)).join(',')
  useEffect(() => { prefetchStocks(codes.split(',').filter(Boolean)) }, [codes])

  return (
    <div className="grp watchpool-groups">
      <div className="grp watchpool-group">
        <GroupHead label="L1 大盘" />
        {l1.map((it) =>
          it.kind === 'index' ? (
            <Row key={it.code} code={it.code} name={it.name} chg={it.chg} sub={<span>{it.value}</span>} />
          ) : (
            <Row key={it.code} code={it.code} name={it.name} sub={<span>{it.value}</span>} />
          ),
        )}
      </div>

      <div className="grp-h">
        <b>L2 题材线</b>
        <span className="ln" />
        <button
          className={`wp-toggle${onlyLeaders ? ' on' : ''}`}
          onClick={() => setOnlyLeaders((v) => !v)}
          title={onlyLeaders ? '显示每条线的全部成员（线内龙头+中军）' : '只显示每条线的线内龙头，节省纵向空间'}
        >
          {onlyLeaders ? '只看线内龙头 ✓' : '全部成员'}
        </button>
        <select
          className="wp-sort"
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as 'hot' | 'chg' | 'stable')}
          title="题材线排序"
          aria-label="题材线排序"
        >
          <option value="hot">按涨停</option>
          <option value="chg">按涨幅</option>
          <option value="stable">按稳定性</option>
        </select>
      </div>
      {lines.length > 0 ? (
        sortedLines.map((ln) => {
          const lead = ln.roles.filter((r) => r.role === '龙头' || r.role === '中军')
          const rest = ln.roles.length - lead.length
          const hint = lineConfidenceHint(ln)
          return (
            <div className="grp watchpool-line" key={ln.line_id}>
              <button
                type="button"
                className="grp-h grp-h-clickable"
                title={`${ln.name} · 凝聚 ${ln.cohesion.toFixed(2)} · ${ln.stability_note}（点击折叠/展开）`}
                aria-expanded={!collapsedLines[ln.line_id]}
                onClick={() => toggleLine(ln.line_id)}
              >
                <span className="fold">{collapsedLines[ln.line_id] ? '▸' : '▾'}</span>
                <span
                  style={{
                    width: 7, height: 7, borderRadius: 2, display: 'inline-block',
                    background: ln.chg >= 0 ? 'var(--up)' : 'var(--down)', flex: '0 0 7px',
                  }}
                />
                <b>{ln.name}</b>
                <span className="ln" />
                <span className={`mono ${toneOf(ln.chg)}`}>{pct(ln.chg)}</span>
                {ln.limit_up_n > 0 && <span className="tline-lu">涨停{ln.limit_up_n}</span>}
                {ln.max_boards >= 2 && <span className="tline-boards">{ln.max_boards}板</span>}
                {hint && <span className="role warn" title={hint.title}>{hint.label}</span>}
              </button>
              {(collapsedLines[ln.line_id] ? [] : (onlyLeaders ? lead.filter((r) => r.role === '龙头') : lead)).map((r) => {
                const missingQuote = r.chg === 0 && (!r.amount_yi || r.amount_yi === 0)
                const quote = quoteByCode.get(r.code)
                const chg = missingQuote ? quote?.chg : r.chg
                const amount = missingQuote ? quote?.amount_yi : r.amount_yi
                const chgLabel = chg == null ? (r.is_limit_up ? '涨停' : '—') : undefined
                return (
                  <Row
                    key={`${ln.line_id}-${r.code}`}
                    code={r.code}
                    name={r.name}
                    chg={chg}
                    chgLabel={chgLabel}
                    role={r.role}
                    roleTone={r.is_limit_up ? 'lu' : undefined}
                    active={activeCode === r.code}
                    onClick={() => onOpenStock(r.code, r.name)}
                    title={`${r.reason}\n${alertCodes.has(r.code) ? '有告警 · ' : ''}点击看分时/日K`}
                    sub={
                      <>
                        <span>额 {typeof amount === 'number' && amount > 0 ? `${amount.toFixed(1)}亿` : '—'}</span>
                        {r.boards >= 2 && <span>{r.boards}板</span>}
                      </>
                    }
                  />
                )
              })}
              {rest > 0 && (
                <button
                  type="button"
                  className="wrow wrow-more"
                  onClick={() => onOpenStock(ln.leader?.code ?? '', ln.leader?.name ?? '')}
                >
                  <span className="l1">+{rest} 只同线（点看龙头）</span>
                </button>
              )}
            </div>
          )
        })
      ) : (
        watchlist.L2.map((it) => (
          <Row
            key={it.code}
            code={it.code}
            name={it.name}
            chg={it.chg}
            role={it.role_label ?? it.role}
            active={activeCode === it.code}
            onClick={() => onOpenStock(it.code, it.name)}
            sub={<span>{it.sector}</span>}
          />
        ))
      )}

      <div style={{ marginTop: 4 }}>
        <WatchListCard
          items={watchItems}
          limit={watchLimit}
          onOpenStock={onOpenStock}
          onRemove={(code) => onRemoveWatch(code)}
        />
      </div>
    </div>
  )
}
