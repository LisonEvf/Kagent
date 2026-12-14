/**
 * 概念线跨日对比面板。
 *
 * 后端 `GET /api/v2/iv/theme-lines/{date}?compare=true` 已经能给出
 * 成员增减、热度变化、变动等级。线头点「对比昨日」打开这张小表。
 *
 * 三种状态都要说清楚：
 *   · 有昨日基线 → 列出每个概念的 涨幅/热度变化/成员增减
 *   · 没有基线（今天才开始记录）→ 明确写"还没有昨日摘要"
 *   · 昨日消失的概念 → 单独一行
 */

import { useEffect, useState } from 'react'
import { api } from '../api'

interface CmpRow {
  concept: string
  name?: string
  chg?: number
  chg_prev?: number
  heat?: number
  heat_prev?: number
  heat_delta?: number
  added: string[]
  removed: string[]
  n_now?: number
  n_prev?: number
  status: string
  change_level: string
  // 无昨日基线时后端给 null（不是 0）。「没有可比的基线」与「换手 0%」
  // 是两件事，声明成 number 会让 UI 拿 null 去做 round/比较并出错。
  turnover_rate: number | null
  heat_jump: boolean
}

interface Cmp {
  available: boolean
  date: string
  prev_date: string | null
  lines?: CmpRow[]
  disappeared?: string[]
  reason?: string
}

export function DayComparePanel({ date }: { date: string }) {
  const [data, setData] = useState<Cmp | null>(null)
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!open || !date) return
    let alive = true
    setLoading(true)
    api.ivThemeLinesCompare(date)
      .then((r) => { if (alive) setData(r as Cmp) })
      .catch(() => { if (alive) setData(null) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [open, date])

  return (
    <div className="daycmp">
      <button className="wp-toggle" onClick={() => setOpen((v) => !v)}>
        {open ? '收起对比' : '对比昨日'}
      </button>
      {open && (
        <div className="daycmp-body">
          {loading && <div className="cmp-empty">读取中…</div>}
          {!loading && data && !data.available && (
            <div className="daycmp-empty">
              {data.reason ?? '该日没有概念线摘要'}
              <span className="faint">（概念线摘要从今天开始逐日累积，明天就能对比了）</span>
            </div>
          )}
          {!loading && data?.available && !data.prev_date && (
            <div className="daycmp-empty">
              还没有昨日摘要（首日开始记录）
              <span className="faint">今日 {data.lines?.length ?? 0} 个概念已落盘</span>
            </div>
          )}
          {!loading && data?.available && data.prev_date && (
            <>
              <div className="daycmp-head">
                {data.prev_date} → {data.date}
                {(data.disappeared?.length ?? 0) > 0 && (
                  <span className="warn"> disappeared: 昨日消失 {data.disappeared!.join('、')}</span>
                )}
              </div>
              <table className="daycmp-table">
                <thead>
                  <tr><th>概念</th><th>涨幅</th><th>热度</th><th>成员</th><th>变动</th></tr>
                </thead>
                <tbody>
                  {(data.lines ?? []).map((r) => (
                    <tr key={r.concept} className={r.change_level}>
                      <td className="c">{r.concept}</td>
                      <td className="n">{r.chg != null ? `${r.chg > 0 ? '+' : ''}${r.chg.toFixed(2)}%` : '—'}</td>
                      <td className="n">
                        {r.heat != null ? r.heat.toFixed(0) : '—'}
                        {r.heat_delta != null && (
                          <b className={r.heat_delta > 0 ? 'up' : r.heat_delta < 0 ? 'down' : ''}>
                            {r.heat_delta > 0 ? '↑' : r.heat_delta < 0 ? '↓' : '·'}{Math.abs(r.heat_delta).toFixed(0)}
                          </b>
                        )}
                      </td>
                      <td className="n">{r.n_prev ?? '—'} → {r.n_now ?? '—'}</td>
                      <td className="chg">
                        {r.change_level === 'new' && <span className="faint">新增</span>}
                        {r.change_level !== 'new' && (
                          <>+{r.added.length} / -{r.removed.length}</>
                        )}
                        {r.heat_jump && <span className="jump">热度跳变</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
      )}
    </div>
  )
}
