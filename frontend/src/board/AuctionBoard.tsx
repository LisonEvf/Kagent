/**
 * 竞价全景图（放大的逐笔竞价）。
 *
 * 左侧窄栏的「竞价逐笔」只能看个大概；要真正读竞价，需要把三件事放在一起看：
 *   ① 价格轨迹：09:15 起每笔撮合价怎么走（贴着昨收线看高开/低开）
 *   ② 撮合量爬升：累计撮合量增长曲线 —— 堆得越快说明分歧越大
 *   ③ 未匹配余量：正=买盘想抢、负=卖盘想跑（柱状，零轴上下）
 *
 * 这个组件用在个股模式的「竞价」页签，占满主图区。
 */

import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useSize } from './useSize'
import { pct } from '../format'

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
  reason?: string
}

export function AuctionBoard({ code, preClose }: { code: string; preClose?: number }) {
  const [detail, setDetail] = useState<Detail | null>(null)
  const [hover, setHover] = useState<number | null>(null)
  /** 回放：只画到第 cut 笔（null = 全量） */
  const [cut, setCut] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const { ref, w, h } = useSize<HTMLDivElement>()

  useEffect(() => {
    let alive = true
    api.ivAuctionDetail(code)
      .then((r) => { if (alive) setDetail(r as Detail) })
      .catch(() => { if (alive) setDetail(null) })
    return () => { alive = false }
  }, [code])

  // 播放：每 120ms 前进一笔（allTicks 必须先于 effect 定义）
  const allTicks = detail?.available ? detail.items : []

  useEffect(() => {
    if (!playing) return
    const t = window.setInterval(() => {
      setCut((c) => {
        const next = (c ?? -1) + 1
        if (next >= allTicks.length - 1) { setPlaying(false); return allTicks.length - 1 }
        return next
      })
    }, 120)
    return () => window.clearInterval(t)
  }, [playing, allTicks.length])

  const ticks = cut === null ? allTicks : allTicks.slice(0, Math.max(1, cut + 1))

  /** 回放单步：delta 为负=向更早，正=向更晚；越界自动夹住 */
  const stepBy = (delta: number) => {
    setPlaying(false)
    const cur = cut ?? allTicks.length - 1
    const next = Math.max(0, Math.min(allTicks.length - 1, cur + delta))
    setCut(next >= allTicks.length - 1 ? null : next)
  }
  const geo = useMemo(() => {
    if (!ticks.length || w < 120 || h < 160) return null
    const prices = ticks.map((x) => x.price).filter((p) => p > 0)
    const lo0 = Math.min(...prices)
    const hi0 = Math.max(...prices)
    const pad = Math.max((hi0 - lo0) * 0.14, lo0 * 0.001)
    const lo = lo0 - pad
    const hi = hi0 + pad
    const priceH = Math.round(h * 0.52)
    const volH = Math.round(h * 0.22)
    const gap = 18
    const top = 18
    const left = 44
    const right = 56
    const plotW = Math.max(20, w - left - right)
    const xOf = (i: number) => left + (i / Math.max(1, ticks.length - 1)) * plotW
    const yOf = (p: number) => top + (1 - (p - lo) / (hi - lo || 1)) * priceH
    const maxMatched = Math.max(1, ...ticks.map((x) => x.matched))
    const maxUnmatched = Math.max(1, ...ticks.map((x) => Math.abs(x.unmatched)))
    const volTop = top + priceH + gap
    const mOf = (m: number) => volTop + volH - (m / maxMatched) * volH
    const uTop = volTop + volH + 22
    const uMid = uTop + 16
    const uOf = (u: number) => uMid - (u / maxUnmatched) * 16
    return { lo, hi, priceH, volH, top, left, right, plotW, xOf, yOf, mOf, maxMatched, volTop, uMid, uOf, maxUnmatched, uTop }
  }, [ticks, w, h])

  if (!ticks.length) {
    return (
      <div className="pane-grow" ref={ref}>
        <div className="cmp-empty">
          {detail ? (detail.reason || '竞价时段尚无撮合记录（09:15–09:25 期间才有逐笔）') : '取数中…'}
        </div>
      </div>
    )
  }

  const chg = detail?.open_price && preClose ? ((detail.open_price - preClose) / preClose) * 100 : null
  const tone = detail?.tone ?? 'flat'
  const hoverTick = hover !== null ? ticks[hover] : null

  return (
    <div className="pane-grow" ref={ref}>
      <div className="aub-bar">
        <b>竞价逐笔</b>
        <span className="faint">{detail?.n} 笔 · {ticks[0].t}–{ticks[ticks.length - 1].t}</span>
        <span className="kv">开 <b className={(chg ?? 0) >= 0 ? 'up' : 'down'}>{detail?.open_price?.toFixed(2)}</b></span>
        <span className="kv">幅 <b className={(chg ?? 0) >= 0 ? 'up' : 'down'}>{chg == null ? '—' : pct(chg)}</b></span>
        <span className="kv">撮合 <b>{(ticks[ticks.length - 1]?.matched ?? 0).toLocaleString()} 手</b></span>
        <span className="kv">未匹配 <b className={tone === 'buy' ? 'up' : tone === 'sell' ? 'down' : ''}>
          {ticks[ticks.length - 1]?.unmatched ?? 0} {tone === 'buy' ? '（买盘余量）' : tone === 'sell' ? '（卖盘余量）' : ''}
        </b></span>
      </div>

      <div
        className="aub-canvas"
        tabIndex={0}
        onKeyDown={(e) => {
          const tag = (e.target as HTMLElement).tagName
          if (tag === 'INPUT' || tag === 'TEXTAREA') return
          if (e.key === 'ArrowLeft') { e.preventDefault(); stepBy(e.shiftKey ? -10 : -1) }
          else if (e.key === 'ArrowRight') { e.preventDefault(); stepBy(e.shiftKey ? 10 : 1) }
          else if (e.key === ' ') { e.preventDefault(); setPlaying((v) => !v) }
          else if (e.key === 'Home') { e.preventDefault(); setPlaying(false); setCut(0) }
          else if (e.key === 'End') { e.preventDefault(); setPlaying(false); setCut(null) }
        }}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect()
          const x = e.clientX - rect.left - (geo?.left ?? 0)
          const i = Math.round((x / Math.max(1, geo?.plotW ?? 1)) * (ticks.length - 1))
          setHover(Math.max(0, Math.min(ticks.length - 1, i)))
        }}
        onMouseLeave={() => setHover(null)}
      >
        {geo && (
          <svg width={w} height={h} style={{ display: 'block' }}>
            {/* 价格区网格 */}
            {[0, 0.5, 1].map((f) => {
              const p = geo.lo + (geo.hi - geo.lo) * f
              return (
                <g key={f}>
                  <line x1={geo.left} x2={geo.left + geo.plotW} y1={geo.yOf(p)} y2={geo.yOf(p)} stroke="#151d29" />
                  <text x={4} y={geo.yOf(p) + 3.5} fontSize={10} fill="#5b6b80" fontFamily="monospace">{p.toFixed(2)}</text>
                </g>
              )
            })}
            {/* 昨收参考线 */}
            {preClose && preClose >= geo.lo && preClose <= geo.hi && (
              <>
                <line x1={geo.left} x2={geo.left + geo.plotW} y1={geo.yOf(preClose)} y2={geo.yOf(preClose)}
                  stroke="rgba(148,163,184,.4)" strokeDasharray="4 4" />
                <text x={geo.left + 4} y={geo.yOf(preClose) - 4} fontSize={10} fill="#94a3b8" fontFamily="monospace">
                  昨收 {preClose.toFixed(2)}
                </text>
              </>
            )}
            {/* 价格轨迹 */}
            <polyline fill="none" stroke={(chg ?? 0) >= 0 ? 'var(--up)' : 'var(--down)'} strokeWidth={1.6}
              points={ticks.map((x, i) => `${geo.xOf(i).toFixed(1)},${geo.yOf(x.price).toFixed(1)}`).join(' ')} />

            {/* 撮合量爬升 */}
            <text x={4} y={geo.volTop - 6} fontSize={10} fill="#5b6b80">累计撮合</text>
            <polygon fill="rgba(63,169,255,.16)" stroke="rgba(63,169,255,.8)" strokeWidth={1.2}
              points={`${geo.xOf(0)},${geo.volTop + geo.volH} ${ticks.map((x, i) => `${geo.xOf(i).toFixed(1)},${geo.mOf(x.matched).toFixed(1)}`).join(' ')} ${geo.xOf(ticks.length - 1)},${geo.volTop + geo.volH}`} />
            <text x={w - geo.right + 6} y={geo.volTop + 10} fontSize={10} fill="#5b6b80" fontFamily="monospace">
              {geo.maxMatched.toLocaleString()}
            </text>

            {/* 未匹配余量 */}
            <text x={4} y={geo.uMid - 18} fontSize={10} fill="#5b6b80">未匹配</text>
            <line x1={geo.left} x2={geo.left + geo.plotW} y1={geo.uMid} y2={geo.uMid} stroke="#2a3648" />
            {ticks.map((x, i) => {
              const bw = Math.max(1.2, geo.plotW / ticks.length * 0.7)
              const y = geo.uOf(x.unmatched)
              return (
                <rect key={x.t + i} x={geo.xOf(i) - bw / 2} y={Math.min(y, geo.uMid)}
                  width={bw} height={Math.max(1, Math.abs(y - geo.uMid))}
                  fill={x.unmatched >= 0 ? 'rgba(246,70,93,.75)' : 'rgba(14,203,129,.75)'} />
              )
            })}

            {/* 十字光标 */}
            {hover !== null && (
              <g>
                <line x1={geo.xOf(hover)} x2={geo.xOf(hover)} y1={geo.top} y2={geo.uMid + 16}
                  stroke="rgba(148,163,184,.45)" />
                <circle cx={geo.xOf(hover)} cy={geo.yOf(ticks[hover].price)} r={2.6} fill="#fff" />
              </g>
            )}
          </svg>
        )}
        {hoverTick && geo && (
          <div className="aub-tip" style={{ left: Math.min(w - 170, geo.xOf(hover!) + 8) }}>
            <div className="d">{hoverTick.t}</div>
            <div className="row"><span>价</span><b>{hoverTick.price.toFixed(2)}</b></div>
            <div className="row"><span>撮合</span><b>{hoverTick.matched.toLocaleString()}</b></div>
            <div className="row"><span>未匹配</span>
              <b className={hoverTick.unmatched >= 0 ? 'up' : 'down'}>{hoverTick.unmatched}</b></div>
          </div>
        )}
      </div>
      <div className="aub-replay">
        <button className="icobtn wide" onClick={() => { setCut(0); setPlaying(true) }} disabled={playing}>
          {playing ? '回放中…' : '▶ 回放'}
        </button>
        <input
          type="range"
          min={0}
          max={Math.max(0, allTicks.length - 1)}
          value={cut ?? allTicks.length - 1}
          onChange={(e) => { setPlaying(false); setCut(Number(e.target.value)) }}
          className="aub-range"
          aria-label="竞价回放进度"
        />
        <span className="aub-time">
          {cut === null ? '全程' : `${allTicks[cut]?.t ?? '—'} · 第 ${cut + 1}/${allTicks.length} 笔`}
        </span>
        <button className="icobtn wide" onClick={() => { setPlaying(false); setCut(null) }} disabled={cut === null}>
          全程
        </button>
      </div>
      <div className="aub-note">{detail?.note}</div>
    </div>
  )
}