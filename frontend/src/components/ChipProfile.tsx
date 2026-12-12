/**
 * 筹码分布（派生）：左侧 60 日收盘路径 + 右侧筹码柱（按价格分箱）。
 * 价格轴用对数刻度：长时间跨度（如 3 倍涨跌）下仍能看清当前价区域的筹码结构。
 * 口径：换手衰减 + 三角核；获利盘 = 价格低于现价的筹码占比。derived=true。
 */

import type { ChipData, KBar } from '../types'
import { palette } from '../theme'

export function ChipProfile({
  chip,
  bars,
  height = 320,
}: {
  chip: ChipData
  bars: KBar[]
  height?: number
}) {
  const bins = chip.bins
  if (!bins.length) return <div className="faint" style={{ padding: 20 }}>无筹码数据</div>

  const closes = bars.slice(-60)
  const lo = Math.max(0.01, Math.min(bins[0].price, ...closes.map((b) => b.l)))
  const hi = Math.max(bins[bins.length - 1].price, ...closes.map((b) => b.h))
  const logLo = Math.log(lo)
  const logHi = Math.log(hi)
  const logSpan = logHi - logLo || 1

  const padT = 10
  const padB = 20
  const h = height - padT - padB
  const w = 760
  const splitX = w * 0.56
  const maxW = Math.max(...bins.map((b) => b.weight)) || 1

  const y = (p: number) => padT + (1 - (Math.log(Math.max(p, 0.01)) - logLo) / logSpan) * h
  const xPath = (i: number) => 10 + (i / Math.max(closes.length - 1, 1)) * (splitX - 30)

  const path = closes.map((b, i) => `${xPath(i).toFixed(1)},${y(b.c).toFixed(1)}`).join(' ')

  const zy = (p: number) => 6 + (1 - (Math.log(Math.max(p, 0.01)) - logLo) / logSpan) * (height - 8)

  const closeY = zy(chip.last_close)
  const costY = zy(chip.avg_cost)
  const costLabelY = Math.abs(costY - closeY) < 14 ? costY + 11 : costY + (costY > closeY ? 10 : -5)

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.exp(logLo + logSpan * f))

  return (
    <svg width="100%" viewBox={`0 0 ${w} ${height}`} preserveAspectRatio="none" style={{ display: 'block' }}>
      {/* 筹码区底色 + 分栏 */}
      <rect x={splitX} y={0} width={w - splitX} height={height} fill="rgba(63,169,255,0.025)" />
      <line x1={splitX} x2={splitX} y1={4} y2={height - 4} stroke={palette.line} strokeWidth={0.7} />

      {/* 水平网格 + 价格刻度 */}
      {ticks.map((p, i) => (
        <g key={i}>
          <line x1={0} x2={w} y1={zy(p)} y2={zy(p)} stroke={palette.lineSoft} strokeWidth={0.7} />
          {i > 0 && (
            <text x={4} y={zy(p) - 2} fontSize={8.5} fill={palette.faint}
              fontFamily="monospace">{p.toFixed(2)}</text>
          )}
        </g>
      ))}

      {/* 90% 成本区间 */}
      <rect x={splitX} width={w - splitX} y={zy(chip.range90[1])}
        height={Math.max(1, Math.abs(zy(chip.range90[0]) - zy(chip.range90[1])))}
        fill="rgba(63,169,255,0.05)" stroke="rgba(63,169,255,0.14)" strokeWidth={0.6} />

      {/* 收盘路径 */}
      <polyline points={path} fill="none" stroke={palette.accent} strokeWidth={1.2}
        strokeLinejoin="round" opacity={0.9} />
      <text x={10} y={height - 6} fontSize={8.5} fill={palette.faint}>近 60 日收盘（对数轴）</text>

      {/* 筹码柱：从右边界向左生长 */}
      {bins.map((b, i) => {
        const bw = (b.weight / maxW) * (w - splitX - 12)
        const yy = y(b.price)
        const bh = Math.max(1.2, (h / bins.length) * 0.74)
        return (
          // key 用下标：价格是浮点分档边界，同价分档会撞 key（见 ChipRail 的说明）
          <rect key={i}
            x={w - bw} y={yy - bh / 2}
            width={Math.max(bw, 0.5)} height={bh}
            fill={b.profit ? 'rgba(246,70,93,0.55)' : 'rgba(14,203,129,0.4)'}
            stroke="none" />
        )
      })}

      {/* 现价 / 平均成本 / 筹码峰 */}
      <line x1={0} x2={w} y1={closeY} y2={closeY}
        stroke={palette.up} strokeDasharray="4 3" strokeWidth={1} opacity={0.95} />
      <rect x={w - 96} y={closeY - 12} width={92} height={12} fill="#0a0f16" opacity={0.82} rx={2} />
      <text x={w - 4} y={closeY - 3} fontSize={9} fill={palette.up}
        textAnchor="end" fontFamily="monospace">现价 {chip.last_close.toFixed(2)}</text>

      <line x1={splitX} x2={w} y1={costY} y2={costY}
        stroke={palette.pending} strokeDasharray="2 3" strokeWidth={1} opacity={0.9} />
      <rect x={w - 96} y={costLabelY - 10} width={92} height={12} fill="#0a0f16" opacity={0.82} rx={2} />
      <text x={w - 4} y={costLabelY - 1} fontSize={9} fill={palette.pending}
        textAnchor="end" fontFamily="monospace">成本 {chip.avg_cost.toFixed(2)}</text>

      <line x1={splitX} x2={w} y1={zy(chip.peak)} y2={zy(chip.peak)}
        stroke={palette.dim} strokeDasharray="1 3" strokeWidth={1} opacity={0.65} />
      <text x={splitX + 4} y={zy(chip.peak) - 3} fontSize={8.5} fill={palette.dim}
        fontFamily="monospace">峰 {chip.peak.toFixed(2)}</text>
    </svg>
  )
}
