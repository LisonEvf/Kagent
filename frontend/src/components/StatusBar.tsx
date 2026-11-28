/** 状态条 ① §8.1 常驻 高48：时钟/状态机阶段 · 市场基调灯（攻/守/观）· 仓位占用 · 风控状态 · 折叠开关 */
import { useStore } from '../store/useStore'
import { statusTone, riskTone } from '../theme'

const PHASE_LABEL: Record<string, string> = {
  IDLE: '夜间/空闲',
  AFTER_HOURS_REVIEW: '盘后复盘',
  PLAN_READY: '预案待审',
  PREMARKET: '盘前',
  AUCTION: '集合竞价',
  OPEN_VERIFY: '开盘验证',
  INTRADAY_MONITOR: '盘中监控',
  T_WINDOW: '做 T 窗口',
  BLOCK: '风控拦截',
  RISK_HALT: '风控熔断',
  CLOSE_JOURNAL: '收盘日志',
}

export function StatusBar() {
  const { phase, marketTone, riskTone: risk, positionPct, capacityPct, clock, toggleLeft } = useStore()
  // 鲁棒性：后端可能下发未注册的 marketTone；回退到 OBSERVE，避免整页崩溃。
  const tone = statusTone[marketTone] ?? statusTone.OBSERVE
  return (
    <header className="statusbar">
      <span className="brand">Kagent</span>
      <span className="phase">
        <span className="dot" style={{ background: tone.dot }} />
        {PHASE_LABEL[phase] || phase}
      </span>

      <span className="tone-lamp" style={{ color: tone.color }}>
        {tone.label}
      </span>

      <span className="meta">
        <span>仓位 <b>{positionPct}%</b>/{capacityPct}%</span>
        <span>风控 <b style={{ color: riskTone[risk] }}>{risk}</b></span>
        <span>🕐 {clock}</span>
      </span>

      <span className="spacer" />

      <button className="fold-btn" onClick={toggleLeft} aria-label="切换左栏折叠">
        {useStore.getState().leftCollapsed ? '展开左栏 ▸' : '折叠左栏 ◂'}
      </button>
    </header>
  )
}
