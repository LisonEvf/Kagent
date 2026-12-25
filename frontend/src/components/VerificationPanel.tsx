/**
 * 核验面板（plan §8.5）：点击标的唤起。
 * 分时 / 日K（lightweight-charts + 关键位/验证标记）+ 筹码分布（SVG）。
 * 目的：让用户用「Agent 判断 + 图表」做二次确认。
 */

import { useEffect, useMemo, useRef } from 'react'
import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineStyle,
  LineSeries,
  createChart,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { useStore } from '../store/useStore'
import { chartTheme, palette } from '../theme'
import { ChipProfile } from './ChipProfile'
import { AnalysisTimeline, StockAnalysisCard } from './StockAnalysisCard'
import { QuickFillEntry } from './QuickFillEntry'
import { TracePanel } from './TracePanel'
import { pct, toneOf, yi } from '../format'
import type { Judgement, StockAnalysis, StockDetail } from '../types'

const TABS: Array<{ id: 'intraday' | 'daily' | 'chip' | 'analysis' | 'trace'; label: string }> = [
  { id: 'analysis', label: '分析' },
  { id: 'trace', label: '轨迹' },
  { id: 'intraday', label: '分时' },
  { id: 'daily', label: '日 K' },
  { id: 'chip', label: '筹码分布' },
]

export function VerificationPanel({
  judgements,
  onEvidence,
  onOpenAnalysisEvidence,
}: {
  judgements: Judgement[]
  onEvidence: (j: Judgement) => void
  onOpenAnalysisEvidence?: (a: StockAnalysis) => void
}) {
  const {
    verify, setVerifyTab, closeVerify, stock, stockLoading, stockError,
    stockAnalysis, stockAnalysisHistory, analysisRunning, analysisError,
    runStockAnalysis, watchlist, toggleWatch, watchBusy,
    archiveRecord, archiveLoading, openArchiveRecord, closeArchiveRecord,
    analysisTrace, traceLoading, loadTrace,
  } = useStore()

  // 打开「轨迹」tab 时按需加载（避免每次开面板都多打一次接口）
  useEffect(() => {
    if (verify?.tab === 'trace' && verify.code) {
      void loadTrace(verify.code)
    }
  }, [verify?.tab, verify?.code, loadTrace])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') closeVerify() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [closeVerify])

  const related = useMemo(() => {
    if (!stock) return []
    return judgements.filter((j) => j.codes.includes(stock.code))
  }, [judgements, stock])

  if (!verify) return null
  const tab = verify.tab
  const code = verify.code
  const watched = watchlist.some((w) => w.code === code)

  return (
    <>
      <div className="backdrop" onClick={closeVerify} />
      <aside className="drawer wide" role="dialog" aria-modal="true" aria-label="核验面板">
        <div className="vp-head">
          <div>
            <div className="nm">{verify.name || stock?.name || verify.code}</div>
            <div className="cd">{verify.code} · {stock?.market ?? ''} · 数据 {stock?.data_quality?.source ?? 'opentdx'}</div>
          </div>
          {stock && (
            <div className="px">
              <div className={`v ${toneOf(stock.quote.chg)}`}>{stock.quote.close.toFixed(2)}</div>
              <div className={`c ${toneOf(stock.quote.chg)}`}>
                {pct(stock.quote.chg)} · 昨收 {stock.quote.pre_close.toFixed(2)}
              </div>
            </div>
          )}
          <button className="dr-close" onClick={closeVerify} aria-label="关闭">×</button>
        </div>

        <div className="tabs">
          {TABS.map((t) => (
            <button key={t.id} className={`tab ${tab === t.id ? 'on' : ''}`} onClick={() => setVerifyTab(t.id)}>
              {t.label}
            </button>
          ))}
          {stock && tab !== 'analysis' && tab !== 'trace' && (
            <span className="faint" style={{ marginLeft: 'auto', fontSize: 12, alignSelf: 'center' }}>
              关键位 {stock.key_levels.length} · 验证标记 0（待下一交易日）
            </span>
          )}
        </div>

        <div className="vp-actions">
          <button
            className="sa-run-btn"
            onClick={() => void runStockAnalysis(code)}
            disabled={analysisRunning}
          >
            {analysisRunning ? '分析中…' : '⚡ 一键分析'}
          </button>
          <button
            className={`sa-watch-btn ${watched ? 'on' : ''}`}
            onClick={() => void toggleWatch(code, verify.name || stock?.name || '')}
            disabled={watchBusy}
            title={watched
              ? '移出自选：不再自动复算与推送结论变化提醒'
              : '加入自选：盘中按异动自动复算，结论变化时推送提醒'}
          >
            {watched ? '★ 已在自选' : '☆ 加入自选'}
          </button>
          <span className="vp-hint">
            {watched ? '持续观察中（异动触发复算）' : '加入自选后才会持续监听'}
          </span>
        </div>

        {/* 快速录入：看着盘面顺手把刚成交的这一笔记下来（不用切到行动台写 CSV） */}
        <div className="vp-quick">
          <div className="vp-quick-head">
            <b>快速录入成交</b>
            <span className="faint">
              回车即记账 · 重复的成交会被识别并提示
            </span>
          </div>
          <QuickFillEntry
            code={code}
            name={verify.name || stock?.name}
            defaultPrice={stock?.quote?.close}
          />
        </div>

        <div className="vp-body">
          {tab === 'trace' && (
            <>
              {traceLoading && <div className="faint" style={{ padding: 20 }}>读取轨迹中…</div>}
              {!traceLoading && <TracePanel trace={analysisTrace} />}
              {stockAnalysis?.trace_id && analysisTrace && analysisTrace.id !== stockAnalysis.trace_id && (
                <button
                  className="sa-link"
                  style={{ marginTop: 8 }}
                  onClick={() => stockAnalysis.trace_id && void loadTrace(stockAnalysis.trace_id)}
                >
                  查看当前结论的轨迹
                </button>
              )}
            </>
          )}
          {tab === 'analysis' && (
            <>
              <StockAnalysisCard
                analysis={stockAnalysis}
                running={analysisRunning}
                error={analysisError}
                onEvidence={onOpenAnalysisEvidence}
                onOpenArchive={() => {
                  const el = document.getElementById('sa-archive')
                  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
                }}
              />
              <div id="sa-archive" />
              <div className="faint" style={{ fontSize: 12, margin: '14px 0 6px' }}>
                分析存档（{stockAnalysisHistory.length} 条，点击展开完整报告）
              </div>
              <AnalysisTimeline
                items={stockAnalysisHistory}
                onOpen={(id) => void openArchiveRecord(id)}
              />
              {archiveRecord && (
                <div className="sa-archive-view">
                  <div className="sa-archive-head">
                    <b>存档详情</b>
                    <span className="faint">{archiveRecord.id}</span>
                    <button className="sa-link" onClick={closeArchiveRecord}>收起</button>
                  </div>
                  <StockAnalysisCard
                    analysis={archiveRecord}
                    running={false}
                    error={null}
                    onEvidence={onOpenAnalysisEvidence}
                  />
                </div>
              )}
              {archiveLoading && <div className="faint" style={{ padding: 12 }}>读取存档中…</div>}
            </>
          )}
          {stockLoading && <div className="faint" style={{ padding: 24 }}>正在从 opentdx 取 K 线 / 分时…</div>}
          {stockError && (
            <div className="boot-err" style={{ margin: 12 }}>
              行情不可用：{stockError}
            </div>
          )}
          {stock && tab !== 'chip' && tab !== 'analysis' && tab !== 'trace' && (
            <ChartBox tab={tab} stock={stock} />
          )}
          {stock && tab === 'chip' && (
            <div className="chart-box">
              <div className="ch">
                <b>筹码分布</b>
                <span>{stock.chip.method} · derived</span>
                <span className="lg">
                  <span><i style={{ background: 'rgba(246,70,93,.6)', width: 8, height: 8, display: 'inline-block' }} />获利盘</span>
                  <span><i style={{ background: 'rgba(14,203,129,.5)', width: 8, height: 8, display: 'inline-block' }} />套牢盘</span>
                </span>
              </div>
              <div style={{ padding: '4px 8px 6px' }}>
                <ChipProfile chip={stock.chip} bars={stock.kline} height={330} />
              </div>
            </div>
          )}

          {stock && (
            <>
              <div className="vp-stats">
                <div className="vp-stat"><div className="k">成交额</div><div className="v">{yi(stock.quote.amount_yi)}</div></div>
                <div className="vp-stat"><div className="k">换手率</div><div className="v">{stock.quote.turnover.toFixed(2)}%</div></div>
                <div className="vp-stat">
                  <div className="k">主力净流入</div>
                  <div className={`v ${toneOf(stock.flow.main_net_yi)}`}>
                    {stock.flow.main_net_yi > 0 ? '+' : ''}{stock.flow.main_net_yi.toFixed(2)} 亿
                  </div>
                </div>
                <div className="vp-stat">
                  <div className="k">5 日主力</div>
                  <div className={`v ${toneOf(stock.quote.main_net_5d_yi)}`}>
                    {stock.quote.main_net_5d_yi > 0 ? '+' : ''}{stock.quote.main_net_5d_yi.toFixed(2)} 亿
                  </div>
                </div>
                <div className="vp-stat"><div className="k">获利盘</div><div className="v">{(stock.chip.profit_ratio * 100).toFixed(0)}%</div></div>
                <div className="vp-stat"><div className="k">筹码平均成本</div><div className="v">{stock.chip.avg_cost.toFixed(2)}</div></div>
                <div className="vp-stat"><div className="k">90% 成本区间</div><div className="v" style={{ fontSize: 12.5 }}>{stock.chip.range90[0].toFixed(1)}–{stock.chip.range90[1].toFixed(1)}</div></div>
                <div className="vp-stat"><div className="k">板块涨停数</div><div className="v">{stock.sector.sector_limit_ups}</div></div>
              </div>

              <div className="keylevels">
                {stock.key_levels.map((k) => (
                  <span className="kl" key={k.type + k.value}>{k.label} <b>{k.value}</b></span>
                ))}
              </div>

              <div style={{ marginTop: 12, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {stock.sector.concepts.slice(0, 6).map((c) => (
                  <span className="kl" key={c}>{c}</span>
                ))}
                {stock.sector.industry.map((c) => (
                  <span className="kl" key={c} style={{ color: 'var(--faint)' }}>{c}</span>
                ))}
              </div>

              {related.length > 0 && (
                <div style={{ marginTop: 14 }}>
                  <div className="faint" style={{ fontSize: 12, marginBottom: 6 }}>相关挂起判断（点开看证据）</div>
                  {related.map((j) => (
                    <div key={j.id} className="rule-strip" style={{ cursor: 'pointer', marginBottom: 6 }}
                      onClick={() => onEvidence(j)}>
                      <span className="tag">{j.agent}</span>
                      <b>{j.title}</b>
                      <span className="why">证据分 {j.confidence.toFixed(2)} · {j.status_label}</span>
                      <span className="why" style={{ marginLeft: 'auto' }}>证据 {j.evidence.length}</span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        <div className="dr-foot">
          <span>资金流：{stock?.flow.note ?? '仅交叉验证'}</span>
          <span>筹码：{stock?.chip.derived ? '派生口径（换手衰减+三角核）' : '—'}</span>
          <span style={{ marginLeft: 'auto' }}>
            {stock ? `${stock.chip.bars_used} 根日线 · ${stock.data_quality.collected_at}` : ''}
          </span>
        </div>
      </aside>
    </>
  )
}


function ChartBox({ tab, stock }: { tab: 'intraday' | 'daily'; stock: StockDetail }) {
  const priceRef = useRef<HTMLDivElement>(null)
  const volRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const priceEl = priceRef.current
    const volEl = volRef.current
    if (!priceEl || !volEl) return

    // 分时：固定 4 小时（240 分钟）长度，午休折叠。
    // 时间轴用「合成时间」= 09:30 + 交易分钟序号，刻度再映射回墙上时间，
    // 这样半天数据只占左半边，不会被 fitContent 拉满（顶格）。
    const isIntraday = tab === 'intraday'
    const [yy, mo, dd] = stock.as_of.split('-').map(Number)
    const BASE = Math.floor(Date.UTC(yy, mo - 1, dd, 9, 30) / 1000)
    const SESSION_MIN = 240
    const synth = (slot: number): UTCTimestamp => (BASE + slot * 60) as UTCTimestamp
    const slotOf = (t: string): number => {
      const [h, m] = t.split(':').map(Number)
      const mins = h * 60 + m
      return mins < 780 ? mins - 570 : 120 + (mins - 780)
    }
    const realLabel = (time: Time): string => {
      const sec = typeof time === 'number' ? time : 0
      const slot = Math.round((sec - BASE) / 60)
      if (slot === 120) return '11:30/13:00'
      const mins = 570 + slot + (slot > 120 ? 90 : 0)
      return `${String(Math.floor(mins / 60)).padStart(2, '0')}:${String(mins % 60).padStart(2, '0')}`
    }

    const baseOptions = {
      layout: {
        background: { type: ColorType.Solid as const, color: chartTheme.bg },
        textColor: chartTheme.text,
        fontSize: 12,
        attributionLogo: false,
      },
      grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
      crosshair: { mode: 0 as const },
      localization: {
        priceFormatter: (p: number) => p.toFixed(2),
        ...(isIntraday ? { timeFormatter: realLabel } : {}),
      },
      // 与 tdxview 显式对齐：滚轮缩放、按住拖动、触控/鼠标惯性滚动都开。
      // 价量图需要各自声明同一组交互选项，不能只在 timeScale 里写（那不是
      // ChartOptions 的合法位置，v5 下会被忽略）。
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
    }

    const price = createChart(priceEl, {
      ...baseOptions,
      width: priceEl.clientWidth,
      height: 288,
      rightPriceScale: {
        borderVisible: false, minimumWidth: 66, entireTextOnly: true,
        scaleMargins: { top: 0.08, bottom: 0.06 },
      },
      timeScale: {
        borderVisible: false, visible: false, secondsVisible: false,
        minBarSpacing: 0.35,
        ...(isIntraday ? { tickMarkFormatter: realLabel, rightOffset: 3 } : { rightOffset: 7 }),
      },
    })
    const volChart = createChart(volEl, {
      ...baseOptions,
      width: volEl.clientWidth,
      height: 62,
      // 与主图保持同样的价格轴最小宽度，否则两张图的 plot 宽度不同、同一
      // logical range 会映射到不同像素，价量同步时容易抖动。
      rightPriceScale: {
        borderVisible: false, minimumWidth: 66, entireTextOnly: true,
        scaleMargins: { top: 0.18, bottom: 0 },
      },
      timeScale: {
        borderVisible: false, timeVisible: isIntraday, secondsVisible: false,
        minBarSpacing: 0.35,
        ...(isIntraday ? { tickMarkFormatter: realLabel, rightOffset: 3 } : { rightOffset: 7 }),
      },
    })

    const vol = volChart.addSeries(HistogramSeries, {
      priceFormat: {
        type: 'custom',
        minMove: 1,
        formatter: (v: number) => (v >= 10000 ? `${(v / 10000).toFixed(1)}万` : String(Math.round(v))),
      },
      lastValueVisible: false,
      priceLineVisible: false,
    })

    if (tab === 'daily') {
      const s = price.addSeries(CandlestickSeries, {
        upColor: chartTheme.up,
        downColor: chartTheme.down,
        borderUpColor: chartTheme.up,
        borderDownColor: chartTheme.down,
        wickUpColor: chartTheme.up,
        wickDownColor: chartTheme.down,
      })
      s.setData(stock.kline.map((d) => ({
        time: d.d as Time, open: d.o, high: d.h, low: d.l, close: d.c,
      })))
      vol.setData(stock.kline.map((d) => ({
        time: d.d as Time,
        value: d.v,
        color: d.c >= d.o ? 'rgba(246,70,93,0.35)' : 'rgba(14,203,129,0.35)',
      })))
      for (const k of stock.key_levels) {
        const labeled = k.type === 'ma20' || k.type === 'prev_high'
        s.createPriceLine({
          price: k.value,
          color: k.type === 'chip_peak' ? palette.dim
            : k.type === 'ma20' ? palette.pending : palette.accent,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: labeled,
          title: labeled ? k.label : '',
        })
      }
    } else {
      const pts = stock.intraday
      const bars = pts.map((p, i) => ({ ...p, slot: slotOf(p.t), i }))
      const s = price.addSeries(LineSeries, {
        color: palette.up, lineWidth: 2, priceLineVisible: false, lastValueVisible: true,
      })
      const avg = price.addSeries(LineSeries, {
        color: palette.pending, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
      })
      // 固定 4 小时横轴：用 whitespace 数据把时间轴补到 240 分钟，
      // 半天数据只占左半边（fitContent 也只铺满 240 格）。
      const lastSlot = bars.length ? bars[bars.length - 1].slot : 0
      const pad = Array.from({ length: Math.max(0, SESSION_MIN - lastSlot) },
        (_, k) => ({ time: synth(lastSlot + 1 + k) }))
      s.setData([...bars.map((b) => ({ time: synth(b.slot), value: b.p })), ...pad] as never)
      avg.setData([...bars.map((b) => ({ time: synth(b.slot), value: b.avg })), ...pad] as never)
      vol.setData([...bars.map((b) => ({
        time: synth(b.slot),
        value: b.v,
        color: b.p >= (b.i > 0 ? pts[b.i - 1].p : b.p)
          ? 'rgba(246,70,93,0.3)' : 'rgba(14,203,129,0.3)',
      })), ...pad] as never)
      s.createPriceLine({
        price: stock.quote.pre_close,
        color: palette.faint,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: '昨收',
      })
    }

    // 初始视野：分时用 whitespace 填满 09:30–15:00；日 K 对齐 tdxview 的
    // 初始窗口（约 42%）并在右侧留 3 根空位，用户才能向左拖看历史、向右拖。
    if (isIntraday) {
      price.timeScale().fitContent()
      volChart.timeScale().fitContent()
    } else {
      const len = stock.kline.length
      const visibleBars = Math.min(210, Math.max(80, Math.floor(len * 0.42)))
      if (len > visibleBars) {
        const range = { from: len - visibleBars, to: len + 3 }
        price.timeScale().setVisibleLogicalRange(range)
        volChart.timeScale().setVisibleLogicalRange(range)
      } else {
        price.timeScale().fitContent()
        volChart.timeScale().fitContent()
      }
    }

    // 主图与量图时间轴双向同步。v5 的 setVisibleLogicalRange 通过
    // requestAnimationFrame 生效：回调里不能立刻把 locked 改回 false，否则
    // 目标图的滞后回调可能把范围又推回旧值（表现为滚轮/拖动没反应）。
    // 这里同时做 range 相等判断，避免两个图互相回灌。
    const same = (a: { from: number; to: number } | null, b: { from: number; to: number }) =>
      Boolean(a && Math.abs(a.from - b.from) < 1e-4 && Math.abs(a.to - b.to) < 1e-4)
    let syncing = false
    let releaseFrame = 0
    const mirror = (
      target: typeof price,
      range: { from: number; to: number } | null,
    ) => {
      if (!range || syncing) return
      if (same(target.timeScale().getVisibleLogicalRange(), range)) return
      syncing = true
      target.timeScale().setVisibleLogicalRange(range)
      if (releaseFrame) cancelAnimationFrame(releaseFrame)
      releaseFrame = requestAnimationFrame(() => {
        releaseFrame = 0
        syncing = false
      })
    }
    const fromPrice = (range: { from: number; to: number } | null) =>
      mirror(volChart, range)
    const fromVol = (range: { from: number; to: number } | null) =>
      mirror(price, range)
    price.timeScale().subscribeVisibleLogicalRangeChange(fromPrice)
    volChart.timeScale().subscribeVisibleLogicalRangeChange(fromVol)

    const ro = new ResizeObserver(() => {
      price.applyOptions({ width: priceEl.clientWidth })
      volChart.applyOptions({ width: volEl.clientWidth })
    })
    ro.observe(priceEl)

    return () => {
      ro.disconnect()
      if (releaseFrame) cancelAnimationFrame(releaseFrame)
      price.timeScale().unsubscribeVisibleLogicalRangeChange(fromPrice)
      volChart.timeScale().unsubscribeVisibleLogicalRangeChange(fromVol)
      price.remove()
      volChart.remove()
    }
  }, [tab, stock])

  return (
    <div className="chart-box">
      <div className="ch">
        <b>{tab === 'daily' ? '日 K · QFQ' : '分时 · 1 分钟'}</b>
        <span>
          {tab === 'daily'
            ? `${stock.kline.length} 根`
            : `${stock.intraday.length} 点 · 09:30–15:00（240 分钟）`}
        </span>
        <span className="lg">
          {tab === 'daily' ? (
            <>
              <span><i style={{ background: palette.accent }} />昨高/今开</span>
              <span><i style={{ background: palette.pending }} />MA20</span>
            </>
          ) : (
            <>
              <span><i style={{ background: palette.up }} />价格</span>
              <span><i style={{ background: palette.pending }} />均价</span>
            </>
          )}
        </span>
      </div>
      <div ref={priceRef} className="pane-price" />
      <div ref={volRef} className="pane-vol" />
    </div>
  )
}
