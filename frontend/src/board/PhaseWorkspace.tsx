/**
 * 时段工作区（v5 · D15-26）：**时段报告 + 当前时段的具体判断**。
 *
 * 用户反馈（本轮 6 条）：
 *   1. 复盘阶段没有准确的复盘报告、判断卡没意义 → 盘后直接是 ReviewReport（判断并入报告）
 *   2. 各阶段差异几乎为零 → 每个时段有自己的 PhaseReport（做什么/不做什么 +
 *      关注标的的分时缩略图 + 关键点位 + 关键读数）
 *   4. 「判断卡上方的对比图」没意义 → 主区不再放 CompareBoard（板块/大盘归一化对比图）
 *   5. 大盘指数要加分时缩略图 → PhaseReport 的「大盘分时」区（/api/v2/index-tick）
 *   6. 判断条放整天整体判断（右栏 JudgeRail，悬浮卡展开）；主图下方放
 *      **当前时段**的具体判断 → PhaseJudgement（持仓看空/持有、建仓建议）
 *
 * 布局：
 *   ┌ 上半区 ── 时段报告（ReviewReport | PhaseReport） ──┐  ← 随时段变化
 *   └ 下半区 ── 当前时段具体判断（PhaseJudgement） ─────┘  ← 当前时段该做什么
 */

import type { Bootstrap } from '../types'
import { PhaseReport } from './PhaseReport'
import { ReviewReport } from './ReviewReport'
import { PhaseJudgement } from './PhaseJudgement'
import type { PhaseKey } from './usePhaseRecipe'

export function PhaseWorkspace({
  data, phase, onEvidence,
}: {
  data: Bootstrap
  phase: PhaseKey
  decisions: Record<string, import('../types').DecisionAction>
  onDecide: (j: import('../types').Judgement, a: import('../types').DecisionAction) => void
  onEvidence: (j: import('../types').Judgement, tab?: import('../types').EvidenceTab) => void
}) {
  const isReview = phase === 'close' || phase === 'offhours'

  return (
    <div className="ws">
      {/* ── 上半区：随时段变化（复盘报告 / 时段报告） ── */}
      <section className="ws-top">
        {isReview ? (
          <ReviewReport data={data} phase={phase} onEvidence={onEvidence} />
        ) : (
          <PhaseReport data={data} phase={phase} />
        )}
      </section>

      {/* ── 下半区：当前时段的具体判断（持仓处置 / 建仓建议） ── */}
      <PhaseJudgement data={data} phase={phase} />
    </div>
  )
}
