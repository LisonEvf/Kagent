/** 后端 API 客户端（/api/v2，经 Vite proxy 到 FastAPI）。 */

import type { ActionPayload, AnalysisState, AuctionPayload, Bootstrap, DecisionAction, FillsResponse, HistoryDayDetail, HistoryStats, HistoryTimeline, Judgement, MarketSlice, PaperAccount, StockDetail, TickPayload, TradeTypesPayload } from './types'

const TIMEOUT_MS = 20000

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), TIMEOUT_MS)
  try {
    const res = await fetch(path, { ...init, signal: ctrl.signal })
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`
      try {
        const body = (await res.json()) as { detail?: string }
        if (body?.detail) detail = body.detail
      } catch {
        /* 非 JSON 错误体 */
      }
      throw new Error(detail)
    }
    return (await res.json()) as T
  } finally {
    window.clearTimeout(timer)
  }
}

export interface LlmModelInfo {
  id: string
  owned_by: string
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

export const api = {
  bootstrap(force = false): Promise<Bootstrap> {
    return request<Bootstrap>(`/api/v2/bootstrap${force ? '?force=true' : ''}`)
  },
  judgements(): Promise<{
    generated_at: string
    trade_date: string
    narrative?: Bootstrap['meta']['narrative']
    judgements: Judgement[]
  }> {
    return request('/api/v2/judgements')
  },
  stock(code: string): Promise<StockDetail> {
    return request<StockDetail>(`/api/v2/stock/${encodeURIComponent(code)}`)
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
    return request('/api/v2/paper')
  },
  paperRun(): Promise<{ ok: boolean; buys?: unknown[]; sells?: unknown[] }> {
    return request('/api/v2/paper/run', { method: 'POST' })
  },
  paperReset(initialCash?: number): Promise<{ ok: boolean }> {
    return request(`/api/v2/paper/reset${initialCash ? `?initial_cash=${initialCash}` : ''}`,
      { method: 'POST' })
  },

  // ── 行动台 / 持仓 ──
  action(): Promise<ActionPayload> {
    return request('/api/v2/action')
  },
  auction(): Promise<AuctionPayload> {
    return request('/api/v2/auction')
  },
  market(): Promise<MarketSlice> {
    return request('/api/v2/market')
  },
  tick(): Promise<TickPayload> {
    return request('/api/v2/tick')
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
}
