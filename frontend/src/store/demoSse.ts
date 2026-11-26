/**
 * 演示 SSE 流（plan §8.4 讨论流）。
 * 无后端时，按时间轴依次播发讨论流消息 + 阶段切换，模拟「盘中实时监控」体验。
 * 真实后端上线后，SseConnection 直连 /sse，本文件不再使用。
 */
import { DISCUSSION } from './demoData'
import type { DiscussionMessage, PhaseState } from '../types'

interface Tick {
  delay: number
  message?: DiscussionMessage
  phase?: PhaseState
}

// 播发时序（毫秒延迟，从连接起算）
const TICKS: Tick[] = [
  { delay: 300, phase: 'AFTER_HOURS_REVIEW' },
  { delay: 900, message: DISCUSSION[0] },
  { delay: 1500, message: DISCUSSION[1] },
  { delay: 2100, message: DISCUSSION[2] },
  { delay: 2700, message: DISCUSSION[3] },
  { delay: 3400, phase: 'PREMARKET' },
  { delay: 4000, phase: 'AUCTION' },
  { delay: 4600, message: DISCUSSION[4] },
  { delay: 5200, message: DISCUSSION[5] },
  { delay: 6000, phase: 'OPEN_VERIFY' },
  { delay: 6600, message: DISCUSSION[6] },
  { delay: 7200, message: DISCUSSION[7] },
  { delay: 7800, message: DISCUSSION[11] },
  { delay: 8600, phase: 'INTRADAY_MONITOR' },
  { delay: 9200, message: DISCUSSION[8] },
  { delay: 9800, message: DISCUSSION[9] },
  { delay: 10400, message: DISCUSSION[10] },
  { delay: 11200, phase: 'T_WINDOW' },
  { delay: 11800, message: { id: 'm13', eventId: 'EVT-T-001', agent: 'TTradingAgent', role: 'ttrade', phase: '做T', time: '14:00', text: '@RiskAgent 用友网络反 T 建议已提交，仓位 1/3，当日了结，证伪条件已设。', atRefs: ['RiskAgent'], inputRef: 'EVT-T-001', ruleVersion: 'R4:2.1', rawInput: '{"direction":"reverse","position":0.33}', unverifiable: false } },
  { delay: 12600, phase: 'CLOSE_JOURNAL' },
  { delay: 13200, message: { id: 'm14', eventId: 'EVT-JOURNAL-001', agent: 'JournalAgent', role: 'journal', phase: '收盘日志', time: '15:00', text: '收盘偏差：预期 inline，实际 below。炸板率升 25%，板块涨停 9→4。假设准确率 2/3。', atRefs: [], rawInput: '{"plan":"inline","actual":"below","hit_rate":0.67}', unverifiable: false } },
]

export function playDemoSse(
  onMessage: (msg: { type: 'discussion' | 'phase' | 'status'; payload: unknown }) => void,
  onDone: () => void,
): () => void {
  const timers: number[] = []
  for (const tick of TICKS) {
    const t = window.setTimeout(() => {
      if (tick.message) {
        onMessage({ type: 'discussion', payload: tick.message })
      } else if (tick.phase) {
        onMessage({ type: 'phase', payload: { phase: tick.phase } })
      }
    }, tick.delay)
    timers.push(t)
  }
  const done = window.setTimeout(onDone, TICKS[TICKS.length - 1].delay + 2000)
  timers.push(done)
  return () => timers.forEach(clearTimeout)
}
