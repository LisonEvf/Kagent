/**
 * 看板根组件（v3 骨架）。
 *
 * ## 和旧 App.tsx 的关系
 *
 * 旧 `App.tsx` 把「状态条 + 左栏 + 主舞台 + 右栏 + 页脚」写死在一个文件里，
 * 主舞台是一条 5000–6900px 的长滚动条，判断挂起台排在第三块。
 *
 * 新结构是一张**四栏看板**，整体占满视口、面板各自滚动（`min-height:0`）：
 *
 *   ┌ 顶栏 26：市场数字 + 时钟/告警/取数 ──────────────────────────┐
 *   ├ 持仓带 28：常驻，空仓不渲染 ─────────────────────────────────┤
 *   ├ 导航 30：看板 / 观察池 / 讨论 / 脉冲 / 验证 · 工具 ──────────┤
 *   ├ 时间轴 32：当日闭环 + 下一验证倒计时（点击回看，PR3）─────────┤
 *   └ 观察池 240 │ 主舞台 1fr │ 判断条 270 │ 讨论 300 ─────────────┘
 *
 * ## 数据与副作用
 *
 * 全部沿用 `useStore`，一处都没有新增接口：
 *   bootstrap（45s TTL）/ judgements（25s）/ market（15s）/ tick（1s）/
 *   SSE `/api/v2/stream`（alert / message / analysis / pulse）/ 观察卡 30s。
 * 这一版**不改任何数据语义**，只改这些数据"摆在哪里"。
 *
 * ## 未变的行为（刻意保留）
 *
 *  - 关注弹窗自动弹出一次（同一条告警永不自动弹第二次，见 alertStore）；
 *  - 所有浮层（关注弹窗 / 证据链 / 核验面板 / 历史 / 复盘 / 扫描 …）暂时沿用；
 *  - 人工决策留痕（采纳 / 存疑）不变——UI 不产生任何交易指令。
 */

import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { TopBar } from './TopBar'
import { PositionStrip } from './PositionStrip'
import { StanceBar } from './StanceBar'
import { StockSearch } from './StockSearch'
import { TimelineBar } from './TimelineBar'
import { WatchPoolRail } from './WatchPoolRail'
import { StageArea } from './StageArea'
import { JudgeRail } from './JudgeRail'
import { EvidenceLayerProvider, suppressEvidenceFocus } from './EvidenceLayer'

import { DiscussionFlow } from '../components/DiscussionFlow'
import { EvidenceDrawer } from '../components/EvidenceDrawer'
import { AttentionModal } from '../components/AttentionModal'
import { HistoryPage } from '../components/HistoryPage'
import { AlertHistory } from '../components/AlertHistory'
import { WatchArchivePanel } from '../components/WatchArchivePanel'
import { FollowWatchPanel } from '../components/FollowWatchPanel'
import { VerdictLedger } from '../components/VerdictLedger'
import { WeightPanel } from '../components/WeightPanel'
import { AdvisorPanel } from '../components/AdvisorPanel'
import { ReviewPanel } from '../components/ReviewPanel'
import { IvScanPage } from '../components/IvScanPage'
import { IvChartPage } from '../components/IvChartPage'
import { HoldingsManager } from '../components/HoldingsManager'
import { CloudAccount } from '../components/CloudAccount'
import { LlmSettings } from '../components/LlmSettings'
import { isCloudClient } from '../cloud'
import { useCollapse } from '../useCollapse'
import { useFocus, type StockTab } from './useFocus'
import { usePhaseRecipe } from './usePhaseRecipe'

import { loadSeen, markPopped, pushHistory, type AlertHistoryItem } from '../alertStore'
import { useStore } from '../store/useStore'
import { whenDesktopReady } from '../desktop'

export default function App() {
  // 是否运行在桌面客户端（无边框窗口）：决定顶栏兼作标题栏并显示自绘按钮。
  // 浏览器里 window.pywebview 不存在 → 恒为 false → 一个按钮都不渲染。
  const [desktop, setDesktop] = useState(false)
  // 顶栏 DOM 节点：拖动 / 双击最大化挂在它上面（见 useWindowDrag）。
  // 用 useRef<HTMLHeadElement> 让 TS 推成 RefObject<HTMLHeadElement>，
  // 直接匹配 <header ref> 的类型；传出去时向上兼容成 HTMLElement。
  const barRef = useRef<HTMLHeadElement>(null)
  useEffect(() => {
    let alive = true
    void whenDesktopReady().then((ready) => {
      if (alive && ready) setDesktop(true)
    })
    return () => {
      alive = false
    }
  }, [])

  const data = useStore((s) => s.data)
  const loading = useStore((s) => s.loading)
  const error = useStore((s) => s.error)
  const refreshing = useStore((s) => s.refreshing)
  const evidence = useStore((s) => s.evidence)
  const alert = useStore((s) => s.alert)
  const decisions = useStore((s) => s.decisions)
  const toast = useStore((s) => s.toast)
  const stockCache = useStore((s) => s.stockCache)
  const alertAutoShown = useStore((s) => s.alertAutoShown)
  const unseenAlerts = useStore((s) => s.unseenAlerts)

  const loadBootstrap = useStore((s) => s.loadBootstrap)
  const refresh = useStore((s) => s.refresh)
  const refreshJudgements = useStore((s) => s.refreshJudgements)
  const refreshTick = useStore((s) => s.refreshTick)
  const refreshAnalysis = useStore((s) => s.refreshAnalysis)
  const runAnalysis = useStore((s) => s.runAnalysis)
  const runStockAnalysis = useStore((s) => s.runStockAnalysis)
  const setAnalysis = useStore((s) => s.setAnalysis)
  const appendLiveMessage = useStore((s) => s.appendLiveMessage)
  const pushLiveAlert = useStore((s) => s.pushLiveAlert)
  const openEvidence = useStore((s) => s.openEvidence)
  const closeEvidence = useStore((s) => s.closeEvidence)
  const setEvidenceTab = useStore((s) => s.setEvidenceTab)
  const openAlert = useStore((s) => s.openAlert)
  const closeAlert = useStore((s) => s.closeAlert)
  const decide = useStore((s) => s.decide)
  const clearToast = useStore((s) => s.clearToast)
  const loadStock = useStore((s) => s.loadStock)
  const action = useStore((s) => s.action)
  const actionError = useStore((s) => s.actionError)
  const loadAction = useStore((s) => s.loadAction)
  const loadAuction = useStore((s) => s.loadAuction)
  // 竞价数据在本骨架里还没有消费方（PR2 的竞价模式用），保留加载即可
  void useStore.getState().auction
  const analysis = useStore((s) => s.analysis)
  
  const loadFills = useStore((s) => s.loadFills)
  const watchlist = useStore((s) => s.watchlist)
  const watchLimit = useStore((s) => s.watchLimit)
  const loadWatchlist = useStore((s) => s.loadWatchlist)
  const toggleWatch = useStore((s) => s.toggleWatch)

  const hasData = Boolean(data)

  // ─────────── 主图位焦点（看板 ⇄ 个股 原位切换） ───────────
  const focusMode = useFocus((s) => s.mode)
  const focusCode = useFocus((s) => s.code)
  const zen = useFocus((s) => s.zen)
  const reviewKey = useFocus((s) => s.reviewKey)
  const openStockFocus = useFocus((s) => s.openStock)
  /** 1366 这类窄屏：进个股模式时自动折叠判断条，把宽度让给主图（用户已确认此行为） */
  const [narrow, setNarrow] = useState(() => window.innerWidth < 1440)

  /**
   * 打开一只票 = 切到主图位的个股模式。
   * 旧流程是弹「核验面板」抽屉（840px 浮层 + backdrop 模糊整屏），
   * 现在改成原位切换：观察池/判断条/时间轴全都还在，Esc 或「← 返回看板」回来。
   */
  const openInStage = (code: string, name: string, tab?: StockTab) => {
    if (!code) return
    // 搜索用裸代码命中时 name 就是代码：先在本页快照里把名称补回来
    let resolved = name
    if (!resolved || resolved === code) {
      const rows = [
        ...(data?.market.theme_lines?.lines ?? []).flatMap((l) => l.roles),
        ...(data?.market.market_emotion_leaders ?? []),
        ...(data?.market.active_amount_leaders ?? data?.market.leaders ?? []),
        ...(data?.watchlist.L2 ?? []),
        ...(data?.watchlist.L3 ?? []),
        ...(data?.market.top_list ?? []),
      ] as Array<{ code: string; name?: string }>
      resolved = rows.find((r) => r.code === code)?.name ?? name
    }
    openStockFocus(code, resolved && resolved !== code ? resolved : '', tab)
    void loadStock(code)
  }
  const [showAlertHistory, setShowAlertHistory] = useState(false)
  const [showSearch, setShowSearch] = useState(false)
  /** 无焦点敲数字唤起搜索时带进弹层的首字；点「搜索」按钮时清空 */
  const [searchSeed, setSearchSeed] = useState('')
  const [showHistory, setShowHistory] = useState(false)
  const [showWatchArchive, setShowWatchArchive] = useState(false)
  const [showFollowWatch, setShowFollowWatch] = useState(false)
  const [showLedger, setShowLedger] = useState(false)
  const [showWeights, setShowWeights] = useState(false)
  const [showAdvisors, setShowAdvisors] = useState(false)
  const [showReview, setShowReview] = useState(false)
  const [showIvScan, setShowIvScan] = useState(false)
  const [showIvChart, setShowIvChart] = useState(false)
  const [showHoldings, setShowHoldings] = useState(false)
  const [showCloudAccount, setShowCloudAccount] = useState(false)
  const [ivChartCode, setIvChartCode] = useState('')

  // 三栏可收起：左（观察池）/ 右（讨论）；判断条折叠在 PR2 的个股模式里触发
  const { isCollapsed, toggle } = useCollapse('rail')
  const leftCollapsed = isCollapsed('left')
  const judgeCollapsed = isCollapsed('judge')
  /**
   * 右侧洞察栏只占一列：整体判断与团队讨论共用它，用标签切换。
   * 之前是两列并排，1366 下主报告只剩 596px，四列都在抢同一屏的阅读带宽。
   */
  const [insightTab, setInsightTab] = useState<'judge' | 'feed'>('judge')
  const insightJudgeTab = useRef<HTMLButtonElement>(null)
  const insightFeedTab = useRef<HTMLButtonElement>(null)
  const chooseInsightTab = (next: 'judge' | 'feed', focus = false) => {
    setInsightTab(next)
    if (focus) {
      window.requestAnimationFrame(() => {
        (next === 'judge' ? insightJudgeTab : insightFeedTab).current?.focus()
      })
    }
  }
  const onInsightTabKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return
    e.preventDefault()
    const next = e.key === 'Home'
      ? 'judge'
      : e.key === 'End'
        ? 'feed'
        : insightTab === 'judge' ? 'feed' : 'judge'
    chooseInsightTab(next, true)
  }

  // ─────────── 数据加载（与旧 App 完全一致） ───────────
  useEffect(() => { void loadBootstrap() }, [loadBootstrap])
  useEffect(() => { void loadWatchlist() }, [loadWatchlist])
  useEffect(() => {
    const timer = window.setInterval(() => { void loadWatchlist() }, 30_000)
    return () => window.clearInterval(timer)
  }, [loadWatchlist])
  useEffect(() => { void loadAction() }, [loadAction])
  useEffect(() => { void loadAuction() }, [loadAuction])
  useEffect(() => { void loadFills() }, [loadFills])

  const lastPulseRefresh = useRef(0)
  useEffect(() => {
    // 2026-12-24：订阅 tick/market 完整快照（载荷与 REST 同构），不再定时轮询这两项。
    // 默认事件（alert/message/analysis/pulse）保持原样；重连后服务端会先发完整 snapshot。
    const es = new EventSource('/api/v2/stream?topics=tick,market')
    es.addEventListener('tick.snapshot', (ev) => {
      try {
        const tick = JSON.parse((ev as MessageEvent).data)
        useStore.getState().ingestTick(tick as never)
      } catch { /* 坏消息忽略，等下一帧完整快照 */ }
    })
    es.addEventListener('market.snapshot', (ev) => {
      try {
        const market = JSON.parse((ev as MessageEvent).data)
        useStore.getState().ingestMarket(market as never)
      } catch { /* 坏消息忽略，等下一帧完整快照 */ }
    })
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as {
          type?: string; alert?: unknown; message?: unknown; analysis?: unknown; phase?: string
        }
        if (msg.type === 'alert' && msg.alert) { pushLiveAlert(msg.alert as never); return }
        if (msg.type === 'message' && msg.message) { appendLiveMessage(msg.message as never); return }
        if (msg.type === 'analysis' && msg.analysis) { setAnalysis(msg.analysis as never); return }
        if (msg.type === 'pulse') {
          const now = Date.now()
          if (now - lastPulseRefresh.current < 8000) return
          lastPulseRefresh.current = now
          const st = useStore.getState()
          void st.refreshMarket()
          void st.refreshJudgements()
          void st.refreshAnalysis()
          void st.loadAction()
          if (msg.phase === 'AUCTION') void st.loadAuction()
        }
      } catch { /* 忽略心跳/坏消息 */ }
    }
    return () => es.close()
  }, [pushLiveAlert, appendLiveMessage, setAnalysis])

  const phaseName = data?.phase.name ?? ''
  useEffect(() => {
    if (!hasData) return
    const trading = ['AUCTION', 'OPEN_VERIFY', 'INTRADAY_MONITOR', 'T_WINDOW'].includes(phaseName)
    const cardTimer = window.setInterval(() => { void refreshJudgements() }, trading ? 30000 : 180000)
    return () => { window.clearInterval(cardTimer) }
  }, [hasData, phaseName, refreshJudgements])

  // tick 由 SSE tick.snapshot 推送（1s 节拍由服务端 FastTicker 决定）；这里只做首帧兜底，
  // 防止 EventSource 尚未连上时页面空白。
  useEffect(() => {
    if (!hasData) return
    void refreshTick()
  }, [hasData, refreshTick])

  useEffect(() => {
    if (!hasData) return
    void refreshAnalysis()
    const t = window.setInterval(() => { void refreshAnalysis() }, 15000)
    return () => window.clearInterval(t)
  }, [hasData, refreshAnalysis])

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return
      const st = useStore.getState()
      void st.refreshMarket()
      void st.refreshJudgements()
      void st.refreshTick()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [])

  // 关注弹窗：只有 danger 级别才自动打断（默认安静）；warn/info 留在顶栏「实时告警 N 条」里。
  // 同一条告警永不自动弹第二次（标记持久化在 alertStore）。
  useEffect(() => {
    if (!data || alertAutoShown) return
    const seen = loadSeen()
    const candidates = data.alerts.filter((a) => a.need_confirm && a.level === 'danger' && !seen.has(a.id))
    if (candidates.length === 0) {
      // 不要因为“此刻没有 danger”就把这一枪打掉：之后轮询到的 danger 仍应自动弹一次。
      return
    }
    const rank = { danger: 0, warn: 1, info: 2 } as Record<string, number>
    const top = [...candidates].sort((a, b) => (rank[a.level] ?? 9) - (rank[b.level] ?? 9))[0]
    const t = window.setTimeout(() => {
      const st = useStore.getState()
      if (st.alert || st.alertAutoShown) return
      st.openAlert(top)
      st.markAutoShown()
      markPopped([top.id])
      if (top.code) void st.loadStock(top.code)
    }, 1400)
    return () => window.clearTimeout(t)
  }, [data, alertAutoShown])

  useEffect(() => {
    if (!data) return
    const items: AlertHistoryItem[] = (data.alerts ?? []).map((a) => ({
      id: a.id, level: a.level, kind: a.kind, code: a.code, name: a.name,
      title: a.title, subtitle: a.subtitle, why: a.why ?? [],
      created_at: a.created_at, confidence: a.confidence,
      judgement_id: a.judgement_id, need_confirm: a.need_confirm,
      seenAt: Date.now(), popped: false,
    }))
    if (items.length === 0) return
    const merged = pushHistory(items)
    const unseen = merged.filter((h) => !h.popped).length
    if (unseen !== useStore.getState().unseenAlerts) useStore.setState({ unseenAlerts: unseen })
  }, [data])

  // 快捷键：⌘K 分时分析 / ⌘H 历史 / Esc 关历史
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey
      if (mod && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setIvChartCode('')
        setShowIvChart(true)
      }
      if (mod && e.key.toLowerCase() === 'h') {
        e.preventDefault()
        setShowHistory(true)
      }
      if (e.key === 'Escape') {
        // 任何浮层（搜索 / 更多菜单 / 各类 dialog）都自己处理 Esc；
        // 这一层只能做“没有浮层时才退出个股”。旧逻辑只判断了 showSearch，
        // 于是个股页里“更多 → 复盘调权 → Esc”会连弹窗带个股一起关掉
        // （window 同级监听 stopPropagation 拦不住另一个 listener）。
        if (showSearch) return
        if (document.querySelector('[role="dialog"], [role="menu"], dialog[open]')) return
        const st = useFocus.getState()
        if (st.mode === 'stock') { st.showBoard(); return }
        setShowHistory(false)
      }
      // 光标不在任何输入框里时直接敲数字 → 唤起全市场搜索浮层，数字自动带进去。
      // 这是行情软件的「直接输代码」习惯；正在输入时绝不抢（input/textarea/select/可编辑区）。
      if (!mod && !e.altKey && !e.isComposing && !showSearch && /^[0-9]$/.test(e.key)) {
        const el = e.target instanceof HTMLElement ? e.target : null
        const typing = Boolean(el && (el.isContentEditable || el.closest('input, textarea, select, [contenteditable]')))
        if (!typing) {
          e.preventDefault()
          setSearchSeed(e.key)
          setShowSearch(true)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [showSearch])

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1439px)')
    const on = () => setNarrow(mq.matches)
    on()
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  const narrowStock = narrow && focusMode === 'stock'

  // 时段引擎：按时钟自动落位（手动切换后锁 40 分钟；回看中暂停）
  usePhaseRecipe(data)

  const alertJudgement = useMemo(() => {
    if (!data || !alert?.judgement_id) return null
    return data.judgements.find((j) => j.id === alert.judgement_id) ?? null
  }, [data, alert])

  useEffect(() => {
    if (alert?.code) void loadStock(alert.code)
  }, [alert?.code, loadStock])

  // ─────────── 渲染 ───────────
  if (loading && !data) {
    return (
      <div className="app3 boot-mode">
        <div className="boot">
          <div className="logo">KAGENT</div>
          <div className="bar"><i /></div>
          <div className="hint">正在从 opentdx 拉取全 A 快照（首次约 2–3 秒）…</div>
        </div>
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="app3 boot-mode">
        <div className="boot">
          <div className="logo">KAGENT</div>
          <div className="err">
            数据源不可用：{error}
            <br />
            请确认后端 <code>python run_backend.py 8000</code> 已启动（opentdx 0.2.4）。
          </div>
          <button className="sb-btn primary" onClick={() => void loadBootstrap()}>重试</button>
        </div>
      </div>
    )
  }

  if (!data) return null
  const alertStock = alert?.code ? stockCache[alert.code] ?? null : null
  const holdings = action?.holdings ?? []
  const reviewNode = reviewKey ? data.timeline.find((n) => n.id === reviewKey) : null

  return (
    <EvidenceLayerProvider>
    <div className={`app3${desktop ? ' app--desktop' : ''}`}>
      <TopBar
        data={data}
        onRefresh={() => void refresh()}
        refreshing={refreshing}
        onOpenAlerts={() => setShowAlertHistory(true)}
        unseenAlerts={unseenAlerts}
        onOpenSearch={() => { setSearchSeed(''); setShowSearch(true) }}
        onOpenFollowWatch={() => setShowFollowWatch(true)}
        desktop={desktop}
        barRef={barRef}
        more={{
          history: () => setShowHistory(true),
          watchArchive: () => setShowWatchArchive(true),
          followWatch: () => setShowFollowWatch(true),
          review: () => setShowReview(true),
          ivScan: () => setShowIvScan(true),
          ivChart: () => { setIvChartCode(''); setShowIvChart(true) },
          ledger: () => setShowLedger(true),
          weights: () => setShowWeights(true),
          advisors: () => setShowAdvisors(true),
          holdings: () => setShowHoldings(true),
          llmSettings: !isCloudClient()
            ? () => { void useStore.getState().openSettings() }
            : undefined,
          cloudAccount: isCloudClient() ? () => setShowCloudAccount(true) : undefined,
        }}
      />

      {/* 建议 + 仓位纪律 + 持仓合成一条 40px 的「决策带」：
          原来 stancebar(30) + posstrip(28) 两条灰带权重一样，现在留给建议最大的字。 */}
      <div className="decisionbar">
        <StanceBar
          data={data}
          action={action}
          hasHoldings={(action?.holdings?.length ?? 0) > 0}
          holdingsCount={action?.holdings?.length ?? 0}
          actionError={actionError}
          onRetry={() => void loadAction()}
          reviewing={Boolean(reviewKey)}
          reviewingLabel={reviewNode ? `${reviewNode.time} ${reviewNode.label}` : reviewKey}
          onReturnLive={() => useFocus.getState().stopReview()}
        />
        <PositionStrip
          holdings={holdings}
          activeCode={focusCode}
          onOpen={openInStage}
          onManage={() => setShowHoldings(true)}
        />
      </div>

      <TimelineBar
        nodes={data.timeline}
        nextCheck={data.phase.next_check}
        reviewId={useFocus.getState().reviewKey}
        onPick={(n) => {
          /**
           * 回看日期规则：
           *   - 已发生（done）：用节点自己的日期（今天）
           *   - 还没到（next/todo）：还没有"那天的数据"，回退到今天（盘中）/最近收盘日，
           *     否则 as_of 截断会把图形截成空
           */
          const today = data.meta.trade_date
          const day = n.state === 'done' ? (n.date || today) : today
          const st = useFocus.getState()
          st.startReview(n.id, day)
          // 不再强制切视图：内容随时段走（合并后的对比视图），deck 只在点判断卡时进入
          st.setComparison('sector')
        }}
      />

      <div
        className={[
          'board3',
          leftCollapsed ? 'left-collapsed' : '',
          judgeCollapsed || narrowStock ? 'judge-collapsed' : '',
          zen ? 'zen' : '',
        // 个股模式：判断条折到 44px、讨论栏隐藏，把宽度让给主图
        focusMode === 'stock' && !zen ? 'stockmode' : '',
        ].join(' ')}
      >
        {/* 观察池（常驻，可收起 48px） */}
        <aside className="bcol watchpool3 sw">
          <div className="bcol-head">
            <b>观察池</b>
            <span className="n">
              {data.market.theme_lines?.available ? `${data.market.theme_lines.lines.length} 线` : ''}
              {` · ${data.watchlist.L3.length} 持仓`}
            </span>
            <button
              type="button"
              className="icobtn"
              onClick={() => toggle('left')}
              title={leftCollapsed ? '展开观察池' : '收起观察池'}
              aria-label={leftCollapsed ? '展开观察池' : '收起观察池'}
              aria-expanded={!leftCollapsed}
            >
              {leftCollapsed ? '»' : '«'}
            </button>
          </div>
          <div className="bcol-body">
            <WatchPoolRail
              data={data}
              watchItems={watchlist}
              watchLimit={watchLimit}
              activeCode={focusCode}
              onOpenStock={openInStage}
              onRemoveWatch={(code) => {
                const it = watchlist.find((w) => w.code === code)
                void toggleWatch(code, it?.name ?? '')
              }}
            />
          </div>
        </aside>

        <StageArea data={data} decisions={decisions} onDecide={(j, a) => void decide(j.id, a)} onEvidence={(j, tab) => openEvidence(j, tab ?? 'input')} />

        {/* 右侧洞察栏：整体判断 / 团队讨论共用一列，主报告因此从 596px 回到 800px 左右 */}
        <aside className={`bcol rail-insight rail-judge sw${insightTab === 'feed' ? ' rail-feed' : ''}`}>
          <div className="bcol-head insight-head">
            <div className="insight-tabs" role="tablist" aria-label="右侧洞察">
              <button
                ref={insightJudgeTab}
                type="button"
                role="tab"
                id="insight-tab-judge"
                aria-selected={insightTab === 'judge'}
                aria-controls="insight-panel"
                tabIndex={insightTab === 'judge' ? 0 : -1}
                className={`insight-tab${insightTab === 'judge' ? ' on' : ''}`}
                onClick={() => chooseInsightTab('judge')}
                onKeyDown={onInsightTabKeyDown}
              >
                整体判断<span className="n">{data.judgements.length}</span>
              </button>
              <button
                ref={insightFeedTab}
                type="button"
                role="tab"
                id="insight-tab-feed"
                aria-selected={insightTab === 'feed'}
                aria-controls="insight-panel"
                tabIndex={insightTab === 'feed' ? 0 : -1}
                className={`insight-tab${insightTab === 'feed' ? ' on' : ''}`}
                onClick={() => chooseInsightTab('feed')}
                onKeyDown={onInsightTabKeyDown}
              >
                团队讨论<span className="n">{data.discussion.length}</span>
              </button>
            </div>
            <button
              type="button"
              className="icobtn"
              onClick={() => toggle('judge')}
              title={judgeCollapsed ? '展开洞察栏' : '收起洞察栏'}
              aria-label={judgeCollapsed ? '展开洞察栏' : '收起洞察栏'}
              aria-expanded={!judgeCollapsed}
            >
              {judgeCollapsed ? '»' : '«'}
            </button>
          </div>
          <div
            className="bcol-body"
            id="insight-panel"
            role="tabpanel"
            aria-labelledby={insightTab === 'judge' ? 'insight-tab-judge' : 'insight-tab-feed'}
            style={insightTab === 'feed' ? { padding: 0 } : undefined}
          >
            {insightTab === 'judge' ? (
              <JudgeRail data={data} onOpen={(j) => openEvidence(j, 'input')} />
            ) : (
              <DiscussionFlow
                data={data}
                analysis={analysis}
                onRunAnalysis={() => void runAnalysis()}
                onEvidence={(cardId) => {
                  const j = cardId ? data.judgements.find((x) => x.id === cardId) : undefined
                  if (j) openEvidence(j, 'input')
                }}
                hideHead
              />
            )}
          </div>
        </aside>
      </div>

      {/* ─────── 浮层（暂时沿用旧组件，PR2–PR5 逐个迁走） ─────── */}
      {showLedger && <VerdictLedger onClose={() => setShowLedger(false)} />}
        {showFollowWatch && (
          <FollowWatchPanel
            onClose={() => setShowFollowWatch(false)}
            onOpenStock={(code, name) => {
              setShowFollowWatch(false)
              openInStage(code, name)
            }}
          />
        )}
        {showWatchArchive && (
          <WatchArchivePanel
            onClose={() => setShowWatchArchive(false)}
            onOpenStock={(code, name) => {
              setShowWatchArchive(false)
              openInStage(code, name)
            }}
          />
        )}
      {showWeights && <WeightPanel onClose={() => setShowWeights(false)} />}
      {showAdvisors && <AdvisorPanel onClose={() => setShowAdvisors(false)} />}
      {showReview && <ReviewPanel onClose={() => setShowReview(false)} />}
      {showIvScan && <IvScanPage onClose={() => setShowIvScan(false)} initialDay={data.meta.trade_date} />}
      {showIvChart && <IvChartPage initialCode={ivChartCode} onClose={() => setShowIvChart(false)} />}
      {showHoldings && <HoldingsManager onClose={() => setShowHoldings(false)} />}
      {showAlertHistory && (
        <AlertHistory
          onClose={() => setShowAlertHistory(false)}
          onOpen={(item) => {
            setShowAlertHistory(false)
            const src = data.alerts.find((a) => a.id === item.id)
            openAlert({
              id: item.id,
              level: item.level as 'info' | 'warn' | 'danger',
              kind: item.kind,
              code: item.code,
              name: item.name,
              title: item.title,
              subtitle: item.subtitle,
              why: src?.why ?? item.why ?? [],
              judgement_id: item.judgement_id ?? null,
              confidence: item.confidence,
              need_confirm: Boolean(item.need_confirm),
              created_at: item.created_at,
              actions: src?.actions ?? [],
            })
            // 从历史打开也要拉一次行情，否则弹窗右侧永远停在"行情加载中…"
            if (item.code) void loadStock(item.code)
          }}
        />
      )}

      {evidence && (
        <EvidenceDrawer
          judgement={evidence.judgement}
          tab={evidence.tab}
          onTab={setEvidenceTab}
          onClose={() => { suppressEvidenceFocus(900); closeEvidence() }}
          onDecide={(a) => void decide(evidence.judgement.id, a)}
          onOpenChart={(c) => { setIvChartCode(c); setShowIvChart(true) }}
        />
      )}

      {alert && (
        <AttentionModal
          alert={alert}
          judgement={alertJudgement}
          stock={alertStock}
          decision={decisions[alert.id]}
          onClose={closeAlert}
          onOpenChart={(_code, name, tab) => {
            closeAlert()
            openInStage(_code, name, tab === 'chip' ? 'daily' : tab)
          }}
          onDecide={(target, a, code, reason) => {
            void decide(target, a, code, reason)
            closeAlert()
          }}
        />
      )}

      {showCloudAccount && <CloudAccount onClose={() => setShowCloudAccount(false)} />}
      <LlmSettings />

      {showHistory && (
        <HistoryPage
          onClose={() => setShowHistory(false)}
          onOpenStock={(code, name, tab) => {
            setShowHistory(false)
            openInStage(code, name, tab)
            if (tab === 'analysis') void runStockAnalysis(code)
          }}
        />
      )}

      {showSearch && (
        <StockSearch
          initialQuery={searchSeed}
          onClose={() => setShowSearch(false)}
          onPick={(c, n) => { setShowSearch(false); openInStage(c, n) }}
        />
      )}

      {toast && <div className="toast" onClick={clearToast}>{toast}</div>}
    </div>
    </EvidenceLayerProvider>
  )
}
