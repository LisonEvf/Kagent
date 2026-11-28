/** 结论卡 §8.6：判定+置信度+徽章+证据摘要+来源+四按钮（证据/日志/核验/采纳）。
 * 铁律：不靠结论取信 —— 缺证据显示「证据不完整」。 */
import { AcceptanceBadge } from './AcceptanceBadge'
import type { ConclusionCard as CardType, EvidenceTab } from '../types'

export function ConclusionCard({
  card,
  onEvidence,
  onVerify,
  onAccept,
}: {
  card: CardType
  onEvidence: (e: CardType, tab?: EvidenceTab) => void
  onVerify: (e: CardType) => void
  onAccept: (e: CardType) => void
}) {
  const isStrike = card.badge === 'falsified' || card.badge === 'recompute'
  // E3：点徽章开证据抽屉；⚠️ 直接开「验证记录」TAB，其余开默认 TAB。
  const onBadgeClick = () => {
    if (!card.eventId) return
    onEvidence(card, card.badge === 'warning' ? 'verification' : 'input')
  }
  return (
    <div className={`card ${card.cardType === 'risk' ? 'risk' : card.cardType === 'verification' ? 'verification' : ''} ${isStrike ? 'strike' : ''}`}>
      <div className="card-head">
        <span className="card-title">{card.title}</span>
        <span style={{ flex: 1 }} />
        <AcceptanceBadge
          state={card.badge}
          eventId={card.eventId}
          verifiedAt={card.verifiedAt}
          onClick={onBadgeClick}
        />
      </div>

      <div className="card-conclusion">{card.conclusion}</div>
      <div className="card-conf">置信度 {(card.confidence * 100).toFixed(0)}% · 来源：{card.source}</div>

      {card.missingEvidence ? (
        <div className="card-evidence missing">⚠ 证据不完整</div>
      ) : (
        <div className="card-evidence">{card.evidenceSummary}</div>
      )}

      {card.falsifyConditions && card.falsifyConditions.length > 0 && (
        <div className="card-falsify">
          <b>证伪条件：</b>
          {card.falsifyConditions.map((f, i) => (
            <span key={i} style={{ display: 'block' }}>· {f}</span>
          ))}
        </div>
      )}

      {(card.showEvidence || card.showJournal || card.showVerify || card.showAccept) && (
        <div className="card-actions">
          {card.showEvidence && <button onClick={() => onEvidence(card)}>证据</button>}
          {card.showJournal && <button onClick={() => onAccept(card)}>日志</button>}
          {card.showVerify && <button onClick={() => onVerify(card)}>核验</button>}
          {card.showAccept && <button className="primary" onClick={() => onAccept(card)}>采纳</button>}
        </div>
      )}
    </div>
  )
}
