/**
 * 资金流视图（按题材聚合）。
 *
 * 数据来自新后端接口 `/api/v2/flow/themes`：
 *   - `basis = theme`           → 真题材线（共动结构切出来的）
 *   - `basis = concept`         → 题材线未切出来时的概念兜底（接口会注明）
 *   - `line.main_net_yi`        = 该线成员主力净额合计
 *
 * 布局（左右两栏，都要能一眼看出"钱往哪个题材去了"）：
 *   左：题材线排行 —— 净流入条（正红负绿）+ 涨停数 + 龙头净额
 *   右：选中题材的成员明细 —— 每只票的净额条，点一只切到个股模式
 *
 * 开盘前净额全为 0 是**真实值**（还没成交），面板会明确写出来，不伪造数据。
 */

import { useEffect, useMemo, useState } from 'react'
import type { Bootstrap } from '../types'
import { api } from '../api'
import { pct, toneOf, yi } from '../format'
import { useFocus } from './useFocus'

interface Member {
  code: string; name: string; role: string; chg: number | null
  main_net_yi: number; amount_yi: number
}
interface FlowLine {
  line_id: string; name: string; chg: number | null; limit_up_n: number
  amount_yi: number; cohesion: number | null
  main_net_yi: number; inflow_yi: number; outflow_yi: number
  leader_net_yi: number; top3_share: number; members: Member[]
}
interface FlowPayload {
  available: boolean
  basis?: 'theme' | 'concept' | 'none'
  lines: FlowLine[]
  total_net_yi: number
  note: string
  generated_at?: string
}

export function FlowBoard({ data }: { data: Bootstrap }) {
  const [flow, setFlow] = useState<FlowPayload | null>(null)
  const [err, setErr] = useState('')
  const [picked, setPicked] = useState('')

  useEffect(() => {
    let alive = true
    const load = () => {
      api.flowThemes()
        .then((r) => { if (alive) { setFlow(r as FlowPayload); setErr('') } })
        .catch((e) => { if (alive) setErr(String(e?.message ?? e)) })
    }
    load()
    const t = window.setInterval(load, 30_000)
    return () => { alive = false; window.clearInterval(t) }
    // data 变化（行情轮询）时也重取一次，避免资金流比行情旧太多
  }, [data.meta.collected_at])

  const lines = useMemo(() => {
    const l = flow?.lines ?? []
    return [...l].sort((a, b) => b.main_net_yi - a.main_net_yi)
  }, [flow])

  const active = lines.find((l) => l.line_id === picked) ?? lines[0]
  const maxAbs = Math.max(1e-9, ...lines.map((l) => Math.abs(l.main_net_yi)))
  const memberMax = Math.max(1e-9, ...(active?.members ?? []).map((m) => Math.abs(m.main_net_yi)))
  const allZero = Math.abs(flow?.total_net_yi ?? 0) < 1e-9

  return (
    <>
      <div className="board-head">
        <span className="title">资金流 · 按题材聚合</span>
        {flow?.basis && (
          <span className="tag3" title="数据口径">
            {flow.basis === 'theme' ? '真题材线' : flow.basis === 'concept' ? '概念兜底' : '不可用'}
          </span>
        )}
        <span className={`mono ${toneOf(flow?.total_net_yi ?? 0)}`}>
          合计 {(flow?.total_net_yi ?? 0) >= 0 ? '+' : ''}{(flow?.total_net_yi ?? 0).toFixed(2)} 亿
        </span>
        <span className="grow" />
        <span className="faint">{flow?.note?.slice(0, 46) ?? ''}</span>
      </div>

      {err && <div className="cmp-empty">资金流取数失败：{err}</div>}
      {!err && lines.length === 0 && (
        <div className="cmp-empty">{flow ? `暂无数据：${flow.note}` : '取数中…'}</div>
      )}

      {lines.length > 0 && (
        <div className="flowgrid">
          {/* 左：题材排行 */}
          <div className="fl-col">
            <div className="fl-head">题材线（按主力净额）</div>
            {lines.map((l) => (
              <button
                key={l.line_id}
                className={`fl-row${active?.line_id === l.line_id ? ' on' : ''}`}
                onClick={() => setPicked(l.line_id)}
                title={`涨停 ${l.limit_up_n} · 额 ${yi(l.amount_yi)} · 龙头净额 ${l.leader_net_yi >= 0 ? '+' : ''}${l.leader_net_yi.toFixed(2)} 亿`}
              >
                <span className="n">{l.name}</span>
                <span className="bar"><i className={l.main_net_yi >= 0 ? 'up' : 'down'}
                  style={{ width: `${(Math.abs(l.main_net_yi) / maxAbs) * 100}%` }} /></span>
                <span className={`v ${toneOf(l.main_net_yi)}`}>
                  {l.main_net_yi >= 0 ? '+' : ''}{l.main_net_yi.toFixed(2)}
                </span>
                <span className="meta">{l.limit_up_n > 0 ? `涨停${l.limit_up_n}` : (l.chg != null ? pct(l.chg) : '')}</span>
              </button>
            ))}
          </div>

          {/* 右：选中题材的成员明细 */}
          <div className="fl-col">
            <div className="fl-head">
              {active?.name ?? ''} · 成员明细
              {active && (
                <span className="faint">
                  　流入 {active.inflow_yi.toFixed(2)} / 流出 {active.outflow_yi.toFixed(2)} 亿
                </span>
              )}
            </div>
            {(active?.members ?? []).slice(0, 14).map((m) => (
              <button
                key={m.code}
                className="fm-row"
                onClick={() => useFocus.getState().openStock(m.code, m.name)}
                title={`${m.code} · 成交 ${yi(m.amount_yi)} · 点开看个股`}
              >
                <span className="n">{m.name}{m.role && m.role !== '成员' ? `（${m.role}）` : ''}</span>
                <span className="bar"><i className={m.main_net_yi >= 0 ? 'up' : 'down'}
                  style={{ width: `${(Math.abs(m.main_net_yi) / memberMax) * 100}%` }} /></span>
                <span className={`v ${toneOf(m.main_net_yi)}`}>
                  {m.main_net_yi >= 0 ? '+' : ''}{m.main_net_yi.toFixed(2)}
                </span>
                <span className={`ch ${m.chg == null ? 'faint' : toneOf(m.chg)}`}>{m.chg == null ? '' : pct(m.chg)}</span>
              </button>
            ))}
            {allZero && (
              <div className="fl-zero">
                现在还没有成交，所以净额都是 0 —— 这是真实值。09:25 竞价撮合后这里会开始有数。
              </div>
            )}
          </div>
        </div>
      )}
    </>
  )
}