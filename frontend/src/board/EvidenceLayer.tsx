/**
 * 被动证据层（候选证据 / 摘要 popover 的唯一宿主机）。
 *
 * 规则（见 docs/UI_CONCLUSION_FIRST_PLAN.md §4）：
 *   - hover / :focus-visible → 只读摘要卡（role=tooltip，pointer-events:none）
 *   - 点「摘要」→ pin（role=region，可选中文字；卡内不放交互控件）
 *   - 点击判断行 / Enter → 打开完整 EvidenceDrawer（不归本层管）
 *   - 任一时刻只挂一张卡；外部滚动 / resize / Esc / 点外 → 关闭
 *   - 定位：portal 到 body，按实测高度 flip / clamp，绝不写死 innerHeight - 400
 */

import {
  createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'

export type EvidenceMode = 'hover' | 'pinned'
export type EvidencePlacement = 'side' | 'below'

interface ActiveState {
  id: string
  mode: EvidenceMode
  /** 打开时刻：刚点击触发的自动滚动不应立刻把 pin 卡关掉 */
  openedAt: number
  /** 几何锚点（通常是 li） */
  anchor: HTMLElement
  /** Esc 后回焦；hover 时通常是行内主按钮，pin 时是「摘要」按钮 */
  focusTarget?: HTMLElement | null
  content: ReactNode
  label: string
  placement: EvidencePlacement
}

export interface EvidenceLayerApi {
  activeId: string | null
  activeMode: EvidenceMode | null
  hoverEnter: (id: string, anchor: HTMLElement, content: ReactNode, label: string, placement?: EvidencePlacement) => void
  hoverLeave: (id: string) => void
  focusEnter: (id: string, anchor: HTMLElement, content: ReactNode, label: string, placement?: EvidencePlacement) => void
  focusLeave: (id: string) => void
  togglePin: (id: string, anchor: HTMLElement, content: ReactNode, label: string, placement?: EvidencePlacement, focusTarget?: HTMLElement | null) => void
  close: () => void
}

const Ctx = createContext<EvidenceLayerApi | null>(null)

/** 关 drawer / 按 Esc 回焦让行重新聚焦时，不要因此重新弹出摘要卡 */
let suppressFocusUntil = 0
export function suppressEvidenceFocus(ms = 900): void {
  suppressFocusUntil = Date.now() + ms
}
/** Esc/点外关掉 pin 后，指针可能正好落在行上触发一次 mouseenter；短暂抑制，避免立刻重开 */
let suppressHoverUntil = 0

export function useEvidenceLayer(): EvidenceLayerApi {
  const api = useContext(Ctx)
  if (!api) throw new Error('useEvidenceLayer must be used inside <EvidenceLayerProvider>')
  return api
}

export function EvidenceLayerProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<ActiveState | null>(null)
  const activeRef = useRef<ActiveState | null>(null)
  activeRef.current = active

  const timer = useRef<number | null>(null)
  const pending = useRef<{ id: string; anchor: HTMLElement; content: ReactNode; label: string; placement: EvidencePlacement; focusTarget?: HTMLElement | null } | null>(null)
  const popRef = useRef<HTMLDivElement | null>(null)

  const clearTimer = useCallback(() => {
    if (timer.current != null) {
      window.clearTimeout(timer.current)
      timer.current = null
    }
    pending.current = null
  }, [])

  const close = useCallback(() => {
    clearTimer()
    setActive(null)
  }, [clearTimer])

  const hoverEnter = useCallback((id: string, anchor: HTMLElement, content: ReactNode, label: string, placement: EvidencePlacement = 'below') => {
    if (Date.now() < suppressHoverUntil) return
    // 已 pin 住另一张卡时，不抢它；用户先关掉 pin 再 hover
    if (activeRef.current?.mode === 'pinned' && activeRef.current.id !== id) return
    if (activeRef.current?.mode === 'hover' && activeRef.current.id !== id) setActive(null)
    clearTimer()
    pending.current = { id, anchor, content, label, placement }
    timer.current = window.setTimeout(() => {
      const p = pending.current
      timer.current = null
      pending.current = null
      if (!p) return
      if (Date.now() < suppressHoverUntil) return
      if (activeRef.current?.mode === 'pinned') return
      setActive({ ...p, mode: 'hover', openedAt: Date.now() })
    }, 120)
  }, [clearTimer])

  const hoverLeave = useCallback((id: string) => {
    if (timer.current != null) clearTimer()
    setActive((prev) => (prev?.mode === 'hover' && prev.id === id ? null : prev))
  }, [clearTimer])

  const focusEnter = useCallback((id: string, anchor: HTMLElement, content: ReactNode, label: string, placement: EvidencePlacement = 'below') => {
    if (Date.now() < suppressFocusUntil) return
    if (activeRef.current?.mode === 'pinned') return
    clearTimer()
    setActive({ id, mode: 'hover', anchor, content, label, placement, openedAt: Date.now() })
  }, [clearTimer])

  const focusLeave = useCallback((id: string) => {
    setActive((prev) => (prev?.mode === 'hover' && prev.id === id ? null : prev))
  }, [])

  const togglePin = useCallback((id: string, anchor: HTMLElement, content: ReactNode, label: string, placement: EvidencePlacement = 'below', focusTarget: HTMLElement | null = null) => {
    clearTimer()
    if (activeRef.current?.mode === 'pinned' && activeRef.current.id === id) suppressHoverUntil = Date.now() + 350
    setActive((prev) => {
      if (prev?.mode === 'pinned' && prev.id === id) return null
      return { id, mode: 'pinned', anchor, focusTarget, content, label, placement, openedAt: Date.now() }
    })
  }, [clearTimer])

  // Esc 关闭并回焦；捕获阶段处理，避免和 BoardApp 的全局 Esc（退出个股）串线
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      clearTimer()
      suppressEvidenceFocus(260)
      suppressHoverUntil = Date.now() + 400
      const target = active.focusTarget ?? (active.mode === 'pinned' ? active.anchor : null)
      setActive(null)
      if (target && typeof target.focus === 'function') {
        window.setTimeout(() => target.focus({ preventScroll: true }), 0)
      }
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [active, clearTimer])

  // 点外关闭（只有 pin 卡需要；hover 由 mouseleave 管）
  useEffect(() => {
    if (!active || active.mode !== 'pinned') return
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node | null
      if (!t) return
      if (popRef.current?.contains(t)) return
      if (active.anchor.contains(t)) return
      setActive(null)
    }
    document.addEventListener('pointerdown', onDown, true)
    return () => document.removeEventListener('pointerdown', onDown, true)
  }, [active])

  // 外部滚动 / resize 关闭：不让卡停在旧锚点上漂移；卡内滚动不算
  useEffect(() => {
    if (!active) return
    const onScroll = (e: Event) => {
      const t = e.target as Node | null
      if (t && popRef.current?.contains(t)) return
      // 点击 trigger 时浏览器可能因滚动到可视区而刚刚产生一个 scroll 事件：
      // pin 卡 400ms 内忽略它，否则会“点了没反应”。之后的外部滚动仍关闭。
      if (active.mode === 'pinned' && Date.now() - active.openedAt < 400) return
      suppressHoverUntil = Date.now() + 260
      setActive(null)
    }
    const onResize = () => {
      setActive(null)
    }
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onResize)
    }
  }, [active])

  // 锚点被卸载（例如键盘打开摘要后 Enter 跳到个股页）→ 立即关闭，别让卡压在新页面上。
  // 键盘激活不会产生 pointerdown，单靠点外关闭覆盖不到；MutationObserver + 兜底检查。
  useEffect(() => {
    if (!active) return
    const anchor = active.anchor
    let stopped = false
    const check = () => {
      if (stopped) return
      if (!anchor.isConnected) {
        stopped = true
        setActive(null)
      }
    }
    check()
    if (stopped) return
    const mo = new MutationObserver(check)
    mo.observe(document.body, { childList: true, subtree: true })
    const timer = window.setInterval(check, 500)
    return () => {
      stopped = true
      mo.disconnect()
      window.clearInterval(timer)
    }
  }, [active])

  // 实测位置：side → 优先放左侧；below → 优先下方；不够就 flip / clamp；高度超限滚动。
  // 直接写 DOM style，不用 setState：否则 setState 触发重渲染会让本 effect 再次运行，
  // 在“滚动后点击 trigger”时会进入 Maximum update depth。
  useLayoutEffect(() => {
    if (!active || !popRef.current) return
    let raf = 0
    const place = () => {
      const el = popRef.current
      if (!el) return
      const a = active.anchor.getBoundingClientRect()
      const r = el.getBoundingClientRect()
      const vw = window.innerWidth
      const vh = window.innerHeight
      const gap = 10
      let left: number
      let top: number
      if (active.placement === 'side' && a.left - r.width - gap >= 12) {
        left = a.left - r.width - gap
        top = Math.min(Math.max(12, a.top - 6), Math.max(12, vh - r.height - 12))
      } else {
        left = Math.min(Math.max(12, a.left), Math.max(12, vw - r.width - 12))
        if (a.bottom + gap + r.height <= vh - 12) top = a.bottom + gap
        else if (a.top - gap - r.height >= 12) top = a.top - gap - r.height
        else if (a.right + gap + r.width <= vw - 12) {
          // 上下都放不下（例如报告下半部的「依据 8 项」）：改放右侧，别盖住触发按钮
          left = a.right + gap
          top = Math.min(Math.max(12, a.top - 8), Math.max(12, vh - r.height - 12))
        } else if (a.left - gap - r.width >= 12) {
          left = a.left - gap - r.width
          top = Math.min(Math.max(12, a.top - 8), Math.max(12, vh - r.height - 12))
        } else top = Math.min(Math.max(12, a.top + gap), Math.max(12, vh - r.height - 12))
      }
      el.style.top = `${Math.round(top)}px`
      el.style.left = `${Math.round(left)}px`
      el.style.visibility = 'visible'
    }
    place()
    raf = window.requestAnimationFrame(place)
    return () => window.cancelAnimationFrame(raf)
  }, [active])

  const api = useMemo<EvidenceLayerApi>(() => ({
    activeId: active?.id ?? null,
    activeMode: active?.mode ?? null,
    hoverEnter, hoverLeave, focusEnter, focusLeave, togglePin, close,
  }), [active?.id, active?.mode, hoverEnter, hoverLeave, focusEnter, focusLeave, togglePin, close])

  return (
    <Ctx.Provider value={api}>
      {children}
      {active && typeof document !== 'undefined' && createPortal(
        <div
          ref={popRef}
          id={`ev-pop-${active.id}`}
          className={`ev-pop ev-pop-${active.mode}`}
          role={active.mode === 'hover' ? 'tooltip' : 'region'}
          aria-label={active.label}
          data-placement={active.placement}
          style={{ top: 0, left: 0, visibility: 'hidden' }}
        >
          {active.content}
        </div>,
        document.body,
      )}
    </Ctx.Provider>
  )
}
