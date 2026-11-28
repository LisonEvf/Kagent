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
  EvidenceTab,
  IntradayEvent,
  PhaseState,
  RiskTone,
  ChartPeriod,
} from '../types'

// E5：抽屉自动收起定时器（模块级，按 event id 索引；组件卸载时统一清理）
const eventTimers = new Map<string, ReturnType<typeof setTimeout>>()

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

  // 盘中结构化事件（E5：折叠/角标/事件抽屉）
  events: IntradayEvent[]
  unhandledCount: number
  currentEvent: IntradayEvent | null

  // 证据抽屉（evidenceTab 控制默认展开 TAB；E3：点 ⚠️ 徽章开验证记录 TAB）
  evidence: EvidenceBundle | null
  evidenceTab: EvidenceTab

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
  addEvent: (e: IntradayEvent) => void
  handleEvent: (id: string, decision: 'accept' | 'ignore') => void
  closeEventDrawer: () => void
  openEvidence: (e: EvidenceBundle | null, tab?: EvidenceTab) => void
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
  evidenceTab: 'input',
  events: [],
  unhandledCount: 0,
  currentEvent: null,
  verifyOpen: false,
  verifyCode: '',
  verifyName: '',
  verifyPeriod: 'intraday',

  cards: [],

  setPhase: (p) => {
    // 折叠规则（§8.2 / E5）：进入盘中且无未处理事件→折叠左栏与右栏（48px 窄条 + 角标）；
    // 有未处理事件→展开。角标数 = 未处理事件数。
    const hasEvent = get().events.some((e) => !e.handled)
    set({
      phase: p,
      leftCollapsed: p === 'INTRADAY_MONITOR' && !hasEvent,
      rightFeedExpanded: p === 'INTRADAY_MONITOR' && hasEvent,
      riskDeskOpen: p === 'BLOCK' || p === 'RISK_HALT',
      leftCorner: p === 'INTRADAY_MONITOR' && !hasEvent ? get().unhandledCount || 3 : 0,
    })
  },
  addEvent: (e) => {
    // E5：新事件入列。盘中进入时右栏由窄条展开；抽屉弹出并 3.2s 后自动收起。
    const { phase, rightFeedExpanded, leftCollapsed } = get()
    const isIntraday = phase === 'INTRADAY_MONITOR'
    set({
      events: [...get().events, e],
      unhandledCount: get().unhandledCount + (e.handled ? 0 : 1),
      currentEvent: e,
      rightFeedExpanded: isIntraday ? true : rightFeedExpanded,
      leftCollapsed: isIntraday ? false : leftCollapsed,
    })
    const existing = eventTimers.get(e.id)
    if (existing) window.clearTimeout(existing)
    const timer = window.setTimeout(() => {
      eventTimers.delete(e.id)
      const st = useStore.getState()
      if (st.currentEvent?.id === e.id) st.closeEventDrawer()
    }, 3200)
    eventTimers.set(e.id, timer)
  },
  handleEvent: (id, decision) => {
    // E5：采纳/忽略——标记已处理、角标 -1、立即关闭抽屉、清理自动收起定时器。
    const ev = get().events.find((e) => e.id === id)
    if (!ev) return
    const timer = eventTimers.get(id)
    if (timer) { window.clearTimeout(timer); eventTimers.delete(id) }
    set({
      events: get().events.map((e) => (e.id === id ? { ...e, handled: true, lastAction: decision } : e)),
      unhandledCount: Math.max(0, get().unhandledCount - 1),
      currentEvent: null,
    })
  },
  closeEventDrawer: () => set({ currentEvent: null }),
  addMessage: (m) => set({ messages: [...get().messages, m] }),
  setFilterAgent: (a) => set({ filterAgent: a }),
  setFilterResult: (r) => set({ filterResult: r }),
  jumpTo: (eventId) => set({ jumpToEventId: eventId }),
  clearJump: () => set({ jumpToEventId: null }),
  toggleLeft: () => set({ leftCollapsed: !get().leftCollapsed }),
  toggleFeed: () => set({ rightFeedExpanded: !get().rightFeedExpanded }),
  setRiskDesk: (open) => set({ riskDeskOpen: open }),
  setLeftCorner: (n) => set({ leftCorner: n }),
  openEvidence: (e, tab = 'input') => set({ evidence: e, evidenceTab: tab }),
  openVerify: (code, name) => set({ verifyOpen: true, verifyCode: code, verifyName: name, verifyPeriod: 'intraday' }),
  closeVerify: () => set({ verifyOpen: false }),
  setVerifyPeriod: (p) => set({ verifyPeriod: p }),
  setClock: (c) => set({ clock: c }),
  setRiskTone: (r) => set({ riskTone: r }),
  setMarketTone: (t) => set({ marketTone: t }),
  setDemoMode: (d) => set({ demoMode: d }),
}))
