/**
 * 判断锚点 + 悬停卡（图上那一小片"提醒"）。
 *
 * ## 设计约束（来自需求）
 *
 * - 图上**只写动作**：`随时准备动手 0.62` / `随时准备撤退 0.41` / `观望·待确认 0.35`，
 *   不放结论全文 —— 盘中的图是给人看形状的，文字一多就成"盯字的界面"；
 * - 悬停 180ms 才弹卡（移动鼠标扫过时不闪），移开 220ms 收起；**点击 = 钉住**（Esc 取消）；
 * - 卡片内容复用判断卡里的详情：WHEN / WHY / HOW + 证据条数 + 证伪条件 + 采纳/存疑。
 *
 * ## 锚点位置
 *
 * 判断本身是"板块级"的，不绑定某个价格。这里的落点规则（纯前端）：
 *   看板模式 → 按判断所属题材线，落在对比图里**该线最强（或最弱）那只票**的末点上方/下方；
 *   个股模式 → 落在该票图上、与判断方向一致的半区。
 * 没有匹配到时**不硬画**，只进右栏判断条（宁缺勿错位）。
 */

import { useEffect, useRef, useState } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { actionWord } from './judgeWords'

const HOVER_OPEN_MS = 180
const HOVER_CLOSE_MS = 220

export interface AnchorSpec {
  j: Judgement
  /** 0–100：在容器里的百分比位置 */
  left: number
  top: number
}

export function AnchorLayer({
  anchors,
  decisions,
  onDecide,
  onEvidence,
}: {
  anchors: AnchorSpec[]
  decisions: Record<string, string>
  onDecide: (j: Judgement, action: 'accept' | 'doubt') => void
  onEvidence: (j: Judgement) => void
}) {
  return (
    <div className="anchor-layer">
      {anchors.map((a) => (
        <Anchor key={a.j.id} spec={a} decisions={decisions} onDecide={onDecide} onEvidence={onEvidence} />
      ))}
    </div>
  )
}

function Anchor({
  spec,
  decisions,
  onDecide,
  onEvidence,
}: {
  spec: AnchorSpec
  decisions: Record<string, string>
  onDecide: (j: Judgement, action: 'accept' | 'doubt') => void
  onEvidence: (j: Judgement) => void
}) {
  const w = actionWord(spec.j)
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const timer = useRef<number | null>(null)

  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current) }, [])
  useEffect(() => {
    if (!pinned && !open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      // 两个状态都要复位：只清 pinned 会让卡片留在原地（Esc 看起来没反应）
      e.stopPropagation()
      setPinned(false)
      setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [pinned, open])

  const schedule = (fn: () => void, ms: number) => {
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(fn, ms)
  }
  const show = () => { if (!pinned) schedule(() => setOpen(true), HOVER_OPEN_MS) }
  const hide = () => { if (!pinned) schedule(() => setOpen(false), HOVER_CLOSE_MS) }

  const decided = decisions[spec.j.id]
  const delta = spec.j.confidence_delta

  return (
    <div
      className={`anchor3 ${w.tone}${open || pinned ? ' open' : ''}`}
      style={{ left: `${spec.left}%`, top: `${spec.top}%` }}
      onMouseEnter={show}
      onMouseLeave={hide}
    >
      <button
        className="a3-btn"
        onClick={() => { setPinned((v) => !v); setOpen(true) }}
        title={pinned ? '点击取消钉住（Esc）' : `${spec.j.title}（点击钉住）`}
        aria-label={`${w.text} 证据分 ${spec.j.confidence.toFixed(2)}：${spec.j.title}`}
      >
        <span className="dot" />
        <span className="lbl">{w.text}</span>
        <span className="conf">{spec.j.confidence.toFixed(2)}</span>
        {delta !== null && delta !== undefined && (
          <span className={`dlt ${delta >= 0 ? 'pos' : 'neg'}`}>{delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}</span>
        )}
      </button>

      {(open || pinned) && (
        <div className="a3-card" role="dialog" aria-label={spec.j.title}>
          <div className="hd">
            <span className={`chip ${w.tone}`}>{w.text}</span>
            <span className="conf">证据分 {spec.j.confidence.toFixed(2)}</span>
            <span className="faint">{spec.j.agent} · {spec.j.status}</span>
            <span className="grow" />
            {pinned && <span className="faint">已钉住 · Esc</span>}
          </div>
          <div className="ttl">{spec.j.title}</div>
          <div className="claim">{spec.j.claim}</div>

          <div className="w3">
            <div>
              <span className="k">何时</span>
              <span className="v"><b>{spec.j.when.at}</b> · {spec.j.when.trigger}</span>
            </div>
            <div>
              <span className="k">为何</span>
              <span className="v">{spec.j.why.text}</span>
            </div>
            <div>
              <span className="k">如何验证</span>
              <span className="v">{spec.j.how.verify}</span>
            </div>
          </div>

          {spec.j.falsify.length > 0 && (
            <div className="fal">
              <span className="k">证伪条件</span>
              {spec.j.falsify.slice(0, 3).map((f) => <span className="fi" key={f}>{f}</span>)}
            </div>
          )}

          <div className="ft">
            <span className="faint">证据 {spec.j.evidence.length} · 验证 {spec.j.confirm.length}</span>
            <span className="grow" />
            <button className="a3-sm" onClick={() => onEvidence(spec.j)}>全部证据</button>
            <button className={`a3-sm ok ${decided === 'accept' ? 'on' : ''}`}
              onClick={() => onDecide(spec.j, 'accept')}>
              {decided === 'accept' ? '已采纳' : '采纳'}
            </button>
            <button className={`a3-sm no ${decided === 'doubt' ? 'on' : ''}`}
              onClick={() => onDecide(spec.j, 'doubt')}>
              {decided === 'doubt' ? '已存疑' : '存疑'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

/**
 * 计算锚点位置（看板模式）：把判断挂到题材线里最强/最弱的成员上。
 * 返回值是百分比坐标（锚在图容器内的相对位置），由调用方的图提供价格坐标。
 */
export function pickAnchors(
  data: Bootstrap,
  mode: 'up' | 'down',
  memberChg: Array<{ code: string; chg: number; left: number; top: number }>,
): AnchorSpec[] {
  const active = data.judgements.filter((j) => j.status === 'SUSPENDED' && j.stance === (mode === 'up' ? 'ATTACK' : 'DEFEND'))
  if (!memberChg.length) return []
  const sorted = [...memberChg].sort((a, b) => (mode === 'up' ? b.chg - a.chg : a.chg - b.chg))
  const slots = sorted.slice(0, Math.min(2, sorted.length))
  return active.slice(0, slots.length).map((j, i) => ({
    j,
    left: Math.min(92, Math.max(6, slots[i].left)),
    top: slots[i].top,
  }))
}