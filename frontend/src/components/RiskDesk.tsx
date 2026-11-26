/** 风控裁决 §8.2 S8：展示被 R1–R9 拦截的规则。
 * 折叠规则：折叠；BLOCK/RISK_HALT 展开；人工处理完毕收起。 */
import { useStore } from '../store/useStore'

const BLOCK_RULES = [
  { rule: 'R8', detail: '假设证伪，禁止新开仓（Open30 裁决：falsified）' },
  { rule: 'R3', detail: '仓位上限 40%，当前 42% → 需减仓' },
  { rule: 'R1', detail: '竞价未确认，禁止开新仓' },
]

export function RiskDesk({ open }: { open: boolean }) {
  const { setRiskDesk } = useStore()
  if (!open) return null
  return (
    <div className="riskdesk">
      <div className="title">
        🚫 风控拦截
        <span style={{ flex: 1 }} />
        <button style={{ cursor: 'pointer', border: '1px solid #d32f2f', background: '#fff', color: '#d32f2f', borderRadius: 4, padding: '2px 8px' }} onClick={() => setRiskDesk(false)}>
          人工处理完毕收起
        </button>
      </div>
      {BLOCK_RULES.map((r) => (
        <div key={r.rule} className="block-rule">
          <span className="rule-id">{r.rule}</span> {r.detail}
        </div>
      ))}
      <div style={{ fontSize: 11, color: '#5f6368', marginTop: 8 }}>
        拦截来自风险规则 R1–R9；阈值变更需人工确认后生效（§6）。
      </div>
    </div>
  )
}
