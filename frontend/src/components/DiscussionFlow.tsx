/** 讨论流 §8.4：Agent 消息 + @引用 + event_id；过滤（按 Agent/结论）+ @可跳转 + 展开原始输入。
 * 同结论重复验证合并，仅状态变更产生新消息。 */
import { useMemo, useState } from 'react'
import { useStore } from '../store/useStore'
import { palette } from '../theme'

const ROLE_COLOR: Record<string, string> = {
  review: palette.roleReview,
  plan: palette.rolePlan,
  flow: palette.roleFlow,
  risk: palette.roleRisk,
  human: palette.roleHuman,
  capital: palette.roleCapital,
  auction: palette.roleReview,
  open30: palette.roleFlow,
  sentinel: palette.warn,
  ttrade: palette.roleFlow,
  journal: palette.rolePlan,
}

export function DiscussionFlow() {
  const { messages, filterAgent, filterResult, setFilterAgent, setFilterResult } = useStore()
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [jumped, setJumped] = useState<string | null>(null)

  const filtered = useMemo(() => {
    return messages.filter((m) => {
      if (filterAgent !== 'all' && m.agent !== filterAgent) return false
      if (filterResult === 'falsified' && !m.text.includes('❌') && !m.text.includes('证伪') && !m.text.includes('🚫') && !m.text.includes('拦截')) return false
      return true
    })
  }, [messages, filterAgent, filterResult])

  const toggleRaw = (id: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const handleJump = (eventId: string) => {
    setJumped(eventId)
    useStore.setState({ jumpToEventId: eventId })
    window.setTimeout(() => setJumped(null), 2000)
  }

  return (
    <div>
      <div className="disc-filter">
        <select value={filterAgent} onChange={(e) => setFilterAgent(e.target.value)}>
          <option value="all">全部 Agent</option>
          <option value="ReviewAgent">ReviewAgent</option>
          <option value="PlanAgent">PlanAgent</option>
          <option value="Open30Agent">Open30Agent</option>
          <option value="RiskAgent">RiskAgent</option>
          <option value="IntradaySentinel">IntradaySentinel</option>
          <option value="你">你</option>
        </select>
        <button className={filterResult === 'falsified' ? 'primary' : ''} onClick={() => setFilterResult(filterResult === 'falsified' ? 'all' : 'falsified')}>
          只看证伪
        </button>
      </div>

      {jumped && (
        <div style={{ padding: '4px 10px', background: palette.warnBg, fontSize: 11, color: palette.warn }}>
          已跳转至 {jumped}（核验面板已定位）
        </div>
      )}

      <div>
        {filtered.map((m) => (
          <div key={m.id + m.time} className="disc-msg">
            <div className="head">
              <span className="role-dot" style={{ background: ROLE_COLOR[m.role] || palette.flow }} />
              <span className="agent" style={{ color: ROLE_COLOR[m.role] || palette.ink }}>{m.agent}</span>
              <span style={{ color: '#9aa0a6', fontSize: 11 }}>[{m.phase}]</span>
              <span className="time">{m.time}</span>
            </div>
            <div className="text">
              {m.text.split(/(@\w+)/).map((part, i) =>
                part.startsWith('@') ? (
                  <span key={i} className="at" onClick={() => handleJump(`${m.agent}-${part.slice(1)}`)}>{part}</span>
                ) : (
                  part
                ),
              )}
            </div>
            {m.ruleVersion && m.ruleVersion !== '-' && (
              <div style={{ fontSize: 10, color: '#9aa0a6' }}>rule_version: {m.ruleVersion} · event_id: {m.eventId}</div>
            )}
            {m.unverifiable && (
              <div className="unverifiable">⚠ 不可核验（仅标注）</div>
            )}
            {m.rawInput && (expanded.has(m.id)) && (
              <div className="raw">原始输入：{m.rawInput}</div>
            )}
            {m.rawInput && (
              <div className="jump-hint" onClick={() => toggleRaw(m.id)}>
                {expanded.has(m.id) ? '收起原始输入' : '展开原始输入'}
              </div>
            )}
          </div>
        ))}
        {filtered.length === 0 && (
          <div style={{ padding: 16, color: '#9aa0a6', textAlign: 'center' }}>无匹配消息</div>
        )}
      </div>
    </div>
  )
}
