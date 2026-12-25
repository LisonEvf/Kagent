/** 传输层选择：Electron preload bridge 优先，否则回退 HTTP。 */

import { BridgeTransport } from './bridge.ts'
import { HttpTransport } from './http.ts'
import type { ApiTransport } from './types.ts'

let current: ApiTransport | null = null

declare global {
  interface Window {
    /** 排障用：当前实际选中的传输，不参与业务。 */
    __kagentTransportKind?: string
  }
}

export async function initTransport(): Promise<ApiTransport> {
  if (current) return current
  // preload 在页面脚本前执行；Electron 主进程只在 Python 后端 ready 后才加载应用页。
  const bridgeReady = Boolean(window.kagentDesktop?.rpc && window.kagentDesktop?.windowCmd)
  current = bridgeReady ? new BridgeTransport() : new HttpTransport()
  window.__kagentTransportKind = current.kind
  return current
}

export function getTransport(): ApiTransport {
  // 正常启动由 main.tsx 先 await initTransport()；这里对少数先于 boot 的调用
  // （以及纯 Node 单测）退化为 HTTP，桌面 bridge 页面不会走到这个分支。
  if (!current) current = new HttpTransport()
  return current
}

export type { ApiTransport } from './types.ts'
