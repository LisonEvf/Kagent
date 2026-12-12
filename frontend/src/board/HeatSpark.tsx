/**
 * 热度 sparkline：把 40 个采样点画成一条极小的折线。
 *
 * 单看 `热度 36 ↑12` 只有方向，看不出走势（是一直在涨，还是刚跳一下）。
 * 这条 44×14 的小线补上了"形状"。
 */

export function HeatSpark({ values, width = 44, height = 14 }: { values: number[]; width?: number; height?: number }) {
  if (!values || values.length < 2) return null
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  const span = hi - lo || 1
  const step = width / (values.length - 1)
  const pts = values
    .map((v, i) => `${(i * step).toFixed(1)},${(height - ((v - lo) / span) * (height - 2) - 1).toFixed(1)}`)
    .join(' ')
  const rising = values[values.length - 1] >= values[0]
  return (
    <svg width={width} height={height} className="heatspark" aria-hidden>
      <polyline
        points={pts}
        fill="none"
        stroke={rising ? 'var(--up)' : 'var(--down)'}
        strokeWidth={1.2}
        strokeLinejoin="round"
      />
      <circle
        cx={width}
        cy={height - ((values[values.length - 1] - lo) / span) * (height - 2) - 1}
        r={1.8}
        fill={rising ? 'var(--up)' : 'var(--down)'}
      />
    </svg>
  )
}