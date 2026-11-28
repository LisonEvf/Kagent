/** OpenVerifyStage §8.1 S5：开盘验证 · 原/新卡并排 · 证据三联 · 证伪横幅（plan §E7）。
 * 旧抱团卡证伪 → 新结构「撤退」；叠加 R8 风控拦截。 */
import { AcceptanceBadge } from './AcceptanceBadge'
import type { ConclusionCard as CardType } from '../types'
import { EVIDENCE } from '../store/demoData'

export function OpenVerifyStage({ cards }: { cards: CardType[] }) {
  const oldCard = cards.find((c) => c.cardType === 'verification' && c.agent === 'open30')
  const riskCard = cards.find((c) => c.cardType === 'risk')
  const falsified = !!oldCard && oldCard.badge === 'falsified'
  const bundle = oldCard?.eventId ? EVIDENCE[oldCard.eventId] : undefined
  return (
    <div className="stage stage-openverify">
      {falsified && (
        <div className="falsify-banner">
          <span className="falsify-x">❌</span>
          <span>开盘 30 分钟证伪：抱团假设不成立，降级「撤退」；触发 R8 禁新开仓。</span>
        </div>
      )}

      <div className="ov-split">
        <div className="ov-panel old">
          <div className="ov-panel-h">
            <b>旧卡 · 抱团延续</b>
            <AcceptanceBadge state={oldCard?.badge ?? 'pending'} />
          </div>
          <div className="ov-conclusion">{oldCard?.conclusion}</div>
          {bundle && <EvidenceTriple bundle={bundle} />}
        </div>

        <div className="ov-panel new">
          <div className="ov-panel-h">
            <b>新卡 · 撤退</b>
            <AcceptanceBadge state={oldCard?.badge === 'falsified' ? 'recompute' : (oldCard?.badge ?? 'pending')} />
          </div>
          <div className="ov-conclusion">结构撤退，暂停开仓，等待盘后复核。</div>
          {riskCard && (
            <div className={`ov-risk ${riskCard.badge === 'falsified' ? 'risk-block' : ''}`}>
              <b>风控裁决：</b>{riskCard.conclusion}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function EvidenceTriple({ bundle }: { bundle: NonNullable<typeof EVIDENCE[string]> }) {
  return (
    <div className="ov-triple">
      <div className="ov-triple-item">
        <div className="ov-triple-h">输入 {bundle.inputs.length}</div>
        <div className="ov-triple-v">{bundle.inputs.map((i) => i.field).join('、')}</div>
      </div>
      <div className="ov-triple-item">
        <div className="ov-triple-h">规则命中</div>
        <div className="ov-triple-v">
          {bundle.rules.map((r) => (
            <span key={r.ruleId} className={`res-${r.result}`}>{r.ruleId}: {r.result}</span>
          ))}
        </div>
      </div>
      <div className="ov-triple-item">
        <div className="ov-triple-h">验证记录</div>
        <div className="ov-triple-v">
          {bundle.verification.map((v) => (
            <span key={v.nodeId} className="ov-verify-row">{v.time} · {v.badgeBefore}→{v.badgeAfter}</span>
          ))}
        </div>
      </div>
    </div>
  )
}
