/**
 * 时段工作区（v5 · D15-26，D16-03 更新）：**时段报告 = 结论 + 执行边界 + 判断**。
 *
 * 用户反馈（本轮 6 条）：
 *   1. 复盘阶段没有准确的复盘报告、判断卡没意义 → 盘后直接是 ReviewReport（判断并入报告）
 *   2. 各阶段差异几乎为零 → 每个时段有自己的 PhaseReport（做什么/不做什么 +
 *      关注标的的分时缩略图 + 关键点位 + 关键读数）
 *   4. 「判断卡上方的对比图」没意义 → 主区不再放 CompareBoard（板块/大盘归一化对比图）
 *   5. 大盘指数要加分时缩略图 → PhaseReport 的「大盘分时」区（/api/v2/index-tick）
 *   6. 判断条放整天整体判断（右栏 JudgeRail）；当前时段的具体判断已合并进报告
 *      （ReviewReport 的「验证与观察」/ PhaseReport 的「现在盯这些标的」），不再重复 pjudge
 *
 * 布局：
 *   └── 主区：时段报告（ReviewReport | PhaseReport） ──┘  ← 随时段变化
 */

import type { Bootstrap } from '../types'
import { PhaseReport } from './PhaseReport'
import { ReviewReport } from './ReviewReport'
import { useFocus } from './useFocus'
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
  // 回看某个已结束时段时间节点时：主区用「该时段冻结的关注档案 + 时段结论」
  // （PhaseReport 里读 watch-archive / slot-conclusion）；顶栏决策条同时切到
  // 「正在回看」提示，避免拿此刻的最新决策冒充当时。
  //
  // 回看一律走 PhaseReport（含 close / 盘前节点）：ReviewReport 是「此刻的」复盘，
  // 回看 close 时看的是当时冻结的时段结论，不能拿当前复盘顶替。
  const reviewing = !!useFocus((s) => s.reviewKey)

  return (
    <div className="ws">
      {/* ── 主区：随时段变化（复盘报告 / 时段报告） ── */}
      <section className="ws-top">
        {isReview && !reviewing ? (
          <ReviewReport data={data} onEvidence={onEvidence} />
        ) : (
          <PhaseReport data={data} phase={phase} />
        )}
      </section>

      {/* 当前时段的具体判断已合并进报告：
          - 盘后：ReviewReport 的「验证与观察」（持仓处置 / 计划观察）
          - 盘中：PhaseReport 的「现在盯这些标的」（TargetCards 提到结论之后）
          不再在报告下方重复一遍 pjudge。 */}
    </div>
  )
}
