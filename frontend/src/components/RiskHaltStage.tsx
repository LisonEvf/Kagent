/** RiskHaltStage §8.2 S8（audit F-05）：风控拦截/熔断时的人工复核留痕。
 * - textarea 输入决策理由（必填，≤500 字）
 * - 三按钮：确认放行 / 驳回 / 申请复核（amend）
 * - 主舞台置灰锁定（BLOCK/RISK_HALT 期间不可操作其他卡片）
 * - demo 模式写 store；真实后端 POST /api/plan-decision */
import { useState } from 'react'
import { useStore } from '../store/useStore'

const BLOCK_RULES = [
  { rule: 'R8', detail: '假设证伪，禁止新开仓（Open30 裁决：falsified）' },
  { rule: 'R3', detail: '仓位上限 40%，当前 42% → 需减仓' },
  { rule: 'R1', detail: '竞价未确认，禁止开新仓' },
]

export function RiskHaltStage() {
  const { phase, setRiskDesk } = useStore()
  const [reason, setReason] = useState('')
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [error, setError] = useState('')

  const isBlock = phase === 'BLOCK' || phase === 'RISK_HALT'
  if (!isBlock) return null

  const handleSubmit = async (action: 'confirm' | 'reject' | 'amend') => {
    setError('')
    if (!reason.trim()) {
      setError('请填写决策理由（留痕要求）')
      return
    }
    if (reason.length > 500) {
      setError('理由不超过 500 字')
      return
    }
    // demo 模式：本地状态；真实后端 POST /api/plan-decision
    // TODO: fetch('/api/plan-decision', { method: 'POST', body: JSON.stringify({ action, target: 'risk-halt', reason, approved_by: 'operator' }) })
    setSubmitted(action)
    window.setTimeout(() => {
      setRiskDesk(false)
      setSubmitted(null)
      setReason('')
    }, 1200)
  }

  if (submitted) {
    return (
      <div className="riskhalt-stage">
        <div className="riskhalt-success">
          ✓ 已提交：{submitted === 'confirm' ? '确认放行' : submitted === 'reject' ? '驳回' : '申请复核'}
          <div style={{ fontSize: 12, color: '#5f6368', marginTop: 4 }}>理由：{reason}</div>
        </div>
      </div>
    )
  }

  return (
    <div className="riskhalt-stage">
      <div className="riskhalt-header">
        🚫 {phase === 'RISK_HALT' ? '风控熔断' : '风控拦截'} · 等待人工决策
      </div>
      <div className="riskhalt-rules">
        {BLOCK_RULES.map((r) => (
          <div key={r.rule} className="block-rule">
            <span className="rule-id">{r.rule}</span> {r.detail}
          </div>
        ))}
      </div>
      <div className="riskhalt-form">
        <label htmlFor="risk-reason" style={{ display: 'block', marginBottom: 4, fontWeight: 500 }}>
          决策理由（必填，留痕）
        </label>
        <textarea
          id="risk-reason"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="说明放行/驳回/复核的理由…"
          maxLength={500}
          rows={3}
          style={{ width: '100%', padding: 8, border: '1px solid #dadce0', borderRadius: 4, resize: 'vertical' }}
        />
        <div style={{ fontSize: 11, color: '#5f6368', textAlign: 'right' }}>{reason.length}/500</div>
        {error && <div style={{ color: '#d32f2f', fontSize: 12, marginTop: 4 }}>{error}</div>}
        <div className="riskhalt-actions" style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          <button type="button" className="btn btn-confirm" onClick={() => handleSubmit('confirm')}>
            确认放行
          </button>
          <button type="button" className="btn btn-reject" onClick={() => handleSubmit('reject')}>
            驳回
          </button>
          <button type="button" className="btn btn-amend" onClick={() => handleSubmit('amend')}>
            申请复核
          </button>
        </div>
      </div>
      <div style={{ fontSize: 11, color: '#9aa0a6', marginTop: 12 }}>
        拦截来自风险规则 R1–R9；阈值变更需人工确认后生效（§6）。决策记录落库 human_decisions。
      </div>
    </div>
  )
}
