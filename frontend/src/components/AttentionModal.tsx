/**
 * 关注弹窗（plan §8.2 S6b + 用户要求）：
 * 需要关注的标的出现时弹出——左侧给「为什么 + Agent 判断 + 二次确认」，右侧给 K 线 / 分时缩略图与筹码概览；
 * 用户可一键跳去完整 K 线 / 分时 / 筹码分布，再决定采纳 / 存疑 / 忽略（留痕，不产生交易指令）。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import type { Alert, DecisionAction, Judgement, StockDetail } from '../types'
import { MiniIntraday, MiniKline } from './MiniChart'
import { pct, toneOf } from '../format'

export function AttentionModal({
  alert,
  judgement,
  stock,
  decision,
  onClose,
  onOpenChart,
  onDecide,
}: {
  alert: Alert
  judgement: Judgement | null
  stock: StockDetail | null
  decision?: DecisionAction
  onClose: () => void
  onOpenChart: (code: string, name: string, tab: 'intraday' | 'daily' | 'chip') => void
  onDecide: (target: string, action: DecisionAction, code: string, reason: string) => void
}) {
  const [reason, setReason] = useState('')
  const backdropRef = useRef<HTMLDivElement>(null)
  // 统一走 useDismiss：Esc 关闭 + 点空白关闭（含"拖选文字不误关"）
  useDismiss(backdropRef, onClose)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const chip = stock?.chip
  const q = stock?.quote
  const chg = q?.chg ?? 0
  const profit = chip ? chip.profit_ratio * 100 : null

  const chipPeak = useMemo(() => {
    if (!chip) return null
    const sorted = chip.bins.slice().sort((a, b) => b.weight - a.weight)
    return sorted[0]?.price ?? null
  }, [chip])

  const level = alert.level === 'warn' ? '待关注' : alert.level === 'danger' ? '立即处理' : '观察'

  return (
    <>
      {/* 点击遮罩 / 按 Esc 关闭；ref 挂在遮罩层上，
          这样"在弹窗内按下、拖到外面松手（选文字）"不会误关 */}
      <div ref={backdropRef} className="backdrop" onClick={onClose} />
      <div className="modal-wrap" role="dialog" aria-modal="true" aria-label="关注标的">
        <div className="modal">
          <div className="m-head">
            <span className="bd">{level}</span>
            <div>
              <h3>{alert.title}</h3>
              <div className="sub">{alert.subtitle} · {alert.created_at} · {alert.kind}</div>
            </div>
            <div className="px">
              {q ? (
                <>
                  <div className={`v ${toneOf(chg)}`}>{q.close.toFixed(2)}</div>
                  <div className={`c ${toneOf(chg)}`}>{pct(chg)}</div>
                </>
              ) : (
                <div className="faint" style={{ fontSize: 11 }}>
                  {alert.code ? '加载行情…' : '大盘级信号'}
                </div>
              )}
            </div>
            <button className="dr-close" onClick={onClose} aria-label="关闭">×</button>
          </div>

          <div className="m-body">
            <div className="m-left">
              <div className="m-block">
                <h5>为什么弹出来</h5>
                <ul className="m-why">
                  {alert.why.map((w) => <li key={w}>{w}</li>)}
                </ul>
              </div>

              {alert.t1 && (
                <div className={`m-block t1-gate ${alert.t1.state}`}>
                  <h5>
                    T+1 校验 · {alert.t1.headline}
                    {alert.t1.sellable === false && <span className="t1-lock">今日不可卖</span>}
                    {alert.t1.sellable === true && <span className="t1-ok">今日可卖</span>}
                  </h5>
                  <ul className="m-why">
                    {alert.t1.advice.map((a) => <li key={a}>{a}</li>)}
                  </ul>
                  {alert.t1.note && <div className="faint" style={{ fontSize: 10 }}>{alert.t1.note}</div>}
                </div>
              )}

              {judgement && (
                <div className="agent-think">
                  <div className="row">
                    <span className="who">{judgement.agent} 的判断</span>
                    <span className="faint" style={{ fontSize: 10 }}>⏳ 挂起</span>
                    <span className="cf">置信度 {judgement.confidence.toFixed(2)}</span>
                  </div>
                  <div className="tx">{judgement.title}：{judgement.claim}</div>
                  <div className="tx" style={{ color: 'var(--faint)', marginTop: 4, fontSize: 11 }}>
                    证伪条件：{judgement.falsify[0]}
                  </div>
                </div>
              )}

              {q && (
                <div className="m-stats">
                  <div className="m-stat">
                    <div className="k">主力净流入</div>
                    <div className={`v ${toneOf(q.main_net_yi)}`}>{q.main_net_yi > 0 ? '+' : ''}{q.main_net_yi.toFixed(2)} 亿</div>
                  </div>
                  <div className="m-stat">
                    <div className="k">换手率</div>
                    <div className="v">{q.turnover.toFixed(2)}%</div>
                  </div>
                  <div className="m-stat">
                    <div className="k">获利盘</div>
                    <div className="v" style={{ color: profit && profit > 60 ? 'var(--up)' : 'var(--dim)' }}>
                      {profit !== null ? `${profit.toFixed(0)}%` : '—'}
                    </div>
                  </div>
                  <div className="m-stat">
                    <div className="k">筹码平均成本</div>
                    <div className="v">{chip ? chip.avg_cost.toFixed(2) : '—'}</div>
                  </div>
                  <div className="m-stat">
                    <div className="k">筹码峰</div>
                    <div className="v">{chipPeak ?? '—'}</div>
                  </div>
                  <div className="m-stat">
                    <div className="k">板块涨停数</div>
                    <div className="v">{stock?.sector.sector_limit_ups ?? '—'}</div>
                  </div>
                </div>
              )}

              <div className="m-block">
                <h5>二次确认（人工留痕，不产生交易指令）</h5>
                <textarea
                  className="decision-input"
                  placeholder="写下你基于上面的判断 + 图表得到的结论，例如：同意龙头加速，但等竞价确认溢价再跟。"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
            </div>

            <div className="m-right">
              {!alert.code && (
                <div className="wp-empty">
                  该信号是大盘宽度级（非单一标的）。<br />
                  可从左栏 L2 主线核心选择标的查看 K 线 / 分时 / 筹码分布。
                </div>
              )}
              {alert.code && !stock && (
                <div className="faint" style={{ fontSize: 11 }}>行情加载中…</div>
              )}
              {stock && (
                <>
                  <div className="mini">
                    <div className="mh">
                      <b>日 K</b><span>近 60 日 · QFQ</span>
                      <span className="leg">{stock.kline.length} 根 · 关键位虚线</span>
                    </div>
                    <MiniKline bars={stock.kline} levels={stock.key_levels} height={170} maxBars={70} />
                  </div>
                  <div className="mini">
                    <div className="mh">
                      <b>分时</b><span>1 分钟</span>
                      <span className="leg">黄线=均价</span>
                    </div>
                    <MiniIntraday points={stock.intraday} preClose={stock.quote.pre_close} height={126} />
                  </div>
                  <div className="chip-legend">
                    <span><i style={{ background: 'var(--up)' }} />获利盘 {profit !== null ? `${profit.toFixed(0)}%` : '—'}</span>
                    <span>平均成本 {chip?.avg_cost.toFixed(2)}</span>
                    <span>90% 区间 {chip?.range90[0].toFixed(2)}–{chip?.range90[1].toFixed(2)}</span>
                  </div>
                </>
              )}
            </div>
          </div>

          <div className="m-actions">
            {alert.code && (
              <>
                <button className="sb-btn primary" onClick={() => onOpenChart(alert.code, alert.name, 'daily')}>
                  打开 K 线
                </button>
                <button className="sb-btn" onClick={() => onOpenChart(alert.code, alert.name, 'intraday')}>
                  打开分时
                </button>
                <button className="sb-btn" onClick={() => onOpenChart(alert.code, alert.name, 'chip')}>
                  筹码分布
                </button>
              </>
            )}
            <button className={`sb-btn ${decision === 'accept' ? 'busy' : ''}`}
              style={{ color: 'var(--confirmed)', borderColor: 'rgba(34,201,160,.35)' }}
              onClick={() => onDecide(alert.id, 'accept', alert.code, reason)}>
              {decision === 'accept' ? '已采纳' : '采纳'}
            </button>
            <button className="sb-btn" onClick={() => onDecide(alert.id, 'doubt', alert.code, reason)}>
              存疑
            </button>
            <button className="sb-btn" onClick={() => onDecide(alert.id, 'ignore', alert.code, reason)}>
              忽略
            </button>
            <span className="note">
              {alert.need_confirm ? '需人工确认 · 确认后仍不产生交易指令' : '仅提示 · 无需确认'}
            </span>
          </div>
        </div>
      </div>
    </>
  )
}
