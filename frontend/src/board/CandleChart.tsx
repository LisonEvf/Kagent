/**
 * K 线图（日K / 5分 / 15分 共用）：蜡烛 + 均线 + 成交量 + 十字光标。
 *
 * 为什么不直接用 lightweight-charts：
 *   它适合"单页 K 线工作台"，但这里 K 线只是看板里的**一个页签**，
 *   切来切去时反复 `create/remove` 图表实例既慢又容易漏销毁。
 *   自绘 SVG 在 250 根以内的渲染成本可以忽略，而且线宽、字体在任何容器宽度下都不变形。
 *
 * 均线：MA5 / MA10 / MA20，MA5 用虚线（和主流软件一致，便于快速辨认）。
 */

import { useMemo, useState } from 'react'
import { useSize } from './useSize'
import { palette } from '../theme'

export interface Bar { t: string; /** 完整日期 YYYY-MM-DD（t 只是坐标轴标签） */ d?: string; o: number; h: number; l: number; c: number; v: number }

const PAD = { t: 14, r: 56, b: 32, l: 6 }

function ma(closes: number[], n: number): Array<number | null> {
  return closes.map((_, i) => {
    if (i < n - 1) return null
    let s = 0
    for (let k = i - n + 1; k <= i; k += 1) s += closes[k]
    return s / n
  })
}

export function CandleChart({
  bars,
  height = 320,
  showVolume = true,
  showMA = true,
  onPickBar,
  levels,
}: {
  bars: Bar[]
  height?: number
  showVolume?: boolean
  showMA?: boolean
  /** 关键位横线（昨高/昨收/今开/MA20…）：value 为价格 */
  levels?: Array<{ label: string; value: number; type?: string }>
  /** click a candle: returns that bar's date label (used to open that day intraday) */
  onPickBar?: (date: string) => void
}) {
  const { ref, w } = useSize<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)

  const geo = useMemo(() => {
    const data = bars.filter((b) => Number.isFinite(b.c) && b.c > 0)
    if (data.length < 2 || w < 80 || height < 80) return null
    const closes = data.map((d) => d.c)
    const ma5 = ma(closes, 5)
    const ma10 = ma(closes, 10)
    const ma20 = ma(closes, 20)
    const hi = Math.max(...data.map((d) => d.h || d.c))
    const lo = Math.min(...data.map((d) => d.l || d.c))
    const span = hi - lo || 1
    const volH = showVolume ? Math.round((height - PAD.t - PAD.b) * 0.2) : 0
    const priceH = height - PAD.t - PAD.b - volH
    const plotW = Math.max(10, w - PAD.l - PAD.r)
    const bw = plotW / data.length
    const maxVol = Math.max(...data.map((d) => d.v), 1)
    const xOf = (i: number) => PAD.l + (i + 0.5) * bw
    const yOf = (p: number) => PAD.t + (1 - (p - lo) / span) * priceH
    const vOf = (v: number) => (v / maxVol) * volH
    return { data, ma5, ma10, ma20, hi, lo, span, plotW, volH, bw, xOf, yOf, vOf }
  }, [bars, w, height, showVolume])

  if (!geo) {
    return (
      <div ref={ref} style={{ width: '100%', height }}>
        <div className="cmp-empty">暂无 K 线数据</div>
      </div>
    )
  }

  const { data, ma5, ma10, ma20, hi, lo, plotW, xOf, yOf, vOf, bw } = geo
  const bodyW = Math.max(1.2, Math.min(10, bw * 0.62))
  const hoverBar = hover !== null ? data[hover] : null
  const lineOf = (arr: Array<number | null>) => arr
    .map((v, i) => (v === null ? null : `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`))
    .filter(Boolean)
    .join(' ')

  return (
    <div
      ref={ref}
      className="candle"
      style={{ height, cursor: onPickBar ? 'crosshair' : undefined }}
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect()
        const x = e.clientX - rect.left - PAD.l
        const i = Math.floor(x / bw)
        setHover(Math.max(0, Math.min(data.length - 1, i)))
      }}
      onMouseLeave={() => setHover(null)}
      onClick={() => {
        if (!onPickBar) return
        const target = hover !== null ? data[hover] : null
        // 传完整日期：t 是 '26-12-11' 这种短标签，后端解析不了
        if (target) onPickBar(target.d ?? target.t)
      }}
    >
      <svg width={w} height={height} style={{ display: 'block' }}>
        {/* 网格 + 右轴价格 */}
        {[0, 0.25, 0.5, 0.75, 1].map((f) => {
          const p = lo + (hi - lo) * f
          const y = yOf(p)
          return (
            <g key={f}>
              <line x1={PAD.l} x2={PAD.l + plotW} y1={y} y2={y} stroke="#151d29" />
              <text x={PAD.l + plotW + 6} y={y + 3.5} fontSize={10} fill="#5b6b80" fontFamily="monospace">
                {p.toFixed(2)}
              </text>
            </g>
          )
        })}

        {/* 关键位：昨高/昨收/今开/MA20 —— 旧 VerificationPanel 有，改造时丢了 */}
        {(levels ?? []).map((lv, li) => {
          const y = yOf(lv.value)
          if (!Number.isFinite(y) || lv.value < lo || lv.value > hi) return null
          return (
            <g key={`${lv.label}-${li}`} className="level-rule">
              <line x1={PAD.l} x2={PAD.l + plotW} y1={y} y2={y}
                stroke="rgba(148,163,184,.38)" strokeDasharray="5 4" strokeWidth={1} />
              <text x={PAD.l + 4} y={y - 3} fontSize={9} fill="#7c8ba0">
                {lv.label} {lv.value.toFixed(2)}
              </text>
            </g>
          )
        })}

        {/* 蜡烛 + 量 */}
        {data.map((d, i) => {
          const up = d.c >= d.o
          const color = up ? palette.up : palette.down
          const yO = yOf(d.o)
          const yC = yOf(d.c)
          const top = Math.min(yO, yC)
          const hh = Math.max(1, Math.abs(yC - yO))
          const vh = Math.max(0.8, vOf(d.v))
          return (
            <g key={d.t + i}>
              <line x1={xOf(i)} x2={xOf(i)} y1={yOf(d.h)} y2={yOf(d.l)} stroke={color} strokeWidth={0.9} />
              <rect x={xOf(i) - bodyW / 2} y={top} width={bodyW} height={hh} fill={color} opacity={0.92} />
              {showVolume && (
                <rect x={xOf(i) - bodyW / 2} y={height - PAD.b - vh} width={bodyW} height={vh}
                  fill={color} opacity={0.34} />
              )}
            </g>
          )
        })}

        {/* 均线 */}
        {showMA && (
          <>
            <polyline points={lineOf(ma5)} fill="none" stroke="#b57bff" strokeWidth={1}
              strokeDasharray="3 3" opacity={0.9} />
            <polyline points={lineOf(ma10)} fill="none" stroke="#f5a524" strokeWidth={1} opacity={0.8} />
            <polyline points={lineOf(ma20)} fill="none" stroke="#3fa9ff" strokeWidth={1} opacity={0.8} />
          </>
        )}

        {/* 横轴日期 */}
        {[0, Math.floor(data.length / 2), data.length - 1].map((i, k) => (
          <text key={k} x={xOf(i)} y={height - 4} fontSize={10} fill="#5b6b80" fontFamily="monospace"
            textAnchor={k === 0 ? 'start' : k === 2 ? 'end' : 'middle'}>
            {data[i]?.t}
          </text>
        ))}

        {hover !== null && hoverBar && (
          <g>
            <line x1={xOf(hover)} x2={xOf(hover)} y1={PAD.t} y2={height - PAD.b} stroke="rgba(148,163,184,.4)" />
            <line x1={PAD.l} x2={PAD.l + plotW} y1={yOf(hoverBar.c)} y2={yOf(hoverBar.c)}
              stroke="rgba(148,163,184,.28)" />
          </g>
        )}
      </svg>

      {hover !== null && hoverBar && (
        <div className="candle-tip" style={{ left: Math.min(w - 168, xOf(hover) + 8) }}>
          <div className="d">{hoverBar.t}</div>
          <div className="row"><span>开</span><b>{hoverBar.o.toFixed(2)}</b><span>高</span><b>{hoverBar.h.toFixed(2)}</b></div>
          <div className="row"><span>低</span><b>{hoverBar.l.toFixed(2)}</b><span>收</span>
            <b className={hoverBar.c >= hoverBar.o ? 'up' : 'down'}>{hoverBar.c.toFixed(2)}</b></div>
          <div className="row"><span>量</span><b>{(hoverBar.v / 100).toFixed(2)}万</b></div>
        </div>
      )}

      <div className="candle-legend">
        {showMA && (
          <>
            <span><i style={{ background: '#b57bff' }} />MA5</span>
            <span><i style={{ background: '#f5a524' }} />MA10</span>
            <span><i style={{ background: '#3fa9ff' }} />MA20</span>
          </>
        )}
        <span className="faint">{data.length} 根</span>
      </div>
    </div>
  )
}