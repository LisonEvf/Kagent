/** 左栏观察池：L1 大盘情绪 / L2 主线核心 / L3 持仓与候选。点击标的唤起核验面板。 */

import type { Bootstrap, StyleShift, WatchItem } from '../types'
import { pct, toneOf } from '../format'
import { WatchListCard } from './WatchListCard'

/** 风格切换横幅：显示"谁让位给了谁"以及**明确的下一确认时间**。 */
function ShiftBanner({ shift }: { shift: StyleShift }) {
  return (
    <div className={`shift-banner ${shift.severity === 'high' ? 'high' : ''}`}
      title={shift.reasons.join('；')}>
      <div className="sb-row">
        <span className="sb-dot" />
        <b>风格切换</b>
        <span className="sb-flow">
          {shift.from.length > 0 && <s>{shift.from.slice(0, 2).join('、')}</s>}
          {shift.from.length > 0 && shift.to.length > 0 && ' → '}
          {shift.to.slice(0, 2).join('、')}
        </span>
      </div>
      {shift.next_check && <div className="sb-next">确认：{shift.next_check}</div>}
      {shift.suggestion && <div className="sb-tip">{shift.suggestion}</div>}
    </div>
  )
}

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
  // 与看板左栏一致：涨跌停 / 两市成交只由顶栏显示，观察池只保留指数。
  const l1 = watchlist.L1.filter((it) => it.kind === 'index')
  const alertCodes = new Set(alerts.filter((a) => a.code).map((a) => a.code))
  // 题材线：优先用它渲染 L2（每条线各有龙头）；不可用时退回旧的单列 leaders
  const tl = data.market.theme_lines
  const themeLines = (tl?.available ? tl.lines : []) || []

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
          {l1.map((it) => {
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
            <b>L2 题材线</b><span className="ln" />
            <span style={{ fontSize: 12, color: 'var(--faint)' }}>每条线各有线内龙头</span>
          </div>

          {/* 风格切换提示：一旦判定切换，顶部立刻挂一条带确认时间的横幅 */}
          {tl?.shift?.shifted && <ShiftBanner shift={tl.shift} />}

          {themeLines.length > 0 ? (
            themeLines.map((ln) => (
              <div className="tl-group" key={ln.line_id}>
                <div className="tl-head" title={`凝聚 ${ln.cohesion.toFixed(2)} · ${ln.stability_note}`}>
                  <span className="tl-name">{ln.name}</span>
                  <span className={`tl-chg num ${toneOf(ln.chg)}`}>{pct(ln.chg)}</span>
                  {ln.limit_up_n > 0 && <span className="tl-tag">涨停{ln.limit_up_n}</span>}
                  {ln.max_boards >= 2 && <span className="tl-tag hot">{ln.max_boards}连板</span>}
                  {ln.low_confidence && <span className="tl-tag warn">低凝聚</span>}
                  {(ln.stability ?? 0) < 0.5 && <span className="tl-tag warn">题材待确认</span>}
                </div>
                {ln.roles.map((r) => (
                  <div key={`${ln.line_id}-${r.code}`} className="wp-item"
                    onClick={() => onOpenStock(r.code, r.name)} title={r.reason}>
                    <div className="nm">
                      {alertCodes.has(r.code) && <span className="alert-dot" />}
                      {r.name}
                      <span className={`role role-${r.role}`}>{r.role_label ?? r.role}</span>
                      {r.boards >= 2 && <span className="tl-boards">{r.boards}板</span>}
                    </div>
                    <div className={`val num ${toneOf(r.chg)}`}>{pct(r.chg)}</div>
                    <div className="sub">
                      <span className="cd">{r.code}</span>
                      <span className="num" style={{ marginLeft: 'auto' }}>
                        额 {r.amount_yi?.toFixed(1)} 亿
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ))
          ) : (
            /* 题材线不可用时退回旧的单列视角（绝不因为新功能失败而没有主线可看） */
            watchlist.L2.map((it) => (
              <div key={it.code} className="wp-item" onClick={() => onOpenStock(it.code, it.name)}>
                <div className="nm">
                  {alertCodes.has(it.code) && <span className="alert-dot" />}
                  {it.name}
                      <span className="role">{it.role_label ?? it.role}</span>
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
            ))
          )}
        </section>

        <section className="wp-section">
          <div className="wp-section-head">
            <b>L3 持仓与候选</b><span className="ln" />
          </div>
          {watchlist.L3.length === 0 ? (
            <div className="wp-empty">
              空仓 · 无持仓风险暴露<br />
              空仓不做 T（做 T 只动已有持仓）· 风控 R4/R7 不适用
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
