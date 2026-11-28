/**
 * App.tsx — 工作台根组件（plan §8.1 工作站布局：状态条 + 三栏 + 时间轴）。
 * 数据源：无后端时跑演示 SSE 流（demoSse）；真实后端上线后切换 SseConnection('/sse')。
 */
import { useEffect, useMemo, useState } from 'react'
import { StatusBar } from './components/StatusBar'
import { WatchPool } from './components/WatchPool'
import { MainStage } from './components/MainStage'
import { SignalFeed } from './components/SignalFeed'
import { Timeline } from './components/Timeline'
import { EvidenceDrawer } from './components/EvidenceDrawer'
import { EventDrawer } from './components/EventDrawer'
import { VerificationPanel } from './components/VerificationPanel'
import { useStore } from './store/useStore'
import { playDemoSse } from './store/demoSse'
import { SseConnection } from './store/sseClient'
import type { SseMessage } from './store/sseClient'
import type { PhaseState } from './types'
import type { IntradayEvent } from './types'
import { mapPhase, envelopeToBundle, discussionToMessage } from './contract'

// 置信度兜底：后端缺字段/越界时归一到 [0,1]
function clampConfidence(v: unknown): number {
  const n = typeof v === 'number' ? v : Number(v)
  if (!Number.isFinite(n)) return 0
  return Math.min(1, Math.max(0, n))
}

const PHASE_LABEL: Record<PhaseState, string> = {
  IDLE: '夜间空闲',
  AFTER_HOURS_REVIEW: '盘后复盘',
  PLAN_READY: '预案待确认 · 剩余 12:00',
  PREMARKET: '盘前',
  AUCTION: '集合竞价',
  OPEN_VERIFY: '开盘验证',
  INTRADAY_MONITOR: '盘中监控',
  T_WINDOW: '做 T 窗口',
  BLOCK: '🚫 风控拦截 · 等待人工决策',
  RISK_HALT: '🚫 风控熔断 · 等待人工决策',
  CLOSE_JOURNAL: '收盘日志',
}

export default function App() {
  const { evidence, phase, setPhase, addMessage, setMarketTone, setRiskTone, leftCollapsed, rightFeedExpanded, currentEvent } =
    useStore()
  const [bannerDismissed, setBannerDismissed] = useState<Set<PhaseState>>(new Set())
  const [, setDemoDone] = useState(false)

  useEffect(() => {
    // 真实后端事件处理（对齐后端 event: 类型：phase / status / discussion）
    const onMessage = (msg: SseMessage) => {
      if (msg.type === 'phase') {
        // §E11 / E10：后端 phase 名（AFTER_HOURS/INTRADAY/CLOSE）→ 前端 PhaseState
        setPhase(mapPhase((msg.payload as { phase: string }).phase))
      } else if (msg.type === 'status') {
        const s = msg.payload as { marketTone?: string; riskTone?: string }
        if (s.marketTone) setMarketTone(s.marketTone as 'ATTACK' | 'DEFEND' | 'OBSERVE')
        if (s.riskTone) setRiskTone(s.riskTone as 'OK' | 'WARN' | 'BLOCK')
      } else if (msg.type === 'discussion') {
        // §E10：后端 UnifiedEnvelope（带 agent_id/event_id、无 text）→ 证据抽屉；
        // 否则为简单讨论消息 → 讨论流（demoSse 消息带 text 走此支）。
        const p = msg.payload as Record<string, unknown>
        if (typeof p.agent_id === 'string' && typeof p.event_id === 'string' && !('text' in p)) {
          useStore.getState().openEvidence(envelopeToBundle(p as never))
        } else {
          addMessage(discussionToMessage(p))
        }
      } else if (msg.type === 'event') {
        // §E5：后端 SignalEvent（无 agent_id）→ 盘中结构化事件，触发折叠展开 + 抽屉。
        const p = msg.payload as Record<string, unknown>
        useStore.getState().addEvent({
          id: String(p.id ?? p.event_id ?? `evt-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`),
          eventId: String(p.event_id ?? p.id ?? ''),
          agent: String(p.agent ?? p.agent_id ?? 'IntradaySentinel'),
          kind: (String(p.kind ?? 'intraday') as IntradayEvent['kind']) || 'intraday',
          label: String(p.type ?? p.scenario_judgement ?? p.conclusion ?? '盘中事件'),
          text: String(p.conclusion ?? p.scenario_judgement ?? p.type ?? '盘中信号'),
          confidence: clampConfidence(p.confidence),
          phase: 'INTRADAY_MONITOR',
          time: String(p.timestamp ?? ''),
          handled: false,
          target: String(p.target ?? p.sector ?? ''),
          code: String(p.code ?? ''),
          needConfirm: p.need_human_confirm === true,
        })
      }
    }

    let stop: (() => void) | undefined
    let conn: SseConnection | null = null
    let realConnected = false
    let demoStarted = false
    let timer: ReturnType<typeof setTimeout> | undefined

    const startDemo = () => {
      if (demoStarted) return
      demoStarted = true
      useStore.setState({ demoMode: true })
      stop = playDemoSse(onMessage, () => setDemoDone(true))
    }

    // 优先真实 SSE；400ms 内未连上才降级演示流（plan §E11）
    const onOpen = () => {
      realConnected = true
      if (timer) window.clearTimeout(timer)
      if (demoStarted) stop?.() // 慢后端：demo 启动后真实流才连上 → 切回真实
    }

    conn = new SseConnection('/sse')
    conn.connect(onMessage, onOpen)

    timer = window.setTimeout(() => {
      if (!realConnected) {
        conn!.close()
        startDemo()
      }
    }, 400)

    return () => {
      if (timer) window.clearTimeout(timer)
      conn?.close()
      stop?.()
    }
  }, [setPhase, addMessage, setMarketTone, setRiskTone])

  // 时钟（演示）
  const clock = useMemo(() => {
    const phaseTime: Record<PhaseState, string> = {
      IDLE: '20:00', AFTER_HOURS_REVIEW: '15:05', PLAN_READY: '16:40', PREMARKET: '08:30',
      AUCTION: '09:22', OPEN_VERIFY: '09:58', INTRADAY_MONITOR: '11:05', T_WINDOW: '14:00',
      BLOCK: '09:59', RISK_HALT: '09:59', CLOSE_JOURNAL: '15:00',
    }
    return phaseTime[phase] ?? '00:00'
  }, [phase])

  useEffect(() => {
    useStore.setState({ clock })
  }, [clock])

  const showBanner =
    (phase === 'BLOCK' || phase === 'RISK_HALT' || phase === 'PLAN_READY') && !bannerDismissed.has(phase)

  return (
    <div className="workstation">
      {showBanner && (
        <div className={`top-banner ${phase === 'BLOCK' || phase === 'RISK_HALT' ? 'block' : 'warn'}`}>
          <span>{PHASE_LABEL[phase]}</span>
          <span className="dismiss" onClick={() => setBannerDismissed((s) => new Set(s).add(phase))}>
            收起 ✕
          </span>
        </div>
      )}

      <StatusBar />

      <div className={`main ${leftCollapsed ? 'left-collapsed' : ''} ${!rightFeedExpanded ? 'right-collapsed' : ''}`}>
        <WatchPool />
        <MainStage />
        <SignalFeed />
      </div>

      <Timeline />

      {evidence && (
        <EvidenceDrawer
          bundle={evidence}
          onClose={() => useStore.getState().openEvidence(null)}
          onJump={(code) => useStore.getState().openVerify(code, code)}
        />
      )}

      {currentEvent && <EventDrawer event={currentEvent} />}

      <VerificationPanel />
    </div>
  )
}
