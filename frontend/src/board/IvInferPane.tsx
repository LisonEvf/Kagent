/**
 * 多日推演面板：连续多日的规则变化 + 位置 → 资金意图与博弈点。
 *
 * 数据：`/api/v2/iv/infer/{code}`（只读，不出买卖）。
 *
 * ## 为什么单独一个面板，而不是塞进分析卡
 *
 * 分析卡回答「这张票今天怎么样」，本面板回答「这几天它在被什么规则指向、
 * 位置在哪、哪些价位是它这次推演的失效线」。前者是状态，后者是**过程**。
 * 混在一起会让人把过程当成新结论。
 *
 * ## 三条展示纪律（与后端一致）
 *
 * 1. **不显示买卖**：只有「偏多候选 / 偏空候选 / 中性 / 待定」；
 * 2. **待定要显眼**：`unclear` 不是失败，是系统的有效输出，必须和结论一样醒目；
 * 3. **每条结论都带证伪条件**：没有证伪条件的结论不支持行动。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { IvInferResponse, IvInferSequenceDay } from '../types'

const DIR_LABEL: Record<string, string> = {
  bullish: '偏多候选',
  bearish: '偏空候选',
  neutral: '中性',
  unclear: '待定',
}

const DIR_CLASS: Record<string, string> = {
  bullish: 'up',
  bearish: 'down',
  neutral: 'flat',
  unclear: 'pending',
}

export function IvInferPane({ code }: { code: string }) {
  const [data, setData] = useState<IvInferResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!code) return
    let alive = true
    setLoading(true)
    setError(null)
    api.ivInfer(code)
      .then((r) => { if (alive) setData(r) })
      .catch((e) => {
        if (!alive) return
        setData(null)
        setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [code])

  if (loading) return <div className="vl-empty">推演中…（读近 10 个交易日的规则记录）</div>
  if (error) return <div className="vl-empty">推演取数失败：{error}</div>
  if (!data) return <div className="vl-empty">暂无推演数据。</div>
  if (data.status === 'no_data') {
    return (
      <div className="vl-empty">
        该标的近 10 个交易日没有规则命中记录。
        <div className="iv-dim">注意：这也可能是这几天区间扫描没跑（见「区间扫描 → 数据覆盖」）。</div>
      </div>
    )
  }
  if (data.status === 'error') {
    return <div className="vl-empty">推演失败：{data.error}</div>
  }

  const it = data.intent
  const tr = data.transition
  const bt = data.battle

  return (
    <div className="iv-infer">
      {/* ① 结论：意图 + 方向 */}
      {it && (
        <section className={`iv-infer-head ${DIR_CLASS[it.direction] ?? 'flat'}`}>
          <div className="iv-infer-title">
            <b>{it.label}</b>
            <span className={`iv-infer-dir ${DIR_CLASS[it.direction] ?? 'flat'}`}>
              {DIR_LABEL[it.direction] ?? it.direction}
            </span>
            <span className="faint">
              {data.window?.[0]} → {data.window?.[1]} · {data.n_days} 天 · 来源 {it.source}
            </span>
          </div>
          <div className="iv-infer-summary">{it.summary}</div>
        </section>
      )}

      {/* ② 位置 + 多日结构 */}
      <section className="iv-infer-row">
        <div className="iv-infer-card">
          <h4>位置</h4>
          <div className="iv-infer-big">{data.position.label}</div>
          {data.position.pos120 != null && (
            <div className="iv-dim">近120日位置 {data.position.pos120.toFixed(2)}</div>
          )}
        </div>
        <div className="iv-infer-card">
          <h4>多日规则结构</h4>
          {tr && (
            <>
              <div className="iv-infer-big">{tr.label}</div>
              <div className="iv-dim">{tr.note}</div>
              {tr.churn != null && <div className="iv-dim">日间构成换手率 {Math.round(tr.churn * 100)}%</div>}
            </>
          )}
          {!tr && <div className="iv-dim">无规则记录</div>}
        </div>
        <div className="iv-infer-card">
          <h4>博弈点</h4>
          {bt.available ? (
            <div className="iv-infer-levels">
              <div><span>压力</span><b>{fmt(bt.resistance)}</b></div>
              <div><span>枢轴</span><b>{fmt(bt.pivot)}</b></div>
              <div><span>支撑</span><b>{fmt(bt.support)}</b></div>
              <div className="dim"><span>多方失效</span><b>{fmt(bt.invalidate_long)}</b></div>
              <div className="dim"><span>空方失效</span><b>{fmt(bt.invalidate_short)}</b></div>
            </div>
          ) : (
            <div className="iv-dim">{bt.note}</div>
          )}
        </div>
      </section>

      {/* ③ 规则序列：每天一条，看变化 */}
      <section className="iv-infer-seq">
        <h4>规则序列（按日）</h4>
        <div className="iv-infer-days">
          {data.sequence.map((d) => (
            <DayBar key={d.hday} d={d} />
          ))}
        </div>
        <div className="iv-dim">柱高=当日命中条数；颜色=主导形态的多空倾向；标签=主导规则分组。</div>
      </section>

      {/* ④ 证据 + 证伪 */}
      {it && (
        <section className="iv-infer-evidence">
          {it.evidence.length > 0 && (
            <div>
              <h4>证据</h4>
              {it.evidence.map((e, i) => <div key={i} className="iv-infer-ev">{e}</div>)}
            </div>
          )}
          {it.falsify.length > 0 && (
            <div>
              <h4>证伪条件（任一成立即作废本次推演）</h4>
              {it.falsify.map((e, i) => <div key={i} className="iv-infer-fal">{e}</div>)}
            </div>
          )}
        </section>
      )}

      {data.disclaimer && <div className="iv-infer-note">{data.disclaimer}</div>}
    </div>
  )
}

/** 单日柱：高度=命中条数，颜色=多空占比 */
function DayBar({ d }: { d: IvInferSequenceDay }) {
  const total = Object.values(d.directions).reduce((a, b) => a + b, 0) || 1
  const bull = (d.directions.bullish ?? 0) / total
  const bear = (d.directions.bearish ?? 0) / total
  const cls = bull > bear + 0.15 ? 'up' : bear > bull + 0.15 ? 'down' : 'flat'
  const top = Object.entries(d.groups).sort((a, b) => b[1] - a[1])[0]
  const max = Math.max(10, d.n_hits)
  return (
    <div className="iv-infer-day" title={`${d.hday}\n命中 ${d.n_hits} 条\n主导：${top ? `${top[0]}×${top[1]}` : '无'}\n最大 z=${d.max_z ?? '—'}`}>
      <div className={`iv-infer-bar ${cls}`} style={{ height: `${Math.max(6, (d.n_hits / max) * 100)}%` }} />
      <div className="iv-infer-daylabel">{d.hday.slice(5)}</div>
      <div className="iv-infer-grp">{top?.[0] ?? '—'}</div>
    </div>
  )
}

function fmt(v: number | null | undefined): string {
  return v == null ? '—' : v.toFixed(2)
}