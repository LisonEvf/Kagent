/** 弹窗内的迷你图：K 线 / 分时。纯 SVG，秒开，不阻塞图表库初始化。 */

import { palette } from '../theme'
import type { IntradayPoint, KBar, KeyLevel } from '../types'

const PAD_T = 6
const PAD_B = 4

export function MiniKline({
  bars,
  width = 440,
  height = 150,
  levels = [],
  maxBars = 60,
}: {
  bars: KBar[]
  width?: number
  height?: number
  levels?: KeyLevel[]
  maxBars?: number
}) {
  const data = bars.slice(-maxBars)
  if (data.length < 2) return <div className="faint" style={{ fontSize: 12.5 }}>无K线数据</div>

  const volH = 26
  const priceH = height - volH - PAD_T - PAD_B
  const lo = Math.min(...data.map((d) => d.l))
  const hi = Math.max(...data.map((d) => d.h))
  const span = hi - lo || 1
  const maxVol = Math.max(...data.map((d) => d.v)) || 1
  const bw = width / data.length
  const bodyW = Math.max(1.4, Math.min(6, bw * 0.6))

  const y = (p: number) => PAD_T + (1 - (p - lo) / span) * priceH
  const x = (i: number) => i * bw + bw / 2

  return (
    <svg width="100%" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none">
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} x1={0} x2={width} y1={PAD_T + f * priceH} y2={PAD_T + f * priceH}
          stroke={palette.lineSoft} strokeWidth={0.8} />
      ))}
      {levels.filter((l) => l.type === 'prev_high' || l.type === 'ma20').map((l) => (
        l.value >= lo && l.value <= hi ? (
          <line key={l.type} x1={0} x2={width} y1={y(l.value)} y2={y(l.value)}
            stroke={l.type === 'ma20' ? palette.pending : palette.accent}
            strokeDasharray="3 3" strokeWidth={0.9} opacity={0.55} />
        ) : null
      ))}
      {data.map((d, i) => {
        const up = d.c >= d.o
        const color = up ? palette.up : palette.down
        const yO = y(d.o)
        const yC = y(d.c)
        const top = Math.min(yO, yC)
        const h = Math.max(1, Math.abs(yC - yO))
        const vh = (d.v / maxVol) * volH
        return (
          <g key={d.d}>
            <line x1={x(i)} x2={x(i)} y1={y(d.h)} y2={y(d.l)} stroke={color} strokeWidth={0.9} />
            <rect x={x(i) - bodyW / 2} y={top} width={bodyW} height={h} fill={color} opacity={0.9} />
            <rect x={x(i) - bodyW / 2} y={height - PAD_B - vh} width={bodyW} height={vh}
              fill={color} opacity={0.3} />
          </g>
        )
      })}
      <text x={width - 3} y={y(hi) + 8} textAnchor="end" fontSize={8} fill={palette.faint}
        fontFamily="monospace">{hi.toFixed(2)}</text>
      <text x={width - 3} y={y(lo) - 2} textAnchor="end" fontSize={8} fill={palette.faint}
        fontFamily="monospace">{lo.toFixed(2)}</text>
    </svg>
  )
}

export function MiniIntraday({
  points,
  width = 440,
  height = 130,
  preClose,
}: {
  points: IntradayPoint[]
  width?: number
  height?: number
  preClose?: number
}) {
  const data = points.filter((p) => p.p > 0)
  if (data.length < 2) return <div className="faint" style={{ fontSize: 12.5 }}>无分时数据</div>

  const volH = 22
  const priceH = height - volH - PAD_T - PAD_B
  const prices = data.map((d) => d.p)
  const base = preClose ?? prices[0]
  const lo = Math.min(...prices, base) * 0.998
  const hi = Math.max(...prices, base) * 1.002
  const span = hi - lo || 1
  const maxVol = Math.max(...data.map((d) => d.v)) || 1

  // 固定 4 小时（240 分钟）横轴：半天数据只画左半边，不拉伸顶格。
  // 午休折叠：9:30–11:30 → 0..120，13:00–15:00 → 120..240。
  const SESSION = 240
  const PAD_L = 2
  const PAD_R = 2
  const innerW = width - PAD_L - PAD_R
  const slotOf = (t: string): number => {
    const [h, m] = t.split(':').map(Number)
    const mins = h * 60 + m
    return mins < 780 ? mins - 570 : 120 + (mins - 780)
  }
  const slots = data.map((d) => Math.max(0, Math.min(SESSION, slotOf(d.t))))
  const bw = innerW / SESSION

  const y = (p: number) => PAD_T + (1 - (p - lo) / span) * priceH
  const x = (i: number) => PAD_L + slots[i] * bw

  const line = data.map((d, i) => `${x(i).toFixed(1)},${y(d.p).toFixed(1)}`).join(' ')
  const avg = data.map((d, i) => `${x(i).toFixed(1)},${y(d.avg).toFixed(1)}`).join(' ')
  const area = `${x(0)},${PAD_T + priceH} ${line} ${x(data.length - 1)},${PAD_T + priceH}`
  const last = data[data.length - 1]
  const up = last.p >= base

  return (
    <svg width="100%" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none">
      <defs>
        <linearGradient id="ia" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={up ? palette.up : palette.down} stopOpacity="0.22" />
          <stop offset="100%" stopColor={up ? palette.up : palette.down} stopOpacity="0" />
        </linearGradient>
      </defs>
      <line x1={0} x2={width} y1={y(base)} y2={y(base)} stroke={palette.faint}
        strokeDasharray="3 3" strokeWidth={0.8} opacity={0.7} />
      <polygon points={area} fill="url(#ia)" />
      <polyline points={line} fill="none" stroke={up ? palette.up : palette.down}
        strokeWidth={1.3} strokeLinejoin="round" />
      <polyline points={avg} fill="none" stroke={palette.pending} strokeWidth={0.9} opacity={0.75} />
      {data.map((d, i) => (
        (i % 2 === 0) ? (
          <rect key={i} x={x(i) - bw * 0.28} y={height - PAD_B - (d.v / maxVol) * volH}
            width={Math.max(0.8, bw * 0.56)} height={(d.v / maxVol) * volH}
            fill={d.p >= (data[i - 1]?.p ?? d.p) ? palette.up : palette.down} opacity={0.35} />
        ) : null
      ))}
      {[{ slot: 60, label: '10:30' }, { slot: 120, label: '13:00' }, { slot: 180, label: '14:00' }].map((m) => (
        <g key={m.slot} opacity={0.5}>
          <line x1={x(0) + m.slot * bw} x2={x(0) + m.slot * bw}
            y1={PAD_T} y2={height - PAD_B} stroke={palette.faint} strokeWidth={0.5} strokeDasharray="2 4" />
          <text x={x(0) + m.slot * bw + 2} y={height - 2} fontSize={6.5} fill={palette.faint}
            fontFamily="monospace">{m.label}</text>
        </g>
      ))}
      <text x={width - 3} y={PAD_T + 8} textAnchor="end" fontSize={8} fill={palette.faint}
        fontFamily="monospace">{hi.toFixed(2)}</text>
      <text x={width - 3} y={PAD_T + priceH - 1} textAnchor="end" fontSize={8} fill={palette.faint}
        fontFamily="monospace">{lo.toFixed(2)}</text>
    </svg>
  )
}
