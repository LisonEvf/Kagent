/** 无边框窗口的「拖动标题栏移动窗口」（自绘实现，不依赖 pywebview）。

## 为什么不用 CSS `-webkit-app-region: drag`

那个属性只在 **Chromium 自己的应用窗口**（Electron / Chrome App）里生效。
桌面版外壳是 WinForms + WebView2，没有这一层，浏览器**直接忽略**这条规则
——最初把状态条标成 drag 区，拖动毫无反应，原因就在这里。

## 为什么不用 pywebview 的两种内置拖动

实测（见 docs/DESKTOP.md 的坑表）：

- `easy_drag`：把指针的页面坐标当窗口绝对坐标，窗口会"跳到指针处"再乱飞；
- `draggable`（`.pywebview-drag-region`）：给 Python 的 x/y 已经**减掉了指针
  在元素内的偏移**（实测拖 80px，请求 x 只从 25 涨到 89）。它适合"点哪儿窗口
  就跟到哪儿"的玩具窗口，不适合标题栏拖动——表现为"拖一半就卡住不跟手"。

## 这里的做法

自己算**增量**：按下后监听指针移动，把每帧的 (dx, dy) 以 CSS 像素发给
Python（`kagent_drag`），由它换算物理像素（窗口真实 DPI）后按增量平移。
窗口永远跟手"移动同样的距离"，不受标题栏高度、DPI、拖动起点影响。

细节：
- 用 `screenX/screenY` 取位移：不受页面滚动/缩放影响，桌面版里就是 CSS 像素；
- rAF 合帧：一次绘制只发一次 IPC，不因 mousemove 高频把进程打满；
- 捕获阶段监听 pointermove/up：指针拖出窗口、甩得很快也不会跟丢；
- 拖动中给 `<body>` 加 `is-dragging`（全局禁选，避免整页被蓝色高亮）；
- 双击（detail>=2）不启动拖动，交给状态条的 dblclick 做最大化/还原。
 */

import { useEffect, type RefObject } from 'react'
import { dragStart, dragWindow } from './desktop'

/** 这些元素上的按下不做窗口拖动（按钮、输入框等） */
const NO_DRAG_SELECTOR =
  'button, a, input, textarea, select, [contenteditable="true"], [data-no-drag], .win-ctl'

export function useWindowDrag(
  enabled: boolean,
  ref: RefObject<HTMLElement>,
  onMaximizeChange?: (maximized: boolean) => void,
) {
  useEffect(() => {
    const bar = ref.current
    if (!enabled || !bar) return

    let dragging = false
    let pointerId = 0
    let lastX = 0
    let lastY = 0
    let pendX = 0
    let pendY = 0
    let frame = 0
    // 排障计数器：桌面版没有 DevTools，kagent_probe() 会把它们回读出来
    const dbg = { downs: 0, moves: 0, sent: 0 }
    ;(bar as HTMLElement & { __kagentDragDbg?: typeof dbg }).__kagentDragDbg = dbg
    ;(bar as HTMLElement & { __kagentDrag?: boolean }).__kagentDrag = true

    const flush = () => {
      frame = 0
      if (!dragging || (pendX === 0 && pendY === 0)) return
      const dx = pendX
      const dy = pendY
      pendX = 0
      pendY = 0
      dbg.sent += 1
      void dragWindow(dx, dy)
    }

    const onMove = (e: PointerEvent) => {
      if (!dragging || e.pointerId !== pointerId) return
      dbg.moves += 1
      // 偶尔某些环境（远程桌面/注入事件）screenX 不更新，退回 pageX
      const sx = e.screenX || e.pageX
      const sy = e.screenY || e.pageY
      pendX += sx - lastX
      pendY += sy - lastY
      lastX = sx
      lastY = sy
      if (!frame) frame = window.requestAnimationFrame(flush)
    }

    const end = () => {
      if (!dragging) return
      // 松手前把最后一帧还没发出去的位移补上，避免"少走一点"
      flush()
      dragging = false
      pointerId = 0
      if (frame) {
        window.cancelAnimationFrame(frame)
        frame = 0
      }
      window.removeEventListener('pointermove', onMove, true)
      window.removeEventListener('pointerup', end, true)
      window.removeEventListener('pointercancel', end, true)
      document.body.classList.remove('is-dragging')
    }

    const onDown = (e: PointerEvent) => {
      if (e.button !== 0 || e.detail >= 2) return
      const r = bar.getBoundingClientRect()
      const inside =
        e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom
      if (!inside) return
      const target = e.target as Element | null
      if (target?.closest?.(NO_DRAG_SELECTOR)) return

      dragging = true
      pointerId = e.pointerId
      lastX = e.screenX || e.pageX
      lastY = e.screenY || e.pageY
      pendX = 0
      pendY = 0
      dbg.downs += 1
      document.body.classList.add('is-dragging')
      window.addEventListener('pointermove', onMove, true)
      window.addEventListener('pointerup', end, true)
      window.addEventListener('pointercancel', end, true)

      // 最大化时先还原，避免第一帧按最大化尺寸把窗口拽出屏幕
      void dragStart()?.then((res) => {
        if (res?.ok && res.was_maximized) onMaximizeChange?.(false)
      })
    }

    window.addEventListener('pointerdown', onDown, true)
    return () => {
      window.removeEventListener('pointerdown', onDown, true)
      ;(bar as HTMLElement & { __kagentDrag?: boolean }).__kagentDrag = false
      end()
    }
  }, [enabled, ref, onMaximizeChange])
}