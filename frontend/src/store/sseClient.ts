/**
 * Agent 事件 SSE 客户端（plan §2：Agent 事件 SSE）。
 * 对后端 `/sse` 使用原生 EventSource；无后端时回退到演示流 demoSse（见 demoSse.ts）。
 * 消息形态对齐后端 SignalEvent.to_envelope()。
 *
 * ⚠️ 后端（kagent/api/sse.py::format_sse_event）发的是带自定义 `event:` 类型的事件
 * （phase / status / discussion / verification / event），不是默认 `message`。
 * 默认 message 监听器收不到自定义事件，故必须用 addEventListener 逐个订阅。
 */
import { useStore } from './useStore'
import type { DiscussionMessage, PhaseState } from '../types'

export interface SseMessage {
  type: 'discussion' | 'phase' | 'event' | 'status' | 'verification'
  payload:
    | DiscussionMessage
    | { phase: PhaseState }
    | { marketTone?: string; riskTone?: string }
    | Record<string, unknown>
}

export type SseHandler = (msg: SseMessage) => void

// 后端 sse.py 通过 event: <type> 发送自定义事件类型（默认 message 收不到）
const CUSTOM_EVENT_TYPES = ['phase', 'status', 'discussion', 'verification', 'event'] as const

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
    }
    // 订阅后端自定义 event: 类型（见 kagent/api/sse.py::format_sse_event）
    for (const name of CUSTOM_EVENT_TYPES) {
      this.es.addEventListener(name, (e: MessageEvent) => {
        try {
          const parsed = JSON.parse(e.data) as Record<string, unknown>
          handler({ type: name as SseMessage['type'], payload: parsed })
        } catch {
          /* 忽略非 JSON */
        }
      })
    }
    this.es.onerror = () => {
      // EventSource 在后台自动重连；由 App 层 400ms 兜底演示流
    }
  }

  close(): void {
    this.es?.close()
    this.es = null
  }
}

/** 供组件查询当前是否演示模式（来源：store 的 demoMode，非全局 window 变量） */
export function isDemoMode(): boolean {
  return useStore.getState().demoMode
}
