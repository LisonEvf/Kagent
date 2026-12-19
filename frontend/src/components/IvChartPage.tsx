/**
 * 个股分时分析页：周期切换 / 历史日期 / 量价筹码竞价 / 规则标注。
 *
 * ## 布局
 *
 * ```
 * ┌ 工具栏 ──────────────────────────────────────────────┐
 * │ 代码输入  日期下拉（含"今天"）  周期 1/5/15/30/60 │
 * ├ 主图（价 + 量 + 筹码 + 规则色带）─────────────────────┤
 * ├ 底部三条信息：竞价 / 筹码关键值 / 命中统计 ───────────┤
 * └ 命中清单（全部，不过滤）────────────────────────────┘
 * ```
 *
 * ## 一条硬规矩
 *
 * **命中清单不做任何过滤**——与 Pending/Confirmed 无关、与证据等级无关，
 * 当天图上标出几条，下面就列几条。用户需要的是「scanner 当时说了什么」的完整记录。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api } from '../api'
import { isStockCode } from '../format'
import type { IvChartMark, IvChartResponse } from '../types'
import { IvIntradayChart, auctionSummary } from './IvIntradayChart'
import { VolumeStructurePanel } from './VolumeStructurePanel'

const PERIODS = [1, 5, 15, 30, 60] as const
const DIR_LABEL: Record<string, string> = {
  bullish: '偏多', bearish: '偏空', neutral: '中性', faking: '说谎',
}

function todayStr(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

export function IvChartPage({
  initialCode = '',
  onClose,
}: {
  initialCode?: string
  onClose: () => void
}) {
  const [code, setCode] = useState(initialCode)
  const [day, setDay] = useState(todayStr())
  const [period, setPeriod] = useState<number>(1)
  const [days, setDays] = useState<string[]>([])
  const [data, setData] = useState<IvChartResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const load = useCallback(async () => {
    const c = code.trim()
    if (!c) return
    if (!isStockCode(c)) {
      // 输入中间态（"6" / "sh"）不要发请求：后端历史后缀回退曾把它匹配成
      // 全市场 1.3M 行，IvIntradayChart 的 Math.min(...bars) 栈溢出整页崩溃。
      setData(null)
      setErr('')
      setLoading(false)
      return
    }
    setLoading(true)
    setErr('')
    try {
      const r = await api.ivChart(c, day, period)
      setData(r)
      if (r.quality === 'missing') setErr('该标的在这一天没有分时数据（可能停牌或数据未回补）')
    } catch (e) {
      setErr(String(e))
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [code, day, period])

  useEffect(() => { void load() }, [load])

  // 日期列表（有本地分时的交易日）
  useEffect(() => {
    const c = code.trim()
    if (!isStockCode(c)) return
    let alive = true
    api.ivChartDays(c, 40)
      .then((r) => { if (alive) setDays(r.days || []) })
      .catch(() => { if (alive) setDays([]) })
    return () => { alive = false }
  }, [code])

  const stats = useMemo(() => {
    const marks = data?.iv_marks || []
    const byRule = new Map<string, number>()
    const byDir = new Map<string, number>()
    for (const m of marks) {
      byRule.set(m.rule_id, (byRule.get(m.rule_id) || 0) + 1)
      byDir.set(m.direction, (byDir.get(m.direction) || 0) + 1)
    }
    return {
      n: marks.length,
      byRule: [...byRule.entries()].sort((a, b) => b[1] - a[1]),
      byDir: [...byDir.entries()],
    }
  }, [data])

  const bars = data?.bars || []

  return (
    <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="分时分析">
      <div className="vl-panel ivc-panel">
        <header className="vl-head">
          <div>
            <h3>分时分析</h3>
            <span className="hint">
              历史分时走本地数仓 · 今天走实时接口 · 规则标注来自区间扫描（不过滤）
            </span>
          </div>
          <div className="vl-head-right">
            <input
              className="ivc-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void load() }}
              placeholder="代码，如 000001"
            />
            <select className="ivc-sel" value={day} onChange={(e) => setDay(e.target.value)}>
              <option value={todayStr()}>今天</option>
              {days.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
            <div className="ss-tabs">
              {PERIODS.map((p) => (
                <button key={p} className={period === p ? 'on' : ''} onClick={() => setPeriod(p)}>
                  {p}分
                </button>
              ))}
            </div>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="iv-err">{err}</div>}
        {loading && <div className="iv-dim iv-loading">加载中…</div>}

        {data && bars.length > 0 && (
          <>
            <div className="ivc-toolbar">
              <span className="iv-dim">
                {data.code} · {data.day} · {data.period}分钟 · {bars.length} 根
                {data.source ? ` · 来源 ${data.source}` : ''}
              </span>
              {data.quality === 'degraded' && (
                <span className="ivhit-warn">数据降级</span>
              )}
            </div>

            <IvIntradayChart
              bars={bars}
              marks={data.iv_marks}
              auction={data.auction}
              chips={data.chips}
              width={Math.min(980, window.innerWidth - 80)}
            />

            <div className="ivc-facts">
              <span>{auctionSummary(data.auction)}</span>
              {data.chips && (
                <span>
                  筹码：平均成本 <b>{data.chips.avg_cost.toFixed(2)}</b> ·
                  获利盘 <b>{(data.chips.profit_ratio * 100).toFixed(0)}%</b> ·
                  峰 <b>{data.chips.peak.toFixed(2)}</b>
                  <i className="iv-dim">（派生数据 · {data.chips.bars_used} 根日线）</i>
                </span>
              )}
              <span>规则命中 <b>{stats.n}</b> 条</span>
            </div>

            {/* 今天没有实时分时的时候，图表可能回退到上一交易日（source=prev:…）；
                量能结构是本地盘后层，必须用图上实际的交易日。 */}
            <VolumeStructurePanel
              code={code.trim()}
              day={data.source?.startsWith('prev:') ? data.source.slice(5) : (data.day || day)}
            />

            <div className="ivc-hitlist">
              <div className="iv-sec-head"><b>当日命中明细</b><span className="iv-dim">全部列出，不做有效性过滤</span></div>
              {stats.n === 0 && (
                <div className="vl-empty">
                  该标的当天没有区间规则命中。
                  <div className="iv-dim">注意：这也可能是当天区间扫描没跑（见「区间扫描 → 数据覆盖」）。</div>
                </div>
              )}
              {data.iv_marks.map((m: IvChartMark, i) => (
                <div className="ivhit-row" key={`${m.iv_code}-${m.rule_id}-${i}`}>
                  <span className={`ivdir ${m.direction}`}>{DIR_LABEL[m.direction] || m.direction}</span>
                  <span className="ivhit-iv">{m.iv_code}</span>
                  <span className="ivhit-rule">{m.rule_id}</span>
                  <span className="ivhit-name">{m.rule_name}</span>
                  <span className="ivhit-str">
                    {m.z_pts != null ? `z ${m.z_pts.toFixed(2)}` : 'z —'}
                  </span>
                  <span className="ivhit-lvl">{m.evidence_level}</span>
                  {m.basis ? <span className="iv-dim">{m.basis}</span> : null}
                </div>
              ))}
            </div>
          </>
        )}

        {data && bars.length === 0 && !loading && !err && (
          <div className="vl-empty">没有分时数据。换一个日期或周期试试。</div>
        )}
      </div>
    </div>
  )
}
