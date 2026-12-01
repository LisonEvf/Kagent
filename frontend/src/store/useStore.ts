/**
 * 根状态（Zustand）：真实数据、判断挂起台、证据抽屉、核验面板、关注弹窗、人工留痕。
 * 设计原则：状态只存「当前观察对象」，数据一次性由 /api/v2/bootstrap 注入。
 */
import { create } from 'zustand'
import { api } from '../api'
import type { LlmConfig, LlmConfigPayload, LlmPreset, LlmTestResponse } from '../api'
import type { ActionPayload, AnalysisState, AuctionPayload, FillsAnalysis, FillsResponse, MarketSlice, PhaseAnalysis, PulseState, TickPayload } from '../types'
import type { LlmModelInfo } from '../api'
import type {
  Alert,
  Bootstrap,
  DiscussionMessage,
  DecisionAction,
  EvidenceTab,
  Judgement,
  StockDetail,
} from '../types'

export interface EvidenceTarget {
  judgement: Judgement
  tab: EvidenceTab
}

export interface VerifyTarget {
  code: string
  name: string
  tab: 'intraday' | 'daily' | 'chip'
}

interface UiState {
  data: Bootstrap | null
  loading: boolean
  error: string | null
  lastSync: number
  refreshing: boolean
  pulse: PulseState | null
  tick: TickPayload | null
  analysis: AnalysisState | null
  refreshMarket: () => Promise<void>
  refreshTick: () => Promise<void>
  refreshAnalysis: () => Promise<void>
  runAnalysis: () => Promise<void>
  setAnalysis: (a: PhaseAnalysis) => void
  appendLiveMessage: (msg: DiscussionMessage) => void

  // 核验面板
  verify: VerifyTarget | null
  stock: StockDetail | null
  stockLoading: boolean
  stockError: string | null
  stockCache: Record<string, StockDetail>

  // 证据抽屉
  evidence: EvidenceTarget | null

  // 实时告警（SSE）
  liveAlerts: Alert[]
  unseenAlerts: number
  pushLiveAlert: (a: Alert) => void
  clearUnseen: () => void
  openLatestAlert: () => void
  checkAlerts: () => Promise<void>

  // 关注弹窗
  alert: Alert | null
  alertAutoShown: boolean
  decisions: Record<string, DecisionAction>

  // 行动台（交易计划 / 持仓）
  action: ActionPayload | null
  actionLoading: boolean
  auction: AuctionPayload | null
  fills: FillsAnalysis | null
  fillsPreview: FillsResponse | null
  fillsBusy: boolean
  loadAction: () => Promise<void>
  loadAuction: () => Promise<void>
  loadFills: () => Promise<void>
  previewFills: (csv: string) => Promise<void>
  importFills: (csv: string) => Promise<boolean>
  clearFills: () => Promise<void>
  addHolding: (p: { code: string; cost: number; shares: number; name?: string; bought_at?: string }) => Promise<void>
  removeHolding: (code: string) => Promise<void>

  // LLM 模型接入（设置弹窗）
  settingsOpen: boolean
  llmConfig: LlmConfig | null
  llmPresets: LlmPreset[]
  llmBusy: boolean
  llmModels: LlmModelInfo[]
  llmModelsBusy: boolean
  llmModelsError: string | null
  llmTest: LlmTestResponse | null
  openSettings: () => Promise<void>
  closeSettings: () => void
  saveLlm: (payload: LlmConfigPayload) => Promise<boolean>
  fetchLlmModels: (payload: LlmConfigPayload) => Promise<void>
  testLlm: (payload: LlmConfigPayload) => Promise<void>
  resetLlm: () => Promise<void>

  // 提示
  toast: string | null
  toastTimer: number | null

  loadBootstrap: () => Promise<void>
  refresh: () => Promise<void>
  refreshJudgements: () => Promise<void>

  openEvidence: (judgement: Judgement, tab?: EvidenceTab) => void
  closeEvidence: () => void
  setEvidenceTab: (tab: EvidenceTab) => void

  openVerify: (code: string, name: string, tab?: VerifyTarget['tab']) => Promise<void>
  setVerifyTab: (tab: VerifyTarget['tab']) => void
  closeVerify: () => void
  loadStock: (code: string) => Promise<StockDetail | null>

  openAlert: (alert: Alert) => void
  closeAlert: () => void
  markAutoShown: () => void
  decide: (target: string, action: DecisionAction, code?: string, reason?: string) => Promise<void>

  notify: (text: string) => void
  clearToast: () => void
}

export const useStore = create<UiState>((set, get) => ({
  data: null,
  loading: true,
  error: null,
  lastSync: 0,
  refreshing: false,
  pulse: null,
  tick: null,
  analysis: null,

  verify: null,
  stock: null,
  stockLoading: false,
  stockError: null,
  stockCache: {},

  evidence: null,

  liveAlerts: [],
  unseenAlerts: 0,

  alert: null,
  alertAutoShown: false,
  decisions: {},

  action: null,
  actionLoading: false,
  auction: null,
  fills: null,
  fillsPreview: null,
  fillsBusy: false,

  settingsOpen: false,
  llmConfig: null,
  llmPresets: [],
  llmBusy: false,
  llmModels: [],
  llmModelsBusy: false,
  llmModelsError: null,
  llmTest: null,

  toast: null,
  toastTimer: null,

  async loadBootstrap() {
    set({ loading: true, error: null })
    try {
      const data = await api.bootstrap()
      set({ data, loading: false, lastSync: Date.now() })
    } catch (err) {
      set({
        loading: false,
        error: err instanceof Error ? err.message : String(err),
      })
    }
  },

  async refresh() {
    if (get().refreshing) return
    set({ refreshing: true })
    try {
      const data = await api.bootstrap(true)
      set({ data, lastSync: Date.now(), error: null, refreshing: false })
      get().notify('已从 opentdx 重新取数')
    } catch (err) {
      set({
        refreshing: false,
        error: err instanceof Error ? err.message : String(err),
      })
    }
  },

  async refreshMarket() {
    try {
      const m: MarketSlice = await api.market()
      const data = get().data
      if (!data) return
      set({
        data: {
          ...data,
          meta: { ...data.meta, ...m.meta },
          phase: m.phase,
          market: m.market,
          watchlist: m.watchlist,
          risk: m.risk,
        },
        pulse: m.pulse,
        lastSync: Date.now(),
      })
    } catch {
      /* 行情切片失败静默：保留上一帧 */
    }
  },
  async refreshTick() {
    try {
      const tick = await api.tick()
      const data = get().data
      if (!data) {
        set({ tick })
        return
      }
      const byCode = new Map(tick.indexes.map((x) => [x.code, x]))
      const leader = new Map(tick.leaders.map((x) => [x.code, x]))
      set({
        tick,
        data: {
          ...data,
          market: {
            ...data.market,
            indexes: data.market.indexes.map((ix) => {
              const t = byCode.get(ix.code)
              return t ? { ...ix, close: t.price, chg: t.chg, amount_yi: t.amount_yi } : ix
            }),
            leaders: data.market.leaders.map((l) => {
              const t = leader.get(l.code)
              return t ? { ...l, close: t.price, chg: t.chg } : l
            }),
          },
        },
      })
    } catch {
      /* 逐笔失败保留上一帧 */
    }
  },
  async refreshAnalysis() {
    try {
      set({ analysis: await api.analysis() })
    } catch {
      /* 分析未就绪时忽略 */
    }
  },
  async runAnalysis() {
    try {
      await api.runAnalysis()
      await get().refreshAnalysis()
    } catch (err) {
      get().notify(`分析失败：${err instanceof Error ? err.message : err}`)
    }
  },
  setAnalysis(a) {
    const cur = get().analysis
    set({
      analysis: {
        seq: (cur?.seq ?? 0) + 1,
        latest: a,
        history: { ...(cur?.history ?? {}), [a.phase]: a },
        profiles: cur?.profiles ?? {},
        enabled: cur?.enabled ?? a.source === 'llm',
      },
    })
  },
  appendLiveMessage(msg) {
    const data = get().data
    if (!data) return
    if (data.discussion.some((m) => m.id === msg.id)) return
    set({ data: { ...data, discussion: [...data.discussion, msg] } })
  },

  async refreshJudgements() {
    if (!get().data) return
    try {
      const r = await api.judgements()
      const byId = new Map(r.judgements.map((j) => [j.id, j]))
      const data = get().data
      if (!data) return
      set({
        data: {
          ...data,
          meta: { ...data.meta, narrative: r.narrative ?? data.meta.narrative },
          judgements: data.judgements.map((j) => {
            const next = byId.get(j.id)
            // 轮询会带回 LLM 叙述（title/claim/when/why/how）与置信度变化，整卡合并
            return next ? { ...j, ...next } : j
          }),
        },
        lastSync: Date.now(),
      })
    } catch {
      /* 轮询失败静默：不打断阅读 */
    }
  },

  openEvidence(judgement, tab = 'input') {
    set({ evidence: { judgement, tab } })
  },
  closeEvidence() {
    set({ evidence: null })
  },
  setEvidenceTab(tab) {
    const e = get().evidence
    if (e) set({ evidence: { ...e, tab } })
  },

  async openVerify(code, name, tab = 'intraday') {
    set({ verify: { code, name, tab } })
    const cached = get().stockCache[code]
    if (cached) {
      set({ stock: cached, stockError: null })
      return
    }
    set({ stockLoading: true, stockError: null, stock: null })
    try {
      const detail = await api.stock(code)
      set((s) => ({
        stock: detail,
        stockLoading: false,
        stockCache: { ...s.stockCache, [code]: detail },
      }))
    } catch (err) {
      set({
        stockLoading: false,
        stockError: err instanceof Error ? err.message : String(err),
      })
    }
  },
  setVerifyTab(tab) {
    const v = get().verify
    if (v) set({ verify: { ...v, tab } })
  },
  closeVerify() {
    set({ verify: null })
  },

  async loadStock(code) {
    const cached = get().stockCache[code]
    if (cached) return cached
    try {
      const detail = await api.stock(code)
      set((s) => ({ stockCache: { ...s.stockCache, [code]: detail } }))
      return detail
    } catch {
      return null
    }
  },

  pushLiveAlert(a) {
    set((s) => ({
      liveAlerts: [...s.liveAlerts.slice(-19), a],
      unseenAlerts: s.unseenAlerts + 1,
    }))
    // Fix #1: 如果当前已有弹窗打开，不自动弹出新告警（避免覆盖用户正在查看的内容）
    // 仅当没有弹窗时才自动弹出 danger 级告警
    const currentAlert = get().alert
    if (a.level === 'danger' && !currentAlert) {
      get().openAlert(a)
      if (a.code) void get().loadStock(a.code)
    } else {
      get().notify(`⚠ ${a.title}`)
    }
  },
  clearUnseen() {
    set({ unseenAlerts: 0 })
  },
  openLatestAlert() {
    const latest = get().liveAlerts[get().liveAlerts.length - 1]
    if (latest) {
      get().openAlert(latest)
      if (latest.code) void get().loadStock(latest.code)
    }
  },
  async checkAlerts() {
    try {
      const r = await api.monitorCheck()
      r.new.forEach((a) => get().pushLiveAlert(a as Alert))
      if (r.new.length === 0) get().notify('已检查：暂无新告警')
    } catch (err) {
      get().notify(`检查失败：${err instanceof Error ? err.message : err}`)
    }
  },

  openAlert(alert) {
    set({ alert })
  },
  closeAlert() {
    set({ alert: null })
  },
  markAutoShown() {
    set({ alertAutoShown: true })
  },

  async decide(target, action, code, reason) {
    set((s) => ({ decisions: { ...s.decisions, [target]: action } }))
    const label =
      action === 'accept' ? '已采纳'
        : action === 'doubt' ? '已标记存疑'
          : action === 'confirm' ? '已确认'
            : '已忽略'
    try {
      await api.decide({ target, action, code: code ?? '', reason: reason ?? '' })
      get().notify(`${label} · 已留痕（不产生交易指令）`)
    } catch (err) {
      get().notify(`${label}（本地记录；后端留痕失败：${err instanceof Error ? err.message : err}）`)
    }
  },

  async loadAction() {
    set({ actionLoading: true })
    try {
      const action = await api.action()
      set({ action, actionLoading: false })
    } catch {
      set({ actionLoading: false })
    }
  },
  async loadAuction() {
    try {
      const auction = await api.auction()
      set({ auction })
    } catch {
      /* 竞价数据失败不影响主流程 */
    }
  },
  async loadFills() {
    try {
      const r = await api.fillsList()
      set({ fills: r.analysis })
    } catch {
      /* 无回单时忽略 */
    }
  },
  async previewFills(csv) {
    set({ fillsBusy: true, fillsPreview: null })
    try {
      const r = await api.fillsPreview(csv)
      set({ fillsBusy: false, fillsPreview: r })
    } catch (err) {
      set({ fillsBusy: false })
      get().notify(`解析失败：${err instanceof Error ? err.message : err}`)
    }
  },
  async importFills(csv) {
    set({ fillsBusy: true })
    try {
      const r = await api.fillsSave(csv)
      set({ fillsBusy: false, fillsPreview: r, fills: r.analysis })
      if (r.ok) {
        get().notify(`已导入 ${r.added ?? 0} 条回单` + ((r.added ?? 0) === 0 ? '（重复未新增）' : ''))
        await get().loadAction()
        return true
      }
      get().notify('回单解析失败，请检查格式')
      return false
    } catch (err) {
      set({ fillsBusy: false })
      get().notify(`导入失败：${err instanceof Error ? err.message : err}`)
      return false
    }
  },
  async clearFills() {
    await api.fillsClear()
    set({ fills: null, fillsPreview: null })
    await get().loadAction()
  },

  async addHolding(p) {
    try {
      await api.addHolding(p)
      await get().loadAction()
      await get().loadAuction()
      get().notify(`已录入持仓 ${p.code}（仅本地，不同步券商）`)
    } catch (err) {
      get().notify(`录入失败：${err instanceof Error ? err.message : err}`)
    }
  },
  async removeHolding(code) {
    try {
      await api.removeHolding(code)
      await get().loadAction()
      await get().loadAuction()
    } catch (err) {
      get().notify(`删除失败：${err instanceof Error ? err.message : err}`)
    }
  },

  async openSettings() {
    set({ settingsOpen: true, llmBusy: true, llmTest: null })
    try {
      const r = await api.llmConfig()
      set({ llmConfig: r.config, llmPresets: r.presets, llmBusy: false })
    } catch (err) {
      set({ llmBusy: false })
      get().notify(`读取 LLM 配置失败：${err instanceof Error ? err.message : err}`)
    }
  },
  closeSettings() {
    set({ settingsOpen: false, llmTest: null })
  },
  async saveLlm(payload) {
    set({ llmBusy: true, llmTest: null })
    try {
      const r = await api.llmSave(payload)
      set({ llmConfig: r.config, llmBusy: false })
      get().notify(`已应用：${r.config.provider} · ${r.config.model || '—'}`)
      // 触发生成 + 拉新数据（叙述在后台线程生成，25s 轮询会拿到）
      void api.llmRegenerate().catch(() => undefined)
      window.setTimeout(() => { void get().loadBootstrap() }, 1200)
      window.setTimeout(() => { void get().refreshJudgements() }, 5000)
      return true
    } catch (err) {
      set({ llmBusy: false })
      get().notify(`保存失败：${err instanceof Error ? err.message : err}`)
      return false
    }
  },
  async fetchLlmModels(payload) {
    set({ llmModelsBusy: true, llmModelsError: null })
    try {
      const r = await api.llmModels({
        provider: payload.provider, base_url: payload.base_url,
        api_key: payload.api_key, model: payload.model,
      })
      if (r.ok) {
        set({ llmModels: r.models ?? [], llmModelsBusy: false, llmModelsError: null })
        get().notify(`已获取 ${r.models?.length ?? 0} 个可用模型`)
      } else {
        set({ llmModels: [], llmModelsBusy: false, llmModelsError: r.error || '获取失败' })
      }
    } catch (err) {
      set({ llmModels: [], llmModelsBusy: false,
            llmModelsError: err instanceof Error ? err.message : String(err) })
    }
  },
  async testLlm(payload) {
    set({ llmBusy: true, llmTest: null })
    try {
      const r = await api.llmTest(payload)
      set({ llmBusy: false, llmTest: r })
    } catch (err) {
      set({ llmBusy: false, llmTest: { ok: false, error: err instanceof Error ? err.message : String(err) } })
    }
  },
  async resetLlm() {
    set({ llmBusy: true, llmTest: null })
    try {
      const r = await api.llmReset()
      set({ llmConfig: r.config, llmBusy: false })
      get().notify('已恢复环境变量默认')
      void api.llmRegenerate().catch(() => undefined)
      window.setTimeout(() => { void get().loadBootstrap() }, 1200)
    } catch (err) {
      set({ llmBusy: false })
      get().notify(`恢复失败：${err instanceof Error ? err.message : err}`)
    }
  },

  notify(text) {
    const prev = get().toastTimer
    if (prev) window.clearTimeout(prev)
    const timer = window.setTimeout(() => set({ toast: null, toastTimer: null }), 2600)
    set({ toast: text, toastTimer: timer })
  },
  clearToast() {
    set({ toast: null })
  },
}))
