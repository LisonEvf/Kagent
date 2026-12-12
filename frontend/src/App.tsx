/**
 * 盯盘台根组件（plan §8.1 布局 + v2 设计）：
 * 状态条 → 观察池 / 判断挂起台 + 市场脉冲 / 团队讨论 → 时间轴。
 * 数据：/api/v2/bootstrap（opentdx 真实行情，45s TTL）+ 25s 判断轮询。
 * 交互：标的/板块可点开核验面板（K线/分时/筹码）；关注弹窗支持二次确认留痕。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { StatusBar } from './components/StatusBar'
import { WatchPool } from './components/WatchPool'
import { JudgementDeck, deckStats } from './components/JudgementCard'
import { MarketPulse } from './components/MarketPulse'
import { DiscussionFlow, DiscussionSummary } from './components/DiscussionFlow'
import { Timeline } from './components/Timeline'
import { EvidenceDrawer } from './components/EvidenceDrawer'
import { AttentionModal } from './components/AttentionModal'
import { VerificationPanel } from './components/VerificationPanel'
import { VerificationPlanCard } from './components/VerificationPlanCard'
import { LlmSettings } from './components/LlmSettings'
import { ActionDesk } from './components/ActionDesk'
import { PlaybookCard } from './components/PlaybookCard'
import { HistoryPage } from './components/HistoryPage'
import { CollapsibleSection } from './components/CollapsibleSection'
import { VerdictLedger } from './components/VerdictLedger'
import { WeightPanel } from './components/WeightPanel'
import { AlertHistory } from './components/AlertHistory'
import { AdvisorPanel } from './components/AdvisorPanel'
import { ReviewPanel } from './components/ReviewPanel'
import { IvScanPage } from './components/IvScanPage'
import { IvChartPage } from './components/IvChartPage'
import {
  loadSeen,
  markPopped,
  pushHistory,
  type AlertHistoryItem,
} from './alertStore'
import { useStore } from './store/useStore'

export default function App() {
  const [showHistory, setShowHistory] = useState(false)
  const [showLedger, setShowLedger] = useState(false)
  const [showWeights, setShowWeights] = useState(false)
  const [showAdvisors, setShowAdvisors] = useState(false)
  const [showAlertHistory, setShowAlertHistory] = useState(false)
  const [showReview, setShowReview] = useState(false)
  const [showIvScan, setShowIvScan] = useState(false)
  const [showIvChart, setShowIvChart] = useState(false)
  // Ctrl/⌘ + K：打开分时分析（K = K 线）；Esc 关闭由页面自己处理
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setIvChartCode('')
        setShowIvChart(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const [ivChartCode, setIvChartCode] = useState('')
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
  const loadStock = useStore((s) => s.loadStock)

  const loadBootstrap = useStore((s) => s.loadBootstrap)
  const refresh = useStore((s) => s.refresh)
  const refreshJudgements = useStore((s) => s.refreshJudgements)
  const openEvidence = useStore((s) => s.openEvidence)
  const closeEvidence = useStore((s) => s.closeEvidence)
  const setEvidenceTab = useStore((s) => s.setEvidenceTab)
  const openVerify = useStore((s) => s.openVerify)
  const openAlert = useStore((s) => s.openAlert)
  const closeAlert = useStore((s) => s.closeAlert)
  const decide = useStore((s) => s.decide)
  const clearToast = useStore((s) => s.clearToast)
  const openSettings = useStore((s) => s.openSettings)
  const action = useStore((s) => s.action)
  const loadAction = useStore((s) => s.loadAction)
  const auction = useStore((s) => s.auction)
  const loadAuction = useStore((s) => s.loadAuction)
  const pushLiveAlert = useStore((s) => s.pushLiveAlert)
  const refreshMarket = useStore((s) => s.refreshMarket)
  const tick = useStore((s) => s.tick)
  const analysis = useStore((s) => s.analysis)
  const refreshTick = useStore((s) => s.refreshTick)
  const refreshAnalysis = useStore((s) => s.refreshAnalysis)
  const runAnalysis = useStore((s) => s.runAnalysis)
  const setAnalysis = useStore((s) => s.setAnalysis)
  const appendLiveMessage = useStore((s) => s.appendLiveMessage)
  const unseenAlerts = useStore((s) => s.unseenAlerts)
  const clearUnseen = useStore((s) => s.clearUnseen)
  const openLatestAlert = useStore((s) => s.openLatestAlert)
  // 顶栏 🔔 现在打开"告警历史"（可回顾全部）；这两个保留给别处调用
  void clearUnseen
  void openLatestAlert
  const checkAlerts = useStore((s) => s.checkAlerts)
  const loadFills = useStore((s) => s.loadFills)
  const watchlist = useStore((s) => s.watchlist)
  const watchLimit = useStore((s) => s.watchLimit)
  const loadWatchlist = useStore((s) => s.loadWatchlist)
  const toggleWatch = useStore((s) => s.toggleWatch)

  const hasData = Boolean(data)

  useEffect(() => { void loadBootstrap() }, [loadBootstrap])

  // 自选（持续观察）：首屏拉一次，之后跟随行情轮询刷新（结论可能被后台复算更新）
  useEffect(() => { void loadWatchlist() }, [loadWatchlist])
  useEffect(() => {
    const timer = window.setInterval(() => { void loadWatchlist() }, 30_000)
    return () => window.clearInterval(timer)
  }, [loadWatchlist])

  // 行动台：交易计划（依赖快照，bootstrap 之后拉一次）
  useEffect(() => { void loadAction() }, [loadAction])
  useEffect(() => { void loadAuction() }, [loadAuction])
  useEffect(() => { void loadFills() }, [loadFills])

  // 实时告警 + 数据脉冲：SSE /api/v2/stream（15s 心跳；EventSource 自带断线重连）
  // 后台脉冲（竞价 20s / 开盘 30s / 盘中 45s）完成后推 type=pulse，
  // 前端收到再拉 REST 缓存 —— 数据自动更新由后端单点驱动，避免多定时器重复取数。
  const lastPulseRefresh = useRef(0)
  useEffect(() => {
    const es = new EventSource('/api/v2/stream')
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as {
          type?: string; alert?: unknown; message?: unknown; analysis?: unknown; phase?: string
        }
        if (msg.type === 'alert' && msg.alert) {
          pushLiveAlert(msg.alert as never)
          return
        }
        if (msg.type === 'message' && msg.message) {
          appendLiveMessage(msg.message as never)
          return
        }
        if (msg.type === 'analysis' && msg.analysis) {
          setAnalysis(msg.analysis as never)
          return
        }
        if (msg.type === 'pulse') {
          const now = Date.now()
          if (now - lastPulseRefresh.current < 8000) return // 节流：≥8s 才跟刷
          lastPulseRefresh.current = now
          const st = useStore.getState()
          // 行情（指数/宽度/量能/观察池）跟着脉冲刷新——这是此前漏掉的一环
          void st.refreshMarket()
          void st.refreshJudgements()
          void st.refreshAnalysis()
          void st.loadAction()
          if (msg.phase === 'AUCTION') void st.loadAuction()
        }
      } catch {
        /* 忽略心跳/坏消息 */
      }
    }
    return () => es.close()
  }, [pushLiveAlert])

  // Ctrl+, / Cmd+, 打开模型接入（与 DSH 一致的快捷键习惯）；Ctrl+H 打开历史记忆
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === ',') {
        e.preventDefault()
        void openSettings()
      }
      if ((e.ctrlKey || e.metaKey) && (e.key === 'h' || e.key === 'H')) {
        e.preventDefault()
        setShowHistory(true)
      }
      if (e.key === 'Escape') setShowHistory(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [openSettings])

  // 轮询兜底：交易时段行情 15s / 判断卡 30s，盘后 60s/180s。
  // SSE pulse 正常时这是保险丝（断线/后端重启时仍然有更新）。
  const phaseName = data?.phase.name ?? ''
  useEffect(() => {
    if (!hasData) return
    const trading = ['AUCTION', 'OPEN_VERIFY', 'INTRADAY_MONITOR', 'T_WINDOW'].includes(phaseName)
    const marketTimer = window.setInterval(
      () => { void refreshMarket() }, trading ? 15000 : 60000)
    const cardTimer = window.setInterval(
      () => { void refreshJudgements() }, trading ? 30000 : 180000)
    return () => { window.clearInterval(marketTimer); window.clearInterval(cardTimer) }
  }, [hasData, phaseName, refreshMarket, refreshJudgements])

  // 1s 逐笔层：交易时段 1s，午休/盘后 5s（tick.trading 由后端给出）
  const tickTrading = tick?.trading
  useEffect(() => {
    if (!hasData) return
    void refreshTick()
    const trading = tickTrading ?? ['AUCTION', 'OPEN_VERIFY', 'INTRADAY_MONITOR', 'T_WINDOW'].includes(phaseName)
    const t = window.setInterval(() => { void refreshTick() }, trading ? 1000 : 5000)
    return () => window.clearInterval(t)
  }, [hasData, tickTrading, phaseName, refreshTick])

  // 阶段分析兜底拉取（SSE analysis 事件是主路径）
  useEffect(() => {
    if (!hasData) return
    void refreshAnalysis()
    const t = window.setInterval(() => { void refreshAnalysis() }, 15000)
    return () => window.clearInterval(t)
  }, [hasData, refreshAnalysis])

  // 切回标签页立刻补一帧（浏览器会节流后台定时器）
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

  // 关注弹窗：首屏自动弹出一次
  // 注意：不要在 effect 里用 ref 锁（StrictMode 双调用会先清定时器再命中锁），
  // 只在定时器真正触发时写 store 的 alertAutoShown。
  //
  // ⚠️ 光靠内存的 alertAutoShown 不够：**刷新页面就重置**，同一条告警会
  // 每次都再弹一次。所以"已弹过"的标记要持久化到 localStorage
  // （见 alertStore.markPopped），同一个 id 永远不会再自动弹第二次。
  useEffect(() => {
    if (!data || alertAutoShown) return
    const seen = loadSeen()
    // 从未自动弹过的、需要确认的告警里取最高优先级的一条
    const candidates = data.alerts.filter((a) => a.need_confirm && !seen.has(a.id))
    if (candidates.length === 0) {
      // 全部弹过了：也把 store 标记为已弹，避免反复进这个分支
      useStore.getState().markAutoShown()
      return
    }
    const rank = { danger: 0, warn: 1, info: 2 } as Record<string, number>
    const top = [...candidates].sort(
      (a, b) => (rank[a.level] ?? 9) - (rank[b.level] ?? 9),
    )[0]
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

  // 把后端给的告警并入本地历史（跨刷新保留），未弹过的计入"未读"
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
    // 未读 = 历史里从未弹过的条数（**跨刷新累计**，刷新不会把它清零）
    const unseen = merged.filter((h) => !h.popped).length
    if (unseen !== useStore.getState().unseenAlerts) {
      useStore.setState({ unseenAlerts: unseen })
    }
  }, [data])

  const stats = useMemo(() => (data ? deckStats(data.judgements) : null), [data])

  const alertJudgement = useMemo(() => {
    if (!data || !alert?.judgement_id) return null
    return data.judgements.find((j) => j.id === alert.judgement_id) ?? null
  }, [data, alert])

  // 弹窗打开即预取行情（K线 / 分时 / 筹码）
  useEffect(() => {
    if (alert?.code) void loadStock(alert.code)
  }, [alert?.code, loadStock])

  if (loading && !data) {
    return (
      <div className="boot">
        <div className="logo">KAGENT</div>
        <div className="bar"><i /></div>
        <div className="hint">正在从 opentdx 拉取全 A 快照（首次约 2–3 秒）…</div>
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="boot">
        <div className="logo">KAGENT</div>
        <div className="err">
          数据源不可用：{error}
          <br />
          请确认后端 <code>python run_backend.py 8000</code> 已启动（opentdx 0.2.4）。
        </div>
        <button className="sb-btn primary" onClick={() => void loadBootstrap()}>重试</button>
      </div>
    )
  }

  if (!data) return null
  const alertStock = alert?.code ? stockCache[alert.code] ?? null : null

  return (
    <div className="app">
      <StatusBar data={data} onRefresh={() => void refresh()} refreshing={refreshing}
        onOpenSettings={() => void openSettings()} unseenAlerts={unseenAlerts}
        onBell={() => setShowAlertHistory(true)}
        onOpenIvScan={() => setShowIvScan(true)}
        onCheckAlerts={() => void checkAlerts()} />

      <div className="body">
        <WatchPool
          data={data}
          onOpenStock={(code, name) => void openVerify(code, name)}
          watchItems={watchlist}
          watchLimit={watchLimit}
          onRemoveWatch={(code) => {
            const it = watchlist.find((w) => w.code === code)
            void toggleWatch(code, it?.name ?? '')
          }}
        />

        <main className="stage">
          <div className="stage-head">
            <div className="stage-title">
              <h2>判断挂起台</h2>
              <p>
                共 {stats?.n ?? 0} 条判断 · 挂起 {stats?.suspended ?? 0} · 平均置信度{' '}
                {(stats?.avg ?? 0).toFixed(2)} · 今日转强 {stats?.rising ?? 0} 条 · 下一验证{' '}
                {stats?.next ?? '—'}
              </p>
            </div>
            <div className="right">
              <div className="legend">
                <span><i style={{ background: 'var(--pending)' }} />挂起待验证</span>
                <span><i style={{ background: 'var(--confirmed)' }} />采信</span>
                <span><i style={{ background: 'var(--falsified)' }} />证伪</span>
              </div>
              <button className="sb-btn primary" onClick={() => {
                const top = data.alerts.find((a) => a.need_confirm) ?? data.alerts[0]
                if (top) openAlert(top)
              }}>
                关注提醒 {data.alerts.length}
              </button>
              <button className="sb-btn" onClick={() => setShowHistory(true)} title="回顾历史市场与判断（Ctrl+H）">
                历史记忆
              </button>
              <button className="sb-btn" onClick={() => setShowReview(true)}
                title="复核历史档案数据 → 判断今日延续还是变化 → 提炼可操作结论">
                历史复盘
              </button>
              <button className="sb-btn" onClick={() => setShowIvScan(true)}
                title="scanner 的区间量价判断：全市场命中、按规则/标的可查可回顾，不做有效性过滤">
                区间扫描
              </button>
              <button className="sb-btn" onClick={() => { setIvChartCode(''); setShowIvChart(true) }}
                title="分时分析：周期 1/5/15/30/60 分钟、可看历史交易日、量价筹码竞价与规则标注">
                分时分析
              </button>
              <button className="sb-btn" onClick={() => setShowLedger(true)}
                title="每条判断怎么结案的：采信 / 证伪 / 归因，只追加可修正">
                证伪档案
              </button>
              <button className="sb-btn" onClick={() => setShowWeights(true)}
                title="复盘归因 → 因子权重建议（有界浮动、留痕可回滚，需人工确认）">
                复盘调权
              </button>
              <button className="sb-btn" onClick={() => setShowAdvisors(true)}
                title="按市场风格挂载预置顾问（参数包，不生成代码；挂载需写原因并留痕）">
                顾问
              </button>
            </div>
          </div>

          <DiscussionSummary data={data} />

          {/* 今日决策：先回答「做什么 / 开多大 / 买不买得到」，再往下看计划与判断。
              大模块可折叠（状态持久化），收起后标题行仍显示总仓/单票/能否开仓。 */}
          <CollapsibleSection
            id="playbook"
            title="今日决策"
            hint="做什么 · 开多大 · 能不能买到"
            summary={
              action?.playbook
                ? `${action.playbook.action_label} · 总仓 ≤${Math.round(action.playbook.max_total * 100)}% · ${action.playbook.can_open_new ? '可开新仓' : '不开新仓'}`
                : '—'
            }
          >
            <PlaybookCard
              playbook={action?.playbook}
              onOpenStock={(code, name) => void openVerify(code, name)}
            />
          </CollapsibleSection>

          <CollapsibleSection
            id="action"
            title="今日行动台"
            hint="时点清单 · 标的计划 · 持仓卖出侧"
            summary={action ? `${action.windows?.length ?? 0} 个时点 · ${action.plans?.length ?? 0} 个标的 · 持仓 ${action.holdings?.length ?? 0}` : '—'}
          >
            <ActionDesk
              action={action}
              auction={auction}
              decisions={decisions}
              onOpenStock={(code, name, tab) => void openVerify(code, name, tab)}
              onDecide={(target, act) => void decide(target, act)}
            />
          </CollapsibleSection>

          <CollapsibleSection
            id="deck"
            title="判断挂起台"
            hint="5 张方向敏感判断 · 带对立面"
            summary={`共 ${data.judgements.length} 条 · 挂起 ${data.judgements.filter((j) => j.status === 'SUSPENDED').length}`}
          >
            <JudgementDeck
              judgements={data.judgements}
              decisions={decisions}
              onEvidence={(j, tab) => openEvidence(j, tab)}
              onDecide={(j, action) => void decide(j.id, action)}
            />
          </CollapsibleSection>

          <CollapsibleSection
            id="pulse"
            title="市场脉冲"
            hint="指数 · 宽度 · 量能 · 概念热度"
            summary={`涨停 ${data.market.breadth.limit_up} · 涨占比 ${Math.round((data.market.breadth.up_ratio ?? 0) * 100)}%`}
          >
            <MarketPulse market={data.market} onOpenStock={(code, name) => void openVerify(code, name)} />
          </CollapsibleSection>

          <CollapsibleSection
            id="verification"
            title="下一交易日验证清单"
            hint="明日逐条打勾"
            summary={data.verification?.next_check ?? '—'}
          >
            <VerificationPlanCard plan={data.verification} />
          </CollapsibleSection>
        </main>

        <DiscussionFlow
          data={data}
          analysis={analysis}
          onRunAnalysis={() => void runAnalysis()}
          onEvidence={(cardId) => {
            const j = cardId ? data.judgements.find((x) => x.id === cardId) : undefined
            if (j) openEvidence(j, 'input')
          }}
        />
      </div>

      <Timeline nodes={data.timeline} nextCheck={data.phase.next_check} />

      {showLedger && <VerdictLedger onClose={() => setShowLedger(false)} />}
      {showWeights && <WeightPanel onClose={() => setShowWeights(false)} />}
      {showAdvisors && <AdvisorPanel onClose={() => setShowAdvisors(false)} />}
      {showReview && <ReviewPanel onClose={() => setShowReview(false)} />}
      {showIvScan && <IvScanPage onClose={() => setShowIvScan(false)} />}
      {showIvChart && <IvChartPage initialCode={ivChartCode} onClose={() => setShowIvChart(false)} />}
      {showAlertHistory && (
        <AlertHistory
          onClose={() => setShowAlertHistory(false)}
          onOpen={(item) => {
            // 历史项转成 Alert 打开详情（字段与后端 Alert 对齐）
            setShowAlertHistory(false)
            openAlert({
              id: item.id,
              level: item.level as 'info' | 'warn' | 'danger',
              kind: item.kind,
              code: item.code,
              name: item.name,
              title: item.title,
              subtitle: item.subtitle,
              why: item.why ?? [],
              judgement_id: item.judgement_id ?? null,
              confidence: item.confidence,
              need_confirm: Boolean(item.need_confirm),
              created_at: item.created_at,
              actions: [],
            })
          }}
        />
      )}

      {evidence && (
        <EvidenceDrawer
          judgement={evidence.judgement}
          tab={evidence.tab}
          verification={data.verification}
          onTab={setEvidenceTab}
          onClose={closeEvidence}
          onDecide={(action) => void decide(evidence.judgement.id, action)}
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
          onOpenChart={(code, name, tab) => {
            closeAlert()
            void openVerify(code, name, tab)
          }}
          onDecide={(target, action, code, reason) => {
            void decide(target, action, code, reason)
            closeAlert()
          }}
        />
      )}

      <VerificationPanel
        judgements={data.judgements}
        onEvidence={(j) => openEvidence(j, 'input')}
      />

      <LlmSettings />

      {showHistory && (
        <HistoryPage
          onClose={() => setShowHistory(false)}
          onOpenStock={(code, name) => {
            // 从历史/搜索打开标的：关掉历史页并打开核验面板（可直接再分析）
            setShowHistory(false)
            void openVerify(code, name)
          }}
        />
      )}

      {toast && <div className="toast" onClick={clearToast}>{toast}</div>}
    </div>
  )
}

