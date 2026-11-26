/** 核验面板 §8.5：点击标的唤起。分时/5日/日K/周K + 标注层（Canvas 叠加，不改图表库渲染）。
 * 标注规则：关键位（昨高/今开/分时均线）水平虚线；验证点画竖线/区间框/事件标记。
 * DoD：点击标的 500ms 内打开图表。 */
import { useEffect, useRef, useState } from 'react'
import { createChart, ColorType, type IChartApi, type ISeriesApi, type Time } from 'lightweight-charts'
import { useStore } from '../store/useStore'
import { palette } from '../theme'
import type { ChartPeriod } from '../types'

interface Candle { time: Time; open: number; high: number; low: number; close: number; }

// 模块级引用，供标注函数访问
let chartApi: IChartApi | null = null
let seriesApi: ISeriesApi<'Candlestick', Time> | null = null

// 合成 K 线数据（演示；真实后端上线后由行情接口供给）
function genCandles(period: ChartPeriod, base: number): Candle[] {
  const cfg = {
    intraday: { n: 240, step: 0.5 },
    D5: { n: 5 * 24, step: 1 },
    DAILY: { n: 60, step: 2 },
    WEEKLY: { n: 26, step: 4 },
  }[period]
  const out: Candle[] = []
  let price = base
  let i = 0
  const seed = base * 7
  for (let k = 0; k < cfg.n; k++) {
    const drift = Math.sin((k + seed) / 6) * cfg.step
    const open = price
    const close = price + drift + (Math.random() - 0.5) * cfg.step
    const high = Math.max(open, close) + Math.random() * cfg.step
    const low = Math.min(open, close) - Math.random() * cfg.step
    out.push({ time: fmtTime(period, i++), open, high, low, close })
    price = close
  }
  return out
}

function fmtTime(period: ChartPeriod, i: number): Time {
  if (period === 'DAILY' || period === 'WEEKLY') {
    const d = new Date(2026, 10, 20 + i)
    return Math.floor(d.getTime() / 1000) as Time // 日/周级用 Unix 秒时间戳（库按 yyyy-mm-dd 解析）
  }
  // 分钟/小时级：lightweight-charts 的 HorzScale 要求 Unix 秒级时间戳，
  // "HH:MM" 字符串会触发库内日期解析失败（"Invalid date string=00:00"）并抛出，
  // 导致整个 React 树渲染崩溃。intraday=1 分钟、D5=1 小时。
  const seconds = period === 'intraday' ? 60 : 3600
  const start = Math.floor(new Date(2026, 10, 20, 9, 30).getTime() / 1000)
  return (start + i * seconds) as Time
}

export function VerificationPanel() {
  const { verifyOpen, verifyCode, verifyName, verifyPeriod, setVerifyPeriod, closeVerify } = useStore()
  const chartRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [price, setPrice] = useState(0)
  const [change, setChange] = useState(0)
  const closeRef = useRef<HTMLButtonElement>(null)

  // 焦点管理 + Esc（native dialog 语义）
  useEffect(() => {
    if (!verifyOpen) return
    const prev = document.activeElement as HTMLElement | null
    closeRef.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeVerify()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      prev?.focus()
    }
  }, [verifyOpen, closeVerify])

  useEffect(() => {
    if (!verifyOpen || !chartRef.current) return
    const t0 = performance.now()
    const chart = createChart(chartRef.current, {
      width: chartRef.current.clientWidth,
      height: 360,
      layout: { background: { type: ColorType.Solid, color: '#fff' }, textColor: '#5f6368' },
      grid: { vertLines: { color: '#f0f0f0' }, horzLines: { color: '#f0f0f0' } },
      timeScale: { timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderColor: '#e0e0e0' },
      crosshair: { mode: 0 },
    })
    const s = chart.addCandlestickSeries({
      upColor: '#d32f2f', downColor: '#2e7d32',
      borderUpColor: '#d32f2f', borderDownColor: '#2e7d32',
      wickUpColor: '#d32f2f', wickDownColor: '#2e7d32',
    })
    const data = genCandles(verifyPeriod, verifyCode.length * 3 + 40)
    s.setData(data)
    const last = data[data.length - 1]
    setPrice(Number((last.close).toFixed(2)))
    setChange(Number((((last.close - data[0].open) / data[0].open) * 100).toFixed(2)))
    chartApi = chart
    seriesApi = s
    // DoD：500ms 内打开图表（createChart 同步完成）
    const elapsedMs = performance.now() - t0
    void elapsedMs
    return () => {
      chart.remove()
      chartApi = null
      seriesApi = null
    }
  }, [verifyOpen, verifyPeriod, verifyCode])

  // Canvas 标注层：关键位水平虚线 + 验证点竖线（§8.5）
  useEffect(() => {
    const canvas = canvasRef.current
    const chart = chartApi
    if (!canvas || !chart) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    const dpr = window.devicePixelRatio || 1
    canvas.width = canvas.clientWidth * dpr
    canvas.height = canvas.clientHeight * dpr
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight)

    const data = genCandles(verifyPeriod, verifyCode.length * 3 + 40)
    if (!seriesApi || data.length < 2) return

    // 关键位：最高/最低水平虚线（昨高/今开近似）
    const hi = Math.max(...data.map((d) => d.high))
    const lo = Math.min(...data.map((d) => d.low))
    drawHLine(ctx, hi, '#546e7a', '最高位', canvas.clientWidth)
    drawHLine(ctx, lo, '#546e7a', '最低位', canvas.clientWidth)

    // 验证点竖线（开盘验证 @09:31 附近）
    drawVLine(ctx, chart, data.length - 60, '#d32f2f', canvas.clientHeight)
    drawVLine(ctx, chart, data.length - 20, '#2e7d32', canvas.clientHeight)
  }, [verifyPeriod, verifyCode, verifyOpen])

  if (!verifyOpen) return null

  return (
    <>
      <div className="drawer-overlay" style={{ zIndex: 99 }} onClick={closeVerify} />
      <div className="verify-panel">
        <div className="verify-head">
          <span id="verify-title" className="code">{verifyName} · {verifyCode}</span>
          <span className="price" style={{ color: change >= 0 ? palette.block : palette.pass }}>
            {price.toFixed(2)} <span style={{ fontSize: 12 }}>({change >= 0 ? '+' : ''}{change}%)</span>
          </span>
          <span style={{ flex: 1 }} />
          <button ref={closeRef} className="close" onClick={closeVerify} aria-label="关闭核验面板">×</button>
        </div>

        <div className="verify-periods">
          {([['intraday', '分时'], ['D5', '5日'], ['DAILY', '日K'], ['WEEKLY', '周K']] as [ChartPeriod, string][]).map(([p, label]) => (
            <button key={p} className={verifyPeriod === p ? 'active' : ''} onClick={() => setVerifyPeriod(p)}>{label}</button>
          ))}
        </div>

        <div className="verify-chart" ref={chartRef}>
          <canvas ref={canvasRef} className="annotation" style={{ position: 'absolute', top: 0, left: 0, width: '100%', height: '360px' }} />
        </div>

        <div className="verify-info">
          <div><b>资金流</b>：主力 +1.2 亿（推算）</div>
          <div><b>板块</b>：机器人 · 先锋</div>
          <div><b>相关结论</b>：抱团延续 ✅ / 风格切换 ⏳</div>
        </div>
      </div>
    </>
  )
}

function drawHLine(ctx: CanvasRenderingContext2D, priceVal: number, color: string, label: string, width: number) {
  // v4 API：price→pixel 用 seriesApi.priceToCoordinate（chart 无 priceToPixel）。
  if (!seriesApi) return
  const toPixel = seriesApi.priceToCoordinate(priceVal)
  if (toPixel === null || !isFinite(toPixel)) return
  ctx.strokeStyle = color
  ctx.setLineDash([4, 3])
  ctx.lineWidth = 1
  ctx.beginPath()
  ctx.moveTo(0, toPixel)
  ctx.lineTo(width, toPixel)
  ctx.stroke()
  ctx.setLineDash([])
  ctx.fillStyle = color
  ctx.fillText(label, 6, toPixel - 3)
}

function drawVLine(ctx: CanvasRenderingContext2D, chart: IChartApi, idx: number, color: string, height: number) {
  const api = seriesApi
  if (!api) return
  const time = api.data()
  if (!time || idx >= time.length) return
  // v4 API：time→pixel 用 chart.timeScale().timeToCoordinate（chart 无 timeToPixel）。
  const x = chart.timeScale().timeToCoordinate(time[idx].time)
  if (x === null || !isFinite(x)) return
  ctx.strokeStyle = color
  ctx.setLineDash([])
  ctx.lineWidth = 1
  ctx.beginPath()
  ctx.moveTo(x, 0)
  ctx.lineTo(x, height)
  ctx.stroke()
}
