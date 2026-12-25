/** Electron IPC bridge 传输适配器：JSON-RPC 2.0 + stream.poll（无本地端口）。 */

import type { ApiTransport, StreamEventHandler, TransportCallOptions } from './types.ts'

interface RpcErrorShape {
  code?: number
  message?: string
  data?: { code?: string; retryable?: boolean; status?: number }
}

interface RpcResponse {
  jsonrpc: '2.0'
  id: string | null
  result?: unknown
  error?: RpcErrorShape
}

let rpcSeq = 0

function bridgeApi() {
  return window.kagentDesktop
}

function rpcError(resp: RpcResponse): Error {
  const message = resp.error?.message || 'bridge RPC 调用失败'
  const err = new Error(message) as Error & { code?: string; retryable?: boolean }
  err.code = resp.error?.data?.code
  err.retryable = resp.error?.data?.retryable
  return err
}

export class BridgeTransport implements ApiTransport {
  readonly kind = 'bridge' as const

  private async rpc<T>(method: string, params: unknown, opts?: TransportCallOptions): Promise<T> {
    const rpc = bridgeApi()?.rpc
    if (!rpc) throw new Error('桌面 bridge 不可用')
    const id = `rpc-${++rpcSeq}-${Date.now()}`
    const timeout = opts?.timeoutMs ?? 30_000
    let timer: number | undefined
    let abortHandler: (() => void) | undefined
    const timeoutPromise = new Promise<never>((_, reject) => {
      timer = window.setTimeout(() => reject(new Error(`bridge RPC 超时（${method}）`)), timeout)
      if (opts?.signal) {
        if (opts.signal.aborted) reject(new Error('请求已取消'))
        abortHandler = () => reject(new Error('请求已取消'))
        opts.signal.addEventListener('abort', abortHandler, { once: true })
      }
    })
    try {
      const raw = await Promise.race([
        rpc({ jsonrpc: '2.0', id, method, params: params ?? {} }),
        timeoutPromise,
      ])
      const resp = (typeof raw === 'string' ? JSON.parse(raw) : raw) as RpcResponse
      if (!resp || typeof resp !== 'object') throw new Error('bridge 返回格式错误')
      if (resp.error) throw rpcError(resp)
      return resp.result as T
    } finally {
      if (timer !== undefined) window.clearTimeout(timer)
      if (opts?.signal && abortHandler) opts.signal.removeEventListener('abort', abortHandler)
    }
  }

  async invoke<T>(method: string, params?: unknown, opts?: TransportCallOptions): Promise<T> {
    return this.rpc<T>(method, params ?? {}, opts)
  }

  async request<T>(path: string, init?: RequestInit, timeoutMs = 20_000): Promise<T> {
    const url = new URL(path, 'http://bridge.local')
    const query: Record<string, string> = {}
    url.searchParams.forEach((value, key) => { query[key] = value })
    const method = (init?.method || 'GET').toUpperCase()
    let body: unknown
    if (init?.body != null) {
      if (typeof init.body !== 'string') throw new Error('bridge 只支持 JSON 字符串请求体')
      try { body = JSON.parse(init.body) } catch { throw new Error('bridge 请求体不是合法 JSON') }
    }
    const params: Record<string, unknown> = {
      method, path: url.pathname, timeout_ms: timeoutMs,
    }
    if (Object.keys(query).length) params.query = query
    if (body !== undefined) params.body = body
    return this.rpc<T>('route.call', params, { timeoutMs: timeoutMs + 2_000 })
  }

  subscribe(topics: string[], onEvent: StreamEventHandler): () => void {
    void topics
    let stopped = false
    let timer: number | undefined
    let after: number | null = null
    let busy = false
    const tick = async () => {
      if (stopped || busy) return
      busy = true
      try {
        const res = await this.rpc<{
          seq: number
          events: Array<{ seq: number; event: string; data: unknown }>
        }>('stream.poll', { after }, { timeoutMs: 10_000 })
        if (!stopped) {
          for (const ev of res.events ?? []) onEvent(ev.event, ev.data)
          if (typeof res.seq === 'number') after = res.seq
        }
      } catch {
        /* 单次轮询失败：继续按节拍重试，不打断页面 */
      } finally {
        busy = false
        if (!stopped) timer = window.setTimeout(tick, 250)
      }
    }
    void tick()
    return () => {
      stopped = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }
}
