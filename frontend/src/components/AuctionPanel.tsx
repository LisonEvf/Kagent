/**
 * 竞价面板：全市场高开家数 + 热概念板块高开 + 市场情绪龙头/成交额活跃股竞价明细 + 持仓做 T 偏离。
 * 数据来自 opentdx stock_auction / board_members / 分时；结论由 auction_verdict 规则给出。
 */

import type { AuctionPayload } from '../types'
import { Sparkline } from './Sparkline'
import { palette } from '../theme'
import { pct } from '../format'

const LEVEL_LABEL: Record<string, string> = {
  ok: '达标 · 可开首笔',
  half: '部分达标 · 半仓试错',
  wait: '高开不足 · 只做核心',
  no: '低开为主 · 不开新仓',
}

export function AuctionPanel({ data }: { data: AuctionPayload }) {
  const v = data.verdict
  return (
    <div className="auction-panel">
      <div className="ap-head">
        <b>竞价面板</b>
        <span className="faint">{data.as_of}</span>
        <span className={`ap-verdict ${v.level}`}>{LEVEL_LABEL[v.level] ?? v.level}</span>
      </div>
      <div className="ap-verdict-text">{v.text}</div>

      <div className="ap-checks">
        {v.checks.map((c) => (
          <div className={`ap-check ${c.ok ? 'ok' : 'no'}`} key={c.k}>
            <span className="mk">{c.ok ? '✓' : '✗'}</span>
            <span className="k">{c.k}</span>
            <b className="v">{c.value}</b>
          </div>
        ))}
      </div>

      <div className="ap-market">
        全市场高开 <b>{data.market.open_up}</b> / {data.market.open_n}
        <span className="faint">（{(data.market.open_ratio * 100).toFixed(1)}%）</span>
        <span className="ap-sep" />
        昨日涨停溢价{' '}
        {data.premium ? (
          <>
            <b className={data.premium.avg_open >= 0 ? 'up' : 'down'}>
              {data.premium.avg_open >= 0 ? '+' : ''}{data.premium.avg_open.toFixed(2)}%
            </b>
            <span className="faint">
              （{data.premium.base_date} 的 {data.premium.matched_n}/{data.premium.pool_n} 只）
            </span>
          </>
        ) : (
          <span className="faint">待下一交易日（需昨日涨停池）</span>
        )}
      </div>

      <div className="ap-boards">
        {data.boards.map((b) => (
          <div className="ap-board" key={b.code}>
            <div className="bh">
              <b>{b.name}</b>
              <span className={`lbl ${b.stats.ratio >= 0.5 ? 'ok' : ''}`}>{b.stats.label}</span>
            </div>
            <div className="bn num">
              高开 {b.stats.up_open} / {b.stats.n}
              <b>{(b.stats.ratio * 100).toFixed(1)}%</b>
            </div>
            <div className="bs faint">
              领涨高开：{b.stats.strong.map((s) => `${s.name} ${pct(s.open_pct)}`).join(' · ') || '—'}
            </div>
          </div>
        ))}
        {data.boards.length === 0 && <div className="wp-empty">板块高开数据不可用</div>}
      </div>

      <div className="ap-leaders">
        {data.leaders.map((l) => (
          <div className="ap-leader" key={l.code}>
            <div className="lh">
              <b>{l.name}</b>
              <span className="cd">{l.code}</span>
              {l.role_label && <span className="faint">{l.role_label}</span>}
              <span className={`mono ${l.auction.open_pct >= 0 ? 'up' : 'down'}`}>
                {pct(l.auction.open_pct)}
              </span>
              <span className={`trend ${l.auction.trend === '抬价' ? 'up' : l.auction.trend === '压价' ? 'down' : ''}`}>
                {l.auction.trend}
              </span>
              {l.chase_max !== undefined && (
                l.over_ceil ? (
                  <span className="ap-chase over" title={`高开已超过分板溢价被吃线 ${l.chase_max}%：停止追高/停止建仓`}>
                    超溢价线 {l.chase_max}%
                  </span>
                ) : (
                  <span className="ap-chase" title={`分板溢价被吃线：高开 >${l.chase_max}% 视为隔夜溢价被吃（D7-16 分板阈值）`}>
                    溢价线 {l.chase_max}%
                  </span>
                )
              )}
              <span className="faint mono" style={{ marginLeft: 'auto' }}>
                竞价量 {l.auction.matched_last}
                {l.vol_ratio !== null && <> · 量比 {l.vol_ratio.toFixed(2)}x</>}
              </span>
            </div>
            <div className="ls">
              {l.auction.ok ? (
                <Sparkline data={l.auction.series.map((s) => s.p)} width={220} height={26}
                  color={l.auction.open_pct >= 0 ? palette.up : palette.down} dots />
              ) : (
                <span className="faint">竞价快照不可用（opentdx 无该标的 9:15 明细）</span>
              )}
            </div>
          </div>
        ))}
      </div>

      {data.holdings_t.length > 0 && (
        <div className="ap-t">
          <span className="t-label">做 T 偏离</span>
          {data.holdings_t.map((h) => (
            <div className="trow" key={h.code}>
              <b>{h.name}</b>
              <span className="mono">{pct(h.t.deviation_pct)}</span>
              <span className="faint mono">量能 {h.t.vol_ratio.toFixed(2)}x{h.dev_th ? ` · 阈值 ±${h.dev_th}%` : ''}</span>
              <span className={`t-side ${h.t.side.startsWith('反') ? 'up' : h.t.side.startsWith('正') ? 'down' : ''}`}>
                {h.t.side}
              </span>
            </div>
          ))}
        </div>
      )}

      {data.gaps.length > 0 && <div className="ap-gaps">{data.gaps.join('；')}</div>}
    </div>
  )
}
