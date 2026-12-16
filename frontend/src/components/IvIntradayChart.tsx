/**
 * 分时分析图（周期切换 / 历史 / 量价筹码竞价 / 规则标注）。
 *
 * ## 一张图里同时给出四层信息
 *
 * 1. **价**：K 线（周期 >1）或分时线（周期 =1），叠加累计均价线（VWAP）
 * 2. **量**：底部量柱，**规则命中的区间用底色标出**（不需要来回切换视图）
 * 3. **筹码**：右侧横向筹码分布，标出筹码峰 / 平均成本 / 获利盘比例
 * 4. **竞价**：09:30 那一根的撮合量单独标出（DEC-15：它含集合竞价量）
 *
 * ## 为什么用纯 SVG
 *
 * 与 ``MiniChart`` 同一取舍：不引入图表库，秒开、不阻塞首屏。
 * 数据量上限 240 根（1 分钟），SVG 元素数在万级以内，浏览器无压力。
 *
 * ## 规则标注的交互
 *
 * 每个命中的**区间**画成一条半透明色带 + 顶部小标签。
 * 色带颜色按方向：偏多=红、偏空=绿、说谎=紫、中性=灰。
 * 点色带 → 展开该区间的全部命中（同区间可能有多条规则，**全部列出不过滤**）。
 */

import { useMemo, useState } from 'react'
import type { IvChartAuction, IvChartBar, IvChartChips, IvChartMark } from '../types'

const DIR_COLOR: Record<string, string> = {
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
const DIR_LABEL: Record<string, string> = {
  bullish: '偏多', bearish: '偏空', faking: '说谎', neutral: '中性',
}

export function IvIntradayChart({
  bars,
  marks,
  auction,
  chips,
  width = 760,
  height = 360,
  onPickMark,
}: {
  bars: IvChartBar[]
  marks: IvChartMark[]
  auction: IvChartAuction | null
  chips: IvChartChips | null
  width?: number
  height?: number
  onPickMark?: (m: IvChartMark | null) => void
}) {
  const [picked, setPicked] = useState<string>('')
  const padL = 8
  const padR = chips ? 96 : 8        // 右侧给筹码分布留位置
  const padT = 18                      // 顶部给规则标签留位置
  const priceH = Math.round(height * 0.68)
  const volH = height - priceH - padT - 6
  const plotW = Math.max(40, width - padL - padR)

  const geo = useMemo(() => {
    const n = bars.length
    if (n < 2) return null
    const prices = bars.flatMap((b) => [b.h, b.l].filter((x): x is number => x != null))
    const avgLine = bars.map((b) => b.avg).filter((x): x is number => x != null)
    // 不用 Math.min(...arr)/Math.max(...arr)：参数展开有调用栈上限，异常数据
    // （比如历史过滤失手返回全市场 1.3M 行）会抛 RangeError: Maximum call stack size exceeded。
    let lo = Infinity
    let hi = -Infinity
    for (const p of prices) { if (p < lo) lo = p; if (p > hi) hi = p }
    for (const p of avgLine) { if (p < lo) lo = p; if (p > hi) hi = p }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) { lo = 0; hi = 1 }
    const span = hi - lo || 1
    const maxVol = bars.reduce((m, b) => Math.max(m, b.v || 0), 1)
    const bw = plotW / n
    const yOf = (p: number) => padT + ((hi - p) / span) * priceH
    const vOf = (v: number) => (v / maxVol) * volH
    const xOf = (i: number) => padL + (i + 0.5) * bw
    return { n, lo, hi, span, maxVol, bw, yOf, vOf, xOf }
  }, [bars, plotW, priceH, volH])

  if (!geo) return <div className="faint" style={{ fontSize: 12.5 }}>无分时数据</div>

  const { n, yOf, vOf, xOf, bw } = geo
  const volTop = padT + priceH + 6

  // 1 分钟用折线，其它周期用 K 线
  const isLine = bars.every((b) => b.o === b.h && b.h === b.l && b.l === b.c)

  const linePath = bars
    .map((b, i) => (b.c == null ? '' : `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(b.c).toFixed(1)}`))
    .join(' ')

  const avgPath = bars
    .map((b, i) => (b.avg == null ? '' : `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(b.avg).toFixed(1)}`))
    .join(' ')

  // 规则区间按 (iv_code) 合并成色带，避免同区间多条规则叠成一团
  const bands = useMemo(() => {
    const m = new Map<string, { x0: number; x1: number; dirs: string[]; marks: IvChartMark[] }>()
    for (const mk of marks) {
      const k = mk.iv_code
      const cur = m.get(k) || { x0: mk.x0, x1: mk.x1, dirs: [], marks: [] }
      cur.x0 = Math.min(cur.x0, mk.x0)
      cur.x1 = Math.max(cur.x1, mk.x1)
      cur.dirs.push(mk.direction)
      cur.marks.push(mk)
      m.set(k, cur)
    }
    // 方向优先级：faking > bearish > bullish > neutral（与 store 视图一致）
    const rank = (d: string) => (d === 'faking' ? 3 : d === 'bearish' ? 2 : d === 'bullish' ? 1 : 0)
    return [...m.entries()].map(([code, v]) => ({
      code, ...v, dir: v.dirs.sort((a, b) => rank(b) - rank(a))[0] || 'neutral',
    }))
  }, [marks])

  const pick = (key: string) => {
    const next = picked === key ? '' : key
    setPicked(next)
    const band = bands.find((b) => b.code === key)
    onPickMark?.(next && band ? band.marks[0] : null)
  }

  return (
    <div className="ivc-wrap">
      <svg width={width} height={height} className="ivc-svg" role="img"
        aria-label={`分时图 ${bars.length} 根`}>
        {/* 规则色带 */}
        {bands.map((b) => {
          const x = padL + b.x0 * bw
          const w = Math.max(bw, (b.x1 - b.x0 + 1) * bw)
          const on = picked === b.code
          return (
            <g key={b.code} onClick={() => pick(b.code)} style={{ cursor: 'pointer' }}>
              <rect x={x} y={padT} width={w} height={priceH + 6 + volH}
                fill={DIR_COLOR[b.dir]} stroke={on ? DIR_EDGE[b.dir] : 'transparent'} strokeWidth={on ? 1.5 : 0} />
              <rect x={x} y={0} width={w} height={padT - 3} fill={DIR_EDGE[b.dir]} opacity={on ? 0.95 : 0.55} rx={2} />
              <text x={x + 2} y={padT - 6} fontSize={9} fill="#f2f4f7" style={{ pointerEvents: 'none' }}>
                {b.code}{b.marks.length > 1 ? `·${b.marks.length}` : ''}
              </text>
            </g>
          )
        })}

        {/* 价格：K 线或折线 */}
        {isLine ? (
          <path d={linePath} fill="none" stroke="var(--accent, #6cb6ff)" strokeWidth={1.2} />
        ) : (
          bars.map((b, i) => {
            if (b.o == null || b.c == null || b.h == null || b.l == null) return null
            const up = b.c >= b.o
            const col = up ? '#e05454' : '#4aa86e'
            const x = xOf(i)
            const bodyW = Math.max(1, bw * 0.62)
            const yO = yOf(b.o)
            const yC = yOf(b.c)
            return (
              <g key={i}>
                <line x1={x} x2={x} y1={yOf(b.h)} y2={yOf(b.l)} stroke={col} strokeWidth={1} />
                <rect x={x - bodyW / 2} y={Math.min(yO, yC)} width={bodyW}
                  height={Math.max(1, Math.abs(yC - yO))} fill={col} />
              </g>
            )
          })
        )}

        {/* 累计均价 */}
        <path d={avgPath} fill="none" stroke="#d9a441" strokeWidth={1} strokeDasharray="3 2" opacity={0.9} />

        {/* 量柱 */}
        {bars.map((b, i) => {
          const up = b.c != null && b.o != null ? b.c >= b.o : true
          return (
            <rect key={`v${i}`} x={xOf(i) - Math.max(1, bw * 0.3)} y={volTop + volH - vOf(b.v)}
              width={Math.max(1, bw * 0.6)} height={vOf(b.v)}
              fill={up ? 'rgba(224,84,84,.45)' : 'rgba(74,168,110,.45)'} />
          )
        })}

        {/* 竞价标注 */}
        {auction && (
          <g>
            <line x1={padL} x2={padL + bw} y1={volTop + volH - vOf(auction.vol)}
              y2={volTop + volH - vOf(auction.vol)} stroke="#d9a441" strokeWidth={1.5} />
            <text x={padL + bw + 2} y={volTop + 10} fontSize={9} fill="#d9a441">
              竞价 {(auction.ratio_of_day * 100).toFixed(1)}%
            </text>
          </g>
        )}

        {/* 时间刻度 */}
        {[0, Math.floor(n / 4), Math.floor(n / 2), Math.floor((3 * n) / 4), n - 1].map((i) => (
          bars[i] ? (
            <text key={`t${i}`} x={xOf(i)} y={height - 1} fontSize={9}
              textAnchor="middle" fill="var(--faint, #8a8f98)">{bars[i].t}</text>
          ) : null
        ))}

        {/* 筹码分布（右侧） */}
        {chips && chips.bins?.length > 0 && (
          <ChipStrip chips={chips} x={padL + plotW + 6} yOf={yOf} padT={padT} width={padR - 14} />
        )}
      </svg>

      {picked && (
        <div className="ivc-detail">
          {bands.find((b) => b.code === picked)?.marks.map((m, i) => (
            <div className="ivc-markrow" key={i}>
              <span className={`ivdir ${m.direction}`}>{DIR_LABEL[m.direction] || m.direction}</span>
              <b>{m.rule_id}</b> {m.rule_name}
              <span className="iv-dim">强度 {m.strength.toFixed(2)} · {m.evidence_level}
                {m.z_pts != null ? ` · z=${m.z_pts.toFixed(2)}` : ''}</span>
              {m.basis ? <span className="iv-dim"> · {m.basis}</span> : null}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/** 右侧横向筹码分布条：宽度 ∝ 权重，峰位高亮。 */
function ChipStrip({
  chips, x, yOf, padT, width,
}: {
  chips: IvChartChips
  x: number
  yOf: (p: number) => number
  padT: number
  width: number
}) {
  const maxW = Math.max(...chips.bins.map((b) => b.weight), 1e-9)
  return (
    <g>
      <text x={x} y={padT - 6} fontSize={9} fill="#8a8f98">筹码分布</text>
      {chips.bins.map((b, i) => {
        const w = (b.weight / maxW) * width
        const isPeak = Math.abs(b.price - chips.peak) < 1e-6
        return (
          <rect key={i} x={x} y={yOf(b.price) - 1} width={Math.max(0.5, w)} height={2.2}
            fill={isPeak ? '#d9a441' : 'rgba(108,182,255,.5)'} />
        )
      })}
      {/* 平均成本线 */}
      <line x1={x} x2={x + width} y1={yOf(chips.avg_cost)} y2={yOf(chips.avg_cost)}
        stroke="#d9a441" strokeDasharray="2 2" strokeWidth={1} />
      <text x={x} y={yOf(chips.avg_cost) - 2} fontSize={8.5} fill="#d9a441">
        成本 {chips.avg_cost.toFixed(2)}
      </text>
      <text x={x} y={padT + 8} fontSize={8.5} fill="#8a8f98">
        获利 {(chips.profit_ratio * 100).toFixed(0)}%
      </text>
    </g>
  )
}

export function auctionSummary(a: IvChartAuction | null): string {
  if (!a) return '竞价：—'
  const px = a.price != null ? a.price.toFixed(2) : '—'
  return `竞价 ${px} · ${a.vol.toLocaleString()} 手 · 占全天 ${(a.ratio_of_day * 100).toFixed(1)}%`
}
