/** 左栏观察池：L1 大盘情绪 / L2 主线核心 / L3 持仓与候选。点击标的唤起核验面板。 */

import type { Bootstrap, WatchItem } from '../types'
import { pct, toneOf } from '../format'
import { WatchListCard } from './WatchListCard'

export function WatchPool({
  data,
  onOpenStock,
  watchItems = [],
  watchLimit = 20,
  onRemoveWatch,
}: {
  data: Bootstrap
  onOpenStock: (code: string, name: string) => void
  watchItems?: WatchItem[]
  watchLimit?: number
  onRemoveWatch?: (code: string) => void
}) {
  const { watchlist, alerts } = data
  const alertCodes = new Set(alerts.filter((a) => a.code).map((a) => a.code))

  return (
    <aside className="watchpool">
      <div className="wp-head">
        <h3>观察池</h3>
        <span className="count">
          L2 {watchlist.L2.length} · L3 {watchlist.L3.length}
        </span>
      </div>

      <div className="wp-scroll">
        <WatchListCard
          items={watchItems}
          limit={watchLimit}
          onOpenStock={onOpenStock}
          onRemove={(code) => onRemoveWatch?.(code)}
        />
        <section className="wp-section">
          <div className="wp-section-head">
            <b>L1 大盘情绪</b><span className="ln" />
          </div>
          {watchlist.L1.map((it) => {
            if (it.kind === 'index') {
              return (
                <div key={it.code} className="wp-item" style={{ cursor: 'default' }}>
                  <div className="nm">{it.name}</div>
                  <div className={`val num ${toneOf(it.chg)}`}>{pct(it.chg)}</div>
                  <div className="sub"><span className="cd">{it.code}</span><span>{it.value}</span></div>
                </div>
              )
            }
            return (
              <div key={it.code} className="wp-item">
                <div className="nm">{it.name}</div>
                <div className="val num">{it.value}</div>
              </div>
            )
          })}
        </section>

        <section className="wp-section">
          <div className="wp-section-head">
            <b>L2 主线核心</b><span className="ln" />
            <span style={{ fontSize: 10, color: 'var(--faint)' }}>点开看 K 线/分时</span>
          </div>
          {watchlist.L2.map((it) => (
            <div key={it.code} className="wp-item" onClick={() => onOpenStock(it.code, it.name)}>
              <div className="nm">
                {alertCodes.has(it.code) && <span className="alert-dot" />}
                {it.name}
                <span className="role">{it.role}</span>
              </div>
              <div className={`val num ${toneOf(it.chg)}`}>{pct(it.chg)}</div>
              <div className="sub">
                <span className="cd">{it.code}</span>
                <span>{it.sector}</span>
                <span className="num" style={{ marginLeft: 'auto' }}>
                  主力 {it.main_net_yi && it.main_net_yi > 0 ? '+' : ''}{it.main_net_yi?.toFixed(2)} 亿
                </span>
              </div>
            </div>
          ))}
        </section>

        <section className="wp-section">
          <div className="wp-section-head">
            <b>L3 持仓与候选</b><span className="ln" />
          </div>
          {watchlist.L3.length === 0 ? (
            <div className="wp-empty">
              空仓 · 无持仓风险暴露<br />
              做 T 窗口不激活，风控 R4/R7 不适用
            </div>
          ) : (
            watchlist.L3.map((it) => (
              <div key={it.code} className="wp-item" onClick={() => onOpenStock(it.code, it.name)}>
                <div className="nm">
                  {it.name}
                  <span className="role">持仓</span>
                </div>
                <div className={`val num ${toneOf(it.chg)}`}>{pct(it.chg)}</div>
                <div className="sub">
                  <span className="cd">{it.code}</span>
                  <span>{it.value}</span>
                  {typeof it.shares === 'number' && <span>{it.shares} 股</span>}
                  <span style={{ marginLeft: 'auto' }}>{it.sector}</span>
                </div>
              </div>
            ))
          )}
        </section>
      </div>

      <div className="wp-foot">
        {watchlist.note} · 标的芯片可点，图表标注可回溯 event_id
      </div>
    </aside>
  )
}
