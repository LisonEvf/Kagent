/** HTTP 传输适配器：浏览器开发态 + pytest/curl 兼容路径。 */

import type { ApiTransport, StreamEventHandler, TransportCallOptions } from './types.ts'

function detailOf(body: unknown): string | null {
  if (body && typeof body === 'object' && 'detail' in body) {
    const d = (body as { detail?: unknown }).detail
    if (typeof d === 'string') return d
    if (d != null) {
      try { return JSON.stringify(d) } catch { return String(d) }
    }
  }
  return null
}

export class HttpTransport implements ApiTransport {
  readonly kind = 'http' as const

  async request<T>(path: string, init?: RequestInit, timeoutMs = 20_000): Promise<T> {
    const ctrl = new AbortController()
    const timer = globalThis.setTimeout(() => ctrl.abort(), timeoutMs)
    try {
      const res = await fetch(path, { ...init, signal: ctrl.signal })
      if (!res.ok) {
        let detail = `${res.status} ${res.statusText}`
        try {
          detail = detailOf(await res.json()) ?? detail
        } catch {
          /* 非 JSON 错误体 */
        }
        throw new Error(detail)
      }
      return (await res.json()) as T
    } finally {
      globalThis.clearTimeout(timer)
    }
  }

  async invoke<T>(method: string, params?: unknown, opts?: TransportCallOptions): Promise<T> {
    const p = (params ?? {}) as Record<string, unknown>
    const timeout = opts?.timeoutMs
    switch (method) {
      case 'app.get_mode':
        return this.request<T>('/api/v2/app/mode', undefined, timeout ?? 5_000)
      case 'bootstrap.get':
        return this.request<T>(`/api/v2/bootstrap${p.force ? '?force=true' : ''}`, undefined, timeout)
      case 'judgements.list':
        return this.request<T>('/api/v2/judgements', undefined, timeout)
      case 'stock.get': {
        const code = encodeURIComponent(String(p.code ?? ''))
        const win = p.chip_window ? `?chip_window=${Number(p.chip_window)}` : ''
        return this.request<T>(`/api/v2/stock/${code}${win}`, undefined, timeout)
      }
      case 'action.get':
        return this.request<T>('/api/v2/action', undefined, timeout ?? 60_000)
      case 'market.get':
        return this.request<T>('/api/v2/market', undefined, timeout)
      case 'tick.get':
        return this.request<T>('/api/v2/tick', undefined, timeout)
      case 'paper.get':
        return this.request<T>('/api/v2/paper', undefined, timeout)
      case 'paper.run':
        return this.request<T>('/api/v2/paper/run', { method: 'POST' }, timeout ?? 60_000)
      case 'paper.reset':
        return this.request<T>(
          `/api/v2/paper/reset${p.initial_cash ? `?initial_cash=${Number(p.initial_cash)}` : ''}`,
          { method: 'POST' }, timeout,
        )
      default:
        throw new Error(`HTTP transport 不支持的 operation：${method}`)
    }
  }

  subscribe(topics: string[], onEvent: StreamEventHandler): () => void {
    const q = topics.length ? `?topics=${encodeURIComponent(topics.join(','))}` : ''
    const es = new EventSource(`/api/v2/stream${q}`)
    const parse = (raw: string): unknown => {
      try { return JSON.parse(raw) } catch { return null }
    }
    for (const name of ['tick.snapshot', 'market.snapshot']) {
      if (!topics.includes(name.split('.')[0])) continue
      es.addEventListener(name, (ev) => {
        const data = parse((ev as MessageEvent).data)
        if (data != null) onEvent(name, data)
      })
    }
    es.onmessage = (ev) => {
      const data = parse(ev.data)
      if (data != null) onEvent('message', data)
    }
    return () => es.close()
  }
}
