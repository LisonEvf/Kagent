export interface TransportCallOptions {
  timeoutMs?: number
  signal?: AbortSignal
}

export type StreamEventHandler = (event: string, data: unknown) => void

export interface ApiTransport {
  readonly kind: 'http' | 'bridge'
  request<T>(path: string, init?: RequestInit, timeoutMs?: number): Promise<T>
  invoke<T>(method: string, params?: unknown, opts?: TransportCallOptions): Promise<T>
  subscribe(topics: string[], onEvent: StreamEventHandler): () => void
}
