/** 市场脉冲：指数 + 宽度 + 量能 + 概念热度（全部真实数据，点击龙头可核验）。 */

import type { Market, SentimentCycle } from '../types'
import { Sparkline } from './Sparkline'
import { palette } from '../theme'
import { pct, toneOf, yi } from '../format'
import { getOversoldRebound, oversoldReboundLine, oversoldReboundTitle } from '../board/oversoldRebound'

/** 情绪周期阶段的中文名与配色（阶段判定在后端，前端只负责如实显示）。 */
const PHASE_LABEL: Record<string, string> = {
  ice: '冰点',
  warmup: '回暖',
  hot: '火热',
  overheat: '过热',
  cooling: '退潮',
  unknown: '未判定',
}
const PHASE_VAR: Record<string, string> = {
  ice: 'var(--down)',
  warmup: 'var(--up)',
  hot: 'var(--up)',
  overheat: 'var(--pending)',
  cooling: 'var(--down)',
  unknown: 'var(--dim)',
}

/** 情绪周期一行。
 *
 *  证据不足时**必须**显示「未判定 + 缺什么」，不能退化成「退潮」——
 *  后端 `sentiment_wiring` 刻意不落 cooling 兜底，前端不能把它偷偷补回去。
 */
function SentimentLine({ sentiment }: { sentiment?: SentimentCycle }) {
  if (!sentiment) return null
  if (!sentiment.available || !sentiment.phase) {
    return (
      <div className="bar-row" style={{ marginTop: 10 }}>
        <div className="t">
          <span>情绪周期</span>
          <span className="faint">
            证据不足，未判定
            {sentiment.missing?.length ? `（缺 ${sentiment.missing.join(' / ')}）` : ''}
          </span>
        </div>
      </div>
    )
  }
  const m = sentiment.metrics
  return (
    <div className="bar-row" style={{ marginTop: 10 }}>
      <div className="t">
        <span>情绪周期</span>
        <span>
          <b style={{ color: PHASE_VAR[sentiment.phase] ?? 'var(--dim)' }}>
            {PHASE_LABEL[sentiment.phase] ?? sentiment.phase}
          </b>
          {typeof sentiment.stage_level === 'number' && (
            <span className="faint" title="阶段标签的序码，仅用于区分阶段；不是 0-100 强度分或概率">
              {' '}· 层级 {sentiment.stage_level}
            </span>
          )}
          {m && (
            <span className="faint">
              {' '}· 晋级 {typeof m.promotion_rate === 'number' ? `${m.promotion_rate.toFixed(1)}%` : '—'}
              {' '}· 亏钱 {typeof m.loss_effect === 'number' ? `${m.loss_effect.toFixed(2)}%` : '—'}
              {' '}· 炸板 {typeof m.fail_rate === 'number' ? `${m.fail_rate.toFixed(1)}%` : '—'}
            </span>
          )}
          {sentiment.degraded?.length ? (
            <span className="faint" title="数据源未提供，相关判据不参与">
              {' '}· 缺 {sentiment.degraded.join('/')}
            </span>
          ) : null}
        </span>
      </div>
    </div>
  )
}

export function MarketPulse({
  market,
  onOpenStock,
}: {
  market: Market
  onOpenStock: (code: string, name: string) => void
}) {
  const b = market.breadth
  const liq = market.liquidity
  const mr = market.market_read
  const msFacts = (mr?.dimensions?.mainline_style?.facts ?? {}) as {
    mainline?: { label?: string }
    style?: { label?: string }
  }
  // 超跌反弹只是参考标准：后端 reference_only，不参与四维/评分/剧本。
  const reboundRef = getOversoldRebound(mr)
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
                    <span className="faint" style={{ marginLeft: 6, fontSize: 12 }}>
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

            {/* 炸板率 / 连板高度：结构判定（撤退、混沌、情绪高潮）的核心输入。
                fail_rate 为 0-1 小数；为 null 表示**无触板样本**，
                绝不能显示成 0% ——「0% 炸板」是极强证据，「没样本」不是。 */}
            <div className="bar-row">
              <div className="t">
                <span>炸板 / 连板</span>
                <span>
                  {typeof b.fail_rate === 'number' ? (
                    <>
                      <b className={b.fail_rate > 0.25 ? 'down' : 'muted'}>
                        {(b.fail_rate * 100).toFixed(1)}%
                      </b>
                      <span className="faint">
                        {' '}炸板 {b.fail_limit ?? '—'} 家 / 触板 {b.touched_limit ?? '—'} 家
                      </span>
                    </>
                  ) : (
                    <span className="faint">炸板率无样本（今日无股票触及涨停价）</span>
                  )}
                  <span className="faint"> · 最高 </span>
                  <b className="num">{market.streak_max ?? '—'}</b>
                  <span className="faint"> 连板</span>
                </span>
              </div>
              <div className="bar-track">
                <i className="d" style={{ width: `${Math.min(100, (b.fail_rate ?? 0) * 100)}%` }} />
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

          <SentimentLine sentiment={market.sentiment} />

          {/* W4：四维并列读数；没有综合总分，也不是动作。动作只在剧本/行动台。 */}
          {mr?.dimensions && (
            <div className="bar-row" style={{ marginTop: 10 }} title={mr.note}>
              <div className="t">
                <span>四维读数</span>
                <span>
                  宽度 <b>{mr.dimensions.breadth.label}</b>
                  {' '}· 情绪 <b>{mr.dimensions.sentiment.label}</b>
                  {' '}· 量能 <b>{mr.dimensions.liquidity.label}</b>
                  {' '}· 主线 <b>{msFacts.mainline?.label ?? '—'}</b>
                  {' '}/ 风格 <b>{msFacts.style?.label ?? '—'}</b>
                  <span className="faint"> · 无综合分；动作看剧本</span>
                </span>
              </div>
            </div>
          )}
          {reboundRef && (
            <div className="bar-row" style={{ marginTop: 6 }} title={oversoldReboundTitle(reboundRef)}>
              <div className="t">
                <span>超跌反弹参考</span>
                <span>
                  <b>{oversoldReboundLine(reboundRef)}</b>
                  <span className="faint"> · 仅参考，不进评分/仓位</span>
                </span>
              </div>
            </div>
          )}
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
