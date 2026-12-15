/**
 * Sparkline：分时缩略图（纯 SVG，无外部依赖）。
 *
 * 用途（D15-26）：
 *   - 时段报告里「现在要盯的标的」——看它今天走成什么样、在均价上还是下；
 *   - 大盘指数条——6 个指数的当日分时。
 *
 * 颜色：相对昨收（baseline）红涨绿跌；基准线（昨收）用虚线画出，
 * 一眼看出现在是水上还是水下。均价线（avg）可选、黄色虚线。
 * 用 viewBox + preserveAspectRatio="none" + vector-effect="non-scaling-stroke"：
 * 线宽不随容器拉伸变形。
 */

import { useId } from 'react'

export function Sparkline({
  values,
  baseline,
  avg,
  width = 112,
  height = 36,
  tone,
  showArea = true,
  emptyText = '分时待开盘',
}: {
  /** 分时价格序列（按时间升序） */
  values: number[]
  /** 昨收（或首点）——用作涨跌色与基准虚线 */
  baseline?: number | null
  /** 均价序列（与 values 等长时画） */
  avg?: number[]
  width?: number
  height?: number
  /** 强制涨跌色（缺省按 baseline 自动） */
  tone?: 'up' | 'down'
  showArea?: boolean
  emptyText?: string
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '')
  const clean = values.filter((v) => Number.isFinite(v) && v > 0)
  if (clean.length < 2) return <span className="spk-empty">{emptyText}</span>

  let lo = Math.min(...clean)
  let hi = Math.max(...clean)
  const b = baseline != null && Number.isFinite(baseline) && baseline > 0 ? baseline : null
  if (b != null) {
    lo = Math.min(lo, b)
    hi = Math.max(hi, b)
  }
  if (hi - lo < 1e-9) {
    hi += 0.01
    lo -= 0.01
  }
  const pad = (hi - lo) * 0.08
  lo -= pad
  hi += pad

  const W = 100
  const H = 36
  const xOf = (i: number, n: number) => (n <= 1 ? 0 : (i / (n - 1)) * W)
  const yOf = (v: number) => H - ((v - lo) / (hi - lo)) * H
  const pts = clean.map((v, i) => `${xOf(i, clean.length).toFixed(1)},${yOf(v).toFixed(1)}`).join(' ')
  const last = clean[clean.length - 1]
  const up = tone ? tone === 'up' : b != null ? last >= b : last >= clean[0]
  const color = up ? 'var(--up)' : 'var(--down)'

  const avgClean = (avg ?? []).filter((v) => Number.isFinite(v) && v > 0)
  const avgPts = avgClean.length === clean.length
    ? avgClean.map((v, i) => `${xOf(i, avgClean.length).toFixed(1)},${yOf(v).toFixed(1)}`).join(' ')
    : ''

  return (
    <svg
      className={`spk${up ? ' up' : ' down'}`}
      width={width}
      height={height}
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label="分时缩略图"
    >
      <defs>
        <linearGradient id={`spk-${uid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.28" />
          <stop offset="100%" stopColor={color} stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {b != null && (
        <line
          x1="0" y1={yOf(b)} x2={W} y2={yOf(b)}
          stroke="var(--faint)" strokeDasharray="2 3" strokeWidth="0.7"
          vectorEffect="non-scaling-stroke" opacity="0.55"
        />
      )}
      {showArea && <polygon points={`0,${H} ${pts} ${W},${H}`} fill={`url(#spk-${uid})`} />}
      <polyline
        points={pts} fill="none" stroke={color} strokeWidth="1.4"
        vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round"
      />
      {avgPts && (
        <polyline
          points={avgPts} fill="none" stroke="var(--pending)" strokeWidth="0.9"
          vectorEffect="non-scaling-stroke" strokeDasharray="3 2" opacity="0.8"
        />
      )}
    </svg>
  )
}
