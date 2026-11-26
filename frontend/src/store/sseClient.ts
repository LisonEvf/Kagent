/**
 * Agent 事件 SSE 客户端（plan §2：Agent 事件 SSE）。
 * 对后端 `/sse` 使用原生 EventSource；无后端时回退到演示流 demoSse（见 demoSse.ts）。
 * 消息形态对齐后端 SignalEvent.to_envelope()。
 */
import type { DiscussionMessage } from '../types'

export interface SseMessage {
  type: 'discussion' | 'phase' | 'event' | 'status'
  payload: DiscussionMessage | { phase: string; marketTone?: string; riskTone?: string }
}

export type SseHandler = (msg: SseMessage) => void

export class SseConnection {
  private es: EventSource | null = null
  private url: string

  constructor(url = '/sse') {
    this.url = url
  }

  connect(handler: SseHandler, onOpen?: () => void): void {
    this.close()
    try {
      this.es = new EventSource(this.url)
    } catch {
      // 无后端时由 App 层回退到演示流（demoSse）
      return
    }
    this.es.onopen = () => {
      onOpen?.()
      // 仅 demo 模式需要重连到真实流
      if ((window as unknown as { __kagentDemo?: boolean }).__kagentDemo) {
        // 演示流结束后可尝试连接真实后端
      }
    }
    this.es.addEventListener('message', (e: MessageEvent) => {
      try {
        const parsed = JSON.parse(e.data) as SseMessage
        handler(parsed)
      } catch {
        /* 忽略非 JSON */
      }
    })
    this.es.onerror = () => {
      // 后端不可用时，EventSource 会持续重连；演示流独立运行不受影响
    }
  }

  close(): void {
    this.es?.close()
    this.es = null
  }
}

/** 供组件查询当前是否演示模式 */
export function isDemoMode(): boolean {
  return !!(window as unknown as { __kagentDemo?: boolean }).__kagentDemo
}
