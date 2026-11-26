/** 右栏 ⑤ SignalFeed §8.1：讨论流 + 风控裁决双 TAB。
 * 折叠规则（§8.2）：常驻窄条；有 PASS/WARN 事件展开；事件清零且非做T窗口折叠。 */
import { useState } from 'react'
import { DiscussionFlow } from './DiscussionFlow'
import { RiskDesk } from './RiskDesk'
import { useStore } from '../store/useStore'

export function SignalFeed() {
  const [tab, setTab] = useState<'feed' | 'risk'>('feed')
  const { messages, riskDeskOpen } = useStore()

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
