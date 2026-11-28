/** AuctionStage §8.1 S3：竞价三宫格 · 对照条 · provenance（plan §E7）。
 * 对照假设卡验证点：开盘 / 量能 / 板块高开。 */
import { AcceptanceBadge } from './AcceptanceBadge'
import type { ConclusionCard as CardType } from '../types'
import { EVIDENCE } from '../store/demoData'

export function AuctionStage({ cards }: { cards: CardType[] }) {
  const bundle = EVIDENCE['EVT-AUC-002']
  const verdict = cards.find((c) => c.cardType === 'verification')
  return (
    <div className="stage stage-auction">
      <div className="auction-head">
        <span className="card-title">竞价验证 · 龙头高开 2.1% 但量不足</span>
        <AcceptanceBadge state={verdict?.badge ?? 'pending'} />
      </div>

      <div className="auction-grid">
        <AuctionCell label="开盘" metric="leader_open_pct" before="+2.1%" after="≥2% 达标" pass />
        <AuctionCell label="量能" metric="auction_volume_ratio" before="0.9x" after="≥1.2x 不足" pass={false} />
        <AuctionCell label="板块高开" metric="sector_high_open_ratio" before="55%" after="≥50% 达标" pass />
      </div>

      <div className="auction-bar">
        <span className="auction-bar-l">达标 2/3</span>
        <div className="auction-bar-track"><div className="auction-bar-fill ok" style={{ width: '67%' }} /></div>
        <span className="auction-bar-r">判定：pending · 量能缺口</span>
      </div>

      {bundle && bundle.inputs.length > 0 && (
        <div className="auction-provenance">
          <b>provenance</b>
          {bundle.inputs.map((inp, i) => (
            <div key={i} className="prov-row">
              <span>{inp.field}</span>
              <span>{inp.value}</span>
              <span style={{ fontSize: 11, color: '#5f6368' }}>{inp.source}</span>
              <span className={inp.quality === 'ok' ? 'q-ok' : 'q-warn'}>{inp.quality}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function AuctionCell({ label, metric, before, after, pass }: {
  label: string; metric: string; before: string; after: string; pass: boolean
}) {
  return (
    <div className={`auction-cell ${pass ? 'ok' : 'fail'}`}>
      <div className="auction-cell-h">{label}</div>
      <div className="auction-cell-metric" title={metric}>{before}</div>
      <div className="auction-cell-thresh">目标 {after}</div>
    </div>
  )
}
