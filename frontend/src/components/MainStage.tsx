/** 主舞台 ④ MainStage §8.1 随状态切换：渲染当前态主卡片。
 * 空态（IDLE/PREMARKET/BLOCK/RISK_HALT）显示占位提示。 */
import { useStore } from '../store/useStore'
import { ConclusionCard } from './ConclusionCard'
import { PHASE_CARDS, EVIDENCE } from '../store/demoData'

export function MainStage() {
  const { phase, openEvidence, openVerify } = useStore()
  const cards = PHASE_CARDS[phase] || []

  const handleEvidence = (c: (typeof PHASE_CARDS)[string][number]) => {
    const map: Record<string, string> = {
      'card-review-001': 'EVT-REVIEW-001',
      'card-plan-above': 'EVT-PLAN-000',
      'card-plan-inline': 'EVT-PLAN-000',
      'card-plan-below': 'EVT-PLAN-000',
      'card-open-003': 'EVT-OPEN-003',
      'card-risk-005': 'EVT-RISK-005',
      'card-intra-004': 'EVT-INTRA-004',
      'card-t-001': 'EVT-INTRA-004',
      'card-journal-001': 'EVT-REVIEW-001',
    }
    const evId = map[c.id]
    if (evId) openEvidence(EVIDENCE[evId] ?? null)
  }

  const handleVerify = (c: (typeof PHASE_CARDS)[string][number]) => {
    const code = c.agent === 'RiskAgent' ? 'SZ000001' : 'SH600519'
    const name = c.agent === 'RiskAgent' ? '平安银行' : '贵州茅台'
    openVerify(code, name)
  }

  return (
    <section className="mainstage" aria-label="主舞台">
      {cards.length === 0 ? (
        <div className="stage-empty">
          {phase === 'IDLE' ? '夜间空闲 · 次日 8:30 盘前 · 预案已就绪' :
            phase === 'PREMARKET' ? '盘前 · 外盘/公告/政策归类中' :
              phase === 'BLOCK' || phase === 'RISK_HALT' ? '风控拦截中 · 等待人工决策' :
                '等待事件…'}
        </div>
      ) : (
        <div className="cards">
          {cards.map((c) => (
            <ConclusionCard key={c.id} card={c} onEvidence={handleEvidence} onVerify={handleVerify} onAccept={() => undefined} />
          ))}
        </div>
      )}
    </section>
  )
}

