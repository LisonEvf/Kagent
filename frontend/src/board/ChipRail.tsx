/**
 * 筹码分布（个股模式常驻右栏，宽度 190–240px）。
 *
 * ## 为什么放在"右栏常驻"而不是一个页签
 *
 * 筹码回答的是"套牢盘 / 获利盘压在哪"，它是**任何一张价格图都要参照的背景**：
 * 看分时要看上方有没有解套盘，看日K要看成本密集区。做成页签就得来回切。
 * 所以按主流软件的习惯：价格图在上/左，筹码柱在右，同屏共存。
 *
 * ## 尺寸来源
 *
 * 图表容器由 `useSize` 独立测量（不依赖父级是否已经量过），
 * 否则在 flex 里会出现"量到 0 宽 → 画成一条线"（已踩过）。
 *
 * 口径沿用后端 `chip`（换手衰减 + 三角核，`derived=true`），这里不二次计算。
 */

import { useMemo, useState } from 'react'
import type { ChipData } from '../types'
import { useSize } from './useSize'
import { palette } from '../theme'

export function ChipRail({ chip, label, basis, loading }: {
  chip: ChipData | null
  /** 口径名：当日分时 / 5日分时 / 60 日 … */
  label?: string
  /** 分时筹码的换手口径：absolute=按流通股绝对换手，relative=按分钟量相对权重 */
  basis?: 'absolute' | 'relative'
  loading?: boolean
}) {
  const [hover, setHover] = useState<{ price: number; weight: number } | null>(null)
  const { ref, w, h } = useSize<HTMLDivElement>()

  const geo = useMemo(() => {
    const bins = (chip?.bins ?? []).filter((b) => Number.isFinite(b.price) && Number.isFinite(b.weight))
    if (!chip || !bins.length || w < 40 || h < 60) return null
    const sorted = [...bins].sort((a, b) => a.price - b.price)
    const weightSum = sorted.reduce((acc, b) => acc + b.weight, 0) || 1
    // 只保留有意义的筹码柱（权重 ≥ 峰值的 2%），否则短窗口会被零碎柱拉满整段
    const peakW = Math.max(...sorted.map((b) => b.weight), 1e-9)
    const meaningful = sorted.filter((b) => b.weight >= peakW * 0.02)
    const lo = meaningful[0]?.price ?? sorted[0].price
    const hi = meaningful[meaningful.length - 1]?.price ?? sorted[sorted.length - 1].price
    const span = hi - lo || 1
    const maxW = Math.max(...sorted.map((b) => b.weight), 1e-9)
    const top = 10
    const bottom = 6
    const padSpan = span * 1.16
    const yOf = (p: number) => top + (1 - (p - (lo - span * 0.08)) / padSpan) * (h - top - bottom)
    return { sorted, lo, hi, span: padSpan, lowBound: lo - span * 0.08, maxW, yOf, weightSum, plotW: Math.max(20, w - 6) }
  }, [chip, w, h])

  return (
    <div className="chip-rail">
      <div className="cr-head">
        <b>筹码分布</b>
        {label && <span className="cr-win" title={basis === 'relative'
          ? '按分钟成交量相对权重计算（未取到流通股，非绝对换手率）'
          : '按分钟成交量与换手衰减计算'}>{label}</span>}
      </div>

      <div className="cr-chart" ref={ref}>
        {!chip || !geo ? (
          <div className="cmp-empty">{loading ? '筹码计算中…' : chip ? '正在测量筹码图尺寸…' : '该口径暂无筹码数据'}</div>
        ) : (
          <svg
            width={w}
            height={h}
            style={{ display: 'block', cursor: 'crosshair' }}
            onMouseMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect()
              const y = e.clientY - rect.top
              let best = geo.sorted[0]
              let bestD = Infinity
              for (const b of geo.sorted) {
                const d = Math.abs(geo.yOf(b.price) - y)
                if (d < bestD) { bestD = d; best = b }
              }
              setHover(best)
            }}
            onMouseLeave={() => setHover(null)}
          >
            {/* 90% 成本区间底纹 */}
            <rect
              x={0}
              width={geo.plotW}
              y={geo.yOf(Math.min(chip.range90[1], geo.lowBound + geo.span))}
              height={Math.max(1, Math.abs(
                geo.yOf(Math.max(chip.range90[0], geo.lowBound)) - geo.yOf(Math.min(chip.range90[1], geo.lowBound + geo.span)),
              ))}
              fill="rgba(63,169,255,0.05)"
            />
            {/* 筹码柱：从右侧向左生长 */}
            {geo.sorted.map((b, i) => {
              const bw = Math.max(0.6, (b.weight / geo.maxW) * (geo.plotW - 2))
              const yy = geo.yOf(b.price)
              const bh = Math.max(1.4, (h - 16) / geo.sorted.length - 0.5)
              return (
                <rect
                  // key 用「排序下标」而不是价格：价格是**浮点分档边界**，
                  // 同价分档（低价股 / 四舍五入后重合）会让 key 撞车，
                  // React 报 "Encountered two children with the same key"
                  // 并可能重复/丢失柱子。分档是**位置**语义，下标才是它的身份。
                  key={i}
                  x={geo.plotW - bw}
                  y={yy - bh / 2}
                  width={bw}
                  height={bh}
                  fill={b.profit ? 'rgba(246,70,93,.55)' : 'rgba(14,203,129,.42)'}
                />
              )
            })}
            {/* 现价 */}
            {chip.last_close >= geo.lowBound && chip.last_close <= geo.lowBound + geo.span && (
              <>
                <line x1={0} x2={geo.plotW} y1={geo.yOf(chip.last_close)} y2={geo.yOf(chip.last_close)}
                  stroke={palette.up} strokeDasharray="4 3" />
                <text x={3} y={geo.yOf(chip.last_close) - 2} fontSize={10} fill={palette.up} fontFamily="monospace">
                  {chip.last_close.toFixed(2)}
                </text>
              </>
            )}
            {/* 平均成本 */}
            {chip.avg_cost >= geo.lowBound && chip.avg_cost <= geo.lowBound + geo.span && (
              <>
                <line x1={0} x2={geo.plotW} y1={geo.yOf(chip.avg_cost)} y2={geo.yOf(chip.avg_cost)}
                  stroke={palette.pending} strokeDasharray="2 3" strokeOpacity={0.85} />
                <text x={3} y={geo.yOf(chip.avg_cost) + 10} fontSize={10} fill={palette.pending} fontFamily="monospace">
                  均 {chip.avg_cost.toFixed(2)}
                </text>
              </>
            )}
            {hover && (
              <line x1={0} x2={geo.plotW} y1={geo.yOf(hover.price)} y2={geo.yOf(hover.price)}
                stroke="rgba(148,163,184,.55)" />
            )}
          </svg>
        )}
      </div>

      {chip && geo && (
        <div className="cr-kv">
          <div><span>获利盘</span><b className="up">{Math.round(chip.profit_ratio * 100)}%</b></div>
          <div><span>筹码峰</span><b>{chip.peak.toFixed(2)}</b></div>
          <div><span>90% 区间</span><b>{chip.range90[0].toFixed(2)}–{chip.range90[1].toFixed(2)}</b></div>
          <div><span>平均成本</span><b>{chip.avg_cost.toFixed(2)}</b></div>
          {hover && (
            <div className="hv">
              <span>该价筹码</span>
              <b>{hover.price.toFixed(2)} · {Math.round((hover.weight / geo.maxW) * 100)}%</b>
            </div>
          )}
        </div>
      )}
      <div className="cr-note">
        {chip?.method === 'intraday-volume-profile'
          ? `分钟成交 ${chip.bars_used} 根 · ${basis === 'relative' ? '相对换手' : '绝对换手'} · 派生数据`
          : `窗口 ${chip?.bars_used ?? 0} 日 · 换手衰减 + 三角核 · 派生数据`}
      </div>
    </div>
  )
}