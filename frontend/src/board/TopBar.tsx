/**
 * 顶栏（看板第一行）：市场数字 + 时钟/告警/取数。
 *
 * ## 为什么单独拆出来
 *
 * 旧 `StatusBar` 把「阶段 / 规则结构 / 基调 / 仓位 / 风控 / 数据质量 / 逐笔 /
 * 叙述 / 区间覆盖 / 挂起 / 告警 / 时钟 / 检查 / 取数」14 个 chip 平铺在一行里，
 * 1366 下 overflow 254px、滚动条被 `scrollbar-width:none` 藏掉 —— 用户根本
 * 不知道自己少看了什么（`ui-audit.mjs` 的 `barOverflow` 指标就是量这个）。
 *
 * v3 的拆法：
 *   - 这一行只留 **决策一眼要的 8 个数字**，其余降级进 tooltip / 后续页面；
 *   - 高度 26px、字号 11px，`flex: 0 0 auto` 且父级 `overflow:hidden`，
 *     宁可截断尾部也绝不横向滚动（滚动条藏掉 = 静默丢信息，是最差的做法）；
 *   - 真正的"健康度"细节走 `title`，点到详情由后续的「系统」页承接。
 */

import { useEffect, useState } from 'react'
import type { Bootstrap } from '../types'
import { useStore } from '../store/useStore'
import { BackfillChip } from './BackfillChip'
import { StaleDataChip } from './StaleDataChip'
import { ConceptWarmChip } from './ConceptWarmChip'
import { MoreMenu, type MoreActions } from './MoreMenu'
import { WindowControls } from '../components/WindowControls'

const PHASE_LABEL: Record<string, string> = {
  IDLE: '空闲',
  AFTER_HOURS_REVIEW: '盘后复盘',
  PLAN_READY: '预案待审',
  PREMARKET: '盘前',
  AUCTION: '集合竞价',
  OPEN_VERIFY: '开盘验证',
  INTRADAY_MONITOR: '盘中监控',
  T_WINDOW: '做 T 窗口',
  CLOSE_JOURNAL: '收盘日志',
}

const TONE_LABEL: Record<string, string> = { ATTACK: '攻', DEFEND: '守', OBSERVE: '观' }

export function TopBar({
  data,
  onRefresh,
  refreshing,
  onOpenSettings,
  onOpenAlerts,
  unseenAlerts,
  onOpenSearch,
  more,
  desktop = false,
  barRef,
}: {
  data: Bootstrap
  onRefresh: () => void
  refreshing: boolean
  onOpenSettings: () => void
  onOpenAlerts: () => void
  unseenAlerts: number
  onOpenSearch?: () => void
  /** 历史与工具菜单（复盘/扫描/档案/调权/顾问） */
  more?: MoreActions
  /**
   * 桌面客户端（无边框窗口）：顶栏兼作标题栏，右侧追加自绘窗口按钮。
   * 浏览器里恒为 false → 一个按钮都不渲染，开发体验不变。
   */
  desktop?: boolean
  /** 顶栏 DOM 节点：拖动 / 双击最大化逻辑挂在它上面（见 useWindowDrag） */
  barRef?: React.RefObject<HTMLElement>
}) {
  const pulse = useStore((s) => s.pulse)
  const tick = useStore((s) => s.tick)
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(t)
  }, [])

  const { market, meta, phase, risk, judgements } = data
  const b = market.breadth
  const weekend = [0, 6].includes(now.getDay())
  const phaseLabel = phase.note.includes('午间休市')
    ? '午间休市'
    : phase.name === 'IDLE'
      ? (weekend ? '周末' : '盘后')
      : PHASE_LABEL[phase.name] ?? phase.name
  

  return (
    <header className="topline" ref={barRef}>
      <span className="brand">KAGENT</span>

      <span className="chip3" title={`${phase.note} · 下一节点 ${phase.next_check}`}>
        {phaseLabel} <b>{meta.trade_date.slice(5)}</b>
      </span>

      <span className="chip3" title={`结构判定：${market.structure.type}（${market.structure.reasons.join(' / ')}）`}>
        涨停 <b>{b.limit_up}</b>
        <span className="sep">·</span>涨占 <b>{Math.round((b.up_ratio ?? 0) * 100)}%</b>
        <span className="sep">·</span>跌停 <b>{b.limit_down}</b>
      </span>

      <span className="chip3 k" title="两市成交 / 五日均 · 全市场中位涨幅">
        量能 <b>{market.liquidity?.ratio?.toFixed(2) ?? '—'}x</b>
        <span className="sep">·</span>中位 <b>{b.median >= 0 ? '+' : ''}{b.median?.toFixed(2)}%</b>
      </span>

      <span
        className="chip3 hot"
        title={`基调 ${TONE_LABEL[market.tone] ?? market.tone} · 当前仓位 ${Math.round(risk.position_pct * 100)}% · 上限 ${Math.round(risk.position_cap * 100)}%`}
      >
        仓位 <b>{Math.round(risk.position_pct * 100)}%</b> / {Math.round(risk.position_cap * 100)}%
      </span>

      <span
        className={`chip3 ${risk.tone === 'OK' ? 'ok' : 'warn'}`}
        title={risk.notes.join('\n') || '风控无提示'}
      >
        ● 风控 <b>{risk.tone}</b>
      </span>

      <span
        className={`chip3 ${meta.quality === 'degraded' ? 'warn' : ''}`}
        title={`来源 ${meta.source} · 采集 ${meta.collected_at} · 每 ${meta.ttl_s}s 刷新`}
      >
        ● {meta.quality === 'degraded' ? '降级缓存' : meta.source}
        {pulse?.lunch_break ? '（午休）' : ''}
      </span>

      {pulse?.faults && pulse.faults.status === 'amber' && (
        <span className="chip3 warn" title={pulse.faults.loud.map((f) => `${f.scope} × ${f.count}`).join('\n')}>
          异常 <b>{pulse.faults.total}</b>
        </span>
      )}

      {/* 状态胶囊：窄屏收起（都带 title，悬停/宽屏仍可见） */}
      <span className="hide-narrow statuschips">
        <ConceptWarmChip />
        <StaleDataChip />
        <BackfillChip />
      </span>

      <span className="grow" />

      <span className="chip3" title={`下一验证节点 ${phase.next_check}`}>
        下一验证 <b>{phase.next_check.slice(5, 16)}</b>
      </span>

      <span
        className={`chip3 btn ${unseenAlerts > 0 ? 'hot' : ''}`}
        onClick={onOpenAlerts}
        title="实时告警（点击查看历史）"
      >
        🔔 <b>{unseenAlerts}</b>
      </span>

      <span className="chip3 k hide-narrow" title={`逐笔 ${tick?.trading ? '1s' : '5s'}${tick?.t ? ` · ${tick.t}` : ''}`}>
        {now.toTimeString().slice(0, 8)}
      </span>

      {onOpenSearch && (
        <span className="chip3 btn" onClick={onOpenSearch} title="搜索标的（Ctrl+K）">
          🔍<span className="hide-narrow-txt"> 搜索</span>
        </span>
      )}
      {more && <MoreMenu actions={more} />}
      <span className="chip3 btn hide-narrow" onClick={onOpenSettings} title="模型接入（Ctrl+,）">⚙ 模型</span>

      <span
        className={`chip3 btn ${refreshing ? 'busy' : ''}`}
        onClick={() => { if (!refreshing) onRefresh() }}
        title="立即取数"
      >
        <span className={refreshing ? 'spin' : ''}>↻</span> 取数
      </span>

      <span className="chip3 k hide-narrow" title="挂起判断">
        挂起 <b>{judgements.filter((j) => j.status === 'SUSPENDED').length}</b>/{judgements.length}
      </span>

      {/* 无边框窗口：最小化 / 最大化 / 关闭。浏览器里 desktop=false，不渲染。 */}
      {desktop && <WindowControls barRef={barRef ?? { current: null }} />}
    </header>
  )
}
