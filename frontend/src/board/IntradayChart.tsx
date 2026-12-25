/**
 * 分时图（个股模式默认页签）：价格线 + 均价线 + 昨收零轴 + 成交量 + 十字光标。
 *
 * 照主流交易软件的分时习惯：
 *   - 横轴固定 240 分钟（09:30–11:30 / 13:00–15:00 折成两段），半天数据只画左半边，
 *     不把上午的数据拉伸到整屏（这是"看起来像暴跌"的经典成因）；
 *   - 昨收为虚线零轴，分时线在轴上方红、下方绿；
 *   - 均价线（VWAP）用琥珀色，能一眼看出"现在是否站在均价之上"；
 *   - 鼠标横移出十字光标 + 浮层（时间 / 价格 / 均价 / 分钟量），不在图上堆文字。
 *
 * 数据：`/api/v2/stock/{code}` 的 `intraday[]` 或 `/api/v2/iv/chart/{code}?period=1` 的 `bars[]`。
 * 两者字段名不同（p/avg/v 与 c/avg/v），所以这里用归一后的 `Point` 数组输入。
 */

import { useId, useMemo, useState } from 'react'
import { useSize } from './useSize'
import { palette } from '../theme'
import type { FocusKeySegment } from './focusChartModel'

export interface IntradayP {
  t: string
  p: number
  avg: number
  v: number
}

const PAD = { t: 14, r: 56, b: 16, l: 6 }
const SESSION = 240
/** 09:20 在竞价段内的占比：09:15→09:25 共 10 分钟，前 5 分钟可撤单 */
const SPLIT = 0.5

function slotOf(t: string): number {
  const [hh, mm] = t.split(':').map(Number)
  if (!Number.isFinite(hh) || !Number.isFinite(mm)) return 0
  const mins = hh * 60 + mm
  const slot = mins < 780 ? mins - 570 : 120 + (mins - 780)
  return Math.max(0, Math.min(SESSION, slot))
}

export interface AuctionTick { t: string; price: number; matched: number; unmatched: number }

/** 区间规则标注（来自 /api/v2/iv/chart 的 iv_marks，1 分钟粒度索引） */
export interface IvMark {
  iv_code: string
  iv_idx: number
  x0: number
  x1: number
  rule_id: string
  rule_name: string
  direction: string
  evidence_level: string
  strength: number
  basis: string
  z_pts: number | null
  close_pos: number | null
  confirm?: string[]
  falsify?: string[]
}

const DIR_FILL: Record<string, string> = {
  bullish: 'rgba(224, 84, 84, .10)',
  bearish: 'rgba(74, 168, 110, .10)',
  faking: 'rgba(190, 110, 210, .14)',
  neutral: 'rgba(140, 148, 160, .08)',
}
const DIR_EDGE: Record<string, string> = {
  bullish: 'rgba(224, 84, 84, .55)',
  bearish: 'rgba(74, 168, 110, .55)',
  faking: 'rgba(190, 110, 210, .65)',
  neutral: 'rgba(140, 148, 160, .45)',
}

export function IntradayChart({
  points,
  preClose,
  height = 320,
  showVolume = true,
  auction,
  ivMarks,
  onPickMark,
  highlight,
}: {
  points: IntradayP[]
  preClose?: number
  height?: number
  showVolume?: boolean
  /** 集合竞价逐笔（09:15–09:25）：有就画在分时前面 */
  auction?: AuctionTick[]
  /**
   * 区间规则标注（scanner 在该区间边界给这只票的规则命中）。
   * 索引是 **1 分钟 bar 序号**，与 points 的粒度一致；
   * 其它周期由调用方负责换算成分钟序号。
   */
  ivMarks?: IvMark[]
  onPickMark?: (m: IvMark | null) => void
  /** 关键线段：用半透明底带 + 加粗价格线标出关注理由对应的时间窗。 */
  highlight?: Pick<FocusKeySegment, 'start' | 'end' | 'label'> | null
}) {
  const { ref, w } = useSize<HTMLDivElement>()
  const gradId = `id-area-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const [hover, setHover] = useState<number | null>(null)
  /** 竞价区的悬停索引（与分时的 hover 分开）*/
  const [aHover, setAHover] = useState<number | null>(null)
  /** 选中的规则区间（点色带切换） */
  const [picked, setPicked] = useState<string>('')

  // 规则区间按 iv_code 合并成色带：同区间多条规则不叠成一团，
  // 但**条数保留**（右上角 `·N`），点开才是那 N 条的明细。
  const bands = useMemo(() => {
    const m = new Map<string, { code: string; x0: number; x1: number; dirs: string[]; marks: IvMark[] }>()
    for (const mk of ivMarks ?? []) {
      const cur = m.get(mk.iv_code) || { code: mk.iv_code, x0: mk.x0, x1: mk.x1, dirs: [], marks: [] }
      cur.x0 = Math.min(cur.x0, mk.x0)
      cur.x1 = Math.max(cur.x1, mk.x1)
      cur.dirs.push(mk.direction)
      cur.marks.push(mk)
      m.set(mk.iv_code, cur)
    }
    const rank = (d: string) => (d === 'faking' ? 3 : d === 'bearish' ? 2 : d === 'bullish' ? 1 : 0)
    return [...m.values()].map((v) => ({ ...v, dir: [...v.dirs].sort((a, b) => rank(b) - rank(a))[0] || 'neutral' }))
  }, [ivMarks])

  const geo = useMemo(() => {
    const data = points.filter((d) => Number.isFinite(d.p) && d.p > 0)
    if (data.length < 2 || w < 80 || height < 80) return null
    const base = preClose && preClose > 0 ? preClose : data[0].p
    const prices = data.map((d) => d.p)
    const avg = data.map((d) => d.avg).filter((x) => Number.isFinite(x) && x > 0)
    const lo = Math.min(base, ...prices, ...avg) * 0.998
    const hi = Math.max(base, ...prices, ...avg) * 1.002
    const span = hi - lo || 1
    const volH = showVolume ? Math.round((height - PAD.t - PAD.b) * 0.22) : 0
    const priceH = height - PAD.t - PAD.b - volH
    const plotW = Math.max(10, w - PAD.l - PAD.r)
    // 竞价区：只在其有数据时占位（历史日没有逐笔，就不占宽度）
    const auc = (auction ?? []).filter((a) => Number.isFinite(a.price) && a.price > 0)
    const AUCTION_W = auc.length > 1 ? Math.min(92, Math.max(44, plotW * 0.11)) : 0
    const sessionW = Math.max(10, plotW - AUCTION_W)
    const bw = sessionW / SESSION
    const axOf = (i: number) =>
      PAD.l + (auc.length > 1 ? (i / (auc.length - 1)) * AUCTION_W : 0)
    const maxVol = Math.max(...data.map((d) => d.v), 1)
    const xOf = (i: number) => PAD.l + AUCTION_W + slotOf(data[i].t) * bw
    const yOf = (p: number) => PAD.t + (1 - (p - lo) / span) * priceH
    const vOf = (v: number) => (v / maxVol) * volH
    // 09:20 是可撤单/不可撤单的分界：找到第一笔 >= 09:20 的下标
    const aucSplit = auc.findIndex((a) => a.t >= '09:20:00')
    const maxMatched = Math.max(1, ...auc.map((a) => a.matched))
    return { data, base, lo, hi, span, plotW, priceH, volH, xOf, yOf, vOf, bw,
             auc, AUCTION_W, axOf, sessionW, aucSplit, maxMatched }
  }, [points, preClose, w, height, auction])

  if (!geo) {
    return (
      <div ref={ref} style={{ width: '100%', height }}>
        <div className="cmp-empty">暂无分时数据（该交易日没有逐笔/分时记录）</div>
      </div>
    )
  }

  const { data, base, hi, lo, plotW, priceH, volH, xOf, yOf, vOf, bw, auc, AUCTION_W, axOf, aucSplit, maxMatched } = geo
  const auctionW = AUCTION_W
  const last = data[data.length - 1]
  const up = last.p >= base
  const lineColor = up ? palette.up : palette.down
  const pricePts = data.map((d, i) => `${xOf(i).toFixed(1)},${yOf(d.p).toFixed(1)}`).join(' ')
  const avgPts = data.map((d, i) => `${xOf(i).toFixed(1)},${yOf(d.avg || d.p).toFixed(1)}`).join(' ')
  const areaPts = `${xOf(0).toFixed(1)},${(PAD.t + priceH).toFixed(1)} ${pricePts} ${xOf(data.length - 1).toFixed(1)},${(PAD.t + priceH).toFixed(1)}`
  const pctOf = (p: number) => ((p - base) / base) * 100
  const hoverP = hover !== null ? data[hover] : null
  const focusBand = (() => {
    if (!highlight) return null
    const a = data.findIndex((d) => d.t === highlight.start)
    const b = data.findIndex((d) => d.t === highlight.end)
    if (a < 0 || b < 0 || a === b) return null
    const loI = Math.min(a, b)
    const hiI = Math.max(a, b)
    return { loI, hiI }
  })()

  return (
    <div
      ref={ref}
      className="intraday"
      style={{ height }}
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect()
        const localX = e.clientX - rect.left
        // 竞价区：单独处理（它的横轴不是分钟 slot）
        if (auctionW > 0 && localX >= PAD.l && localX <= PAD.l + auctionW && auc.length > 1) {
          const t = (localX - PAD.l) / auctionW
          setAHover(Math.max(0, Math.min(auc.length - 1, Math.round(t * (auc.length - 1)))))
          setHover(null)
          return
        }
        setAHover(null)
        const x = localX - PAD.l - auctionW
        const slot = Math.round(x / bw)
        let best = 0
        let bestD = Infinity
        data.forEach((d, i) => {
          const dd = Math.abs(slotOf(d.t) - slot)
          if (dd < bestD) { bestD = dd; best = i }
        })
        setHover(best)
      }}
      onMouseLeave={() => { setHover(null); setAHover(null) }}
    >
      <svg width={w} height={height} style={{ display: 'block' }}>
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={lineColor} stopOpacity="0.2" />
            <stop offset="100%" stopColor={lineColor} stopOpacity="0" />
          </linearGradient>
        </defs>

        {/* 网格 + 右轴百分比 */}
        {[1, 0.5, 0, -0.5, -1].map((f) => {
          const price = base * (1 + (f * (hi - base > base - lo ? hi - base : base - lo)) / base)
          const y = yOf(price)
          if (y < PAD.t - 2 || y > PAD.t + priceH + 2) return null
          return (
            <g key={f}>
              <line x1={PAD.l} x2={PAD.l + plotW} y1={y} y2={y}
                stroke={f === 0 ? 'rgba(148,163,184,.45)' : '#151d29'}
                strokeDasharray={f === 0 ? '4 4' : undefined} />
              <text x={PAD.l + plotW + 6} y={y + 3.5} fontSize={10}
                fontFamily="monospace" fill={f === 0 ? '#94a3b8' : pctOf(price) >= 0 ? palette.up : palette.down}>
                {pctOf(price) >= 0 ? '+' : ''}{pctOf(price).toFixed(2)}%
              </text>
              <text x={PAD.l + plotW + 6} y={y + 14} fontSize={9.5} fontFamily="monospace" fill="#4b5768">
                {price.toFixed(2)}
              </text>
            </g>
          )
        })}

        {/* 时段分隔 */}
        {[120].map((slot) => (
          <line key={slot} x1={PAD.l + AUCTION_W + slot * bw} x2={PAD.l + AUCTION_W + slot * bw} y1={PAD.t}
            y2={PAD.t + priceH + volH} stroke="#1b2431" strokeDasharray="2 4" />
        ))}

        {/* 集合竞价段（09:15–09:25）：底色略深 + 逐笔价格 + 09:30 分隔线 */}
        {AUCTION_W > 0 && (
          <g>
            {/* 分段底色：左=可撤单(09:15–09:20)，右=不可撤单(09:20–09:25) */}
            <rect x={PAD.l} y={PAD.t} width={AUCTION_W * SPLIT} height={priceH + volH}
              fill="rgba(63,169,255,.05)" />
            <rect x={PAD.l + AUCTION_W * SPLIT} y={PAD.t} width={AUCTION_W * (1 - SPLIT)}
              height={priceH + volH} fill="rgba(245,181,61,.06)" />
            {aucSplit > 0 && (
              <>
                <line x1={PAD.l + AUCTION_W * SPLIT} x2={PAD.l + AUCTION_W * SPLIT}
                  y1={PAD.t} y2={PAD.t + priceH + volH}
                  stroke="rgba(245,181,61,.45)" strokeDasharray="2 3" />
                {AUCTION_W >= 70 && (
                  <>
                    <text x={PAD.l + 2} y={PAD.t + 20} fontSize={8} fill="#6b7d94">可撤单</text>
                    <text x={PAD.l + AUCTION_W * SPLIT + 2} y={PAD.t + 20} fontSize={8} fill="#b08d4a">不可撤</text>
                  </>
                )}
              </>
            )}

            {/* 累计撮合量：阶梯线（累计值，不与分钟量共用尺度） */}
            <polyline
              points={auc.map((a, i) => {
                const y = PAD.t + priceH + volH - (a.matched / maxMatched) * volH * 0.9
                return `${axOf(i).toFixed(1)},${y.toFixed(1)}`
              }).join(' ')}
              fill="none" stroke="rgba(63,169,255,.55)" strokeWidth={1}
              strokeLinejoin="round" />
            <text x={PAD.l + 2} y={PAD.t + priceH + 10} fontSize={8} fill="#4b6685">撮合</text>
            <polyline
              points={auc.map((a, i) => `${axOf(i).toFixed(1)},${yOf(a.price).toFixed(1)}`).join(' ')}
              fill="none" stroke="rgba(148,163,184,.85)" strokeWidth={1.1}
              strokeLinejoin="round" opacity={0.9} />
            {/* 09:25 最后一笔 → 09:30 开盘：一线相连，看得出高开后是接着走还是被打回 */}
            <line
              x1={axOf(auc.length - 1)} y1={yOf(auc[auc.length - 1].price)}
              x2={xOf(0)} y2={yOf(data[0].p)}
              stroke="rgba(148,163,184,.55)" strokeWidth={1} strokeDasharray="2 2" />
            <line x1={PAD.l + AUCTION_W} x2={PAD.l + AUCTION_W}
              y1={PAD.t} y2={PAD.t + priceH + volH} stroke="#1f2a38" />
            <text x={PAD.l + 3} y={PAD.t + 10} fontSize={9} fill="#5b6b80">竞价</text>
          </g>
        )}

        {/* 关键线段底带：来自关注信号的辅助证据，不参与后端关注评分。 */}
        {focusBand && highlight && (
          <g>
            <rect
              x={xOf(focusBand.loI)}
              y={PAD.t}
              width={Math.max(2, xOf(focusBand.hiI) - xOf(focusBand.loI))}
              height={priceH + volH}
              fill="rgba(56,189,248,.075)"
              stroke="rgba(56,189,248,.32)"
              strokeDasharray="3 3"
            />
          </g>
        )}

        {/* 规则色带：scanner 在每个区间边界对这只票给出的规则命中。
            画成半透明底 + 顶部标签，不遮挡价格线；点一下切换选中。 */}
        {bands.map((b) => {
          const x = PAD.l + auctionW + b.x0 * bw
          const wd = Math.max(bw, (b.x1 - b.x0 + 1) * bw)
          const on = picked === b.code
          return (
            <g key={b.code} style={{ cursor: 'pointer' }}
              onClick={(e) => {
                e.stopPropagation()
                const next = picked === b.code ? '' : b.code
                setPicked(next)
                onPickMark?.(next ? b.marks[0] : null)
              }}>
              <rect x={x} y={PAD.t} width={wd} height={priceH + volH}
                fill={DIR_FILL[b.dir]}
                stroke={on ? DIR_EDGE[b.dir] : 'transparent'} strokeWidth={on ? 1.5 : 0} />
              <rect x={x} y={0} width={wd} height={PAD.t - 2} fill={DIR_EDGE[b.dir]}
                opacity={on ? 0.95 : 0.5} rx={2} />
              <text x={x + 2} y={PAD.t - 5} fontSize={9} fill="#f2f4f7"
                style={{ pointerEvents: 'none' }}>
                {b.code}{b.marks.length > 1 ? `·${b.marks.length}` : ''}
              </text>
            </g>
          )
        })}

        {/* 分时 + 均价 */}
        <polygon points={areaPts} fill={`url(#${gradId})`} />
        <polyline points={pricePts} fill="none" stroke={lineColor} strokeWidth={1.4}
          strokeLinejoin="round" strokeLinecap="round" />
        {focusBand && (
          <>
            <polyline
              points={data.slice(focusBand.loI, focusBand.hiI + 1)
                .map((d, j) => `${xOf(focusBand.loI + j).toFixed(1)},${yOf(d.p).toFixed(1)}`)
                .join(' ')}
              fill="none" stroke="#38bdf8" strokeWidth={2.4}
              strokeLinejoin="round" strokeLinecap="round" opacity={0.95}
            />
            {[focusBand.loI, focusBand.hiI].map((i) => (
              <circle key={i} cx={xOf(i)} cy={yOf(data[i].p)} r={2.8} fill="#38bdf8" stroke="#0b121b" strokeWidth={1} />
            ))}
          </>
        )}
        <polyline points={avgPts} fill="none" stroke={palette.pending} strokeWidth={1}
          strokeLinejoin="round" opacity={0.85} />

        {/* 成交量 */}
        {showVolume && data.map((d, i) => {
          const prev = data[i - 1]
          const vUp = !prev || d.p >= prev.p
          const hh = Math.max(0.8, vOf(d.v))
          return (
            <rect key={d.t + i} x={xOf(i) - Math.max(0.6, bw * 0.3)} width={Math.max(1, bw * 0.6)}
              y={height - PAD.b - hh} height={hh}
              fill={vUp ? palette.up : palette.down} opacity={0.42} />
          )
        })}

        {/* 横轴时间：竞价段左端标 09:15，右端（分隔线）标 09:30 */}
        {AUCTION_W === 0 && (
          <text x={PAD.l + 2} y={height - 3} fontSize={8.5} fill="#3f4c5f">
            无竞价逐笔
          </text>
        )}
        {AUCTION_W > 0 && (
          <>
            <text x={PAD.l} y={height - 3} fontSize={9.5} fill="#5b6b80" fontFamily="monospace">
              09:15
            </text>
            <text x={PAD.l + AUCTION_W} y={height - 3} fontSize={9.5} fill="#5b6b80"
              fontFamily="monospace" textAnchor="middle">
              09:30
            </text>
          </>
        )}
        {[
          // 有竞价段时，会话区从分隔线开始，所以 09:30 已单独标注，这里只标中段与收盘
          { slot: 0, label: AUCTION_W > 0 ? '' : '09:30', anchor: 'start' },
          { slot: 120, label: '11:30/13:00', anchor: 'middle' },
          { slot: 240, label: '15:00', anchor: 'end' },
        ].filter((m) => m.label).map((m) => (
          <text key={m.label} x={PAD.l + AUCTION_W + m.slot * bw} y={height - 3} fontSize={10}
            fill="#5b6b80" fontFamily="monospace" textAnchor={m.anchor as 'start' | 'middle' | 'end'}>
            {m.label}
          </text>
        ))}

        {/* 竞价区的悬停标记 */}
        {aHover !== null && auc[aHover] && (
          <g>
            <line x1={axOf(aHover)} x2={axOf(aHover)} y1={PAD.t} y2={height - PAD.b}
              stroke="rgba(148,163,184,.5)" />
            <circle cx={axOf(aHover)} cy={yOf(auc[aHover].price)} r={2.6} fill="#cbd5e1" />
          </g>
        )}

        {/* 十字光标 */}
        {hover !== null && hoverP && (
          <g>
            <line x1={xOf(hover)} x2={xOf(hover)} y1={PAD.t} y2={height - PAD.b} stroke="rgba(148,163,184,.45)" />
            <line x1={PAD.l} x2={PAD.l + plotW} y1={yOf(hoverP.p)} y2={yOf(hoverP.p)} stroke="rgba(148,163,184,.3)" />
            <circle cx={xOf(hover)} cy={yOf(hoverP.p)} r={2.6} fill={lineColor} />
          </g>
        )}
      </svg>

      {aHover !== null && auc[aHover] && (
        <div className="intraday-tip" style={{ left: Math.min(w - 150, axOf(aHover) + 8), top: 26 }}>
          <div className="d">竞价 {auc[aHover].t}</div>
          <div className="row"><span>价</span>
            <b className={auc[aHover].price >= base ? 'up' : 'down'}>{auc[aHover].price.toFixed(2)}</b></div>
          <div className="row"><span>幅</span>
            <b className={pctOf(auc[aHover].price) >= 0 ? 'up' : 'down'}>
              {pctOf(auc[aHover].price) >= 0 ? '+' : ''}{pctOf(auc[aHover].price).toFixed(2)}%
            </b></div>
          <div className="row"><span>撮合</span><b>{auc[aHover].matched.toLocaleString()}</b></div>
          <div className="row"><span>未匹配</span>
            <b className={auc[aHover].unmatched >= 0 ? 'up' : 'down'}>{auc[aHover].unmatched}</b></div>
        </div>
      )}

      {hover !== null && hoverP && (
        <div className="intraday-tip" style={{ left: Math.min(w - 150, xOf(hover) + 8) }}>
          <div className="d">{hoverP.t}</div>
          <div className="row"><span>价</span><b className={hoverP.p >= base ? 'up' : 'down'}>{hoverP.p.toFixed(2)}</b></div>
          <div className="row"><span>均</span><b>{hoverP.avg.toFixed(2)}</b></div>
          <div className="row"><span>幅</span><b className={pctOf(hoverP.p) >= 0 ? 'up' : 'down'}>
            {pctOf(hoverP.p) >= 0 ? '+' : ''}{pctOf(hoverP.p).toFixed(2)}%
          </b></div>
          <div className="row"><span>量</span><b>{(hoverP.v / 100).toFixed(2)}万</b></div>
        </div>
      )}

      <div className="intraday-legend">
        <span><i style={{ background: lineColor }} />分时 {last.p.toFixed(2)}</span>
        <span><i style={{ background: palette.pending }} />均价 {last.avg.toFixed(2)}</span>
        {auc.length > 1 && (
          <span><i style={{ background: '#94a3b8' }} />竞价 {auc[auc.length - 1].price.toFixed(2)}</span>
        )}
        <span className="faint">昨收 {base.toFixed(2)}</span>
      </div>
    </div>
  )
}
