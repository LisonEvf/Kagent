/**
 * 自持上下文面板（D15-21）：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验。
 *
 * 数据：`/api/v2/context/brief?code=`（只读状态聚合，不预测、不出买卖）。
 *
 * 展示纪律（与后端 self_context 一致）：
 * 1. 缺数据就写「无数据」，不装成 0；
 * 2. `probability.p_bull` **未校准** → 必须标出来，不能当胜率读；
 * 3. 经验只做上下文提示：不改阈值、不改证据分。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { SelfContextBrief } from '../api'

const DIR_CLASS: Record<string, string> = {
  bullish: 'up', bearish: 'down', neutral: 'flat', unclear: 'pending',
}

export function SelfContextPanel({ code }: { code: string }) {
  const [data, setData] = useState<SelfContextBrief | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!code) return
    let alive = true
    setLoading(true)
    setError(null)
    api.selfContext(code)
      .then((r) => { if (alive) setData(r) })
      .catch((e) => {
        if (!alive) return
        setData(null)
        setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [code])

  if (loading) return <div className="vl-empty">自持上下文加载中…（情绪 / 规则 / 分时 / 多日 / 经验）</div>
  if (error) return <div className="vl-empty">自持上下文取数失败：{error}</div>
  if (!data) return <div className="vl-empty">暂无自持上下文。</div>
  if (!data.available) return <div className="vl-empty">自持上下文不可用：{data.note || '快照缺失'}</div>

  const s: NonNullable<SelfContextBrief['sentiment']> = data.sentiment ?? {}
  const p: NonNullable<SelfContextBrief['probability']> = data.probability ?? {}
  const st: NonNullable<SelfContextBrief['strength']> = data.strength ?? {}
  const g: NonNullable<SelfContextBrief['game']> = data.game ?? {}
  const e: NonNullable<SelfContextBrief['experience']> = data.experience ?? {}
  const it: NonNullable<NonNullable<SelfContextBrief['game']>['intent']> = g.intent ?? {}
  const bt: NonNullable<NonNullable<SelfContextBrief['game']>['battle']> = g.battle ?? {}
  const pos: NonNullable<NonNullable<SelfContextBrief['game']>['position']> = g.position ?? {}
  const j: NonNullable<NonNullable<SelfContextBrief['experience']>['judgement']> = e.judgement ?? {}
  const vl: NonNullable<NonNullable<SelfContextBrief['experience']>['verdict_ledger']> = e.verdict_ledger ?? {}
  const stock = e.stock

  return (
    <div className="iv-infer">
      <div className="iv-dim">
        {data.as_of} · 只读状态聚合（不是新信号）· 缺：{data.missing?.join('、') || '无'}
      </div>

      <section className="iv-infer-row">
        <div className="iv-infer-card">
          <h4>情绪</h4>
          {s.available ? (
            <>
              <div className="iv-infer-big">
                {s.phase_cn ?? s.phase}
                {s.stage_level != null ? `（阶段序码 ${s.stage_level}）` : ''}
              </div>
              <div className="iv-dim">
                结构 {s.structure || '—'} · 涨停 {s.breadth?.limit_up ?? '—'} / 跌停 {s.breadth?.limit_down ?? '—'}
              </div>
              <div className="iv-dim">
                上涨占比 {s.breadth?.up_ratio ?? '—'} · 炸板率 {s.breadth?.fail_rate ?? '—'}
              </div>
            </>
          ) : <div className="iv-dim">无数据</div>}
        </div>

        <div className="iv-infer-card">
          <h4>规则概率（未校准）</h4>
          {p.available ? (
            <>
              <div className="iv-infer-big">
                rule_score {p.rule_score ?? '—'} · {p.verdict ?? '—'}
              </div>
              <div className="iv-dim">
                p_bull {p.p_bull ?? '—'}（**不是胜率** · calibrated: {String(p.calibrated ?? false)}）
              </div>
              {(p.hits ?? []).length > 0 && (
                <div className="iv-dim">
                  命中：{(p.hits ?? []).map((h) => h.rule_name || h.rule_id).join('、')}
                </div>
              )}
            </>
          ) : <div className="iv-dim">{p.note || '无数据'}</div>}
        </div>

        <div className="iv-infer-card">
          <h4>分时强弱</h4>
          {st.available ? (
            <>
              <div className="iv-infer-big">{st.label}</div>
              <div className="iv-dim">
                现价 {st.p ?? '—'} / 均价 {st.avg ?? '—'}（{st.chg_pct ?? '—'}%）
              </div>
              <div className="iv-dim">
                均价上方分钟占比 {st.above_avg_ratio ?? '—'} · 区间位置 {st.range_pos ?? '—'} · {st.as_of_time}
              </div>
            </>
          ) : <div className="iv-dim">{st.note || '无数据'}</div>}
        </div>
      </section>

      <section className="iv-infer-row">
        <div className="iv-infer-card">
          <h4>多日博弈</h4>
          {g.available ? (
            <>
              <div className="iv-infer-big">
                {it.label ?? '—'}{' '}
                <span className={`iv-infer-dir ${DIR_CLASS[it.direction ?? ''] ?? 'flat'}`}>
                  {it.direction ?? '—'}
                </span>
              </div>
              <div className="iv-dim">{it.summary ?? ''}</div>
              <div className="iv-dim">位置 {pos.label ?? '—'} · {g.n_days ?? '—'} 天</div>
            </>
          ) : <div className="iv-dim">{g.note || '无数据'}</div>}
        </div>

        <div className="iv-infer-card">
          <h4>博弈位</h4>
          {bt.available ? (
            <div className="iv-infer-levels">
              <div><span>压力</span><b>{bt.resistance ?? '—'}</b></div>
              <div><span>枢轴</span><b>{bt.pivot ?? '—'}</b></div>
              <div><span>支撑</span><b>{bt.support ?? '—'}</b></div>
              <div><span>失效</span><b>{bt.invalidate_long ?? '—'}</b></div>
            </div>
          ) : <div className="iv-dim">无博弈位</div>}
          {(g.falsify ?? []).length > 0 && (
            <div className="iv-dim">证伪：{(g.falsify ?? []).slice(0, 2).join('；')}</div>
          )}
        </div>

        <div className="iv-infer-card">
          <h4>经验（只做上下文）</h4>
          {j.decided != null ? (
            <>
              <div className="iv-infer-big">
                判断卡 {j.confirmed ?? 0} 确认 / {j.falsified ?? 0} 证伪
              </div>
              <div className="iv-dim">
                （{j.decided} 已决，confirmed_rate {j.confirmed_rate ?? '—'}，按 card 去重）
              </div>
            </>
          ) : <div className="iv-dim">无判断卡统计</div>}
          {vl.settled != null && (
            <div className="iv-dim">证伪档案 settled {vl.settled} · hit_rate {vl.hit_rate ?? '—'}</div>
          )}
          {stock?.n ? (
            <div className="iv-dim">该票近期分析 {stock.n} 条</div>
          ) : null}
          {(e.lessons ?? []).slice(0, 2).map((ls) => (
            <div className="iv-dim" key={ls.at ?? ls.title}>教训：{ls.title} → {ls.lesson}</div>
          ))}
        </div>
      </section>

      <div className="iv-dim">
        自持上下文只是把项目已有能力聚合成状态卡：不预测、不给买卖；概率未校准。
      </div>
    </div>
  )
}
