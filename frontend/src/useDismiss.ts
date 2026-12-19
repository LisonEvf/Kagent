/**
 * 点击遮罩空白处关闭弹窗（点击弹窗内部不关闭）。
 *
 * ## 为什么要单独一个 hook
 *
 * 六个弹窗各自实现一遍"判断点的是不是遮罩本身"，一定会有人写成
 * `onClick={onClose}` 加在容器上——那样点弹窗内部也会关，体验更糟。
 *
 * 正确做法是只在 **target === 遮罩自身** 时才关（事件从内部冒泡上来时，
 * target 是内部元素，不是遮罩）。这个 hook 把这条判断封装一次，各处复用。
 *
 * 另外处理两件事：
 * - **拖动选中文字后松手不关**：用户框选文本时鼠标按下在内部、松开在外部，
 *   若按 click 关，会误关。这里用 mousedown 记录起点，只有"按下也在遮罩上"才关。
 * - **Esc 关闭**：统一在这里挂，避免每个弹窗各写一份且容易漏。
 */

import { useEffect, useRef, type RefObject } from 'react'

export function useDismiss(
  ref: RefObject<HTMLElement | null>,
  onClose: () => void,
  enabled = true,
) {
  // onClose 多是父级的 inline 箭头；若把它放进 effect 依赖，看板每秒几次
  // 重渲染就会不停 detach/attach 监听，恰好按 Esc 时可能落在空档里。
  // 用 ref 取最新回调，监听只随 ref/enabled 挂一次。
  const closeRef = useRef(onClose)
  useEffect(() => { closeRef.current = onClose })
  // 首次渲染时（浮层还没拿到焦点）记住触发者，关闭时把焦点还回去。
  // 必须在 render 阶段取：useEffect 里此时可能已被 autoFocus 换成了弹窗内元素。
  const previousFocus = useRef<HTMLElement | null>(null)
  if (previousFocus.current === null && enabled && typeof document !== 'undefined') {
    const active = document.activeElement
    previousFocus.current = active instanceof HTMLElement ? active : null
  }

  useEffect(() => {
    if (!enabled) return
    const el = ref.current
    if (!el) return

    let downOnOverlay = false
    const focusables = () => Array.from(el.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )).filter((node) => node.getClientRects().length > 0)

    // 打开时把焦点送进浮层；不然键盘用户第一次 Tab 会落到背后的看板
    // （实测：复盘调权 / 顾问 / 关注档案打开后 Tab → 顶栏“取数”）。
    const focusRaf = window.requestAnimationFrame(() => {
      if (el.contains(document.activeElement)) return
      focusables()[0]?.focus({ preventScroll: true })
    })

    const onTab = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return
      const items = focusables()
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (!(active instanceof HTMLElement) || !el.contains(active)) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
        return
      }
      if (e.shiftKey && active === first) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && active === last) {
        e.preventDefault()
        first.focus()
      }
    }

    const onDown = (e: MouseEvent | PointerEvent) => {
      // 只有"按下就落在遮罩本身"才算空白处点击；
      // 在内部按下、拖到外面松手（选文字）不应该关窗。
      downOnOverlay = e.target === el
    }

    const onClick = (e: MouseEvent) => {
      if (e.target === el && downOnOverlay) {
        e.stopPropagation()
        closeRef.current()
      }
      downOnOverlay = false
    }

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        closeRef.current()
      }
    }

    el.addEventListener('mousedown', onDown)
    el.addEventListener('click', onClick)
    document.addEventListener('keydown', onTab, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.cancelAnimationFrame(focusRaf)
      el.removeEventListener('mousedown', onDown)
      el.removeEventListener('click', onClick)
      document.removeEventListener('keydown', onTab, true)
      window.removeEventListener('keydown', onKey)
      const prev = previousFocus.current
      if (prev && prev.isConnected) prev.focus({ preventScroll: true })
    }
  }, [ref, enabled])
}
