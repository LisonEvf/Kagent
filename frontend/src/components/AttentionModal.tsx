/**
 * 关注弹窗（plan §8.2 S6b + 用户要求）：
 * 需要关注的标的出现时弹出——左侧给「为什么 + Agent 判断 + 二次确认」，右侧给 K 线 / 分时缩略图与筹码概览；
 * 用户可一键跳去完整 K 线 / 分时 / 筹码分布，再决定采纳 / 存疑 / 忽略（留痕，不产生交易指令）。
 */

import { useMemo, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import type { Alert, DecisionAction, Judgement, StockDetail } from '../types'
import { pct, toneOf } from '../format'

/**
 * `alert.actions` 来自后端：多数是 open_chart / accept / doubt / ignore 这样的原始 key；
 * 少数告警（候选雷达）已经是写好的中文句子。这里统一翻成给人看的说法，
 * 界面（含「另有 N 条」）不再出现原始 key。只做展示映射，不影响 onDecide 的参数。
 */
const ACTION_LABEL: Record<string, string> = {
  open_chart: '打开分时/K线查看',
  accept: '采纳',
  doubt: '存疑',
  ignore: '忽略',
}

function actionLabel(raw: unknown): string {
  if (typeof raw !== 'string') return ''
  const s = raw.trim()
  if (!s) return ''
  if (ACTION_LABEL[s]) return ACTION_LABEL[s]
  // 已是中文的项原样透传；未知英文 key 也不裸奔到界面上。
  if (/[\u3400-\u9fff]/.test(s)) return s
  return '其他操作'
}

/**
 * 验证状态 → 文案/图标（与 judgeWords 的可靠性语法同口径）。
 * 注意：不依赖 judgeWords 的新导出，直接按传入的 judgement.status 映射。
 */
const STATUS_META: Record<string, { label: string; icon: string; color: string; note: string }> = {
  // 与主账本同一套状态语言：已采信 = 骨白 + ✓（不占色相）；待验证金、已修正粉、已证伪玫红。
  CONFIRMED: { label: '已采信', icon: '✓', color: 'var(--text)', note: '今日验证点全中，非次日已验证' },
  SUSPENDED: { label: '待验证', icon: '○', color: 'var(--pending)', note: '确认点尚未全中，等下一验证' },
  PENDING: { label: '待验证', icon: '○', color: 'var(--pending)', note: '确认点尚未全中，等下一验证' },
  REVISED: { label: '已修正', icon: '↻', color: 'var(--revised)', note: '原判断已修正，仍待验证' },
  FALSIFIED: { label: '已证伪', icon: '×', color: 'var(--falsified)', note: '已被验证点证伪' },
}
const FALLBACK_STATUS = STATUS_META.PENDING

/** falsify 正常是 string[]；兼容后端偶发的单个字符串，避免 [0] 只取到首字符。 */
function textList(v: unknown): string[] {
  if (Array.isArray(v)) return v.filter((x): x is string => typeof x === 'string' && x.trim().length > 0)
  if (typeof v === 'string' && v.trim()) return [v]
  return []
}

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
  const overlayRef = useRef<HTMLDivElement>(null)
  // 统一走 useDismiss：Esc 关闭 + 点空白关闭（含"拖选文字不误关"）
  // 必须挂在 `.modal-wrap`（全屏、位于 backdrop 之上）：挂到 backdrop 时
  // 空白点击的 target 其实是盖在它上面的 modal-wrap，永远不会触发。
  useDismiss(overlayRef, onClose)

  const chip = stock?.chip
  const q = stock?.quote
  const chg = q?.chg ?? 0
  const [whyAll, setWhyAll] = useState(false)
  const [claimOpen, setClaimOpen] = useState(false)

  const actionLabels = (alert.actions ?? []).map(actionLabel).filter(Boolean)
  const statusMeta = judgement ? (STATUS_META[judgement.status] ?? FALLBACK_STATUS) : FALLBACK_STATUS
  const falsify = judgement ? textList(judgement.falsify) : []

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
      <div className="backdrop" aria-hidden="true" />
      <div ref={overlayRef} className="modal-wrap" role="dialog" aria-modal="true" aria-label="关注标的">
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
                <div className="faint" style={{ fontSize: 12.5 }}>
                  {alert.code ? '加载行情…' : '大盘级信号'}
                </div>
              )}
            </div>
            <button className="dr-close" onClick={onClose} aria-label="关闭">×</button>
          </div>

          <div className="m-body">
            <div className="m-left">
              {/* 先给"该做什么"，再给"为什么"：决策顺序与阅读顺序一致 */}
              {actionLabels.length > 0 && (
                <div className="m-block m-act-first">
                  <h5>动作建议</h5>
                  <div className="m-act-line">{actionLabels[0]}</div>
                  {actionLabels.length > 1 && (
                    <div className="faint" style={{ fontSize: 12 }}>
                      另有 {actionLabels.length - 1} 条：{actionLabels.slice(1).join('；')}
                    </div>
                  )}
                </div>
              )}

              <div className="m-block">
                <h5>
                  为什么弹出来
                  {alert.why.length > 2 && (
                    <button className="m-why-more" onClick={() => setWhyAll((v) => !v)}>
                      {whyAll ? '收起' : `展开全部 (${alert.why.length})`}
                    </button>
                  )}
                </h5>
                <ul className="m-why">
                  {(whyAll ? alert.why : alert.why.slice(0, 2)).map((w) => <li key={w}>{w}</li>)}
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
                  {alert.t1.note && <div className="faint" style={{ fontSize: 12 }}>{alert.t1.note}</div>}
                </div>
              )}

              {judgement && (
                <div className="agent-think">
                  <div className="row">
                    <span className="who">{judgement.agent} 的判断</span>
                    <span
                      title={`验证状态：${statusMeta.label} · ${statusMeta.note}`}
                      style={{
                        fontSize: 12, lineHeight: '18px', padding: '0 6px', borderRadius: 999,
                        whiteSpace: 'nowrap',
                        color: statusMeta.color,
                        border: `1px ${judgement.status === 'SUSPENDED' || judgement.status === 'PENDING' ? 'dashed' : 'solid'} currentColor`,
                      }}
                    >
                      <span aria-hidden="true">{statusMeta.icon}</span> {statusMeta.label}
                    </span>
                    <span className="cf" title="证据分，不是概率；当前未校准">证据分 {judgement.confidence.toFixed(2)}</span>
                  </div>
                  <div style={{ marginTop: 6, fontSize: 14.5, lineHeight: 1.5, fontWeight: 600, color: 'var(--text)' }}>
                    {judgement.title}
                  </div>
                  {falsify.length > 0 && (
                    <div style={{ color: 'var(--faint)', marginTop: 4, fontSize: 12.5, lineHeight: 1.55 }}>
                      证伪条件：{falsify[0]}
                      {falsify.length > 1 && <span>（另有 {falsify.length - 1} 条，展开完整判断查看）</span>}
                    </div>
                  )}
                  <button
                    type="button"
                    className="m-why-more"
                    style={{ marginLeft: 0, marginTop: 6 }}
                    aria-expanded={claimOpen}
                    aria-controls="attention-full-claim"
                    onClick={() => setClaimOpen((v) => !v)}
                  >
                    {claimOpen ? '收起完整判断' : '展开完整判断'}
                  </button>
                  <div id="attention-full-claim" className="tx" hidden={!claimOpen} style={{ marginTop: 6 }}>
                    <div>{judgement.claim}</div>
                    {falsify.length > 1 && (
                      <ul className="m-why" style={{ marginTop: 6, fontSize: 13 }}>
                        {falsify.map((f) => <li key={f}>{f}</li>)}
                      </ul>
                    )}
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
                <div className="faint" style={{ fontSize: 12.5 }}>行情加载中…</div>
              )}
              {stock && (
                <>
                  <div className="quickquote">
                    <div className="qq-head">
                      <b>{stock.name || alert.name}</b>
                      <span className="cd">{stock.code}</span>
                      <span className={`px ${stock.quote.chg >= 0 ? 'up' : 'down'}`}>
                        {stock.quote.close.toFixed(2)}
                      </span>
                      <span className={`ch ${stock.quote.chg >= 0 ? 'up' : 'down'}`}>
                        {stock.quote.chg >= 0 ? '+' : ''}{stock.quote.chg.toFixed(2)}%
                      </span>
                    </div>
                    <div className="qq-grid">
                      <div><span>开</span><b>{stock.quote.open?.toFixed(2) ?? '—'}</b></div>
                      <div><span>高</span><b>{stock.quote.high?.toFixed(2) ?? '—'}</b></div>
                      <div><span>低</span><b>{stock.quote.low?.toFixed(2) ?? '—'}</b></div>
                      <div><span>昨收</span><b>{stock.quote.pre_close?.toFixed(2) ?? '—'}</b></div>
                      <div><span>量比</span><b>{stock.quote.vol_ratio?.toFixed(2) ?? '—'}</b></div>
                      <div><span>换手</span><b>{stock.quote.turnover != null ? `${stock.quote.turnover.toFixed(1)}%` : '—'}</b></div>
                      <div><span>额</span><b>{stock.quote.amount_yi != null ? `${stock.quote.amount_yi.toFixed(1)}亿` : '—'}</b></div>
                      <div><span>主净</span><b className={(stock.quote.main_net_yi ?? 0) >= 0 ? 'up' : 'down'}>
                        {(stock.quote.main_net_yi ?? 0) >= 0 ? '+' : ''}{(stock.quote.main_net_yi ?? 0).toFixed(2)}亿
                      </b></div>
                    </div>
                    <div className="qq-foot">
                      缩略图在这个尺寸下读不出东西，直接看完整图形 ↓
                    </div>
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
              style={{ color: 'var(--accent)', borderColor: 'rgba(122,185,255,.45)' }}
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
