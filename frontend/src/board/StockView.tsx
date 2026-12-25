/**
 * 个股模式（v4）：按用户第 4 轮反馈重排。
 *
 *   ┌ 页头：← 返回 | 名称 代码 价格 … | ★加自选 | 记录买卖 | 搜索 | 日期 ▾ | 专注 ┐
 *   ├ 页签：分时 日K 5分 筹码 竞价 分析（竞价同时在分时左侧常显）              │
 *   ├────────────┬───────────────────────────────┬───────────────────────────┤
 *   │ 竞价竖条    │ 主图（与所选周期一致）          │ 筹码分布（高度=主图高度）  │
 *   │ 09:15–09:25│ 量                             │ 周期同步：日K↔60日筹码     │
 *   │            │ 资金流                          │ 5分↔近10日                │
 *   └────────────┴───────────────────────────────┴───────────────────────────┘
 *
 * 关键修正（都来自你的原话）：
 *   - **筹码与周期/高度对应**：筹码窗口随页签变化，且与主图等高（同一 flex 行）；
 *   - **竞价拼在分时左侧**：不再藏在一个页签里；
 *   - **个股分析补回**：`StockAnalysisCard`（一键分析 + 结论 + 证据）接回「分析」页；
 *   - **加自选 / 快捷记录买卖**：页头直接可点（`watchAdd` / `QuickFillEntry`）；
 *   - **搜索指定标的 + 看指定 K 线的分时**：页头搜索框 + 日期下拉 + 点日K 的某根看当日分时。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { IvChartResponse, StockDetail } from '../types'
import { pct, toneOf, yi } from '../format'
import { useFocus, STOCK_TABS, type StockTab } from './useFocus'
import { useStock } from './useStockCache'
import { useChip } from './useChip'
import { AnalysisPane } from './AnalysisPane'
import { IntradayChart, type IntradayP, type IvMark } from './IntradayChart'
import { CandleChart, type Bar } from './CandleChart'
import { ChipRail } from './ChipRail'
import { AuctionAside } from './AuctionAside'
import { useSize } from './useSize'
import { useStore } from '../store/useStore'
import { QuickFillEntry } from '../components/QuickFillEntry'
import { StockSearch } from './StockSearch'

const PERIOD_OF: Record<string, number> = { intraday: 1, m5: 5 }

/** 筹码窗口跟随周期：日K 看 60 日筹码，5分看 10 日 */
/** 页签 → 筹码窗口（日线根数）。分时看当日成本，5 分看 5 日，日K 看 60 日 */
/**
 * 页签 → 筹码口径。
 *   0  = 当日分钟筹码（分时成交 + 换手衰减）
 *   -5 = 5 日分时筹码（5 个交易日的分钟成交合并，不是 5 根日线）
 *   >0 = 日线根数
 */
const CHIP_WINDOW_BARS: Record<string, number> = {
  intraday: 0,
  m5: -5,
  daily: 60,
  chip: 120,
  auction: 60,
  analysis: 60,
}

function useIvChart(code: string, period: number, day: string) {
  const [data, setData] = useState<IvChartResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    if (!code) return
    let alive = true
    setLoading(true)
    setError(null)
    api.ivChart(code, day || undefined, period)
      .then((r) => { if (alive) setData(r) })
      .catch((e) => {
        if (!alive) return
        // 失败要留痕：原来静默 setData(null)，界面显示成"没有分时数据"，
        // 用户无法区分"真没数据"和"请求失败"。
        setData(null)
        setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [code, period, day, nonce])

  return { data, loading, error, reload: () => setNonce((n) => n + 1) }
}

function barsToIntraday(bars: IvChartResponse['bars']): IntradayP[] {
  return bars.filter((b) => b.c !== null)
    .map((b) => ({ t: b.t, p: b.c as number, avg: b.avg ?? (b.c as number), v: b.v }))
}



export function StockView({ focusCode, focusName }: { focusCode: string; focusName: string }) {
  const tab = useFocus((s) => s.tab)
  const setTab = useFocus((s) => s.setTab)
  const reviewDay = useFocus((s) => s.reviewDay)
  const setReviewDay = useFocus((s) => s.setReviewDay)
  const showBoard = useFocus((s) => s.showBoard)
  const zen = useFocus((s) => s.zen)
  const setZen = useFocus((s) => s.setZen)
  const openStock = useFocus((s) => s.openStock)

  // 筹码口径随页签：分时=当日分钟筹码，5分=5日分时池，日K/筹码=日线窗口
  const chipWindow = CHIP_WINDOW_BARS[tab] ?? 60
  const { chip, label: chipLabel, basis: chipBasis, loading: chipLoading } = useChip(focusCode, chipWindow)
  // 图表数据与筹码窗口无关，固定用日线 60 窗口那份，避免切页签重复拉取整份详情
  const stock = useStock(focusCode, 60)
  const code = focusCode
  const name = stock?.name || focusName || code

  // 自选 / 记录买卖
  const watchlist = useStore((s) => s.watchlist)
  const watchBusy = useStore((s) => s.watchBusy)
  const toggleWatch = useStore((s) => s.toggleWatch)
  const loadWatchlist = useStore((s) => s.loadWatchlist)
  const watched = watchlist.some((w) => w.code === code)
  const [fillOpen, setFillOpen] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)

  useEffect(() => { void loadWatchlist() }, [loadWatchlist, code])

  // 分钟数据覆盖日期（只用于判断"这天能否回看"，不再做下拉菜单）
  const [covDays, setCovDays] = useState<string[]>([])
  const [covMsg, setCovMsg] = useState<{ day: string; nearest: string } | null>(null)
  useEffect(() => {
    if (!code) return
    let alive = true
    api.ivChartDays(code, 120)
      .then((r) => { if (alive) setCovDays(r.days ?? []) })
      .catch(() => { if (alive) setCovDays([]) })
    return () => { alive = false }
  }, [code])
  const covSet = useMemo(() => new Set(covDays), [covDays])

  const period = PERIOD_OF[tab] ?? 1
  const iv = useIvChart(code, period, reviewDay)

  const intraday = useMemo<IntradayP[]>(() => {
    const local = (stock?.intraday ?? []).filter((p) => p.p > 0)
    if (!reviewDay && local.length > 1) return local.map((p) => ({ t: p.t, p: p.p, avg: p.avg, v: p.v }))
    return barsToIntraday(iv.data?.bars ?? [])
  }, [stock, iv.data, reviewDay])

  // 日K分页：先展示 /stock/{code} 自带的近 250 根，拖到左缘再向前读本地历史。
  // 不截成 120：详情接口已有的更早 K 根先免费给出，真正到边才发请求。
  const [dailyOlder, setDailyOlder] = useState<Bar[]>([])
  const [dailyMore, setDailyMore] = useState(true)
  const [dailyLoading, setDailyLoading] = useState(false)
  const [dailyMsg, setDailyMsg] = useState('')
  const dailyBusyRef = useRef(false)
  const dailyCodeRef = useRef(code)

  useEffect(() => {
    dailyCodeRef.current = code
    dailyBusyRef.current = false
    setDailyOlder([])
    setDailyMore(true)
    setDailyLoading(false)
    setDailyMsg('')
  }, [code])

  const dailyBars = useMemo<Bar[]>(() => {
    const byDate = new Map<string, Bar>()
    for (const k of stock?.kline ?? []) {
      // t 只用于坐标轴显示；d 保留完整日期，供"点 K 线看当天分时"使用
      byDate.set(k.d, { t: k.d.slice(2), d: k.d, o: k.o, h: k.h, l: k.l, c: k.c, v: k.v })
    }
    for (const b of dailyOlder) {
      if (b.d && !byDate.has(b.d)) byDate.set(b.d, b)
    }
    return [...byDate.values()].sort((a, b) => String(a.d).localeCompare(String(b.d)))
  }, [stock, dailyOlder])

  const loadMoreDaily = async () => {
    if (dailyBusyRef.current || !dailyMore) return
    const oldest = dailyBars[0]?.d
    if (!oldest) return
    dailyBusyRef.current = true
    const reqCode = code
    setDailyLoading(true)
    setDailyMsg('')
    try {
      const r = await api.stockKlinePage(reqCode, { before: oldest, limit: 120 })
      if (dailyCodeRef.current !== reqCode) return
      const older = r.bars
        .filter((k) => k.d && k.d < oldest)
        .map((k) => ({ t: k.d.slice(2), d: k.d, o: k.o, h: k.h, l: k.l, c: k.c, v: k.v }))
      if (older.length) {
        setDailyOlder((prev) => {
          const seen = new Set(prev.map((b) => b.d))
          return [...older.filter((b) => !seen.has(b.d)), ...prev]
        })
      }
      setDailyMore(Boolean(r.has_more) && older.length > 0)
      if (!r.has_more) {
        setDailyMsg(r.earliest ? `已到本地最早历史 ${r.earliest}` : '已到本地最早历史')
      }
    } catch {
      if (dailyCodeRef.current === reqCode) setDailyMsg('加载更早日K失败，拖到左缘可重试')
    } finally {
      if (dailyCodeRef.current === reqCode) {
        dailyBusyRef.current = false
        setDailyLoading(false)
      }
    }
  }

  const q = stock?.quote

  return (
    <div className="stockpage">
      {/* 页头 */}
      <div className="stock-head">
        <button className="back-btn" onClick={() => showBoard()} title="返回看板（Esc）">← 返回</button>
        <span className="head-info">
          <span className="nm">{name}</span>
          <span className="cd">{code}</span>
          {q && (
            <>
              <span className={`px ${toneOf(q.chg)}`}>{q.close.toFixed(2)}</span>
              <span className={`ch ${toneOf(q.chg)}`}>{pct(q.chg)}</span>
              <span className="kv">开 <b>{q.open.toFixed(2)}</b></span>
              <span className="kv">高 <b>{q.high.toFixed(2)}</b></span>
              <span className="kv">低 <b>{q.low.toFixed(2)}</b></span>
              <span className="kv">昨 <b>{q.pre_close.toFixed(2)}</b></span>
              <span className="kv">量比 <b>{q.vol_ratio?.toFixed(2) ?? '—'}</b></span>
              <span className="kv">换手 <b>{q.turnover != null ? `${q.turnover.toFixed(1)}%` : '—'}</b></span>
              <span className="kv">额 <b>{yi(q.amount_yi)}</b></span>
              <span className="kv">主净 <b className={toneOf(q.main_net_yi)}>{q.main_net_yi >= 0 ? '+' : ''}{(q.main_net_yi ?? 0).toFixed(2)}亿</b></span>
            </>
          )}
        </span>
        <span className="grow" />
        <DayBadge source={iv.data?.source} reviewDay={reviewDay} />
        <button
          className={`icobtn wide ${watched ? 'on' : ''}`}
          disabled={watchBusy}
          onClick={() => void toggleWatch(code, name)}
          title={watched ? '已在自选，点击移出' : '加入自选：盘中按异动自动复算并提醒'}
        >
          {watched ? '★ 已自选' : '☆ 加自选'}
        </button>
        <button className={`icobtn wide ${fillOpen ? 'on' : ''}`} onClick={() => setFillOpen((v) => !v)}
          title="记录一笔成交（仅本地，不同步券商）">
          ✎ 记录买卖
        </button>
        <button className="icobtn wide" onClick={() => setSearchOpen(true)} title="搜索其它标的">🔍 搜索</button>
        {/* 日期下拉已删除：点日K某根即可回看那天（用户："通过k线点击就够了"） */}
        <button className={`icobtn wide ${zen ? 'on' : ''}`} onClick={() => setZen(!zen)} title="专注：临时收起观察池与讨论">
          {zen ? '退出专注' : '专注'}
        </button>
      </div>

      {fillOpen && (
        <div className="fillrow">
          {/* 保存后不卸载：成功回执 + 本票最近成交要留在屏幕上（以前 setFillOpen(false)
              会把「已记账」一起卸掉，用户点完只看到表单消失）。 */}
          <QuickFillEntry
            code={code}
            name={name}
            defaultPrice={q?.close}
          />
        </div>
      )}

      {/* 页签 */}
      <div className="stock-tabs">
        {STOCK_TABS.map((t) => (
          <button key={t.id} className={`stab ${tab === t.id ? 'on' : ''}`}
            onClick={() => setTab(t.id as StockTab)}>
            {t.label}
          </button>
        ))}
        <span className="grow" />
        {covMsg ? (
          <span className="cov-hint">
            {covMsg.day} 没有分钟数据（本地 {covDays.length} 天有覆盖，中间有缺口）
            {covMsg.nearest && (
              <button
                className="cov-btn"
                onClick={() => { const d = covMsg.nearest; setCovMsg(null); setTab('intraday'); setReviewDay(d) }}
              >
                看 {covMsg.nearest}
              </button>
            )}
            <button className="cov-btn" onClick={() => setCovMsg(null)}>忽略</button>
          </span>
        ) : (
          reviewDay && <span className="tag3 warn">回看 {reviewDay}</span>
        )}
        {reviewDay && (
          <button
            className="review-today-btn"
            onClick={() => { setCovMsg(null); setReviewDay(''); setTab('intraday') }}
            title="退出历史回看，返回当日分时"
          >
            ← 回到当日分时
          </button>
        )}
        {tab === 'daily' && covDays.length > 0 && !covMsg && (
          <span className="faint" style={{ fontSize: 12 }}>点某根K线看该日分时（本地 {covDays.length} 天有分钟数据）</span>
        )}
        {iv.loading && <span className="faint" style={{ fontSize: 12.5 }}>取数中…</span>}
        {tab === 'daily' && (dailyLoading || dailyMsg) && (
          <span className="faint" style={{ fontSize: 12 }}>{dailyLoading ? '加载更早历史中…' : dailyMsg}</span>
        )}
      </div>

      <div className="stock-body">
        <div className="stock-main">
          {tab === 'intraday' && (
            <IntradayPane
              points={intraday}
              preClose={q?.pre_close}
              onPickDay={(day) => setReviewDay(day)}
              auction={iv.data?.auction_ticks ?? []}
              ivMarks={iv.data?.iv_marks ?? []}
              loading={iv.loading || !stock}
              error={iv.error}
              onRetry={() => iv.reload()}
            />
          )}
          {tab === 'daily' && (
            <CandlePane bars={dailyBars} empty="暂无日K数据"
              onPickBar={(d) => {
                // 只在本地真有分钟数据的日期上回看，缺数据就明确告知（不假装加载）
                if (covSet.size === 0 || covSet.has(d)) {
                  setCovMsg(null)
                  setTab('intraday')
                  setReviewDay(d)
                } else {
                  const nearest = [...covSet].filter((x) => x <= d).sort().pop()
                    ?? [...covSet].sort()[0] ?? ''
                  setCovMsg({ day: d, nearest })
                }
              }}
              levels={stock?.key_levels}
              onReachStart={() => void loadMoreDaily()} />
          )}
          {tab === 'm5' && <M5Pager code={code} reviewDay={reviewDay} />}
          {tab === 'analysis' && (
            <div className="pane-grow analysis-pane"><AnalysisPane code={code} day={reviewDay || undefined} /></div>
          )}
          {(tab === 'intraday' || tab === 'daily' || tab === 'm5') && q && <FlowPane stock={stock} />}
        </div>

        {/* 右栏（仿 Binance）：筹码在上、竞价在下，**常驻**，不再是页签 */}
        <div className="stock-aside">
          <div className="aside-chips">
            <ChipRail chip={chip} label={chipLabel} basis={chipBasis} loading={chipLoading} />
          </div>
          <div className="aside-auction">
            <AuctionAside code={code} auction={iv.data?.auction ?? null} preClose={q?.pre_close} />
          </div>
        </div>
      </div>

      {searchOpen && (
        <StockSearch
          onClose={() => setSearchOpen(false)}
          onPick={(c, n) => { setSearchOpen(false); openStock(c, n, 'intraday') }}
        />
      )}
    </div>
  )
}

/** 分时：容器量高度 → 图；点横轴某处 → 回看该日（仅实时模式下可切） */
function IntradayPane({ points, preClose, onPickDay, loading, error, onRetry, auction, ivMarks }: {
  points: IntradayP[]; preClose?: number; onPickDay: (d: string) => void
  /** 集合竞价逐笔：画在分时左段（09:15–09:25） */
  auction?: Array<{ t: string; price: number; matched: number; unmatched: number }>
  /** 区间规则标注（scanner 在该区间边界对这只票的规则命中） */
  ivMarks?: IvMark[]
  /** 数据仍在加载（此时 0 个点不代表"没有分时"） */
  loading?: boolean
  /** 取数失败原因 */
  error?: string | null
  onRetry?: () => void
}) {
  const { ref, h } = useSize<HTMLDivElement>()
  void onPickDay
  const [pickedMark, setPickedMark] = useState<IvMark | null>(null)

  // 四态：有图 / 加载中 / 失败可重试 / 确实没有
  let body: React.ReactNode = null
  if (h > 0 && points.length > 1) {
    body = (
      <IntradayChart
        points={points}
        preClose={preClose}
        height={h}
        auction={auction}
        ivMarks={ivMarks}
        onPickMark={setPickedMark}
      />
    )
  } else if (loading) {
    body = (
      <div className="intraday-wait">
        <b>分时加载中…</b>
        <span>正在取当日逐笔，通常 1–3 秒。数据到齐后会自动出现。</span>
      </div>
    )
  } else if (error) {
    body = (
      <div className="intraday-wait">
        <b>分时取数失败</b>
        <span>{error}</span>
        {onRetry && <button className="icobtn wide" onClick={onRetry}>重试</button>}
      </div>
    )
  } else {
    body = (
      <div className="intraday-wait">
        <b>这天的分时没有数据</b>
        <span>该交易日没有逐笔/分时记录（停牌、未落盘，或还没开盘）。左侧「竞价」仍会给出撮合信息。</span>
        {onRetry && <button className="icobtn wide" onClick={onRetry}>重新加载</button>}
      </div>
    )
  }

  return (
    <div className="pane-grow" ref={ref}>
      {body}
      {pickedMark && <MarkDetail mark={pickedMark} onClose={() => setPickedMark(null)} />}
    </div>
  )
}

/** 点击规则色带后展开的明细：该区间命中的规则、依据、确认条件、否证条件。
 *
 *  设计上**只列事实**：不下结论、不排序、不隐藏同区间的其它规则。
 *  ``confirm`` / ``falsify`` 以前在落库时被丢掉，是人能不能继续跟踪的唯一抓手。
 */
function MarkDetail({ mark, onClose }: { mark: IvMark; onClose: () => void }) {
  const dirLabel: Record<string, string> = { bullish: '偏多候选', bearish: '偏空候选', neutral: '中性', faking: '假装强势' }
  return (
    <div className="iv-mark-detail">
      <div className="iv-md-head">
        <b>{mark.iv_code}</b>
        <span className={`iv-md-dir ${mark.direction}`}>{dirLabel[mark.direction] ?? mark.direction}</span>
        <span className="iv-md-rule">{mark.rule_id} {mark.rule_name}</span>
        <span className="faint">证据 {mark.evidence_level} · 强度 {mark.strength.toFixed(2)}</span>
        <button className="icobtn" onClick={onClose}>×</button>
      </div>
      <div className="iv-md-basis">{mark.basis}</div>
      <div className="iv-md-nums">
        {mark.z_pts != null && <span>z={mark.z_pts.toFixed(2)}</span>}
        {mark.close_pos != null && <span>收盘位置={mark.close_pos.toFixed(2)}</span>}
      </div>
      {mark.confirm && mark.confirm.length > 0 && (
        <div className="iv-md-cond ok"><b>确认</b>{mark.confirm.join('；')}</div>
      )}
      {mark.falsify && mark.falsify.length > 0 && (
        <div className="iv-md-cond bad"><b>否证</b>{mark.falsify.join('；')}</div>
      )}
    </div>
  )
}


/**
 * 5 分钟 K 线分页器：可以一直向前翻（跨交易日）。
 *
 * 交互：图左上角按钮「加载更早」；每次 48 根（≈一个交易日）。
 * 数据：`/api/v2/iv/bars`，服务端会用 `before=HH:MM` 返回更早的一页，
 * 当天翻完之后再接上一交易日的尾部，保证连续。
 * 向前拖/缩到左缘时也会自动调用同一分页接口（按钮保留为可发现的手动入口）。
 */
function M5Pager({ code, reviewDay }: { code: string; reviewDay: string }) {
  const [bars, setBars] = useState<Bar[]>([])
  const [cursor, setCursor] = useState<{ day: string; before: string } | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [earliestDay, setEarliestDay] = useState('')
  const [backfillBusy, setBackfillBusy] = useState(false)
  const [backfillMsg, setBackfillMsg] = useState('')
  const [loading, setLoading] = useState(false)
  const [nonce, setNonce] = useState(0)
  const [pageErr, setPageErr] = useState('')
  const loadingRef = useRef(false)
  const { ref, h } = useSize<HTMLDivElement>()

  // 首次加载 / 换票 / 换回看日 → 重置
  useEffect(() => {
    let alive = true
    setBars([])
    setCursor(null)
    setHasMore(false)
    setLoading(true)
    setPageErr('')
    loadingRef.current = true
    // ETF/LOF 的分钟数据没有本地落盘（tdxview canonical 仅覆盖个股），
    // 直接用实时的今日 5 分钟接口，避免 /iv/bars 在候选日里空转。
    if (!reviewDay && /^(?:1|5)\d{5}$/.test(code)) {
      api.ivChart(code, undefined, 5)
        .then((r) => {
          if (!alive) return
          setBars((r.bars ?? [])
            .filter((b) => b.c !== null)
            .map((b) => ({
              t: `${r.day.slice(5)} ${b.t}`, d: r.day,
              o: b.o ?? 0, h: b.h ?? 0, l: b.l ?? 0, c: b.c as number, v: b.v,
            })))
          setCursor(null)
          setHasMore(false)
          setEarliestDay('')
        })
        .catch(() => { if (alive) setBars([]) })
        .finally(() => {
          if (!alive) return
          loadingRef.current = false
          setLoading(false)
        })
      return () => { alive = false }
    }
    api.ivBarsPage(code, { period: 5, day: reviewDay || undefined, limit: 48 })
      .then((r) => {
        if (!alive) return
        setBars(r.bars.map((b) => ({
          t: `${r.day.slice(5)} ${b.t}`, d: r.day,
          o: b.o ?? 0, h: b.h ?? 0, l: b.l ?? 0, c: b.c ?? 0, v: b.v,
        })))
        // 游标用本页第一根的原始时刻（HH:MM），跨日时后端会接上一交易日的尾部
        setCursor({ day: r.next_day ?? r.day, before: r.next_before ?? '' })
        setHasMore(Boolean(r.has_more))
        setEarliestDay(r.earliest ?? '')
      })
      .catch(() => { if (alive) setBars([]) })
      .finally(() => {
        if (!alive) return
        loadingRef.current = false
        setLoading(false)
      })
    return () => { alive = false }
  }, [code, reviewDay, nonce])

  /** 回补更早的分钟数据（后端已有接口，这里只是把入口放出来） */
  const startBackfill = async () => {
    setBackfillBusy(true)
    setBackfillMsg('')
    try {
      const r = await api.ivBackfillStart()
      if (!r.started) {
        setBackfillMsg(`回补未启动：${r.error ?? '未知原因'}`)
        return
      }
      // 启动 ≠ 成功：后台线程可能马上失败。必须等 running=false 后再看
      // last_error；旧文案“回补已启动，完成后可…”会在已失败时还在骗人。
      setBackfillMsg('回补已启动，正在等待结果…')
      for (let i = 0; i < 8; i += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 700))
        const st = await api.ivStatus()
        const bf = st.backfill
        if (bf?.running) {
          setBackfillMsg(`回补中… ${bf.current ?? '准备中'} · ${bf.done_hdays.length}/${bf.target_hdays.length} 日`)
          continue
        }
        if (bf?.last_error) {
          setBackfillMsg(`回补失败：${bf.last_error}`)
          return
        }
        setBackfillMsg(`回补完成：${st.coverage?.hdays_available ?? 0}/${st.coverage?.hdays_required ?? 20} 个交易日有覆盖，正在重新加载…`)
        setNonce((n) => n + 1)
        return
      }
      setBackfillMsg('回补仍在运行，请稍后回到本页查看进度')
    } catch (e) {
      setBackfillMsg(`回补失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBackfillBusy(false)
    }
  }

  const loadEarlier = async () => {
    if (loadingRef.current || !hasMore || !cursor?.day) return
    loadingRef.current = true
    setLoading(true)
    setPageErr('')
    try {
      const r = await api.ivBarsPage(code, {
        period: 5,
        day: cursor.day,
        before: cursor.before,
        limit: 48,
      })
      // 用「日期 时间」做唯一键：跨日时仅 HH:MM 会与上一页重名，React 会把它们合并掉
      const older = r.bars.map((b) => ({
        t: `${r.day.slice(5)} ${b.t}`, d: r.day,
        o: b.o ?? 0, h: b.h ?? 0, l: b.l ?? 0, c: b.c ?? 0, v: b.v,
      }))
      setBars((prev) => {
        const seen = new Set(prev.map((x) => x.t))
        return [...older.filter((x) => !seen.has(x.t)), ...prev]
      })
      // 下一次游标由服务端给出：跨日时 next_day 是上一交易日，next_before 为空表示从该日尾部开始
      setCursor({ day: r.next_day ?? r.day, before: r.next_before ?? '' })
      setHasMore(Boolean(r.has_more))
      setEarliestDay(r.earliest ?? earliestDay)
    } catch {
      setPageErr('加载更早失败，拖到左缘可重试')
    } finally {
      loadingRef.current = false
      setLoading(false)
    }
  }

  return (
    <div className="pane-grow" ref={ref}>
      <div className="m5-bar">
        <span className="faint">
          5 分钟 · {bars.length} 根
          {bars.length > 0 && ` · ${bars[0].t.slice(0, 5)} ~ ${bars[bars.length - 1].t.slice(0, 5)}`}
        </span>
        <button className="icobtn wide" disabled={loading || !hasMore} onClick={() => void loadEarlier()}>
          {loading ? '加载中…' : hasMore ? '← 加载更早' : earliestDay ? `已到本地最早 ${earliestDay.slice(5)}` : '已到最早'}
        </button>
        {!hasMore && (
          <button className="icobtn wide" disabled={backfillBusy} onClick={() => void startBackfill()}
            title="向后端请求回补更早的分钟数据（完成后可继续向前翻页）">
            {backfillBusy ? '回补中…' : '⟲ 回补更早'}
          </button>
        )}
        {backfillMsg && <span className="faint m5-msg">{backfillMsg}</span>}
        {pageErr && <span className="faint m5-msg">{pageErr}</span>}
      </div>
      {h > 0 && bars.length > 1
        ? <CandleChart
            bars={bars}
            height={Math.max(120, h - 28)}
            onReachStart={() => void loadEarlier()}
          />
        : (
          <div className="m5-empty">
            <span>{loading ? '取数中…' : '该交易日没有 5 分钟数据'}</span>
            {!loading && (
              <button className="icobtn wide" disabled={backfillBusy} onClick={() => void startBackfill()}>
                {backfillBusy ? '回补中…' : '⟲ 回补分钟数据'}
              </button>
            )}
            {backfillMsg && <span className="faint" style={{ fontSize: 12 }}>{backfillMsg}</span>}
          </div>
        )}
    </div>
  )
}

function CandlePane({ bars, empty, onPickBar, levels, onReachStart }: {
  bars: Bar[]
  empty: string
  onPickBar?: (d: string) => void
  levels?: Array<{ label: string; value: number; type?: string }>
  onReachStart?: () => void
}) {
  const { ref, h } = useSize<HTMLDivElement>()
  return (
    <div className="pane-grow" ref={ref}>
      {h > 0 && bars.length > 1
        ? <CandleChart bars={bars} height={h} onPickBar={onPickBar} levels={levels} onReachStart={onReachStart} />
        : <div className="cmp-empty" style={{ height: '100%' }}>{empty}</div>}
    </div>
  )
}

/** 当日资金流：主买/主卖 + 散户净 */
function FlowPane({ stock }: { stock: StockDetail | null }) {
  const f = stock?.flow
  if (!f) return null
  const total = Math.abs(f.main_in_yi) + Math.abs(f.main_out_yi) || 1
  const inPct = (Math.abs(f.main_in_yi) / total) * 100
  return (
    <div className="flow-pane">
      <div className="fp-head">
        <b>资金流</b>
        <span className={toneOf(f.main_net_yi)}>净 {f.main_net_yi >= 0 ? '+' : ''}{f.main_net_yi.toFixed(2)} 亿</span>
        <span className="faint">主买 {f.main_in_yi.toFixed(2)} · 主卖 {f.main_out_yi.toFixed(2)}</span>
        <span className="grow" />
        <span className="faint">{f.derived ? '派生口径' : '逐笔口径'} · 散户 {f.retail_net_yi >= 0 ? '+' : ''}{f.retail_net_yi?.toFixed(2)} 亿</span>
      </div>
      <div className="fp-bar">
        <i className="in" style={{ width: `${inPct}%` }} />
        <i className="out" style={{ width: `${100 - inPct}%` }} />
      </div>
      <div className="fp-note">{f.note}</div>
    </div>
  )
}

function DayBadge({ source, reviewDay }: { source?: string; reviewDay: string }) {
  if (reviewDay) return <span className="daybadge">回看 {reviewDay}</span>
  if (!source) return null
  const m = /^prev:(\d{4}-\d{2}-\d{2})$/.exec(source)
  if (m) return <span className="daybadge prev" title="当前时段（开盘前/盘后/停牌）没有当日数据，显示前一个交易日">前一日 {m[1].slice(5)}</span>
  if (source === 'live') return <span className="daybadge now" title="当日实时分时">当日</span>
  return null
}
