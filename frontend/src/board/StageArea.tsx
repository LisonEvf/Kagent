/**
 * 主舞台容器：**看板模式 ⇄ 个股模式** 的原位切换。
 *
 * 这是本次重构的核心交互：
 *
 *   看板模式（板块对比 / 大盘 / 资金流）
 *        │ 点观察池某行 / 点图例 / 点资金条 / 点判断锚点
 *        ▼
 *   个股模式（分时 / 日K / 5分 / 筹码 / 竞价 / 分析）
 *        │ ← 返回看板 或 Esc
 *        ▲
 *
 * 两种模式**共用同一个 DOM 位置**（不新开页、不弹抽屉），所以：
 *   - 观察池、判断条、讨论栏、时间轴全程不动，切换零上下文成本；
 *   - 返回时 `useFocus` 里的题材线选择与滚动位置都还在。
 *
 * 窄屏（<1440）进个股模式会自动折叠判断条——以 1366 为例，个股主图需要
 * 556-220=336px 太窄，折叠后回到 562px（引擎在 `BoardApp` 里）。
 */

import type { Bootstrap } from '../types'
import { useFocus } from './useFocus'
import { ReviewBar, AutoHint } from './PhaseBar'
import { PhaseWorkspace } from './PhaseWorkspace'
import { usePhaseRecipe, type PhaseKey } from './usePhaseRecipe'
import { StockView } from './StockView'

export function StageArea({ data, onDecide, onEvidence, decisions }: {
  data: Bootstrap
  onDecide: (j: import("../types").Judgement, a: import("../types").DecisionAction) => void
  onEvidence: (j: import("../types").Judgement, tab?: import("../types").EvidenceTab) => void
  decisions: Record<string, import("../types").DecisionAction>
}) {
  const mode = useFocus((s) => s.mode)
  const comparison = useFocus((s) => s.comparison)
  const setComparison = useFocus((s) => s.setComparison)
  const code = useFocus((s) => s.code)
  const name = useFocus((s) => s.name)
  const zen = useFocus((s) => s.zen)
  const setZen = useFocus((s) => s.setZen)
  const { phase } = usePhaseRecipe(data)
  const reviewKey = useFocus((s) => s.reviewKey)

  /**
   * 点时间轴节点 → 用该节点的时段渲染主区内容。
   * 没有回看时用后端当前 phase。这样"点时间轴就切换内容"，不需要再手动切页签。
   */
  const NODE_PHASE: Record<string, PhaseKey> = {
    premarket: 'offhours',
    auction: 'auction',
    open30: 'open30',
    intraday: 'intraday',
    t_window: 'tail',
    close: 'close',
    plan: 'offhours',
  }
  const contentPhase: PhaseKey = (reviewKey ? NODE_PHASE[reviewKey] : undefined) ?? phase

  if (mode === 'stock' && code) {
    /**
     * ⚠ 个股模式必须整体塞进 `.stage3` 这一个网格单元里。
     * 之前这里返回的是 `<><ReviewBar/><StockView/></>` 两个并列元素：
     * 于是 StockView 的 `<main class="stage3">` 成了 `.board3` 的**第四个网格项**，
     * 被挤到判断条的位置、宽度只剩 49px（MCP 走查抓到：点个股后主图整块塌成黑屏）。
     */
    return (
      <main className="stage3">
        <ReviewBar />
        <StockView focusCode={code} focusName={name} />
      </main>
    )
  }

  return (
    <main className="stage3">
      <ReviewBar />
      <div className="focusbar3">
        {/* 不再有「判断卡 / 板块对比 / 大盘 / 资金流」手动页签：
            内容随时段走，点时间轴即切换。仅在临时进入判断卡时给一个返回。 */}
        {comparison === 'deck' ? (
          <button className="modetab on" onClick={() => setComparison('sector')} title="返回对比视图">
            ← 返回对比
          </button>
        ) : (
          <span className="focus-hint">内容随时段切换 · 点上方时间轴查看该时段该关注什么</span>
        )}
        <span className="grow" />
        <AutoHint />
        <button className={`icobtn wide ${zen ? 'on' : ''}`} onClick={() => setZen(!zen)} title="专注">
          {zen ? '退出专注' : '专注'}
        </button>
      </div>

      <div className="focusbody3">
        {/*
          主位 = 时段工作区：判断卡永远是第一块（用户："判断卡反而藏得太深了"），
          时段专属块（竞价全景 / 持仓处置 / 明日计划 / 验证要点）紧随其后，
          板块对比/大盘降为可折叠的辅助块。页签只决定"看哪个视角"，不藏判断。
        */}
        <PhaseWorkspace
          data={data}
          phase={contentPhase}
          comparison={comparison}
          decisions={decisions}
          onDecide={onDecide}
          onEvidence={onEvidence}
        />
      </div>

      {/* 帮助行：说清楚这一屏能做什么，不等于给一堆按钮 */}
      <div className="hintbar">
        点题材线里的个股名 → 原位切到该票（分时/日K/5分/筹码/竞价）· 右上角可切换对比的题材线
      </div>
    </main>
  )
}