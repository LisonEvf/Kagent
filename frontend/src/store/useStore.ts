/**
 * 根状态（Zustand）：真实数据、判断挂起台、证据抽屉、核验面板、关注弹窗、人工留痕。
 * 设计原则：状态只存「当前观察对象」，数据一次性由 /api/v2/bootstrap 注入。
 */
import { create } from 'zustand'
import { api } from '../api'
import { reconcileJudgements } from './judgements'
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
  AnalysisSummary,
  AnalysisTrace,
  StockAnalysis,
  StockDetail,
  WatchItem,
} from '../types'

/** 防止慢请求叠加：轮询每次都打同一批行情/叙述接口，前一轮未完不再发。 */
let judgementRefreshRunning = false

export interface EvidenceTarget {
  judgement: Judgement
  tab: EvidenceTab
}

export interface VerifyTarget {
  code: string
  name: string
  tab: 'intraday' | 'daily' | 'chip' | 'analysis' | 'trace'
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
  /** SSE market.snapshot：把 REST 同构载荷合并进当前状态（不再二次 REST） */
  ingestMarket: (m: MarketSlice) => void
  /** SSE tick.snapshot：把逐笔载荷合并进当前状态 */
  ingestTick: (tick: TickPayload) => void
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

  // 个股单票分析（P_STOCK_01）
  stockAnalysis: StockAnalysis | null
  /** 当前 stockAnalysis 属于哪只票（防止串标的） */
  stockAnalysisCode: string
  /** 分析存档摘要（新→旧），不含 facts 正文 */
  stockAnalysisHistory: AnalysisSummary[]
  /** 点击存档条目后展开的完整记录 */
  archiveRecord: StockAnalysis | null
  archiveLoading: boolean
  openArchiveRecord: (id: string) => Promise<void>
  closeArchiveRecord: () => void
  /** 当前分析轨迹（提示词 / 模型原文 / 取数调用） */
  analysisTrace: AnalysisTrace | null
  traceLoading: boolean
  loadTrace: (traceIdOrCode: string) => Promise<void>
  setTrace: (t: AnalysisTrace | null) => void
  analysisRunning: boolean
  analysisError: string | null
  runStockAnalysis: (code: string) => Promise<void>
  loadStockAnalysis: (code: string) => Promise<void>

  // 自选（持续观察）
  watchlist: WatchItem[]
  watchLimit: number
  watchBusy: boolean
  loadWatchlist: () => Promise<void>
  toggleWatch: (code: string, name: string) => Promise<void>
  isWatched: (code: string) => boolean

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
  /** 取 action 失败的原因；null=无错误（首次加载中仍由 actionLoading 表示） */
  actionError: string | null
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

  loadBootstrap: (silent?: boolean) => Promise<void>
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

  stockAnalysis: null,
  stockAnalysisCode: '',
  stockAnalysisHistory: [],
  archiveRecord: null,
  archiveLoading: false,
  analysisTrace: null,
  traceLoading: false,
  analysisRunning: false,
  analysisError: null,

  watchlist: [],
  watchLimit: 20,
  watchBusy: false,

  evidence: null,

  liveAlerts: [],
  unseenAlerts: 0,

  alert: null,
  alertAutoShown: false,
  decisions: {},

  action: null,
  actionLoading: false,
  actionError: null,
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

  async loadBootstrap(silent = false) {
    if (!silent) set({ loading: true, error: null })
    try {
      const data = await api.bootstrap()
      set({ data, loading: false, lastSync: Date.now(), ...(silent ? {} : { error: null }) })
    } catch (err) {
      if (!silent) {
        set({
          loading: false,
          error: err instanceof Error ? err.message : String(err),
        })
      }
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
      get().ingestMarket(m)
    } catch {
      /* 行情切片失败静默：保留上一帧 */
    }
  },
  ingestMarket(m: MarketSlice) {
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
  },
  async refreshTick() {
    try {
      const tick = await api.tick()
      get().ingestTick(tick)
    } catch {
      /* 逐笔失败保留上一帧 */
    }
  },
  ingestTick(tick: TickPayload) {
    const data = get().data
    if (!data) {
      set({ tick })
      return
    }
    const byCode = new Map(tick.indexes.map((x) => [x.code, x]))
    const leader = new Map(tick.leaders.map((x) => [x.code, x]))
    const withTick = <T extends { code: string; close?: number; chg?: number }>(rows: T[]) =>
      rows.map((l) => {
        const t = leader.get(l.code)
        return t ? { ...l, close: t.price, chg: t.chg } : l
      })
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
          leaders: withTick(data.market.leaders),
          active_amount_leaders: withTick(data.market.active_amount_leaders ?? data.market.leaders),
          market_emotion_leaders: withTick(data.market.market_emotion_leaders ?? []),
        },
      },
    })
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
    if (judgementRefreshRunning) return
    judgementRefreshRunning = true
    try {
      const r = await api.judgements()
      const data = get().data
      if (!data) return
      const { judgements, membershipChanged } = reconcileJudgements(data.judgements, r.judgements)
      if (membershipChanged) {
        // 轻量接口缺 evidence/rules 等字段：成员变化时静默重取完整 bootstrap。
        await get().loadBootstrap(true)
        return
      }
      set({
        data: {
          ...data,
          meta: { ...data.meta, narrative: r.narrative ?? data.meta.narrative },
          judgements,
        },
        lastSync: Date.now(),
      })
    } catch {
      /* 轮询失败静默：不打断阅读 */
    } finally {
      judgementRefreshRunning = false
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
    if (get().verify?.code !== code) {
      set({ stockAnalysis: null, stockAnalysisHistory: [], analysisError: null })
    }
    set({ verify: { code, name, tab } })
    void get().loadStockAnalysis(code)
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

  // ── 个股单票分析 ──
  async loadStockAnalysis(code) {
    try {
      const [latest, cmp] = await Promise.all([
        api.stockAnalysisLatest(code),
        // 走存档接口拿**摘要**：一次分析的完整记录约 3~5KB（含 facts 正文），
        // 列表页全量返回既慢又没必要。点开某条时再用 openArchiveRecord 取完整版。
        api.analysisCompare(code, 12).catch(() => ({ code, n: 0, items: [], action_changes: [] })),
      ])
      // 打开面板时如果正在跑，保持「进行中」状态，避免把旧结论当成本次结果
      // ⚠ 不能用 `?? get().stockAnalysis`：新标的没有分析时会**保留上一只的结论**，
      //   于是 A 的分析显示在 B 上（用户实测到的问题）。
      set({
        stockAnalysis: latest.analysis ?? null,
        stockAnalysisCode: code,
        stockAnalysisHistory: cmp.items ?? [],
        analysisRunning: latest.state === 'running',
      })
    } catch {
      /* 分析不可用不影响面板其余部分 */
    }
  },

  async openArchiveRecord(id) {
    set({ archiveLoading: true })
    try {
      const r = await api.analysisRecord(id)
      set({ archiveRecord: r.record, archiveLoading: false })
    } catch (err) {
      set({ archiveLoading: false })
      get().notify(`读取存档失败：${err instanceof Error ? err.message : err}`)
    }
  },
  closeArchiveRecord() {
    set({ archiveRecord: null })
  },

  async loadTrace(traceIdOrCode) {
    if (!traceIdOrCode) return
    set({ traceLoading: true })
    try {
      // 传的是 trace id（SA-...）→ 按 id 取；传 6 位代码 → 取该票最近一次
      const isId = /^SA-/.test(traceIdOrCode)
      const r = isId
        ? await api.analysisTrace(traceIdOrCode)
        : await api.latestTrace(traceIdOrCode)
      set({ analysisTrace: r.ok ? (r.trace ?? null) : null, traceLoading: false })
    } catch {
      set({ traceLoading: false, analysisTrace: null })
    }
  },
  setTrace(t) {
    set({ analysisTrace: t })
  },

  async runStockAnalysis(code) {
    if (get().analysisRunning) return
    set({ analysisRunning: true, analysisError: null })
    try {
      await api.startStockAnalysis(code)
      // 后端是异步作业（LLM 可能几十秒到几分钟），所以轮询作业状态而不是等结果。
      //
      // 等待时限**由后端给**（wait_budget_s = LLM 超时 × 重试次数 + 余量）。
      // 之前这里写死 120s，而后端是 90s × 2 次 = 180s —— 前端先放弃，
      // 用户看到"超时"，其实后台几秒后就出结果了。现在不再猜测，直接问后端。
      let budgetMs = 180_000
      let deadline = Date.now() + budgetMs
      let waited = 0
      let budgetSynced = false
      while (Date.now() < deadline) {
        await new Promise((r) => window.setTimeout(r, 1200))
        waited += 1200
        const job = await api.stockAnalysisJob(code)
        // 首次拿到后端给的预算就同步一次（允许比本地默认更长/更短）
        if (!budgetSynced && job.wait_budget_s) {
          budgetMs = job.wait_budget_s * 1000
          deadline = Date.now() - waited + budgetMs
          budgetSynced = true
        }
        if (job.state === 'done') {
          if (job.analysis) {
            const a = job.analysis
            set({ stockAnalysis: a, analysisRunning: false })
            get().notify(
              a.source === 'llm'
                ? `分析完成：${a.action}（证据分 ${a.confidence.toFixed(2)}）`
                : `分析降级为规则版：${a.failed_checks[0] ?? '未知原因'}`,
            )
            // 存档列表从后端重新拉（权威来源是 JSONL，不在前端拼接）
            void get().loadStockAnalysis(code)
          } else {
            set({ analysisRunning: false, analysisError: job.error ?? '分析未产出结果' })
            get().notify(`分析失败：${job.error ?? '未知原因'}`)
          }
          return
        }
        // 每 30s 提示一次"仍在分析"，避免用户以为卡死（长上下文模型可能跑几分钟）
        if (waited % 30_000 < 1200) {
          get().notify(`仍在分析…（已 ${Math.round(waited / 1000)}s，模型可能在处理长上下文）`)
        }
      }
      set({ analysisRunning: false, analysisError: `等待超时（${Math.round(budgetMs / 1000)}s）` })
      get().notify('等待超时：后台仍在跑，稍后可在「分析记录」查看结果')
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      set({ analysisRunning: false, analysisError: msg })
      get().notify(`分析失败：${msg}`)
    }
  },

  // ── 自选（持续观察）──
  async loadWatchlist() {
    try {
      const r = await api.watch()
      set({ watchlist: r.items ?? [], watchLimit: r.limit ?? 20 })
    } catch {
      /* 自选读取失败静默，不影响主界面 */
    }
  },
  async toggleWatch(code, name) {
    if (get().watchBusy) return
    set({ watchBusy: true })
    const watched = get().watchlist.some((w) => w.code === code)
    try {
      if (watched) {
        await api.watchRemove(code)
        get().notify(`已移出自选 ${code}，不再持续观察`)
      } else {
        await api.watchAdd(code, { name })
        get().notify(`已加入自选 ${code}，将持续观察并在结论变化时提醒`)
      }
      await get().loadWatchlist()
    } catch (err) {
      get().notify(`操作失败：${err instanceof Error ? err.message : err}`)
    } finally {
      set({ watchBusy: false })
    }
  },
  isWatched(code) {
    return get().watchlist.some((w) => w.code === code)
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
    // 多个调用点（mount / SSE pulse / 手动重试）并发时只发一个请求，避免后到的
    // 旧响应覆盖新响应。
    if (get().actionLoading) return
    set({ actionLoading: true, actionError: null })
    try {
      const action = await api.action()
      set({ action, actionLoading: false })
    } catch (err) {
      set({
        actionLoading: false,
        actionError: err instanceof Error ? err.message : String(err),
      })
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
