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
import { VerificationPanel } from './components/VerificationPanel'
import { useStore } from './store/useStore'
import { playDemoSse } from './store/demoSse'
import type { PhaseState } from './types'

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
  const { evidence, phase, setPhase, addMessage, setMarketTone, setRiskTone } = useStore()
  const [bannerDismissed, setBannerDismissed] = useState<Set<PhaseState>>(new Set())
  const [demoDone, setDemoDone] = useState(false)

  // 演示模式标记（无后端时启用）
  window.__kagentDemo = true

  useEffect(() => {
    // 真实后端：SseConnection('/sse').connect(onMessage)
    const onMessage = (msg: { type: string; payload: unknown }) => {
      if (msg.type === 'discussion') {
        addMessage(msg.payload as never)
      } else if (msg.type === 'phase') {
        setPhase((msg.payload as { phase: PhaseState }).phase)
      } else if (msg.type === 'status') {
        const s = msg.payload as { marketTone?: string; riskTone?: string }
        if (s.marketTone) setMarketTone(s.marketTone as 'ATTACK' | 'DEFEND' | 'OBSERVE')
        if (s.riskTone) setRiskTone(s.riskTone as 'OK' | 'WARN' | 'BLOCK')
      }
    }

    let stop: (() => void) | undefined
    // 优先真实 SSE；不可用时跑演示流
    const es = new EventSource('/sse')
    const timer = window.setTimeout(() => {
      es.close()
      stop = playDemoSse(onMessage, () => setDemoDone(true))
    }, 400)

    es.onerror = () => {
      window.clearTimeout(timer)
      es.close()
      stop = playDemoSse(onMessage, () => setDemoDone(true))
    }

    return () => {
      window.clearTimeout(timer)
      es.close()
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

      <div className={`main ${useStore.getState().leftCollapsed ? 'left-collapsed' : ''}`}>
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

      <VerificationPanel />

      {demoDone && (
        <div style={{ position: 'fixed', bottom: 76, left: 16, fontSize: 11, color: '#9aa0a6', background: 'rgba(255,255,255,0.9)', padding: '4px 8px', borderRadius: 6, border: '1px solid #e0e0e0' }}>
          演示流结束 · 真实后端上线后由 /sse 驱动
        </div>
      )}
    </div>
  )
}
