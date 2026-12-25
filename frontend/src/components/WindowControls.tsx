/**
 * 桌面窗口的自绘控制区（最小化 / 最大化 / 关闭 + 拖动标题栏）。
 *
 * 逻辑都挂在这个常驻组件上（`active=false` 时只渲染 null，不占视觉空间），
 * 因为它存在期间状态条是稳定的，拖动逻辑可以放心地常驻监听：
 *  - **拖动 / 双击**：由 Electron 的 `-webkit-app-region: drag` 原生处理；
 *  - 按钮区域标记 `win-ctl`，拖动逻辑会跳过，保证按钮可点。
 */

import { useEffect, useState } from 'react'
import { onMaximizeChange, whenDesktopReady, windowCmd } from '../desktop'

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

export function WindowControls() {
  const [active, setActive] = useState(false)
  const [maximized, setMaximized] = useState(false)

  useEffect(() => {
    let alive = true
    let off: (() => void) | undefined
    void whenDesktopReady().then(async (ready) => {
      if (!alive || !ready) return
      setActive(true)
      off = onMaximizeChange((value) => {
        if (alive) setMaximized(value)
      })
      const st = await windowCmd('state')
      if (alive && st?.ok) setMaximized(Boolean(st.maximized))
    })
    return () => {
      alive = false
      off?.()
    }
  }, [])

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
