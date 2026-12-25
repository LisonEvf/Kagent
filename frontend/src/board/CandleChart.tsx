/**
 * K 线图（日K / 5分 共用）。
 *
 * 真实个股页使用的是本组件（而不是旧 components/VerificationPanel.tsx）。
 * v5 前这里是自绘 SVG，只能 hover，不能滚轮缩放 / 拖动 / 平移；现在直接使用
 * Lightweight Charts 5.4：
 *   - K 线 + MA5/10/20 + 底部成交量（隐藏 volume 价格轴，tradingview 式叠加）
 *   - 滚轮缩放、按住拖动、惯性滚动、右侧留白；与 tdxview 同一组交互选项
 *   - 十字光标浮层、点击日 K 回看该日分时（onPickBar）
 *   - 关键位横线（createPriceLine）
 *   - 拖到最左缘时 onReachStart（父组件据此继续加载更早历史页）
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { useSize } from './useSize'
import { chartTheme } from '../theme'

export interface Bar {
  /** 展示用的短标签：日K 是 ``25-12-25``，分钟是 ``09:30`` / ``12-25 09:30`` */
  t: string
  /** 完整交易日 YYYY-MM-DD；LWC 用它构造真实时间轴（分钟线还会拼 t 的 HH:MM） */
  d?: string
  o: number
  h: number
  l: number
  c: number
  v: number
}

type ChartPoint = { bar: Bar; time: Time; key: string }

function ma(closes: number[], n: number): Array<number | null> {
  return closes.map((_, i) => {
    if (i < n - 1) return null
    let s = 0
    for (let k = i - n + 1; k <= i; k += 1) s += closes[k]
    return s / n
  })
}

/**
 * 把 Bar 映射成 LWC 时间：
 *   - 日线：BusinessDay 字符串 YYYY-MM-DD；
 *   - 分钟线：用交易日 + HH:MM 合成 UTC 秒（展示时也用 UTC getter，避免本机时区
 *     把交易时间平移 8 小时）。
 */
function timeOf(bar: Bar): Time | null {
  if (!bar.d || !/^\d{4}-\d{2}-\d{2}$/.test(bar.d)) return null
  const hm = /(\d{1,2}):(\d{2})/.exec(bar.t)
  if (hm) {
    const [y, m, d] = bar.d.split('-').map(Number)
    return (Date.UTC(y, m - 1, d, Number(hm[1]), Number(hm[2])) / 1000) as UTCTimestamp
  }
  return bar.d as Time
}

/** LWC 回调里的 Time 可能是 string / number / BusinessDay，统一成 map key。 */
function timeKey(t: unknown): string {
  if (typeof t === 'number') return `n:${t}`
  if (typeof t === 'string') return `s:${t}`
  if (t && typeof t === 'object') {
    const b = t as { year?: number; month?: number; day?: number }
    if (b.year && b.month && b.day) {
      return `s:${b.year}-${String(b.month).padStart(2, '0')}-${String(b.day).padStart(2, '0')}`
    }
  }
  return ''
}

function timeOfKey(t: Time): string {
  if (typeof t === 'number') {
    const d = new Date(t * 1000)
    return `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`
  }
  if (typeof t === 'string') return t
  const b = t as unknown as { year: number; month: number; day: number }
  return `${b.year}-${String(b.month).padStart(2, '0')}-${String(b.day).padStart(2, '0')}`
}

/**
 * 新数据若是旧数据的「前面补了 N 根」（或完全没变），返回旧逻辑范围平移 N
 * 后的范围，滚动位置就不会因为加载更早 / 盘中刷新而跳回右端。
 */
function shiftRangeFor(
  prev: ChartPoint[],
  range: { from: number; to: number },
  next: ChartPoint[],
): { from: number; to: number } | null {
  if (!prev.length) return null
  const pos = new Map(next.map((p, i) => [p.key, i]))
  let shift = -1
  for (let i = 0; i < prev.length; i += 1) {
    const at = pos.get(prev[i].key)
    if (at === undefined) return null
    if (i === 0) shift = at
    else if (at !== shift + i) return null
  }
  if (shift < 0) return null
  return { from: range.from + shift, to: range.to + shift }
}

export function CandleChart({
  bars,
  height = 320,
  showVolume = true,
  showMA = true,
  onPickBar,
  levels,
  onReachStart,
}: {
  bars: Bar[]
  height?: number
  showVolume?: boolean
  showMA?: boolean
  /** click a candle: returns that bar's date label (used to open that day intraday) */
  onPickBar?: (date: string) => void
  /** 关键位横线（昨高/昨收/今开/MA20…）：value 为价格 */
  levels?: Array<{ label: string; value: number; type?: string }>
  /** 用户把视图拖/缩到最左缘时通知父组件；父组件负责加载更早数据并去重 */
  onReachStart?: () => void
}) {
  const { ref, w } = useSize<HTMLDivElement>()
  const [hover, setHover] = useState<{ bar: Bar; x: number } | null>(null)
  const onPickBarRef = useRef(onPickBar)
  const onReachStartRef = useRef(onReachStart)
  /** 记住上一次可见逻辑范围：组件因数据变化重建 chart 时用来平移复原视图。 */
  const viewRef = useRef<{ points: ChartPoint[]; range: { from: number; to: number } } | null>(null)
  useEffect(() => { onPickBarRef.current = onPickBar }, [onPickBar])
  useEffect(() => { onReachStartRef.current = onReachStart }, [onReachStart])

  const points = useMemo<ChartPoint[]>(() => {
    const byKey = new Map<string, ChartPoint>()
    for (const bar of bars) {
      if (!Number.isFinite(bar.c) || bar.c <= 0) continue
      const time = timeOf(bar)
      if (time === null) continue
      const key = timeKey(time)
      if (!key) continue
      byKey.set(key, { bar, time, key })
    }
    return [...byKey.values()].sort((a, b) => {
      if (typeof a.time === 'number' && typeof b.time === 'number') return a.time - b.time
      return String(a.time).localeCompare(String(b.time))
    })
  }, [bars])

  const maValues = useMemo(() => {
    const closes = points.map((p) => p.bar.c)
    return { 5: ma(closes, 5), 10: ma(closes, 10), 20: ma(closes, 20) }
  }, [points])

  const minuteLike = typeof points[0]?.time === 'number'
  const canDraw = points.length > 1 && w >= 80 && height >= 80

  useEffect(() => {
    const el = ref.current
    if (!el || !canDraw) return
    setHover(null)
    const remembered = viewRef.current
    const restored = remembered
      ? shiftRangeFor(remembered.points, remembered.range, points)
      : null
    if (!restored) viewRef.current = null

    const chart = createChart(el, {
      width: w,
      height,
      layout: {
        background: { type: ColorType.Solid, color: chartTheme.bg },
        textColor: chartTheme.text,
        fontSize: 11,
        fontFamily: "'Segoe UI', 'Microsoft YaHei', sans-serif",
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: chartTheme.grid },
        horzLines: { color: chartTheme.grid },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderVisible: false,
        minimumWidth: 64,
        entireTextOnly: true,
        scaleMargins: { top: 0.06, bottom: showVolume ? 0.2 : 0.06 },
      },
      timeScale: {
        borderVisible: false,
        timeVisible: minuteLike,
        secondsVisible: false,
        rightOffset: 7,
        minBarSpacing: 0.35,
      },
      localization: {
        locale: 'zh-CN',
        priceFormatter: (p: number) => p.toFixed(2),
        timeFormatter: (t: Time) => {
          const hit = points.find((p) => p.key === timeKey(t))
          return hit?.bar.t ?? timeOfKey(t)
        },
      },
      // 与 tdxview 同一组交互开关，显式写出来，不依赖库默认值。
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: true,
        mouseWheel: true,
        pinch: true,
      },
      kineticScroll: { mouse: true, touch: true },
    })

    const candle = chart.addSeries(CandlestickSeries, {
      upColor: chartTheme.up,
      downColor: chartTheme.down,
      borderUpColor: chartTheme.up,
      borderDownColor: chartTheme.down,
      wickUpColor: chartTheme.up,
      wickDownColor: chartTheme.down,
      priceLineVisible: false,
    })
    candle.setData(points.map((p) => ({
      time: p.time,
      open: p.bar.o,
      high: p.bar.h,
      low: p.bar.l,
      close: p.bar.c,
    })))

    if (showVolume) {
      const volume = chart.addSeries(HistogramSeries, {
        priceScaleId: 'volume',
        priceFormat: { type: 'volume' },
        priceLineVisible: false,
        lastValueVisible: false,
        base: 0,
      })
      volume.setData(points.map((p) => ({
        time: p.time,
        value: p.bar.v,
        color: p.bar.c >= p.bar.o ? chartTheme.volumeUp : chartTheme.volumeDown,
      })))
      // 成交量放在主图底部 18%：隐藏自己的价格轴，与 tdxview 的做法一致。
      volume.priceScale().applyOptions({
        scaleMargins: { top: 0.82, bottom: 0 },
        visible: false,
      })
    }

    if (showMA) {
      const maDefs: Array<[5 | 10 | 20, string, boolean]> = [
        [5, '#b57bff', true],
        [10, '#f5a524', false],
        [20, '#3fa9ff', false],
      ]
      for (const [n, color, dashed] of maDefs) {
        const line = chart.addSeries(LineSeries, {
          color,
          lineWidth: 1,
          lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        })
        line.setData(points.map((p, i) => {
          const value = maValues[n][i]
          return value == null ? { time: p.time } : { time: p.time, value }
        }))
      }
    }

    const low = Math.min(...points.map((p) => p.bar.l))
    const high = Math.max(...points.map((p) => p.bar.h))
    for (const level of levels ?? []) {
      if (!Number.isFinite(level.value) || level.value < low || level.value > high) continue
      candle.createPriceLine({
        price: level.value,
        color: 'rgba(148,163,184,.38)',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: level.label,
      })
    }

    // 初始视野对齐 tdxview：日K 取约 42% 的可见根数、右侧留 3 根；分钟线
    // 超过 160 根也只看最近一段，其余可以拖动/滚轮回看。
    // 如果是向前加载补进来的旧数据，则恢复用户原来的视野（平移新增根数）。
    let initialRange: { from: number; to: number } | null = null
    const len = points.length
    if (restored) {
      initialRange = restored
      chart.timeScale().setVisibleLogicalRange(restored)
      viewRef.current = { points, range: restored }
    } else if (minuteLike) {
      // 分钟线也留出可向左拖的空间：一天 48 根时初始只显示 30 根，
      // 否则 fitContent 把全部 48 根铺满、用户到不了"左缘"就永远触发不了翻页。
      const visibleBars = Math.min(160, Math.max(30, Math.floor(len * 0.42)))
      if (len > visibleBars) {
        initialRange = { from: len - visibleBars, to: len + 3 }
        chart.timeScale().setVisibleLogicalRange(initialRange)
      } else {
        chart.timeScale().fitContent()
      }
    } else {
      const visibleBars = Math.min(210, Math.max(80, Math.floor(len * 0.42)))
      if (len > visibleBars) {
        initialRange = { from: len - visibleBars, to: len + 3 }
        chart.timeScale().setVisibleLogicalRange(initialRange)
      } else {
        chart.timeScale().fitContent()
      }
    }
    if (initialRange) viewRef.current = { points, range: initialRange }

    const byKey = new Map(points.map((p) => [p.key, p]))
    chart.subscribeCrosshairMove((param) => {
      if (!param.point || param.time === undefined) {
        setHover(null)
        return
      }
      const hit = byKey.get(timeKey(param.time))
      setHover(hit ? { bar: hit.bar, x: param.point.x } : null)
    })
    chart.subscribeClick((param) => {
      const cb = onPickBarRef.current
      if (!cb || param.time === undefined) return
      const hit = byKey.get(timeKey(param.time))
      if (hit) cb(hit.bar.d ?? hit.bar.t)
    })

    // 用户在图上真实操作过（按住拖/滚轮）后才允许边缘触发加载，避免首次
    // fitContent 或程序性 setVisibleLogicalRange 自己把自己当成"到边"。
    let userInteracted = false
    const markInteracted = () => { userInteracted = true }
    el.addEventListener('pointerdown', markInteracted, true)
    el.addEventListener('wheel', markInteracted, { capture: true, passive: true })
    const onVisibleRange = (range: { from: number; to: number } | null) => {
      if (!range) return
      viewRef.current = { points, range: { from: range.from, to: range.to } }
      if (userInteracted && range.from <= 2.5) onReachStartRef.current?.()
    }
    chart.timeScale().subscribeVisibleLogicalRangeChange(onVisibleRange)

    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onVisibleRange)
      const current = chart.timeScale().getVisibleLogicalRange()
      if (current) {
        viewRef.current = { points, range: { from: current.from, to: current.to } }
      }
      el.removeEventListener('pointerdown', markInteracted, true)
      el.removeEventListener('wheel', markInteracted, true)
      chart.remove()
    }
  }, [canDraw, height, minuteLike, points, ref, showMA, showVolume, w, maValues, levels])

  return (
    <div className="candle" style={{ height }}>
      <div ref={ref} style={{ position: 'absolute', inset: 0 }} />
      {!canDraw && <div className="cmp-empty" style={{ position: 'absolute', inset: 0 }}>暂无 K 线数据</div>}

      {canDraw && (
        <div className="candle-legend">
          {showMA && (
            <>
              <span><i style={{ background: '#b57bff' }} />MA5</span>
              <span><i style={{ background: '#f5a524' }} />MA10</span>
              <span><i style={{ background: '#3fa9ff' }} />MA20</span>
            </>
          )}
          <span className="faint">{points.length} 根</span>
        </div>
      )}

      {hover && (
        <div className="candle-tip" style={{ left: Math.max(8, Math.min(w - 176, hover.x + 10)) }}>
          <div className="d">{hover.bar.t}</div>
          <div className="row"><span>开</span><b>{hover.bar.o.toFixed(2)}</b><span>高</span><b>{hover.bar.h.toFixed(2)}</b></div>
          <div className="row"><span>低</span><b>{hover.bar.l.toFixed(2)}</b><span>收</span>
            <b className={hover.bar.c >= hover.bar.o ? 'up' : 'down'}>{hover.bar.c.toFixed(2)}</b></div>
          <div className="row"><span>量</span><b>{(hover.bar.v / 100).toFixed(2)}万</b></div>
        </div>
      )}
    </div>
  )
}
