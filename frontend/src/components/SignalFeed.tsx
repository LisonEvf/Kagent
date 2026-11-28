/** 右栏 ⑤ SignalFeed §8.1：讨论流 + 风控裁决双 TAB。
 * 折叠规则（§8.2 / E5）：盘中无事件时右栏塌缩为 40px 窄条（仅留铃铛角标）；
 * 有未处理事件展开。收起态点击铃铛可重新展开（plan §E5）。 */
import { useState } from 'react'
import { DiscussionFlow } from './DiscussionFlow'
import { RiskDesk } from './RiskDesk'
import { useStore } from '../store/useStore'

export function SignalFeed() {
  const { messages, riskDeskOpen, rightFeedExpanded, unhandledCount, toggleFeed } = useStore()
  const [tab, setTab] = useState<'feed' | 'risk'>('feed')

  // 收起态：仅显示窄条铃铛 + 角标（§8.2 E5）
  if (!rightFeedExpanded) {
    return (
      <aside className="rightcol rightcol-collapsed" aria-label="右侧信号栏（收起）">
        <button className="rightcol-expand" onClick={toggleFeed} aria-label="展开信号栏">
          <span className="rightcol-icon">🔔</span>
          {unhandledCount > 0 && <span className="rightcol-badge">{unhandledCount}</span>}
        </button>
      </aside>
    )
  }

  const hasEvent = messages.some((m) => /❌|⚠|PASS|WARN/.test(m.text))

  return (
    <aside className="rightcol" aria-label="右侧信号栏">
      <div className="right-tabbar">
        <button
          className={`tab ${tab === 'feed' ? 'active' : ''}`}
          onClick={() => setTab('feed')}
          aria-selected={tab === 'feed'}
          role="tab"
        >
          讨论流
          {hasEvent && <span className="badge-count">{messages.length}</span>}
        </button>
        <button
          className={`tab ${tab === 'risk' ? 'active' : ''}`}
          onClick={() => setTab('risk')}
          aria-selected={tab === 'risk'}
          role="tab"
        >
          风控裁决
        </button>
      </div>
      <div className="right-body">
        {tab === 'feed' ? <DiscussionFlow /> : <RiskDesk open={riskDeskOpen || tab === 'risk'} />}
      </div>
    </aside>
  )
}
