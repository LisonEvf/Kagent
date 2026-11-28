/** PlanReviewStage §8.1 S2：预案三档并排 · 观察池行内 + footer（plan §E7）。
 * 铁律：S2 有观察池 input 但无聊天框。 */
import { AcceptanceBadge } from './AcceptanceBadge'
import type { ConclusionCard as CardType } from '../types'
import { WATCH_POOL } from '../store/demoData'

export function PlanReviewStage({ cards }: { cards: CardType[] }) {
  const plans = cards.filter((c) => c.cardType === 'plan')
  if (plans.length === 0) return <div className="stage-empty">无预案</div>
  return (
    <div className="stage stage-plan">
      <div className="plan-grid">
        {plans.map((card) => (
          <PlanRow key={card.id} card={card} />
        ))}
      </div>

      <div className="plan-watchpool">
        <div className="plan-watchpool-head">
          <b>观察池（行内）</b>
          <span style={{ fontSize: 11, color: '#9aa0a6' }}>L1 主线 · L2 先锋/中军 · L3 持仓</span>
        </div>
        {WATCH_POOL.map((chip, i) => (
          <div key={i} className={`wp-row layer-${chip.layer}`}>
            <span className="wp-layer">{chip.layer}</span>
            <span className="wp-name">{chip.name}</span>
            <span className="wp-role">{chip.role}</span>
            <span className={`wp-chg ${chip.changePct && chip.changePct < 0 ? 'neg' : 'pos'}`}>
              {chip.changePct != null ? (chip.changePct > 0 ? '+' : '') + chip.changePct + '%' : ''}
            </span>
            {chip.badge && <AcceptanceBadge state={chip.badge} />}
          </div>
        ))}
      </div>

      <div className="plan-footer">
        <span>三档预案已写入观察池 · 验证点：板块涨停家数 / 炸板率 / 龙头封板时序</span>
        <span style={{ flex: 1 }} />
        <button className="primary" data-plan-footer-adopt>人工采纳 · 发布预案</button>
      </div>
    </div>
  )
}

function PlanRow({ card }: { card: CardType }) {
  return (
    <div className={`plan-card ${card.badge === 'pending' ? 'pending' : ''}`}>
      <div className="plan-card-head">
        <span className="plan-card-title">{card.title}</span>
        <AcceptanceBadge state={card.badge} />
      </div>
      <div className="plan-card-conclusion">{card.conclusion}</div>
      <div className="plan-card-conf">置信度 {(card.confidence * 100).toFixed(0)}%</div>
      <div className="plan-card-cols">
        <div className="plan-col">
          <div className="plan-col-h">条件</div>
          <div className="plan-col-v">{splitFirst(card.conclusion)}</div>
        </div>
        <div className="plan-col">
          <div className="plan-col-h">动作</div>
          <div className="plan-col-v">{splitSecond(card.conclusion)}</div>
        </div>
      </div>
      {card.falsifyConditions && card.falsifyConditions.length > 0 && (
        <div className="plan-falsify">
          <b>证伪：</b>
          {card.falsifyConditions.map((f, i) => <span key={i} style={{ display: 'block' }}>· {f}</span>)}
        </div>
      )}
    </div>
  )
}

// 简易切分「如果 X → Y」为条件/动作两列
function splitFirst(s: string): string {
  const idx = s.indexOf('→')
  const head = s.startsWith('如果') ? s.slice(2) : s
  return idx > 0 ? head.slice(0, idx).trim() : head
}
function splitSecond(s: string): string {
  const idx = s.indexOf('→')
  return idx > 0 ? s.slice(idx + 1).trim() : ''
}
