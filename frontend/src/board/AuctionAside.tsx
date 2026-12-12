/**
 * 竞价侧栏：从"一个汇总数字"升级为**真实逐笔竞价**。
 *
 * 数据：`/api/v2/iv/auction/{code}` → 09:15–09:25 每笔的
 * `{t, price, matched(累计撮合量), unmatched(未匹配量, 正=买盘余量)}`。
 *
 * 画法（竖栏，与分时同一高度）：
 *   上：价格轨迹（逐笔连线，起点横线=昨收）
 *   中：撮合量爬升（面积图，看分歧：量堆得越快分歧越大）
 *   下：最终未匹配量（买盘余量红 / 卖盘余量绿）
 *
 * 没有逐笔数据（盘前/停牌）时，退回原来的"首分钟价量"摘要并注明口径。
 */

import { useEffect, useMemo, useState } from 'react'
import type { IvChartAuction } from '../types'
import { api } from '../api'
import { useSize } from './useSize'

interface Tick { t: string; price: number; matched: number; unmatched: number }
interface Detail {
  available: boolean
  items: Tick[]
  n?: number
  open_price?: number
  final_matched?: number
  final_unmatched?: number
  tone?: 'buy' | 'sell' | 'flat'
  price_high?: number
  price_low?: number
  note?: string
}

export function AuctionAside({
  code, auction, preClose,
}: {
  code: string
  /** 旧的汇总口径（首分钟价量），逐笔不可用时兜底 */
  auction: IvChartAuction | null
  preClose?: number
}) {
  const { ref, w, h } = useSize<HTMLDivElement>()
  const [detail, setDetail] = useState<Detail | null>(null)

  useEffect(() => {
    let alive = true
    api.ivAuctionDetail(code)
      .then((r) => { if (alive) setDetail(r as Detail) })
      .catch(() => { if (alive) setDetail(null) })
    return () => { alive = false }
  }, [code])

  const ticks = detail?.available ? detail.items : []
  const geo = useMemo(() => {
    if (!ticks.length || w < 40 || h < 120) return null
    const prices = ticks.map((x) => x.price).filter((p) => p > 0)
    const base = preClose && preClose > 0 ? preClose : prices[0]
    // 竞价幅度通常只有 ±1~2%：用逐笔价自身范围定标，昨收线仍画出来作参照
    const rawLo = Math.min(...prices)
    const rawHi = Math.max(...prices)
    const padP = Math.max((rawHi - rawLo) * 0.12, rawLo * 0.0008)
    const lo = rawLo - padP
    const hi = rawHi + padP
    const spanH = Math.round(h * 0.46)          // 价格区
    const volH = Math.round(h * 0.26)           // 撮合量区
    const padTop = 16
    const innerW = w - 8
    const yOf = (p: number) => padTop + (1 - (p - lo) / (hi - lo || 1)) * spanH
    const xOf = (i: number) => 4 + (i / Math.max(1, ticks.length - 1)) * innerW
    const maxMatched = Math.max(1, ...ticks.map((x) => x.matched))
    const mOf = (m: number) => (m / maxMatched) * volH
    return { lo, hi, base, spanH, volH, padTop, innerW, yOf, xOf, mOf, maxMatched }
  }, [ticks, w, h, preClose])

  // ── 兜底：没有逐笔 → 用首分钟汇总 ──
  if (!ticks.length) {
    if (!auction) {
      return (
        <div className="auaside" ref={ref}>
          <div className="aa-head">竞价</div>
          <div className="cmp-empty" style={{ fontSize: 10.5 }}>{detail?.available === false ? '竞价时段尚无撮合' : '无竞价记录'}</div>
        </div>
      )
    }
    const chg = auction.price != null && preClose ? ((auction.price - preClose) / preClose) * 100 : null
    return (
      <div className="auaside" ref={ref}>
        <div className="aa-head">竞价 <span className="faint">汇总</span></div>
        <div className="aa-body">
          <div className="aa-row aa-primary" title="竞价撮合量（含 09:30 首分钟）">
            <span className="k">竞价量</span><b>{(auction.vol / 100).toFixed(1)}万</b>
          </div>
          <div className="aa-row"><span className="k">开盘</span>
            <b className={chg == null ? '' : chg >= 0 ? 'up' : 'down'}>{auction.price?.toFixed(2) ?? '未撮合'}</b></div>
          <div className="aa-row"><span className="k">幅</span>
            <b className={chg == null ? '' : chg >= 0 ? 'up' : 'down'}>{chg == null ? '' : `${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%`}</b></div>
        </div>
        <div className="aa-note">逐笔竞价不可用，显示首分钟汇总口径</div>
      </div>
    )
  }

  const chg = detail?.open_price && preClose ? ((detail.open_price - preClose) / preClose) * 100 : null
  const tone = detail?.tone ?? 'flat'

  return (
    <div className="auaside" ref={ref}>
      <div className="aa-head">竞价逐笔 <span className="faint">{detail?.n} 笔</span></div>
      <div className="aa-kv">
        <div><span className="k">开</span>
          <b className={chg == null ? '' : chg >= 0 ? 'up' : 'down'}>{detail?.open_price?.toFixed(2)}</b></div>
        <div><span className="k">幅</span>
          <b className={chg == null ? '' : chg >= 0 ? 'up' : 'down'}>{chg == null ? '' : `${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%`}</b></div>
        <div><span className="k">撮合</span><b>{(detail?.final_matched ?? 0).toLocaleString()}手</b></div>
        <div><span className="k">未匹配</span>
          <b className={tone === 'buy' ? 'up' : tone === 'sell' ? 'down' : ''}>
            {detail?.final_unmatched ?? 0}{tone === 'buy' ? ' 买' : tone === 'sell' ? ' 卖' : ''}
          </b></div>
      </div>

      {geo && (
        <svg width={w} height={h - 96} className="aa-svg" style={{ display: 'block' }}>
          {/* 价格区：区间上下界 + 昨收参考线（在范围内才画） */}
          <text x={4} y={geo.yOf(geo.hi) - 3} fontSize={9} fill="#5b6b80" fontFamily="monospace">{geo.hi.toFixed(2)}</text>
          <text x={4} y={geo.yOf(geo.lo) + 10} fontSize={9} fill="#5b6b80" fontFamily="monospace">{geo.lo.toFixed(2)}</text>
          {geo.base >= geo.lo && geo.base <= geo.hi && (
            <>
              <line x1={4} x2={4 + geo.innerW} y1={geo.yOf(geo.base)} y2={geo.yOf(geo.base)}
                stroke="rgba(148,163,184,.35)" strokeDasharray="3 3" />
              <text x={4} y={geo.yOf(geo.base) - 3} fontSize={9} fill="#5b6b80" fontFamily="monospace">
                昨 {(geo.base ?? 0).toFixed(2)}
              </text>
            </>
          )}
          <polyline
            fill="none" stroke={(chg ?? 0) >= 0 ? 'var(--up)' : 'var(--down)'} strokeWidth={1.4}
            points={ticks.map((x, i) => `${geo.xOf(i).toFixed(1)},${geo.yOf(x.price).toFixed(1)}`).join(' ')}
          />
          {/* 撮合量爬升 */}
          <g transform={`translate(0, ${geo.padTop + geo.spanH + 14})`}>
            <text x={4} y={-5} fontSize={9} fill="#5b6b80">撮合量</text>
            <polygon
              fill="rgba(63,169,255,.18)" stroke="rgba(63,169,255,.75)" strokeWidth={1}
              points={`${geo.xOf(0)},${geo.volH} ${ticks.map((x, i) => `${geo.xOf(i).toFixed(1)},${(geo.volH - geo.mOf(x.matched)).toFixed(1)}`).join(' ')} ${geo.xOf(ticks.length - 1)},${geo.volH}`}
            />
            <text x={4} y={geo.volH + 10} fontSize={9} fill="#5b6b80" fontFamily="monospace">
              max {geo.maxMatched.toLocaleString()} 手
            </text>
          </g>
        </svg>
      )}
      <div className="aa-note" title={detail?.note}>逐笔撮合：量为累计撮合，未匹配正=买盘余量</div>
    </div>
  )
}