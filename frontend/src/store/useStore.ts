/**
 * Zustand 根状态（plan §2：Zustand 状态广播）。
 * 承载状态机阶段、讨论流、观察池、证据抽屉、核验面板、折叠与角标。
 */
import { create } from 'zustand'
import { DISCUSSION } from './demoData'
import type {
  ConclusionCard,
  DiscussionMessage,
  EvidenceBundle,
  PhaseState,
  RiskTone,
  ChartPeriod,
} from '../types'

export interface UiState {
  // 状态机
  phase: PhaseState
  marketTone: 'ATTACK' | 'DEFEND' | 'OBSERVE'
  riskTone: RiskTone
  positionPct: number
  capacityPct: number
  clock: string
  // 演示模式：无后端时跑 demoSse（plan §E11，标志由 window 全局量移入 store）
  demoMode: boolean

  // 讨论流
  messages: DiscussionMessage[]
  filterAgent: string
  filterResult: 'all' | 'falsified'
  jumpToEventId: string | null

  // 左栏 / 右栏折叠（§8.2 折叠规则）
  leftCollapsed: boolean
  rightFeedExpanded: boolean
  riskDeskOpen: boolean
  // 角标：左栏 L2 未读/告警数，右栏偏差库数
  leftCorner: number
  rightCorner: number

  // 证据抽屉
  evidence: EvidenceBundle | null

  // 核验面板
  verifyOpen: boolean
  verifyCode: string
  verifyName: string
  verifyPeriod: ChartPeriod

  // 当前态主舞台卡片
  cards: ConclusionCard[]

  // ── actions ──
  setPhase: (p: PhaseState) => void
  addMessage: (m: DiscussionMessage) => void
  setFilterAgent: (a: string) => void
  setFilterResult: (r: 'all' | 'falsified') => void
  jumpTo: (eventId: string) => void
  clearJump: () => void
  toggleLeft: () => void
  toggleFeed: () => void
  setRiskDesk: (open: boolean) => void
  setLeftCorner: (n: number) => void
  openEvidence: (e: EvidenceBundle | null) => void
  openVerify: (code: string, name: string) => void
  closeVerify: () => void
  setVerifyPeriod: (p: ChartPeriod) => void
  setClock: (c: string) => void
  setRiskTone: (r: RiskTone) => void
  setMarketTone: (t: 'ATTACK' | 'DEFEND' | 'OBSERVE') => void
  setDemoMode: (d: boolean) => void
}

export const useStore = create<UiState>((set, get) => ({
  phase: 'AFTER_HOURS_REVIEW',
  marketTone: 'DEFEND',
  riskTone: 'WARN',
  positionPct: 42,
  capacityPct: 60,
  clock: '11:05',
  demoMode: false,

  messages: DISCUSSION,
  filterAgent: 'all',
  filterResult: 'all',
  jumpToEventId: null,

  leftCollapsed: false,
  rightFeedExpanded: false,
  riskDeskOpen: false,
  leftCorner: 0,
  rightCorner: 0,

  evidence: null,
  verifyOpen: false,
  verifyCode: '',
  verifyName: '',
  verifyPeriod: 'intraday',

  cards: [],

  setPhase: (p) => {
    // 折叠规则（§8.2）：进入盘中且无事件→折叠左栏；有 PASS/WARN 事件→展开右栏
    const hasEvent = get().messages.length > 0
    set({
      phase: p,
      leftCollapsed: p === 'INTRADAY_MONITOR' && !hasEvent,
      rightFeedExpanded: p === 'INTRADAY_MONITOR' && hasEvent,
      riskDeskOpen: p === 'BLOCK' || p === 'RISK_HALT',
      leftCorner: p === 'INTRADAY_MONITOR' && !hasEvent ? 3 : 0,
    })
  },
  addMessage: (m) => set({ messages: [...get().messages, m] }),
  setFilterAgent: (a) => set({ filterAgent: a }),
  setFilterResult: (r) => set({ filterResult: r }),
  jumpTo: (eventId) => set({ jumpToEventId: eventId }),
  clearJump: () => set({ jumpToEventId: null }),
  toggleLeft: () => set({ leftCollapsed: !get().leftCollapsed }),
  toggleFeed: () => set({ rightFeedExpanded: !get().rightFeedExpanded }),
  setRiskDesk: (open) => set({ riskDeskOpen: open }),
  setLeftCorner: (n) => set({ leftCorner: n }),
  openEvidence: (e) => set({ evidence: e }),
  openVerify: (code, name) => set({ verifyOpen: true, verifyCode: code, verifyName: name, verifyPeriod: 'intraday' }),
  closeVerify: () => set({ verifyOpen: false }),
  setVerifyPeriod: (p) => set({ verifyPeriod: p }),
  setClock: (c) => set({ clock: c }),
  setRiskTone: (r) => set({ riskTone: r }),
  setMarketTone: (t) => set({ marketTone: t }),
  setDemoMode: (d) => set({ demoMode: d }),
}))
