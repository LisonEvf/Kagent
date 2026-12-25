/**
 * Electron 桌面桥接（只有 preload 注入的窗口里才存在）。
 *
 * 生产打包的 renderer 跑在 sandbox + contextIsolation 的 BrowserWindow 里：
 * 没有 Node，也不能直接连网络。窗口控制、JSON-RPC 都经 preload 暴露的
 * `window.kagentDesktop` 走 IPC，业务请求由 Electron main 转给独立的 Python
 * 后端子进程（stdin/stdout JSON Lines）。
 *
 * 普通浏览器里 `window.kagentDesktop` 不存在 → 所有桥接函数安静退化，
 * UI 不渲染窗口按钮，传输层走 HTTP。这样浏览器调试和 Electron 桌面可以并行。
 */

export type WindowCmd = 'minimize' | 'maximize' | 'restore' | 'toggle_maximize' | 'close' | 'state'

export interface DesktopWindowResult {
  ok: boolean
  maximized?: boolean
  error?: string
}

export interface DesktopInfo {
  desktop: boolean
  title: string
  version: string
  bridge: boolean
  electron?: string
  chrome?: string
  node?: string
}

interface KagentDesktopApi {
  /** JSON-RPC 2.0：main 转发到 Python 后端，返回 JSON-RPC 响应信封。 */
  rpc?: (payload: unknown) => Promise<unknown>
  windowCmd?: (cmd: WindowCmd) => Promise<DesktopWindowResult>
  info?: () => Promise<DesktopInfo>
  onMaximizeChange?: (callback: (maximized: boolean) => void) => () => void
}

declare global {
  interface Window {
    kagentDesktop?: Partial<KagentDesktopApi>
  }
}

/** Electron preload 在页面脚本前执行，正常无需等待；保留 Promise 便于调用方一致。 */
export function whenDesktopReady(): Promise<boolean> {
  return Promise.resolve(Boolean(window.kagentDesktop?.windowCmd))
}

export function windowCmd(cmd: WindowCmd): Promise<DesktopWindowResult> | undefined {
  return window.kagentDesktop?.windowCmd?.(cmd)
}

export async function desktopInfo(): Promise<DesktopInfo | null> {
  try {
    return (await window.kagentDesktop?.info?.()) ?? null
  } catch {
    return null
  }
}

export function onMaximizeChange(callback: (maximized: boolean) => void): () => void {
  return window.kagentDesktop?.onMaximizeChange?.(callback) ?? (() => {})
}
