/** 迷你折线（置信度演化 / 指数 20 日走势）。纯 SVG，不依赖图表库。 */

import { palette } from '../theme'

interface Props {
  data: number[]
  width?: number
  height?: number
  color?: string
  fill?: boolean
  strokeWidth?: number
  baseline?: number
  dots?: boolean
}

export function Sparkline({
  data,
  width = 96,
  height = 26,
  color = palette.accent,
  fill = true,
  strokeWidth = 1.4,
  baseline,
  dots = false,
}: Props) {
  if (!data || data.length < 2) return <svg width={width} height={height} />
  const min = Math.min(...data)
  const max = Math.max(...data)
  const span = max - min || 1
  const pad = 2
  const w = width
  const h = height
  const x = (i: number) => pad + (i / (data.length - 1)) * (w - pad * 2)
  const y = (v: number) => pad + (1 - (v - min) / span) * (h - pad * 2)
  const pts = data.map((v, i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(' ')
  const area = `${pad},${h - pad} ${pts} ${w - pad},${h - pad}`
  const id = `g-${color.replace('#', '')}-${data.length}-${Math.round(min * 100)}`

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="spark" aria-hidden>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.35" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      {baseline !== undefined && (
        <line
          x1={0} x2={w}
          y1={y(baseline)} y2={y(baseline)}
          stroke={palette.line} strokeWidth={1} strokeDasharray="2 2"
        />
      )}
      {fill && <polygon points={area} fill={`url(#${id})`} />}
      <polyline points={pts} fill="none" stroke={color} strokeWidth={strokeWidth}
        strokeLinejoin="round" strokeLinecap="round" />
      {dots && data.map((v, i) => (
        <circle key={i} cx={x(i)} cy={y(v)} r={i === data.length - 1 ? 2 : 1.2}
          fill={i === data.length - 1 ? color : palette.panel3} stroke={color} strokeWidth={0.8} />
      ))}
    </svg>
  )
}
