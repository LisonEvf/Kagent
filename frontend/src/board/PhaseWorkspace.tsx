/**
 * 时段工作区（v4.2）：上半区随时段变化，下半区（判断）固定。
 *
 * 高度策略（用户第 2 条"按内容动态调整"）：
 *   - 竞价全景 / 明日计划 / 持仓 / 验证：内容驱动（自动撑开）
 *   - 板块对比 / 大盘：图表需要空间，clamp(200px, 40vh, 360px) 之间伸缩
 *   - 资金流：按题材条数算高度（每条 30px），最多显示 8 条，超出内部滚动
 */

import type { Bootstrap } from '../types'
import { ActionBanner, CompareBoard } from './BoardPanels'
import { JudgeDeckMain } from './JudgeDeckMain'
import { PhaseExtras } from './PhaseExtras'
import { JudgeStrip } from './JudgeStrip'
import type { PhaseKey } from './usePhaseRecipe'

export function PhaseWorkspace({
  data, phase, comparison, decisions, onDecide, onEvidence,
}: {
  data: Bootstrap
  phase: PhaseKey
  comparison: 'sector' | 'index' | 'flow' | 'deck'
  decisions: Record<string, import('../types').DecisionAction>
  onDecide: (j: import('../types').Judgement, a: import('../types').DecisionAction) => void
  onEvidence: (j: import('../types').Judgement, tab?: import('../types').EvidenceTab) => void
}) {
  const isAuction = phase === 'auction'

  return (
    <div className="ws">
      {/* ── 上半区：随时段 / 页签变化 ── */}
      <section className="ws-top">
        {/* 竞价时段：竞价全景永远排第一块 */}
        <PhaseExtras data={data} phase={phase} />

        <div className={`ws-chart mode-compare`} data-phase={phase}>
          <ActionBanner data={data} />
          {/*
            合并视图：指数条 + 题材线成员曲线。
            不再有「板块对比 / 大盘」两个页签——它们本来就是同一个图的两个数据源。
          */}
          {comparison === 'deck' ? (
            <JudgeDeckMain data={data} onOpen={(j) => onEvidence(j, 'input')} />
          ) : (
            <CompareBoard
              data={data}
              onDecide={onDecide}
              onEvidence={(j) => onEvidence(j, 'input')}
              decisions={decisions}
            />
          )}
        </div>
        {isAuction && (
          <div className="ws-note">竞价时段以「竞价全景」为准；下面这块行情视图是辅助参考</div>
        )}
      </section>

      {/* ── 下半区：判断，位置与内容都固定 ── */}
      <JudgeStrip data={data} onOpen={(j) => onEvidence(j, 'input')} />
    </div>
  )
}
