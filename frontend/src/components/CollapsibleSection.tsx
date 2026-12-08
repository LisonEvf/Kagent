/**
 * 可折叠的大模块区块（今日决策 / 行动台 / 判断挂起台 / 市场脉冲 …）。
 *
 * ## 为什么需要它
 *
 * 主舞台从上到下堆了五六个大模块（今日决策、行动台、判断挂起台、市场脉冲、
 * 验证清单），一屏根本放不下，要滚动才能看到下面几块；而盘中真正需要一直盯的
 * 往往只有一两块。
 *
 * **不是判断小卡片**——那些是单条判断，卡片本身不大。这里折叠的是整块模块。
 *
 * ## 交互
 *
 * - 点标题行任意位置切换（标题 + 右侧概要始终可见，收起后仍能一眼看到关键数字）；
 * - 状态按模块 id 持久化到 localStorage（见 useCollapse），刷新后保持习惯；
 * - 收起时显示 `summary`（一行关键指标），避免"收起来就什么都不知道"。
 */

import type { ReactNode } from 'react'
import { useCollapse } from '../useCollapse'

export function CollapsibleSection({
  id,
  title,
  hint,
  summary,
  actions,
  children,
}: {
  /** 稳定标识（存 localStorage 用，不要用标题文案） */
  id: string
  title: string
  /** 标题右侧的说明小字 */
  hint?: string
  /** 收起时这一行显示的概要（关键数字），避免收起来就失去信息 */
  summary?: ReactNode
  /** 标题行右侧的操作按钮（不参与折叠点击） */
  actions?: ReactNode
  children: ReactNode
}) {
  const { isCollapsed, toggle } = useCollapse('section')
  const collapsed = isCollapsed(id)

  return (
    <section className={`cs${collapsed ? ' collapsed' : ''}`} data-section={id}>
      <div className="cs-head">
        <button
          className="cs-toggle"
          onClick={() => toggle(id)}
          aria-expanded={!collapsed}
          title={collapsed ? `展开${title}` : `收起${title}`}
        >
          <span className="cs-caret">{collapsed ? '▸' : '▾'}</span>
          <span className="cs-title">{title}</span>
          {hint && <span className="cs-hint">{hint}</span>}
        </button>
        {collapsed && summary != null && <div className="cs-summary">{summary}</div>}
        {actions && <div className="cs-actions">{actions}</div>}
      </div>
      {!collapsed && <div className="cs-body">{children}</div>}
    </section>
  )
}