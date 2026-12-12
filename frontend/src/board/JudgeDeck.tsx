/**
 * 判断详情面板（PR5 补回完整判断卡）。
 *
 * ## 背景
 *
 * 看板改造时把每张判断压缩成右栏 32px 的一行，详情塞进了图上锚点的悬停卡。
 * 实际用起来的问题是：**锚点卡只适合"扫一眼"**，而复盘时要看的是
 * 结论 / 指标 / 对立面 / WHEN-WHY-HOW / 盘内验证 / 复盘先验 / 打分分解 / 证据 / 验证记录
 * 这一整套 —— 这些在旧版 `JudgementCard` 里都有，迁移时被落下了。
 *
 * 现在把它放回一个**不进图、不遮挡**的位置：主舞台顶部「判断卡」页签。
 *
 *   - 右栏判断条：负责"有哪些判断、哪条变了"（一行一条，点开在下栏翻到该卡）
 *   - 图上锚点：负责"这条判断指向什么动作"（悬停看摘要）
 *   - 本面板：完整的卡片（复用 `components/JudgementCard`，同一份表格和交互）
 *
 * 卡片本体一行没改，避免"看板版"和"旧版"两套说法。
 */

import { useEffect, useRef } from 'react'
import type { Bootstrap, DecisionAction, Judgement } from '../types'
import { JudgementCard } from '../components/JudgementCard'
import { useFocus } from './useFocus'

export function JudgeDeck({ data, decisions, onEvidence, onDecide, activeId }: {
  data: Bootstrap
  decisions: Record<string, DecisionAction>
  onEvidence: (j: Judgement, tab: 'input' | 'llm' | 'rules' | 'verify') => void
  onDecide: (j: Judgement, action: DecisionAction) => void
  /** 右栏点中的那张卡：滚动定位并高亮 */
  activeId?: string
}) {
  const refs = useRef(new Map<string, HTMLElement>())
  const sorted = [...data.judgements].sort((a, b) => b.confidence - a.confidence)

  useEffect(() => {
    if (!activeId) return
    const el = refs.current.get(activeId)
    el?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  }, [activeId])

  return (
    <div className="deckwrap">
      <div className="deckwrap-head">
        <b>判断卡</b>
        <span className="faint">{sorted.length} 张 · 按置信度排序 · 与右栏判断条同一份数据</span>
        <span className="grow" />
        <span className="tag3">挂起 {data.judgements.filter((j) => j.status === 'SUSPENDED').length}</span>
      </div>
      <div className="deck-scroll">
        {sorted.map((j) => (
          <div
            key={j.id}
            ref={(el) => { if (el) refs.current.set(j.id, el); else refs.current.delete(j.id) }}
            className={activeId === j.id ? 'deck-item on' : 'deck-item'}
          >
            <JudgementCard
              j={j}
              decision={decisions[j.id]}
              onEvidence={onEvidence}
              onDecide={onDecide}
            />
          </div>
        ))}
        {sorted.length === 0 && <div className="cmp-empty">暂无判断</div>}
      </div>
    </div>
  )
}

/** 让右栏判断条能切换主舞台到「判断卡」页并定位到某张卡 */
export function openDeckFor(j: Judgement) {
  const st = useFocus.getState()
  st.showBoard()
  st.setComparison('deck')
  st.setDeckFocus(j.id)
}