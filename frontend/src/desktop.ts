/**
 * 桌面客户端桥接（只有在无边框窗口里才存在）。
 *
 * 打包成 Windows 应用后，外壳是 pywebview 的**无边框** WebView2 窗口：
 * 没有系统标题栏、没有最小化/最大化/关闭按钮。这些交互由 Python 侧
 * `kagent/desktop.py` 的 `WindowApi` 提供，前端通过 `window.pywebview.api`
 * 调用（pywebview 注入，返回 Promise）。
 *
 * 浏览器里 `window.pywebview` 不存在 → `isDesktop()` 为 false → UI 不渲染
 * 自绘控制按钮，开发体验与之前完全一致。
 */

type WindowCmd = 'minimize' | 'maximize' | 'restore' | 'toggle_maximize' | 'close' | 'state'

interface DragStartResult {
  ok: boolean
  was_maximized?: boolean
  maximized?: boolean
  rect?: [number, number, number, number]
  scale?: number
  error?: string
}

interface DesktopApi {
  kagent_window: (cmd: WindowCmd) => Promise<{ ok: boolean; maximized?: boolean; error?: string }>
  kagent_info: () => Promise<{ desktop: boolean; title: string; version: string; hwnd: number | null }>
  /** 拖动：按物理像素增量平移窗口 */
  kagent_drag: (dx: number, dy: number) => Promise<{ ok: boolean; error?: string }>
  /** 拖动起点：若正最大化会先还原，并回报窗口矩形与 DPI 缩放 */
  kagent_drag_start: () => Promise<DragStartResult>
}

declare global {
  interface Window {
    pywebview?: {
      api?: Partial<DesktopApi>
      /** pywebview 注入的桥接状态（事件名固定） */
    }
  }
}

/** pywebview 的 API 是异步注入的：页面可能先于桥接就绪。 */
export function whenDesktopReady(timeoutMs = 1500): Promise<boolean> {
  if (window.pywebview?.api?.kagent_window) return Promise.resolve(true)
  return new Promise((resolve) => {
    let settled = false
    const done = (v: boolean) => {
      if (settled) return
      settled = true
      window.removeEventListener('pywebviewready', onReady)
      resolve(v)
    }
    const onReady = () => done(Boolean(window.pywebview?.api?.kagent_window))
    window.addEventListener('pywebviewready', onReady)
    window.setTimeout(() => done(Boolean(window.pywebview?.api?.kagent_window)), timeoutMs)
  })
}

export function windowCmd(cmd: WindowCmd) {
  return window.pywebview?.api?.kagent_window?.(cmd)
}

export async function desktopInfo() {
  try {
    return (await window.pywebview?.api?.kagent_info?.()) ?? null
  } catch {
    return null
  }
}

export function dragWindow(dx: number, dy: number) {
  return window.pywebview?.api?.kagent_drag?.(dx, dy)
}

export function dragStart() {
  return window.pywebview?.api?.kagent_drag_start?.()
}