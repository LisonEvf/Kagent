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

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { IconMore } from './Icons'

export interface MoreActions {
  history: () => void
  watchArchive: () => void
  /** 跟风观察（C-0001 研究落成的只读观察板） */
  followWatch: () => void
  review: () => void
  ivScan: () => void
  ivChart: () => void
  ledger: () => void
  weights: () => void
  advisors: () => void
  holdings: () => void
  /** 无后端桌面版才有：自行配置 OpenAI 兼容 LLM 接口 */
  llmSettings?: () => void
        /** 机器码模式才有：打开机器码 / Sub2API 账户余额弹窗 */
  cloudAccount?: () => void
}

export function MoreMenu({ actions }: { actions: MoreActions }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLSpanElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const popRef = useRef<HTMLDivElement | null>(null)

  // 顶栏在 1024px 附近会换行，「更多」落到视口左侧；菜单固定右对齐会跑出
  // 视口。打开时按触发器与菜单的实际尺寸夹到视口内，避免被裁切。
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const pop = popRef.current
      const trigger = triggerRef.current
      if (!pop || !trigger) return
      const t = trigger.getBoundingClientRect()
      const w = pop.offsetWidth
      const h = pop.offsetHeight
      const left = Math.min(Math.max(8, t.right - w), Math.max(8, window.innerWidth - w - 8))
      const top = Math.min(t.bottom + 8, Math.max(8, window.innerHeight - h - 8))
      pop.style.position = 'fixed'
      pop.style.left = `${Math.round(left)}px`
      pop.style.top = `${Math.round(top)}px`
      pop.style.right = 'auto'
    }
    place()
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [open])

  useEffect(() => {
    if (!open) return
    const raf = window.requestAnimationFrame(() => {
      popRef.current?.querySelector<HTMLButtonElement>('.mm-item')?.focus({ preventScroll: true })
    })
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      setOpen(false)
      triggerRef.current?.focus()
    }
    document.addEventListener('mousedown', onDoc)
    window.addEventListener('keydown', onKey)
    return () => {
      window.cancelAnimationFrame(raf)
      document.removeEventListener('mousedown', onDoc)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  const onPopKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      setOpen(false)
      triggerRef.current?.focus()
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
    const items = Array.from(popRef.current?.querySelectorAll<HTMLButtonElement>('.mm-item') ?? [])
    if (items.length === 0) return
    e.preventDefault()
    const current = items.indexOf(document.activeElement as HTMLButtonElement)
    let next = current
    if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = items.length - 1
    else if (e.key === 'ArrowDown') next = (current + 1 + items.length) % items.length
    else next = (current - 1 + items.length) % items.length
    items[next].focus()
  }

  const item = (label: string, hint: string, fn: () => void, hot?: string) => (
    <button
      key={label}
      type="button"
      className="mm-item"
      role="menuitem"
      onClick={() => {
        // 先回到触发按钮，再开浮层：useDismiss 首次渲染时记录的
        // previousFocus 就是它，Esc 关闭后焦点能回到“更多”而不是 body。
        triggerRef.current?.focus()
        setOpen(false)
        fn()
      }}
      title={hint}
    >
      <span className="mm-l">{label}</span>
      {hot && <span className="mm-k">{hot}</span>}
    </button>
  )

  return (
    <span className="moremenu" ref={ref}>
      <button
        ref={triggerRef}
        type="button"
        className={`chip3 btn${open ? ' on' : ''}`}
        onClick={() => setOpen((v) => !v)}
        title="历史与工具：复盘、扫描、证伪档案、调权、顾问"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={open ? 'more-tools-menu' : undefined}
      >
        <IconMore /><span className="hide-narrow-txt">更多</span>
      </button>
      {open && (
        <div ref={popRef} id="more-tools-menu" className="mm-pop" role="menu" aria-label="历史与工具" onKeyDown={onPopKeyDown}>
          <div className="mm-group" role="group" aria-label="观察">观察</div>
          {item('跟风观察', '强封板→次日跟风 / 出货不顺利→诱多证伪 / 昨日名单今日兑现 · 只读观察板', actions.followWatch)}
          <div className="mm-group" role="group" aria-label="回看">回看</div>
          {item('历史记忆', '回顾历史市场与判断（Ctrl+H）', actions.history, 'Ctrl+H')}
          {item('关注档案', '每个时段的关注标的（冻结快照）+ 当时结论（做什么/不做什么）+ 为什么纳入 / 为什么退出', actions.watchArchive)}
          {item('历史复盘', '复核历史档案 → 判断今日延续还是变化', actions.review)}
          <div className="mm-group" role="group" aria-label="验证">验证</div>
          {item('区间扫描', '区间量价判断：全市场命中、按规则/标的可查', actions.ivScan)}
          {item('分时分析', '周期 1/5/15/30/60 分钟、历史交易日、筹码竞价（Ctrl+K）', actions.ivChart, 'Ctrl+K')}
          {item('证伪档案', '每条判断怎么结案：采信 / 证伪 / 归因', actions.ledger)}
          <div className="mm-group" role="group" aria-label="调参">调参</div>
          {item('复盘调权', '复盘归因 → 因子权重建议（需人工确认）', actions.weights)}
          {item('顾问', '按市场风格挂载预置顾问（留痕可回滚）', actions.advisors)}
          <div className="mm-group" role="group" aria-label="持仓">持仓</div>
          {item('持仓管理', '查看 / 删除 / 录入本地持仓（不是纸面账户成交）', actions.holdings)}
          {actions.llmSettings && (
            <>
              <div className="mm-group" role="group" aria-label="模型">模型</div>
              {item('模型接入', '本地版：配置自己的 OpenAI 兼容接口；云版由后端统一管控', actions.llmSettings)}
            </>
          )}
          {actions.cloudAccount && (
            <>
              <div className="mm-group" role="group" aria-label="账户">账户</div>
              {item('账户与余额', '查看机器码与 Sub2API 账户余额', actions.cloudAccount)}
            </>
          )}
        </div>
      )}
    </span>
  )
}
