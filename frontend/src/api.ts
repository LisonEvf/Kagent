/** 后端 API 客户端（/api/v2，经 Vite proxy 到 FastAPI）。 */

import type { Bootstrap, DecisionAction, Judgement, StockDetail } from './types'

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
}
