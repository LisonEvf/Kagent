/**
 * 归一化走势图（看板主图 + 叠加对比共用）。
 *
 * ## 为什么要"归一化"
 *
 * 比较的是"谁强"而不是"谁贵"：璞泰来 40 元、北方华创 400 元，直接画原始价格
 * 只会得到一条贴顶线和一条贴底线。所以统一换成 **相对首日收盘的涨跌幅（%）**，
 * 零轴 = 起点，读法变成"从高点到低点谁跑得多"。
 *
 * ## 为什么不引图表库
 *
 * lightweight-charts 适合单标的 K 线 + 十字光标；这里是 2–6 条折线的对比，
 * 自绘 SVG 反而更可控（线宽不随容器拉伸、标签不模糊、首屏零初始化成本）。
 * 容器尺寸走 `useSize`，坐标全部用像素算。
 */

import { useMemo, useState } from 'react'
import { useSize } from './useSize'

export interface SeriesPoint { d: string; v: number }

export interface Series {
  key: string
  label: string
  color: string
  points: SeriesPoint[]
  /** 加粗高亮（当前选中的那只票 / 龙头） */
  emphasis?: boolean
  /** 被其它成员的悬停压暗 */
  faded?: boolean
  /** 子群用虚线，与主组区分 */
  dashed?: boolean
}

/** 两条线的差异小于这个（百分点）就没意义，直接用全零基线兜底 */
const MIN_SPAN = 0.4

const PAD = { t: 12, r: 52, b: 18, l: 6 }

type Range = 'day' | 'week' | 'month'

const RANGE_DAYS: Record<Range, number> = { day: 5, week: 10, month: 30 }
const RANGE_LABEL: Record<Range, string> = { day: '1日', week: '5日', month: '30日' }

export function CompareChart({
  series,
  empty = '暂无对比数据',
  onPick,
  marks,
  range = 'month',
  onRange,
  asOf,
  onSeriesHover,
}: {
  series: Series[]
  empty?: string
  onPick?: (key: string) => void
  /** 横轴上的重要日期（判断/计划标注） */
  marks?: Array<{ d: string; label: string; color: string }>
  /** 时间窗：1日（5 根）/ 5日 / 30日 */
  range?: Range
  onRange?: (r: Range) => void
  /** 回看：只画到该日期（含）。缺省=最新 */
  asOf?: string
  /** 悬停某条曲线（或图例）时回调 key，离开传 null */
  onSeriesHover?: (key: string | null) => void
}) {
  const { ref, w, h } = useSize<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const topBarH = isRangeBar(range, onRange) ? 22 : 0

  const geo = useMemo(() => {
    // 回看截断：先把晚于 asOf 的 bar 去掉，否则"正在回看"标题与图形对不上
    const base = asOf
      ? series.map((s) => ({ ...s, points: s.points.filter((p) => p.d <= asOf) }))
      : series
    const valid = base.filter((s) => s.points.length >= 2)
    if (!valid.length || w < 80 || h < 60) return null
    // 只取最近 N 根：默认 30 根（约一个交易月），日内视角看 5 根
    const nKeep = RANGE_DAYS[range]
    const trimmed = valid.map((s) => ({ ...s, points: s.points.slice(-nKeep) }))
    const allDates = [...new Set(trimmed.flatMap((s) => s.points.map((p) => p.d)))].sort()
    const idx = new Map(allDates.map((d, i) => [d, i]))
    const n = allDates.length

    const seriesPct = trimmed.map((s) => {
      const base = s.points[0].v
      return {
        ...s,
        vals: s.points.map((p) => ({
          i: idx.get(p.d) ?? 0,
          pct: base ? ((p.v - base) / base) * 100 : 0,
        })),
      }
    })
    const allVals = seriesPct.flatMap((s) => s.vals.map((v) => v.pct))
    let lo = Math.min(0, ...allVals)
    let hi = Math.max(0, ...allVals)
    if (hi - lo < MIN_SPAN) { hi += 0.2; lo -= 0.2 }
    const span = hi - lo
    const plotW = Math.max(10, w - PAD.l - PAD.r)
    const plotH = Math.max(10, h - PAD.t - PAD.b)
    const xOf = (i: number) => PAD.l + (n <= 1 ? 0 : (i / (n - 1)) * plotW)
    const yOf = (pct: number) => PAD.t + (1 - (pct - lo) / span) * plotH

    return { n, allDates, seriesPct, lo, hi, span, xOf, yOf, plotW, plotH, idx }
  }, [series, w, h, range, asOf])

  if (!geo) {
    return (
      <div ref={ref} style={{ width: '100%', height: '100%' }}>
        <div className="cmp-empty">{empty}</div>
      </div>
    )
  }

  const { n, allDates, seriesPct, lo, hi, xOf, yOf, plotW, plotH } = geo
  const ticks = [lo, lo + (hi - lo) / 2, 0, hi].filter((v, i, a) => a.indexOf(v) === i)
  const dateTicks = [0, Math.floor(n / 2), n - 1].filter((v, i, a) => a.indexOf(v) === i)

  return (
    <div
      ref={ref}
      className="cmp"
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect()
        const x = e.clientX - rect.left - PAD.l
        const i = Math.round((x / plotW) * (n - 1))
        setHover(Math.max(0, Math.min(n - 1, i)))
      }}
      onMouseLeave={() => setHover(null)}
    >
      <svg width={w} height={h} style={{ display: 'block' }}>
        {/* 网格 + 右侧百分比刻度 */}
        {ticks.map((v) => (
          <g key={v}>
            <line
              x1={PAD.l} x2={PAD.l + plotW}
              y1={yOf(v)} y2={yOf(v)}
              stroke={v === 0 ? 'rgba(148,163,184,.42)' : '#151d29'}
              strokeDasharray={v === 0 ? '4 4' : undefined}
            />
            <text x={w - PAD.r + 6} y={yOf(v) + 3.5} fontSize={10} fill={v === 0 ? '#94a3b8' : '#5b6b80'}
              fontFamily="monospace">
              {v > 0 ? '+' : ''}{v.toFixed(1)}%
            </text>
          </g>
        ))}

        {/* 横轴日期 */}
        {dateTicks.map((i) => (
          <text key={i} x={xOf(i)} y={h - 5} fontSize={10} fill="#5b6b80"
            textAnchor={i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'} fontFamily="monospace">
            {allDates[i]?.slice(5)}
          </text>
        ))}

        {/* 标注（判断锚点的横轴位置） */}
        {(marks ?? []).map((mk) => {
          const i = geo.idx.get(mk.d)
          if (i === undefined) return null
          return (
            <g key={mk.d + mk.label}>
              <line x1={xOf(i)} x2={xOf(i)} y1={PAD.t} y2={PAD.t + plotH}
                stroke={mk.color} strokeOpacity={0.45} strokeDasharray="2 4" />
            </g>
          )
        })}

        {/* 折线 */}
        {seriesPct.map((s) => {
          const pts = s.vals.map((v) => `${xOf(v.i).toFixed(1)},${yOf(v.pct).toFixed(1)}`).join(' ')
          return (
            <polyline
              key={s.key}
              points={pts}
              fill="none"
              stroke={s.color}
              strokeWidth={s.emphasis ? 1.9 : 1.2}
              strokeLinejoin="round"
              strokeLinecap="round"
              strokeDasharray={s.dashed ? '4 3' : undefined}
              opacity={s.faded ? 0.18 : s.emphasis ? 1 : 0.78}
              style={{ cursor: onPick ? 'pointer' : undefined }}
              onMouseEnter={() => onSeriesHover?.(s.key)}
              onMouseLeave={() => onSeriesHover?.(null)}
              onClick={() => onPick?.(s.key)}
            />
          )
        })}

        {/* 十字光标 + 数值气泡 */}
        {hover !== null && (
          <g>
            <line x1={xOf(hover)} x2={xOf(hover)} y1={PAD.t} y2={PAD.t + plotH}
              stroke="rgba(148,163,184,.5)" />
            {seriesPct.map((s) => {
              const hit = s.vals.find((v) => v.i === hover)
              if (!hit) return null
              return <circle key={s.key} cx={xOf(hover)} cy={yOf(hit.pct)} r={2.6} fill={s.color} />
            })}
          </g>
        )}
      </svg>

      {hover !== null && (
        <div className="cmp-tip">
          <div className="d">{allDates[hover]}</div>
          {seriesPct.map((s) => {
            const hit = s.vals.find((v) => v.i === hover)
            if (!hit) return null
            return (
              <div className="row" key={s.key}>
                <i style={{ background: s.color }} />
                <span className="l">{s.label}</span>
                <b className={hit.pct >= 0 ? 'up' : 'down'}>
                  {hit.pct > 0 ? '+' : ''}{hit.pct.toFixed(2)}%
                </b>
              </div>
            )
          })}
        </div>
      )}

      {/* 图例放到右下角：左上角已经是"数字 + 时间窗"那一行，再放图例会叠字 */}
      <div className="cmp-legend">
        {topBarH === 0 && seriesPct.map((s) => (
          <span key={s.key} className={s.emphasis ? 'on' : ''} onClick={() => onPick?.(s.key)}>
            <i style={{ background: s.color }} />{s.label}
          </span>
        ))}
        {onRange && (
          <span className="ranges">
            {(['day', 'week', 'month'] as const).map((r) => (
              <button key={r} className={range === r ? 'on' : ''} onClick={() => onRange(r)}>{RANGE_LABEL[r]}</button>
            ))}
          </span>
        )}
      </div>
    </div>
  )
}

function isRangeBar(range: Range, onRange?: (r: Range) => void): boolean {
  return Boolean(onRange) || range === 'day'
}