/**
 * 5 分钟量能结构（v0 · 盘后复盘参考）。
 *
 * 这是行为假设，不是「真实资金意图」：
 * - 底层只有 1 分钟总成交量，没有主动买卖方向；
 * - 位置 / 同时点基线 / 证伪条件必须一起展示，不能只截一个结论。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import { isStockCode } from '../format'
import type { VolStructureResponse } from '../types'

const POS_LABEL: Record<string, string> = {
  low: '低位', mid: '中位', high: '高位', unknown: '位置未知',
}
const DIR_LABEL: Record<string, string> = { up: '上涨', down: '下跌', flat: '平盘' }
const REGIME_LABEL: Record<string, string> = {
  absolute_expansion: '绝对放量',
  relative_only: '相对占优（整体缩量）',
  mixed: '量能混合',
  unknown: '基线不足',
}
const TREND_LABEL: Record<string, string> = {
  low_downtrend_late: '低位 · 下跌趋势中/末段',
  low_downtrend: '低位 · 下跌趋势初段',
  low_uptrend: '低位 · 上升趋势',
  high_uptrend: '高位 · 上升趋势',
  range: '区间震荡',
  other: '其他',
  unknown: '位置语境缺失',
}

function fmtVol(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(2)} 亿手`
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(2)} 万手`
  return `${Math.round(v).toLocaleString()} 手`
}

function fmtZ(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`
}

function fmtRel(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(2)}×`
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtPos(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(2)
}

/** 5 分钟桶收盘路径 + 涨跌段底纹（纯展示；不是买卖信号）。
 * 点击底纹与表格/量能柱共享同一个 activeSeq。 */
function LegChart({
  data, activeSeq, onPick,
}: {
  data: VolStructureResponse
  activeSeq: number | null
  onPick: (seq: number | null) => void
}) {
  const bars = data.bars
  const values = bars.map((b) => b.c).filter((x): x is number => x != null && Number.isFinite(x))
  if (bars.length < 2 || values.length < 2) return null
  const W = 960
  const H = 148
  const pad = 8
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  const span = hi - lo || Math.max(Math.abs(hi) * 0.01, 0.01)
  const y = (v: number) => H - pad - ((v - (lo - span * 0.08)) / (span * 1.16)) * (H - 2 * pad)
  const x = (i: number) => pad + (i * (W - 2 * pad)) / Math.max(bars.length - 1, 1)
  const path = bars
    .map((b, i) => (b.c == null ? null : `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(b.c).toFixed(1)}`))
    .filter(Boolean).join(' ')
  const vwapY = data.summary?.vwap != null ? y(data.summary.vwap) : null
  return (
    <svg className="vst-legchart" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none"
      role="img" aria-label="5分钟价格路径与涨跌段">
      {data.legs.map((l) => {
        const ids = bars.map((b, i) => (b.t >= l.start && b.t < l.end ? i : -1)).filter((i) => i >= 0)
        if (!ids.length) return null
        const x0 = x(ids[0])
        const x1 = x(ids[ids.length - 1]) + (W - 2 * pad) / Math.max(bars.length - 1, 1)
        const on = activeSeq === l.seq
        return (
          <rect key={`band-${l.seq}`} x={x0} y={0} width={Math.max(2, x1 - x0)} height={H}
            className={`legband ${l.dir}${on ? ' on' : ''}`}
            onClick={() => onPick(on ? null : l.seq)}
            style={{ cursor: 'pointer' }}
          >
            <title>{`${l.start}–${l.end} ${DIR_LABEL[l.dir] || l.dir} ${fmtPct(l.ret_pct)} · 点击高亮`}</title>
          </rect>
        )
      })}
      {vwapY != null && (
        <line x1={0} x2={W} y1={vwapY} y2={vwapY} className="vwapref" />
      )}
      {path && <path d={path} className="priceline" />}
    </svg>
  )
}

export function VolumeStructurePanel({ code, day }: { code: string; day?: string }) {
  const [data, setData] = useState<VolStructureResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const [activeSeq, setActiveSeq] = useState<number | null>(null)

  useEffect(() => {
    const c = code.trim()
    if (!c) { setData(null); setErr(''); setLoading(false); return }
    if (!isStockCode(c)) {
      // 输入中间态（"6" / "sh"）不发请求；历史后缀回退崩溃的客户端第一道门。
      setData(null); setErr(''); setLoading(false); return
    }
    let alive = true
    setLoading(true)
    setErr('')
    api.ivVolumeStructure(c, day)
      .then((r) => { if (alive) setData(r) })
      .catch((e) => { if (alive) { setData(null); setErr(String(e)) } })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [code, day])

  const hasContent = data && data.available && data.summary
  const maxVol = data ? Math.max(1, ...data.bars.map((b) => b.vol || 0)) : 1

  return (
    <section className="vst" aria-label="5分钟量能结构">
      <header className="vst-head">
        <div className="vst-head-title">
          <b>5 分钟量能结构</b>
          <span className="vst-tag">v1 pilot · 盘后复盘 · 参考假设</span>
          {data && <span className="vst-day">{data.day} · {data.window} 分钟</span>}
        </div>
        <span className="vst-sub">差分 VWAP · 同时点基线 · 位置 / 时点</span>
      </header>

      {loading && <div className="vst-empty">量能结构加载中…</div>}
      {err && !loading && <div className="vst-empty vst-err">量能结构取数失败：{err}</div>}

      {data && !loading && !hasContent && (
        <div className="vst-empty">
          {data.reason || '该日暂无可用的 5 分钟量能结构（盘后分钟线未落盘或数据不足）。'}
          <div className="vst-dim">只读本地已落盘的 1 分钟线；此面板不取实时行情。</div>
        </div>
      )}

      {data && !loading && hasContent && data.summary && (
        <>
          <p className="vst-disclaimer">
            {data.disclaimer}
            <span className="vst-ver"> {data.rule_version}</span>
          </p>

          {data.quality !== 'ok' && (
            <div className="vst-warn">
              数据降级：{(data.quality_notes || []).join('；') || '部分口径缺失'}
            </div>
          )}

          <div className={`vst-hyp ${data.hypothesis.tone}`}>
            <div className="vst-hyp-top">
              <span className="vst-kicker">初判（v1 pilot · 未校准）</span>
              <b>{data.hypothesis.label}</b>
            </div>
            <div className="vst-hyp-note">{data.hypothesis.note}</div>
            <div className="vst-hyp-lists">
              {data.hypothesis.evidence.length > 0 && (
                <div>
                  <h5>依据</h5>
                  <ul>{data.hypothesis.evidence.map((s, i) => <li key={i}>{s}</li>)}</ul>
                </div>
              )}
              {data.hypothesis.falsify.length > 0 && (
                <div>
                  <h5>证伪 / 下一观察</h5>
                  <ul>{data.hypothesis.falsify.map((s, i) => <li key={i}>{s}</li>)}</ul>
                </div>
              )}
            </div>
          </div>

          <div className="vst-facts">
            <span>
              <i>盘前位置</i>
              <b>{POS_LABEL[data.position.label] || data.position.label}</b>
              <small>pos120 {fmtPos(data.position.pos120)} · pos250 {fmtPos(data.position.pos250)}</small>
              {data.position.as_of && <small>截至 {data.position.as_of}</small>}
            </span>
            {data.summary.volume_regime && (
              <span title="v1 pilot：区分绝对放量与缩量里的相对占优；阈值未校准">
                <i>量能形态</i>
                <b>{REGIME_LABEL[data.summary.volume_regime] ?? data.summary.volume_regime}</b>
              </span>
            )}
            {data.summary.trend_context && data.summary.trend_context !== 'unknown' && (
              <span title="v1 pilot：由盘前日线 trend/phase 派生，不偷看未来">
                <i>趋势语境</i>
                <b>{TREND_LABEL[data.summary.trend_context] ?? data.summary.trend_context}</b>
              </span>
            )}
            <span>
              <i>日内收盘位置</i>
              <b>{data.summary.close_pos == null ? '—' : `${Math.round(data.summary.close_pos * 100)}%`}</b>
              <small>相对 VWAP {fmtPct(data.summary.close_vs_vwap_pct)}</small>
            </span>
            <span>
              <i>同时点基线</i>
              <b>{data.baseline.available ? data.baseline.n_days : 0} 日</b>
              <small>{data.baseline.from || '—'} → {data.baseline.to || '—'} · n≥{data.baseline.min_valid}</small>
            </span>
            <span>
              <i>窗口</i>
              <b>{data.bars_used} 桶 / {data.summary.minutes} 分钟</b>
              <small>已剔 {data.excluded.map((e) => e.t).join('、')} 竞价桶</small>
            </span>
          </div>

          <div className="vst-metrics">
            <div>
              <span>上 / 下 量速比</span>
              <b>{data.summary.up_down_volume_ratio == null ? '—' : `${data.summary.up_down_volume_ratio.toFixed(2)}×`}</b>
              <small>上涨桶量/分钟 ÷ 下跌桶量/分钟</small>
            </div>
            <div>
              <span>上行量占比</span>
              <b>{data.summary.up_volume_share == null ? '—' : `${Math.round(data.summary.up_volume_share * 100)}%`}</b>
              <small>只算上涨 / 下跌桶</small>
            </div>
            <div>
              <span>当日涨跌</span>
              <b className={(data.summary.chg_pct || 0) > 0 ? 'vst-up' : (data.summary.chg_pct || 0) < 0 ? 'vst-down' : ''}>
                {fmtPct(data.summary.chg_pct)}
              </b>
              <small>相对前收 {data.position.prev_close == null ? '—' : data.position.prev_close}</small>
            </div>
            <div>
              <span>距日内高</span>
              <b>{fmtPct(data.summary.drawdown_from_high_pct)}</b>
              <small>高 {data.summary.high ?? '—'} · 低 {data.summary.low ?? '—'}</small>
            </div>
          </div>

          <div className="vst-sides">
            <div className="vst-side up">
              <div className="vst-side-t"><span className="vst-dot up" />上涨 5 分钟 bar</div>
              <div className="vst-side-n">{data.summary.up.bars} 根 · {data.summary.up.minutes} 分钟</div>
              <div className="vst-side-v">
                <span>量/分钟 <b>{fmtVol(data.summary.up.vol_per_min)}</b></span>
                <span>z <b>{fmtZ(data.summary.up.z)}</b></span>
                <span>量能倍数 <b>{fmtRel(data.summary.up.rel)}</b></span>
                <span title="上涨 leg 累计 |涨跌%|×100 ÷ 上涨量能倍数；越高=单位量能推动价格越多">
                  效率 <b>{data.summary.up_efficiency == null ? '—' : data.summary.up_efficiency.toFixed(1)}</b>
                </span>
              </div>
            </div>
            <div className="vst-side down">
              <div className="vst-side-t"><span className="vst-dot down" />下跌 5 分钟 bar</div>
              <div className="vst-side-n">{data.summary.down.bars} 根 · {data.summary.down.minutes} 分钟</div>
              <div className="vst-side-v">
                <span>量/分钟 <b>{fmtVol(data.summary.down.vol_per_min)}</b></span>
                <span>z <b>{fmtZ(data.summary.down.z)}</b></span>
                <span>量能倍数 <b>{fmtRel(data.summary.down.rel)}</b></span>
                <span title="下跌 leg 累计 |涨跌%|×100 ÷ 下跌量能倍数；下跌效率越低而量越大 → 吸筹/抛压衰竭候选">
                  效率 <b>{data.summary.down_efficiency == null ? '—' : data.summary.down_efficiency.toFixed(1)}</b>
                </span>
              </div>
            </div>
          </div>

          <div className="vst-legchart-wrap">
            <div className="vst-strip-h">
              <b>5 分钟价格路径与涨跌段</b>
              <span>底纹=上涨 / 下跌段；点击底纹或下表高亮；虚线=VWAP 参考（不是自动证伪）</span>
            </div>
            <LegChart data={data} activeSeq={activeSeq} onPick={setActiveSeq} />
          </div>

          <div className="vst-strip-wrap">
            <div className="vst-strip-h">
              <b>46 个 5 分钟桶的量能带</b>
              <span>柱高 = 成交量；颜色 = 该桶方向（红涨 / 绿跌 / 灰平）；点击下方任一段可高亮</span>
            </div>
            <div className="vst-strip" role="img" aria-label="5分钟成交量柱带">
              {data.bars.map((b) => {
                const leg = activeSeq == null ? null : data.legs.find((l) => l.seq === activeSeq)
                const on = Boolean(leg && b.t >= leg.start && b.t < leg.end)
                return (
                  <span
                    key={b.t}
                    className={`vst-col ${b.dir}${on ? ' active' : ''}`}
                    title={`${b.t} · ${DIR_LABEL[b.dir] || b.dir} · ${fmtPct(b.ret_pct)} · 量 ${fmtVol(b.vol)} · z ${fmtZ(b.z)}`}
                    style={{ height: `${Math.max(5, Math.round(100 * (b.vol || 0) / maxVol))}%` }}
                  />
                )
              })}
            </div>
          </div>

          {data.legs.length > 0 && (
            <div className="vst-table-wrap">
              <div className="vst-table-h">
                <b>涨跌段明细</b>
                <span>连续同向桶合成一段；{data.legs.length} 段 · 点击一行高亮量能柱 · 效率 = |段涨跌%|×100 ÷ 同时点量能倍数</span>
              </div>
              <table className="vst-table">
                <thead>
                  <tr>
                    <th>时段</th><th>方向</th><th>涨跌</th><th>分钟</th>
                    <th>量/分钟</th><th>同时点 z</th><th>量能倍数</th><th>效率</th>
                  </tr>
                </thead>
                <tbody>
                  {data.legs.map((l) => (
                    <tr key={l.seq} className={activeSeq === l.seq ? 'on' : ''}
                      onClick={() => setActiveSeq(activeSeq === l.seq ? null : l.seq)}
                      title="点击高亮对应量能柱；再点取消">
                      <td className="vst-t">{l.start}–{l.end}</td>
                      <td><span className={`vst-dot ${l.dir}`} />{DIR_LABEL[l.dir] || l.dir}</td>
                      <td className={l.dir === 'up' ? 'vst-up' : l.dir === 'down' ? 'vst-down' : ''}>
                        {fmtPct(l.ret_pct, 2)}
                      </td>
                      <td>{l.minutes}</td>
                      <td>{fmtVol(l.vol_per_min)}</td>
                      <td>{fmtZ(l.z)}</td>
                      <td>{fmtRel(l.rel)}</td>
                      <td>{l.efficiency == null ? '—' : l.efficiency.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <details className="vst-details">
            <summary>口径与限制（{data.rule_version}）</summary>
            <ul>{data.caveats.map((s, i) => <li key={i}>{s}</li>)}</ul>
            <div className="vst-dim">
              这不是主动买卖 / 大单 / 委托簿数据；要进一步接近「资金意图」，需要补逐笔 bs_flag 或大单数据。
            </div>
          </details>
        </>
      )}
    </section>
  )
}
