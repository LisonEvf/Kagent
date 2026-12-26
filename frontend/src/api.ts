/** 后端 API 客户端（/api/v2，经 Vite proxy 到 FastAPI）。 */

import { getTransport } from './transport'
import type { ActionPayload, AnalysisState, AuctionPayload, Bootstrap, DecisionAction, DecisionChallenge, DecisionChallengeRun, DecisionChallengeState, FillsResponse, HistoryDayDetail, HistoryStats, HistoryTimeline, Judgement, MarketSlice, PaperAccount, AnalysisSummary, AnalysisTrace, StockAnalysis, StockAnalysisJob, StockAnalysisLatest, StockDetail, TickPayload, IndexTickResponse, TradeTypesPayload, WatchList, IvDayResponse, IvStockResponse, IvStatusResponse, IvScanMetaResponse, IvChartResponse, IvInferResponse, VolStructureResponse, WatchArchiveDay, WatchArchiveDates, SlotConclusionDay, FollowWatchDay } from './types'

const TIMEOUT_MS = 20000
// 个股分析相关请求走更长的超时：它们是**轮询**而不是长调用，
// 但如果后端正忙于跑 LLM，连一个轻量 job 查询也可能被拖慢。
const ANALYSIS_TIMEOUT_MS = 60000

async function request<T>(path: string, init?: RequestInit, timeoutMs = TIMEOUT_MS): Promise<T> {
  return getTransport().request<T>(path, init, timeoutMs)
}

function invoke<T>(method: string, params?: unknown, timeoutMs?: number): Promise<T> {
  return getTransport().invoke<T>(method, params, { timeoutMs })
}

export interface LlmModelInfo {
  id: string
  owned_by: string
}

/** 搜索命中的「按票聚合」条目：每只票只留最近一次分析。 */
export interface AnalysisSearchCode {
  code: string
  name: string
  n_analyses: number
  last_at: string
  last_as_of: string
  last_action: string
  last_confidence: number
  last_source: string
  last_verdict: string
  last_id: string
}

export interface AnalysisSearchResult {
  ok: boolean
  total: number
  codes: AnalysisSearchCode[]
  items: AnalysisSummary[]
}

/** 证伪档案：待补录的一条判断。 */
export interface VerdictPending {
  card_id: string
  as_of: string
  theme: number
  title: string
  claim: string
  falsify: string[]
  status: string
  confidence: number
  due: string
}

export interface VerdictStats {
  ok: boolean
  total: number
  settled: number
  hit_rate: number | null
  by_outcome: Record<string, number>
  by_theme: Record<string, Record<string, number>>
  by_cause: Record<string, number>
}

/** 因子权重状态（当前 / 基线 / 允许区间）。 */
export interface WeightState {
  ok: boolean
  current: Record<string, number>
  baseline: Record<string, number>
  bounds: Record<string, [number, number]>
  labels: Record<string, string>
  limits: { min_ratio: number; max_ratio: number; max_step: number; min_samples: number }
}

export interface WeightFactor {
  label: string
  current: number
  suggested: number
  hits: number
  misses: number
  baseline: number
  bounds: [number, number]
}

/** 复盘建议：从证伪档案归因算出来的建议权重（不生效）。 */
export interface WeightReview {
  ok: boolean
  samples: number
  min_samples: number
  can_apply: boolean
  reason: string
  per_factor: Record<string, WeightFactor>
  suggested: Record<string, number>
  current: Record<string, number>
  explanation: string[]
  changed: boolean
  ignored_causes: string[]
}

export interface WeightAudit {
  index: number
  action: string
  at: string
  by: string
  reason: string
  samples?: number
  before?: Record<string, number>
  after?: Record<string, number>
}

/** 历史复盘：单日档案。 */
export interface ReviewDayAudit {
  as_of: string
  cards: number
  rows: number
  structure: string
  avg_confidence: number | null
  confidence_drift: number
  source_mode: string
  /** 档案自身问题（只作数据完好度提示，不决定可信度） */
  issues: string[]
  data_issues?: string[]
  /** 由次日实际走势结算得出：hit / miss / changed / partly / unknown */
  verdict: string
  summary: string
  next_day: string
}

export interface ReviewDim {
  dim: string
  label: string
  expected: unknown
  actual: unknown
  verdict: string
  note: string
}

export interface ReviewSettlement {
  as_of: string
  next_day: string
  dims: ReviewDim[]
  verdict: string
  summary: string
  settled_at: string
}

export interface ReviewChange {
  dim: string
  label: string
  prev: unknown
  now: unknown
  delta?: number
  unit?: string
  changed: boolean
  incomparable?: boolean
  note: string
  added?: string[]
  dropped?: string[]
}

export interface ReviewResult {
  ok: boolean
  audit: {
    days: ReviewDayAudit[]
    comparable_days: string[]
    settled_days: string[]
    hit_days: string[]
    miss_days: string[]
    changed_days: string[]
    pending_days: string[]
    regime_breaks: Array<{ from: string; to: string; from_avg: number; to_avg: number; note: string }>
    summary: string
  }
  history: Array<Record<string, unknown>>
  today?: Record<string, unknown>
  comparison?: {
    verdict: string
    baseline: { as_of: string } | null
    changes: ReviewChange[]
    changed_count: number
    incomparable_dims: string[]
    insights: string[]
  }
  structure_timeline?: Array<{ as_of: string; structure: string }>
  turning_points?: string[]
  settlements?: ReviewSettlement[]
  settlement_stats?: {
    total: number
    hit: number
    miss: number
    changed: number
    partly?: number
    resolved?: number
    sample_basis?: string
    accuracy: number | null
    by_verdict: Record<string, number>
    by_dim: Record<string, Record<string, number>>
  }
}

/** 分钟复盘：可溯源的事件 / 题材强度序列 / 规则叙事。 */
export interface MinuteEvent {
  id: string
  time: string
  type: string
  label: string
  code: string
  name: string
  price?: number
  pct?: number | null
  boards?: number
  board_label?: string
  themes?: string[]
  key?: boolean
  text?: string
  detail?: string
  drawdown_pct?: number | null
  low_pct_before?: number | null
}

export interface MinuteTheme {
  key: string
  name: string
  code?: string
  membership_source?: string
  stats?: {
    member_n: number
    matched_n: number
    first_limit_up_time: string | null
    peak_avg_chg?: { time: string; value: number } | null
    peak_up_ratio?: { time: string; value: number } | null
    peak_sealed?: { time: string; value: number } | null
    break_total?: number
    reseal_total?: number
    close_avg_chg?: number | null
    close_sealed?: number | null
    first_limit_up_n?: number
    limit_down_first_n?: number
  }
  top_members?: Array<{
    code: string; name: string; chg?: number | null; boards?: number
    first_limit_up?: string | null; limit_up_sealed?: boolean
  }>
  key_event_count?: number
  first_event_time?: string | null
  event_ids?: string[]
}

export interface MinuteReview {
  ok: boolean
  available: boolean
  date?: string
  reason?: string
  generated_at?: string
  quality?: string
  warnings?: string[]
  coverage?: Record<string, number | string | null | Record<string, number | null>>
  context?: {
    breadth?: Record<string, number>
    structure?: { type?: string; reasons?: string[] }
  }
  themes?: MinuteTheme[]
  events?: MinuteEvent[]
  key_events?: MinuteEvent[]
  narrative?: Array<{ theme: string; sentence: string; event_ids: string[]; more: number; stats?: string }>
  notes?: string[]
}

/** 单条成交回单（快速录入 / 编辑）。 */
export interface FillRow {
  date: string
  code: string
  side: 'buy' | 'sell' | string
  price: number
  shares: number
  time?: string
  name?: string
  fee?: number
  note?: string
  key?: string
}

export interface FillMutationResult {
  ok: boolean
  duplicate?: boolean
  added?: number
  record?: FillRow
  removed?: FillRow
  items?: FillRow[]
  analysis?: unknown
}

/** 预置顾问（一套参数包，不是新代码）。 */
export interface AdvisorInfo {
  id: string
  name: string
  summary: string
  regime_fit: string[]
  weight_bias: Record<string, number>
  position_factor: number
  entry_tightness: number
  notes: string[]
}

export interface AdvisorState {
  ok: boolean
  advisor: AdvisorInfo
  mounted: boolean
  base_weights: Record<string, number>
  effective_weights: Record<string, number>
  position_factor: number
  entry_tightness: number
  reason: string
  mounted_at: string
}

export interface LlmModelsResponse {
  ok: boolean
  provider?: string
  models: LlmModelInfo[]
  count?: number
  latency_ms?: number
  endpoint?: string
  error?: string
}

export interface LlmPreset {
  id: string
  name: string
  provider: 'openai' | 'gateway' | 'offline' | 'auto'
  base_url: string
  model: string
  models: string[]
  need_key: boolean
}

export interface LlmConfig {
  provider: string
  base_url: string
  model: string
  temperature: number
  timeout_s: number
  max_tokens: number
  gateway_url: string
  gateway_token_set: boolean
  api_key_masked: string
  has_api_key: boolean
  source: 'runtime' | 'env' | 'default'
  runtime_override: boolean
  settings_path: string
}

export interface LlmConfigPayload {
  provider: string
  base_url: string
  api_key: string
  clear_api_key?: boolean
  model: string
  gateway_url?: string
  gateway_token?: string
  temperature?: number
  timeout_s?: number
  max_tokens?: number
}

export interface LlmConfigResponse {
  config: LlmConfig
  narrator: { provider: string; model: string; base_url: string; configured: boolean }
  presets: LlmPreset[]
}

export interface LlmTestResponse {
  ok: boolean
  provider?: string
  model?: string
  latency_ms?: number
  sample?: string
  error?: string
}

/** 系统自评（只读）：有效日终样本 / 校准与调权闸门。 */
export interface OutcomeMetrics {
  generated_at: string
  as_of: string
  definition: string
  canonical: {
    basis: string
    eod_cards: number
    n_decided: number
    confirmed: number
    falsified: number
    hit_rate: number | null
    wilson_95: [number, number] | null
    brier: number | null
    ece: number | null
    avg_confidence: number | null
    sufficient: boolean
    min_required: number
    verdict: string
  }
  diagnostics: {
    legacy_preclose_eod: {
      basis: string
      n_decided: number
      confirmed: number
      falsified: number
      hit_rate: number | null
      brier: number | null
      ece: number | null
      sufficient: boolean
      min_required: number
    }
    invalid_ids: number
    judgement_rows: number
    unique_eod_cards: number
    eod_after_close: number
    eod_preclose: number
    date_range: string[]
  }
  gates: {
    calibration?: {
      n: number
      min_required: number
      sufficient: boolean
      ece: number | null
      affects_gating: boolean
      note: string
      error?: string
    }
    weights?: {
      samples: number
      min_required: number
      can_apply: boolean
      current_equals_baseline: boolean
      reason: string
      error?: string
    }
    human_decisions?: {
      n: number
      accept: number
      ignore: number
      feeds_learning: boolean
      note: string
    }
    review?: {
      usable_days: number
      all_days: number
      resolved: number
      hit: number
      partly: number
      miss: number
      changed: number
      accuracy: number | null
      raw_accuracy: number | null
      raw_days: number
    }
  }
  note: string
}

/** 自持上下文：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验（只读状态聚合，不预测）。 */
export interface SelfContextBrief {
  available: boolean
  as_of: string
  built_at?: string
  code?: string | null
  missing?: string[]
  note?: string
  sentiment?: {
    available?: boolean
    phase?: string | null
    phase_cn?: string | null
    stage_level?: number | null
    conditions?: Record<string, string>
    description?: string
    structure?: string
    structure_reasons?: string[]
    breadth?: Record<string, number | null>
    missing?: string[]
    degraded?: string[]
  }
  probability?: {
    available?: boolean
    hday?: string
    rule_score?: number
    verdict?: string
    p_bull?: number
    calibrated?: boolean
    considered?: number
    hits?: Array<{ rule_id?: string; rule_name?: string; iv_code?: string; level?: string }>
    note?: string
  }
  strength?: {
    available?: boolean
    label?: string
    p?: number
    avg?: number
    chg_pct?: number | null
    above_avg?: boolean
    above_avg_ratio?: number | null
    range_pos?: number | null
    day_high?: number
    day_low?: number
    n_minutes?: number
    as_of_time?: string
    note?: string
  }
  game?: {
    available?: boolean
    window?: [string, string] | null
    n_days?: number
    position?: { label?: string; position?: string; trend?: string; pos120?: number; pos250?: number }
    intent?: {
      label?: string
      direction?: string
      summary?: string
      dominant_group?: string
      group_intent?: string
      evidence?: string[]
      falsify?: string[]
    }
    battle?: {
      available?: boolean
      pivot?: number | null
      support?: number | null
      resistance?: number | null
      invalidate_long?: number | null
      invalidate_short?: number | null
      note?: string
    }
    transition?: Record<string, unknown> | null
    falsify?: string[]
    disclaimer?: string
    note?: string
  }
  experience?: {
    available?: boolean
    judgement?: {
      confirmed?: number
      falsified?: number
      decided?: number
      confirmed_rate?: number | null
      themes?: Array<Record<string, unknown>>
    }
    verdict_ledger?: { settled?: number; hit_rate?: number | null; by_outcome?: Record<string, number>; total?: number }
    lessons?: Array<{ title?: string; cause?: string; lesson?: string; at?: string }>
    review?: Record<string, number | string>
    stock?: { n?: number; recent?: Array<{ at?: string; action?: string; confidence?: number; source?: string }> }
    flips_total?: number
    note?: string
    missing?: string[]
  }
}

export interface IngestStatus {
  enabled: boolean
  running: boolean
  started?: boolean
  phase: string
  message?: string | null
  error?: string | null
  targetDate?: string | null
  backfillDays?: number
  daysTotal?: number
  daysDone?: number
  currentDay?: string | null
  progress?: { done: number; total: number }
  lastRun?: { status?: string; message?: string; targetDate?: string | null } | null
  lastAttemptAt?: string | null
  nextRetryInSeconds?: number
  warehouseRoot?: string | null
  hasHistory: boolean
  asOf?: string | null
  dailyBars?: number | null
  minuteRows?: number | null
  tradingDays?: number | null
  symbols?: number
  opentdxd?: {
    enabled: boolean
    running: boolean
    pid?: number | null
    mode?: string
    endpoint?: string | null
    http?: string | null
    stateDb?: string | null
    stateBytes?: number | null
    stateWalBytes?: number | null
    log?: string | null
  }
}

export const api = {
  /** 运行时自动落库（空库首启 / 收盘后增量）状态与手动重试 */
  ingestStatus(): Promise<IngestStatus> {
    return request('/api/v2/ingest/status')
  },
  ingestRun(): Promise<IngestStatus> {
    return request('/api/v2/ingest/run', { method: 'POST' })
  },
  /** 全市场搜索（代码或名称，快照驱动，不额外取数） */
  searchSymbols(q: string, limit = 20): Promise<{
    q: string
    total: number
    items: Array<{
      code: string; name: string; chg: number | null; close: number | null
      amount_yi: number | null; is_limit_up: boolean; sector: string
      kind?: 'stock' | 'etf'
    }>
  }> {
    return request(`/api/v2/search?q=${encodeURIComponent(q)}&limit=${limit}`)
  },
  bootstrap(force = false): Promise<Bootstrap> {
    return invoke<Bootstrap>('bootstrap.get', { force })
  },
  judgements(): Promise<{
    generated_at: string
    trade_date: string
    narrative?: Bootstrap['meta']['narrative']
    judgements: Judgement[]
  }> {
    return invoke('judgements.list')
  },
  /** 个股详情。chipWindow = 筹码分布参与计算的日线根数（1/5/20/60/120） */
  stock(code: string, chipWindow?: number): Promise<StockDetail> {
    return invoke<StockDetail>('stock.get', { code, chip_window: chipWindow })
  },
  /** 日K向前翻页：before=YYYY-MM-DD 返回更早（不含）的本地历史日线。 */
  stockKlinePage(code: string, opts: { before?: string; limit?: number } = {}): Promise<{
    code: string
    bars: Array<{ d: string; o: number; h: number; l: number; c: number; v: number }>
    n: number
    has_more: boolean
    next_before: string | null
    earliest: string | null
    stop_reason?: string | null
  }> {
    const q = new URLSearchParams()
    if (opts.before) q.set('before', opts.before)
    if (opts.limit) q.set('limit', String(opts.limit))
    const suffix = q.toString() ? `?${q.toString()}` : ''
    return request(`/api/v2/stock/${encodeURIComponent(code)}/kline${suffix}`)
  },
  decide(payload: {
    target: string
    action: DecisionAction
    reason?: string
    code?: string
  }): Promise<{ ok: boolean; record: { id: string } }> {
    return request('/api/v2/decision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  // ── LLM 模型接入（UI 换模型）──
  llmModels(body: Record<string, unknown>): Promise<LlmModelsResponse> {
    return request('/api/v2/llm/models', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  },
  llmConfig(): Promise<LlmConfigResponse> {
    return request('/api/v2/llm/config')
  },
  llmSave(payload: LlmConfigPayload): Promise<LlmConfigResponse & { ok: boolean }> {
    return request('/api/v2/llm/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  llmTest(payload: LlmConfigPayload): Promise<LlmTestResponse> {
    return request('/api/v2/llm/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  llmReset(): Promise<LlmConfigResponse & { ok: boolean }> {
    return request('/api/v2/llm/reset', { method: 'POST' })
  },
  llmRegenerate(): Promise<{ ok: boolean; scheduled: boolean }> {
    return request('/api/v2/llm/regenerate', { method: 'POST' })
  },

  // ── 历史记忆（回顾历史市场与判断）──
  history(limit = 60): Promise<HistoryTimeline> {
    return request(`/api/v2/history?limit=${limit}`)
  },
  historyDay(date: string): Promise<HistoryDayDetail> {
    return request(`/api/v2/history/${encodeURIComponent(date)}`)
  },
  historyStats(): Promise<HistoryStats> {
    return request('/api/v2/history-stats')
  },
  tradeTypes(): Promise<TradeTypesPayload> {
    return request('/api/v2/trade-types')
  },

  // ── 纸面账户（自动执行 + 教训）──
  paper(): Promise<PaperAccount> {
    return invoke('paper.get')
  },
  paperRun(): Promise<{ ok: boolean; reason?: string; buys?: unknown[]; sells?: unknown[] }> {
    return invoke('paper.run', undefined, ANALYSIS_TIMEOUT_MS)
  },
  paperReset(initialCash?: number): Promise<{ ok: boolean }> {
    return invoke('paper.reset', { initial_cash: initialCash || null })
  },

  // ── 行动台 / 持仓 ──
  action(): Promise<ActionPayload> {
    // 冷启动首次计算 action 实测 19.4–20.0s，默认 20s 超时会在最后一刻 abort，
    // 于是 StanceBar 永远拿不到数据、首屏显示“行动数据加载失败”。action 首算
    // 走与个股分析同级的 60s 预算；热态以后同一请求是毫秒级。
    return invoke('action.get', undefined, ANALYSIS_TIMEOUT_MS)
  },
  auction(): Promise<AuctionPayload> {
    return request('/api/v2/auction')
  },
  market(): Promise<MarketSlice> {
    return invoke('market.get')
  },
  tick(): Promise<TickPayload> {
    return invoke('tick.get')
  },
  /** 统一事件流：HTTP 下是 EventSource；桌面 bridge 下是 JSON-RPC stream.poll。 */
  stream(topics: string[], onEvent: (event: string, data: unknown) => void): () => void {
    return getTransport().subscribe(topics, onEvent)
  },
  indexTick(refresh = false): Promise<IndexTickResponse> {
    return request(`/api/v2/index-tick${refresh ? '?refresh=true' : ''}`)
  },
  analysis(): Promise<AnalysisState> {
    return request('/api/v2/analysis')
  },
  runAnalysis(phase?: string): Promise<{ ok: boolean; analysis: unknown }> {
    return request(`/api/v2/analysis/run${phase ? `?phase=${phase}` : ''}`, { method: 'POST' })
  },
  messages(): Promise<{ items: unknown[]; n: number }> {
    return request('/api/v2/messages')
  },
  fillsPreview(csv: string): Promise<FillsResponse> {
    return request('/api/v2/fills/preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv }),
    })
  },
  fillsSave(csv: string): Promise<FillsResponse> {
    return request('/api/v2/fills', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv }),
    })
  },
  fillsList(): Promise<{ items: unknown[]; analysis: FillsResponse['analysis'] }> {
    return request('/api/v2/fills')
  },
  fillsClear(): Promise<{ ok: boolean }> {
    return request('/api/v2/fills', { method: 'DELETE' })
  },
  monitorCheck(): Promise<{ ok: boolean; new: unknown[]; seq: number }> {
    return request('/api/v2/monitor/check', { method: 'POST' })
  },
  monitorSimulate(kind: string): Promise<{ ok: boolean; new: unknown[] }> {
    return request(`/api/v2/monitor/simulate?kind=${encodeURIComponent(kind)}`, { method: 'POST' })
  },
  addHolding(payload: { code: string; name?: string; cost: number; shares: number; bought_at?: string }): Promise<{ ok: boolean; items: unknown[] }> {
    return request('/api/v2/holdings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  removeHolding(code: string): Promise<{ ok: boolean }> {
    return request(`/api/v2/holdings/${encodeURIComponent(code)}`, { method: 'DELETE' })
  },

  // ── 个股单票分析（P_STOCK_01）──
  // POST 是异步的：只返回 job_id，结果靠轮询 job / latest 取。
  startStockAnalysis(code: string, force = false): Promise<{ ok: boolean; job_id: string; running: boolean }> {
    return request(`/api/v2/stock/${encodeURIComponent(code)}/analysis`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ force }),
    }, ANALYSIS_TIMEOUT_MS)
  },
  stockAnalysisJob(code: string): Promise<StockAnalysisJob> {
    return request(`/api/v2/stock/${encodeURIComponent(code)}/analysis/job`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  stockAnalysisLatest(code: string): Promise<StockAnalysisLatest> {
    return request(`/api/v2/stock/${encodeURIComponent(code)}/analysis/latest`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  stockAnalysisHistory(code: string, n = 10): Promise<{ code: string; n: number; items: StockAnalysis[] }> {
    return request(`/api/v2/stock/${encodeURIComponent(code)}/analysis?n=${n}`, undefined, ANALYSIS_TIMEOUT_MS)
  },

  // ── 分析存档（历史回顾）──
  analysisDates(): Promise<{ dates: string[] }> {
    return request('/api/v2/stock-analysis/dates', undefined, ANALYSIS_TIMEOUT_MS)
  },
  analysisDay(date: string): Promise<{
    date: string; n: number; llm: number; rules: number; items: AnalysisSummary[]
  }> {
    return request(`/api/v2/stock-analysis/day/${encodeURIComponent(date)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  analysisRecord(id: string): Promise<{ ok: boolean; record: StockAnalysis }> {
    return request(`/api/v2/stock-analysis/record/${encodeURIComponent(id)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  analysisTrace(id: string): Promise<{ ok: boolean; trace?: AnalysisTrace; error?: string }> {
    return request(`/api/v2/stock-analysis/trace/${encodeURIComponent(id)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  latestTrace(code: string): Promise<{ ok: boolean; trace?: AnalysisTrace; error?: string }> {
    return request(`/api/v2/stock-analysis/trace?code=${encodeURIComponent(code)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },  analysisCompare(code: string, n = 6): Promise<{
    code: string
    n: number
    items: AnalysisSummary[]
    action_changes: Array<{ at: string; from: string; to: string; reason: string }>
  }> {
    return request(`/api/v2/stock-analysis/compare?code=${encodeURIComponent(code)}&n=${n}`,
      undefined, ANALYSIS_TIMEOUT_MS)
  },
  /**
   * 跨维度搜索分析存档（找回「分析过但忘了是哪只」的标的）。
   *
   * 返回两个视图：`codes` 按票聚合（每只票只留最近一次，用来找票再分析）；
   * `items` 按记录匹配（用来回看当时的结论）。`q` 会匹配代码/名称/结论/证伪条件。
   */
  analysisSearch(params: {
    q?: string
    action?: string
    source?: string
    date_from?: string
    date_to?: string
    only_with_action?: boolean
    limit?: number
  } = {}): Promise<AnalysisSearchResult> {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.action) sp.set('action', params.action)
    if (params.source) sp.set('source', params.source)
    if (params.date_from) sp.set('date_from', params.date_from)
    if (params.date_to) sp.set('date_to', params.date_to)
    if (params.only_with_action) sp.set('only_with_action', 'true')
    if (params.limit) sp.set('limit', String(params.limit))
    return request(`/api/v2/stock-analysis/search?${sp.toString()}`, undefined, ANALYSIS_TIMEOUT_MS)
  },

  // ── 证伪档案：每条判断怎么结案的（只追加，可补录/修正）──
  verdictPending(): Promise<{ ok: boolean; as_of: string; n: number; items: VerdictPending[] }> {
    return request('/api/v2/verdicts/ledger/pending')
  },
  verdictStats(since = ''): Promise<VerdictStats> {
    return request(`/api/v2/verdicts/ledger/stats${since ? `?since=${since}` : ''}`)
  },
  verdictSeal(payload: {
    card_id: string
    as_of?: string
    outcome: 'confirmed' | 'falsified' | 'expired'
    cause?: string
    note?: string
    actual?: Record<string, unknown>
  }): Promise<{ ok: boolean; record: Record<string, unknown> }> {
    return request('/api/v2/verdicts/ledger/seal', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  verdictAmend(payload: {
    card_id: string
    as_of?: string
    outcome?: string
    cause?: string
    note?: string
  }): Promise<{ ok: boolean; record: Record<string, unknown> }> {
    return request('/api/v2/verdicts/ledger/amend', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },

  // ── 复盘调权：归因 → 建议 → 人工确认 → 可回滚 ──
  weights(): Promise<WeightState> {
    return request('/api/v2/weights')
  },
  weightReview(since = ''): Promise<WeightReview> {
    return request(`/api/v2/weights/review${since ? `?since=${since}` : ''}`)
  },
  weightApply(): Promise<{ ok: boolean; applied?: boolean; reason?: string; after?: Record<string, number> }> {
    return request('/api/v2/weights/review/apply', { method: 'POST' })
  },
  weightReset(): Promise<{ ok: boolean; weights: Record<string, number> }> {
    return request('/api/v2/weights/reset', { method: 'POST' })
  },
  weightHistory(): Promise<{ ok: boolean; n: number; items: WeightAudit[] }> {
    return request('/api/v2/weights/history')
  },
  weightRollback(index: number, reason = ''): Promise<{ ok: boolean; weights: Record<string, number> }> {
    return request('/api/v2/weights/rollback', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ index, reason }),
    })
  },

  // ── 顾问：预置参数包，按市场风格挂载（不生成代码，全留痕）──
  advisor(): Promise<AdvisorState> {
    return request('/api/v2/advisor')
  },
  advisorAll(): Promise<{ ok: boolean; default: string; items: AdvisorInfo[] }> {
    return request('/api/v2/advisor/all')
  },
  advisorRecommend(): Promise<{
    ok: boolean
    regime_state: string
    regime_label: string
    recommended: AdvisorInfo
    current: AdvisorInfo
    same: boolean
  }> {
    return request('/api/v2/advisor/recommend')
  },
  advisorMount(advisorId: string, reason: string): Promise<AdvisorState & { ok: boolean }> {
    return request('/api/v2/advisor/mount', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ advisor_id: advisorId, reason }),
    })
  },
  advisorUnmount(): Promise<AdvisorState & { ok: boolean }> {
    return request('/api/v2/advisor/unmount', { method: 'POST' })
  },
  advisorHistory(): Promise<{ ok: boolean; n: number; items: Array<Record<string, unknown>> }> {
    return request('/api/v2/advisor/history')
  },

  // ── 历史复盘：复核旧档案 → 与今日对比 → 变化与结论 ──
  review(): Promise<ReviewResult> {
    return request('/api/v2/review', undefined, ANALYSIS_TIMEOUT_MS)
  },
  reviewSettle(): Promise<{
    ok: boolean
    settled: ReviewSettlement[]
    pending: number
    skipped: string[]
  }> {
    return request('/api/v2/review/settle', { method: 'POST' }, ANALYSIS_TIMEOUT_MS)
  },
  minuteReview(date: string): Promise<MinuteReview> {
    return request(`/api/v2/minute-review/${encodeURIComponent(date)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  minuteReviewBuild(date: string): Promise<MinuteReview> {
    return request(`/api/v2/minute-review/${encodeURIComponent(date)}/build`, { method: 'POST' }, ANALYSIS_TIMEOUT_MS)
  },

  // ── 成交回单：单条增删改（快速录入 / 纠错 / 补记）──
  fills(): Promise<{ items: FillRow[]; analysis?: unknown }> {
    return request('/api/v2/fills')
  },
  fillAddOne(row: FillRow): Promise<FillMutationResult> {
    return request('/api/v2/fills/one', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(row),
    })
  },
  fillUpdateOne(key: string, row: FillRow): Promise<FillMutationResult> {
    return request(`/api/v2/fills/one/${encodeURIComponent(key)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(row),
    })
  },
  fillDeleteOne(key: string): Promise<FillMutationResult> {
    return request(`/api/v2/fills/one/${encodeURIComponent(key)}`, { method: 'DELETE' })
  },
  fillClear(): Promise<{ ok: boolean }> {
    return request('/api/v2/fills', { method: 'DELETE' })
  },

  // ── 自选（持续观察）──
  watch(): Promise<WatchList> {
    return request('/api/v2/watch')
  },
  watchAdd(code: string, payload: { name?: string; note?: string } = {}): Promise<{ ok: boolean; n: number; items: unknown[] }> {
    return request(`/api/v2/watch/${encodeURIComponent(code)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  watchRemove(code: string): Promise<{ ok: boolean; n: number; items: unknown[] }> {
    return request(`/api/v2/watch/${encodeURIComponent(code)}`, { method: 'DELETE' })
  },

  // ── 区间扫描（融合方案 C4–C7）──
  // 一律只读；后端保证「不过滤」，任何筛选都由前端显式发起并提示。
  ivStatus(): Promise<IvStatusResponse> {
    return request('/api/v2/iv/status')
  },
  ivDay(hday: string, opts: { iv?: string; rule?: string } = {}): Promise<IvDayResponse> {
    const q = new URLSearchParams()
    if (opts.iv) q.set('iv_code', opts.iv)
    if (opts.rule) q.set('rule_id', opts.rule)
    const qs = q.toString()
    return request(`/api/v2/iv/day/${encodeURIComponent(hday)}${qs ? `?${qs}` : ''}`)
  },
  ivStock(code: string, days = 20): Promise<IvStockResponse> {
    return request(`/api/v2/iv/stock/${encodeURIComponent(code)}?days=${days}`)
  },
  ivScanMeta(hday: string): Promise<IvScanMetaResponse> {
    return request(`/api/v2/iv/scan/${encodeURIComponent(hday)}`)
  },
  ivBackfillStart(force = false): Promise<{ started: boolean; error?: string }> {
    return request(`/api/v2/iv/backfill/start?force=${force}`, { method: 'POST' })
  },
  // 分时分析：周期切换 / 历史 / 量价筹码竞价 / 规则标注
  ivChart(code: string, day?: string, period = 1): Promise<IvChartResponse> {
    const q = new URLSearchParams({ period: String(period) })
    if (day) q.set('day', day)
    return request(`/api/v2/iv/chart/${encodeURIComponent(code)}?${q.toString()}`)
  },
  /** 5 分钟量能结构 v0（盘后复盘）：行为假设，不是资金意图定论 */
  ivVolumeStructure(code: string, day?: string): Promise<VolStructureResponse> {
    const q = new URLSearchParams({ window: '5' })
    if (day) q.set('day', day)
    return request(`/api/v2/iv/vol-structure/${encodeURIComponent(code)}?${q.toString()}`)
  },
  /** 多日推演：连续多日规则变化 + 位置 → 资金意图与博弈点（只读，不出买卖） */
  ivInfer(code: string, days = 10, end?: string): Promise<IvInferResponse> {
    const q = new URLSearchParams({ days: String(days) })
    if (end) q.set('end', end)
    return request(`/api/v2/iv/infer/${encodeURIComponent(code)}?${q.toString()}`)
  },
  /** 自持上下文：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验（只读，不预测） */
  selfContext(code: string): Promise<SelfContextBrief> {
    return request(`/api/v2/context/brief?code=${encodeURIComponent(code)}`, undefined, ANALYSIS_TIMEOUT_MS)
  },
  /** 系统自评：有效日终/校准/调权闸门（只读） */
  outcomeMetrics(): Promise<OutcomeMetrics> {
    return request('/api/v2/context/outcome', undefined, ANALYSIS_TIMEOUT_MS)
  },
  /** 手动生成一次 LLM 反例（advisory；不改 action/risk/仓位） */
  decisionChallenge(): Promise<{
    ok: boolean
    run: DecisionChallengeRun & { challenges?: DecisionChallenge[] }
    challenges: DecisionChallenge[]
    latest: DecisionChallengeState
    note: string
  }> {
    return request('/api/v2/decision-audit/challenge', { method: 'POST' },
      ANALYSIS_TIMEOUT_MS)
  },
  /** 题材线资金流聚合（/api/v2/flow/themes）：资金流模式的数据源 */
  flowThemes(): Promise<{
    available: boolean
    basis?: 'theme' | 'concept' | 'none'
    lines: Array<{
      line_id: string
      name: string
      chg: number | null
      limit_up_n: number
      amount_yi: number
      cohesion: number | null
      main_net_yi: number
      inflow_yi: number
      outflow_yi: number
      leader_net_yi: number
      top3_share: number
      members: Array<{ code: string; name: string; role: string; chg: number | null; main_net_yi: number; amount_yi: number }>
    }>
    total_net_yi: number
    note: string
    as_of?: string
    generated_at?: string
  }> {
    return request('/api/v2/flow/themes')
  },
  /** 概念线跨日对比：与前一交易日比成员增减 / 热度变化 */
  ivThemeLinesCompare(date: string): Promise<unknown> {
    return request(`/api/v2/iv/theme-lines/${encodeURIComponent(date)}?compare=true`)
  },

  /** 竞价逐笔（09:15–09:25 每笔撮合）：价格 / 累计撮合量 / 未匹配量 */
  ivAuctionDetail(code: string): Promise<{
    available: boolean
    items: Array<{ t: string; price: number; matched: number; unmatched: number }>
    n?: number
    open_price?: number
    final_matched?: number
    final_unmatched?: number
    tone?: 'buy' | 'sell' | 'flat'
    price_high?: number
    price_low?: number
    note?: string
    reason?: string
  }> {
    return request(`/api/v2/iv/auction/${encodeURIComponent(code)}`)
  },
  /** 分时筹码：days=1 当日分钟成交；days=5 最近 5 个交易日的分时成交合并 */
  ivChipIntraday(code: string, days = 1, day?: string): Promise<{
    available: boolean
    reason?: string
    bins: Array<{ price: number; weight: number; profit: boolean }>
    avg_cost: number
    profit_ratio: number
    range90: [number, number]
    peak: number
    last_close: number
    bars_used: number
    method: string
    derived: boolean
    basis?: 'absolute' | 'relative'
    window?: string
    days?: string[]
  }> {
    const q = new URLSearchParams({ days: String(days) })
    if (day) q.set('day', day)
    return request(`/api/v2/iv/chip/${encodeURIComponent(code)}?${q.toString()}`)
  },

  /** 分钟 K 线翻页：before=HH:MM 返回更早的 bar */
  ivBarsPage(code: string, opts: { period?: number; before?: string; day?: string; limit?: number } = {}): Promise<{
    code: string
    day: string
    period: number
    bars: Array<{ t: string; o: number | null; h: number | null; l: number | null; c: number | null; v: number; avg: number | null }>
    has_more: boolean
    next_before: string | null
    /** 下一页所属交易日（跨日时与 day 不同） */
    next_day?: string | null
    /** 翻到底时的原因（如 no-earlier-data） */
    stop_reason?: string | null
    /** 本地分钟数据最早交易日 */
    earliest?: string | null
    prev_day: string | null
  }> {
    const q = new URLSearchParams({ period: String(opts.period ?? 5) })
    if (opts.before) q.set('before', opts.before)
    if (opts.day) q.set('day', opts.day)
    if (opts.limit) q.set('limit', String(opts.limit))
    return request(`/api/v2/iv/bars/${encodeURIComponent(code)}?${q.toString()}`)
  },

  ivChartDays(code: string, limit = 30): Promise<{
    code: string
    days: string[]
    n: number
    /** 本地分钟数据总天数 */
    count?: number
    /** 本地分钟数据最早 / 最新交易日 */
    earliest?: string | null
    latest?: string | null
    coverage_note?: string
  }> {
    return request(`/api/v2/iv/chart/${encodeURIComponent(code)}/days?limit=${limit}`)
  },

  /** 阶段关注档案：某日分时段冻结的关注名单 + 当日曾关注名单（含进退原因） */
  watchArchive(date?: string): Promise<WatchArchiveDay> {
    const q = date ? `?date=${encodeURIComponent(date)}` : ''
    return request<WatchArchiveDay>(`/api/v2/watch-archive${q}`)
  },

  /** 有档案的日期（最近优先） */
  watchArchiveDates(): Promise<WatchArchiveDates> {
    return request<WatchArchiveDates>('/api/v2/watch-archive/dates')
  },

  /** 时段结论档案：某日分时段冻结的「现在做什么 / 不做什么」结论 */
  slotConclusion(date?: string): Promise<SlotConclusionDay> {
    const q = date ? `?date=${encodeURIComponent(date)}` : ''
    return request<SlotConclusionDay>(`/api/v2/slot-conclusion${q}`)
  },

  /** 有时段结论档案的日期（最近优先） */
  slotConclusionDates(): Promise<{ dates: string[]; latest: string | null }> {
    return request('/api/v2/slot-conclusion/dates')
  },

  /** 跟风观察（C-0001 只读观察板）：某交易日的强封板 / 出货不顺利代理 / 昨日验证 */
  followWatch(date?: string): Promise<FollowWatchDay> {
    const q = date ? `?date=${encodeURIComponent(date)}` : ''
    return request<FollowWatchDay>(`/api/v2/follow-watch${q}`, undefined, 60000)
  },

  /** 跟风观察：有归档的交易日（升序） */
  followWatchDates(): Promise<{ dates: string[]; latest: string | null }> {
    return request('/api/v2/follow-watch/dates')
  },
}
