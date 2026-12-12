/** 市场脉冲：指数 + 宽度 + 量能 + 概念热度（全部真实数据，点击龙头可核验）。 */

import type { Market } from '../types'
import { Sparkline } from './Sparkline'
import { palette } from '../theme'
import { pct, toneOf, yi } from '../format'

export function MarketPulse({
  market,
  onOpenStock,
}: {
  market: Market
  onOpenStock: (code: string, name: string) => void
}) {
  const b = market.breadth
  const liq = market.liquidity
  const total = Math.max(b.up + b.down + b.flat, 1)
  const upPct = (b.up / total) * 100
  const flatPct = (b.flat / total) * 100
  const downPct = (b.down / total) * 100
  const maxChg = Math.max(...market.concepts.slice(0, 8).map((c) => Math.abs(c.chg)), 1)

  return (
    <div className="pulse">
      <div className="panel">
        <div className="panel-head">
          <h4>指数 · 宽度 · 量能</h4>
          <span className="hint">{market.date} 收盘 · opentdx</span>
        </div>
        <div className="panel-body">
          <div className="idx-grid">
            {market.indexes.map((ix) => (
              <div className="idx" key={ix.code}>
                <div className="nm">
                  <span>{ix.name}</span>
                  <span className="mono">{ix.code}</span>
                </div>
                <div className="pxrow">
                  <div className="px num">{ix.close.toFixed(2)}</div>
                  <Sparkline data={ix.spark ?? []} width={52} height={20}
                    color={(ix.chg ?? 0) >= 0 ? palette.up : palette.down} fill={false} strokeWidth={1} />
                </div>
                <div className={`ch num ${toneOf(ix.chg ?? 0)}`}>
                  {ix.chg == null ? '待开盘' : pct(ix.chg)}
                  {typeof ix.dev_ma20 === 'number' && (
                    <span className="faint" style={{ marginLeft: 6, fontSize: 9.5 }}>
                      MA20 {pct(ix.dev_ma20)}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>

          <div className="bars" style={{ marginTop: 12 }}>
            <div className="bar-row">
              <div className="t">
                <span>涨跌家数</span>
                <span>
                  <b className="up">{b.up}</b> 涨 / <b className="down">{b.down}</b> 跌
                  <span className="faint"> · 中位 {pct(b.median)}</span>
                </span>
              </div>
              <div className="bar-track">
                <i className="u" style={{ width: `${upPct}%` }} />
                <i className="f" style={{ width: `${flatPct}%` }} />
                <i className="d" style={{ width: `${downPct}%` }} />
              </div>
            </div>

            <div className="bar-row">
              <div className="t">
                <span>涨停 / 跌停</span>
                <span>
                  <b className="up">{b.limit_up}</b> 涨停 / <b className="down">{b.limit_down}</b> 跌停
                  <span className="faint"> · 占比 {(b.limit_up_ratio * 100).toFixed(1)}%</span>
                </span>
              </div>
              <div className="bar-track">
                <i className="u" style={{ width: `${Math.min(100, b.limit_up_ratio * 100 * 3)}%` }} />
              </div>
            </div>

            <div className="bar-row">
              <div className="t">
                <span>两市成交</span>
                <span>
                  <b>{yi(liq.amount_yi)}</b>
                  <span className="faint"> · 五日均 {liq.ratio.toFixed(2)}x · </span>
                  <b style={{ color: liq.state === 'EXPANDING' ? 'var(--up)' : liq.state === 'CONTRACTING' ? 'var(--down)' : 'var(--dim)' }}>
                    {liq.state === 'EXPANDING' ? '扩张' : liq.state === 'CONTRACTING' ? '收缩' : '中性'}
                  </b>
                </span>
              </div>
              <div className="bar-track">
                <i className="u" style={{ width: `${Math.min(100, (liq.ratio / 2) * 100)}%` }} />
                <i className="f" style={{ width: `${Math.max(0, 100 - (liq.ratio / 2) * 100)}%`, opacity: 0.25 }} />
              </div>
            </div>

            <div className="bar-row">
              <div className="t">
                <span>大小盘价差</span>
                <span>
                  中证1000 <b className="up">{pct(market.size_bias.small)}</b> − 上证50{' '}
                  <b className="up">{pct(market.size_bias.large)}</b>
                  <span className="faint"> = </span>
                  <b className="up">{market.size_bias.spread.toFixed(2)}pct</b>
                </span>
              </div>
              <div className="bar-track">
                <i className="u" style={{ width: `${Math.min(100, Math.abs(market.size_bias.spread) * 12)}%` }} />
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">
          <h4>概念热度</h4>
          <span className="hint">按涨幅 · 领涨股可点</span>
        </div>
        <div className="panel-body">
          <div className="heat">
            {market.concepts.slice(0, 8).map((c) => (
              <div className="heat-row" key={c.code || c.name}
                onClick={() => c.lead_code && onOpenStock(c.lead_code, c.lead_name || c.name)}
                title={`${c.name} ${pct(c.chg)} · 领涨 ${c.lead_name} ${pct(c.lead_chg)}`}>
                <div>
                  <div className="nm">{c.name}</div>
                  <div className="lead">{c.lead_name}</div>
                </div>
                <div className="track">
                  <i style={{ width: `${Math.min(100, (Math.abs(c.chg) / maxChg) * 100)}%` }} />
                </div>
                <div className="v">{pct(c.chg)}</div>
              </div>
            ))}
          </div>
          <div className="chip-legend" style={{ marginTop: 8 }}>
            <span><i style={{ background: 'var(--up)' }} />涨幅</span>
            <span>共 {market.concepts.length} 个概念进入前 14</span>
          </div>
        </div>
      </div>
    </div>
  )
}
