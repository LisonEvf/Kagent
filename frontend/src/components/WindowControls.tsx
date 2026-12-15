/**
 * 桌面窗口的自绘控制区（最小化 / 最大化 / 关闭 + 拖动标题栏）。
 *
 * 逻辑都挂在这个常驻组件上（`active=false` 时只渲染 null，不占视觉空间），
 * 因为它存在期间状态条是稳定的，拖动逻辑可以放心地常驻监听：
 *  - **拖动**：在状态条空白处按下并移动 → 窗口跟随指针（见 useWindowDrag）；
 *  - **双击**：状态条空白处双击 = 最大化/还原（Windows 通用习惯）；
 *  - 按钮区域标记 `win-ctl`，拖动逻辑会跳过，保证按钮可点。
 *
 * 之所以不用 CSS `-webkit-app-region: drag`：那个属性只在 Chromium 自己的
 * 应用窗口（Electron 等）里生效，WinForms + WebView2 会直接忽略——
 * 这也是最初"能看见标题栏但拖不动"的原因。
 */

import { useEffect, useState, type RefObject } from 'react'
import { useWindowDrag } from '../useWindowDrag'
import { whenDesktopReady, windowCmd } from '../desktop'

function IconMinimize() {
  return (
    <svg viewBox="0 0 10 10" aria-hidden="true">
      <path d="M2 5h6" />
    </svg>
  )
}

function IconMaximize() {
  return (
    <svg viewBox="0 0 10 10" aria-hidden="true">
      <rect x="2" y="2" width="6" height="6" rx=".5" />
    </svg>
  )
}

function IconClose() {
  return (
    <svg viewBox="0 0 10 10" aria-hidden="true">
      <path d="M2.2 2.2l5.6 5.6M7.8 2.2L2.2 7.8" />
    </svg>
  )
}

/** 还原图标：两个叠放的方框（与最大化区分开） */
function IconRestore() {
  return (
    <svg viewBox="0 0 10 10" aria-hidden="true">
      <rect x="2" y="3.5" width="4.5" height="4.5" rx=".5" />
      <path d="M4 3.5V2h4v4H6.5" />
    </svg>
  )
}

export function WindowControls({ barRef }: { barRef: RefObject<HTMLElement> }) {
  const [active, setActive] = useState(false)
  const [maximized, setMaximized] = useState(false)

  useEffect(() => {
    let alive = true
    void whenDesktopReady().then(async (ready) => {
      if (!alive || !ready) return
      setActive(true)
      const st = await windowCmd('state')
      if (alive && st?.ok) setMaximized(Boolean(st.maximized))
    })
    return () => {
      alive = false
    }
  }, [])

  // 拖动：挂到状态条（= 标题栏）上
  useWindowDrag(active, barRef, setMaximized)

  // 双击标题栏空白处 = 最大化 / 还原
  useEffect(() => {
    const el = barRef.current
    if (!active || !el) return
    const onDblClick = (e: MouseEvent) => {
      const target = e.target as Element | null
      if (target?.closest?.('button, a, input, textarea, select, [data-no-drag], .win-ctl')) return
      void windowCmd('toggle_maximize')?.then((r) => {
        if (r?.ok) setMaximized(Boolean(r.maximized))
      })
    }
    el.addEventListener('dblclick', onDblClick)
    return () => el.removeEventListener('dblclick', onDblClick)
  }, [active, barRef])

  if (!active) return null

  const toggle = async () => {
    const r = await windowCmd('toggle_maximize')
    if (r?.ok) setMaximized(Boolean(r.maximized))
  }

  return (
    <div className="win-ctl">
      <button className="win-btn" title="最小化" aria-label="最小化"
        onClick={() => void windowCmd('minimize')}>
        <IconMinimize />
      </button>
      <button className="win-btn" title={maximized ? '还原' : '最大化'}
        aria-label={maximized ? '还原' : '最大化'} onClick={() => void toggle()}>
        {maximized ? <IconRestore /> : <IconMaximize />}
      </button>
      <button className="win-btn close" title="关闭" aria-label="关闭"
        onClick={() => void windowCmd('close')}>
        <IconClose />
      </button>
    </div>
  )
}