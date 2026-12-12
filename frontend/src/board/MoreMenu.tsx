/**
 * 顶栏「更多」菜单：把改造中**丢失入口**的 5 个面板接回来。
 *
 * 审计发现：`showLedger / showWeights / showAdvisors / showReview / showIvScan`
 * 这五个状态在 BoardApp 里声明、也渲染了组件，但**没有任何地方把它们设为 true**
 * —— 也就是说「证伪档案 / 复盘调权 / 顾问 / 历史复盘 / 区间扫描」全部点不出来。
 * 旧版是通过 StatusBar 的一排按钮进入的。
 *
 * 另外 `showHistory / showIvChart` 只剩键盘快捷键（Ctrl+H / Ctrl+K），
 * 没有可见入口，同样不可发现。
 *
 * 这里用一个「⋯ 更多」菜单统一放回去，并按用途分组。
 */

import { useEffect, useRef, useState } from 'react'

export interface MoreActions {
  history: () => void
  review: () => void
  ivScan: () => void
  ivChart: () => void
  ledger: () => void
  weights: () => void
  advisors: () => void
}

export function MoreMenu({ actions }: { actions: MoreActions }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLSpanElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', onDoc)
    window.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDoc)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const item = (label: string, hint: string, fn: () => void, hot?: string) => (
    <button
      key={label}
      className="mm-item"
      onClick={() => { setOpen(false); fn() }}
      title={hint}
    >
      <span className="mm-l">{label}</span>
      {hot && <span className="mm-k">{hot}</span>}
    </button>
  )

  return (
    <span className="moremenu" ref={ref}>
      <span
        className={`chip3 btn${open ? ' on' : ''}`}
        onClick={() => setOpen((v) => !v)}
        title="历史与工具：复盘、扫描、证伪档案、调权、顾问"
      >
        ⋯ 更多
      </span>
      {open && (
        <div className="mm-pop">
          <div className="mm-group">回看</div>
          {item('历史记忆', '回顾历史市场与判断（Ctrl+H）', actions.history, 'Ctrl+H')}
          {item('历史复盘', '复核历史档案 → 判断今日延续还是变化', actions.review)}
          <div className="mm-group">验证</div>
          {item('区间扫描', '区间量价判断：全市场命中、按规则/标的可查', actions.ivScan)}
          {item('分时分析', '周期 1/5/15/30/60 分钟、历史交易日、筹码竞价（Ctrl+K）', actions.ivChart, 'Ctrl+K')}
          {item('证伪档案', '每条判断怎么结案：采信 / 证伪 / 归因', actions.ledger)}
          <div className="mm-group">调参</div>
          {item('复盘调权', '复盘归因 → 因子权重建议（需人工确认）', actions.weights)}
          {item('顾问', '按市场风格挂载预置顾问（留痕可回滚）', actions.advisors)}
        </div>
      )}
    </span>
  )
}