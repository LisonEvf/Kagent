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
import { amountYi, liquidityTone, LIQ_LABEL } from '../format'
import { useStore } from '../store/useStore'
import { BackfillChip } from './BackfillChip'
import { StaleDataChip } from './StaleDataChip'
import { ConceptWarmChip } from './ConceptWarmChip'
import { MoreMenu, type MoreActions } from './MoreMenu'
import { WindowControls } from '../components/WindowControls'
import { IconBell, IconRefresh, IconSearch } from './Icons'

const PHASE_LABEL: Record<string, string> = {
  IDLE: '空闲',
  AFTER_HOURS_REVIEW: '盘后复盘',
  PLAN_READY: '预案待审',
  PREMARKET: '盘前',
  AUCTION: '集合竞价',
  OPEN_VERIFY: '开盘验证',
  INTRADAY_MONITOR: '盘中监控',
  T_WINDOW: '尾盘',
  CLOSE_JOURNAL: '收盘日志',
}

/** 精确时段标签；工作台 phase 仍用于决定渲染哪个页面组件。 */
const SEGMENT_LABEL: Record<string, string> = {
  PREMARKET: '盘前',
  CALL_AUCTION: '集合竞价',
  PREOPEN_WAIT: '等开盘',
  OPENING: '开盘验证',
  MORNING: '上午盘中',
  LUNCH: '午间休市',
  PM_REOPEN: '午后重开',
  AFTERNOON: '下午盘中',
  TAIL: '尾盘',
  CLOSE_AUCTION: '收盘竞价',
  POST_CLOSE: '收盘确认',
  REVIEW_PLAN: '复盘与预案',
  CLOSED: '盘后',
}

const TONE_LABEL: Record<string, string> = { ATTACK: '攻', DEFEND: '守', OBSERVE: '观' }

export function TopBar({
  data,
  onRefresh,
  refreshing,
  onOpenAlerts,
  unseenAlerts,
  onOpenSearch,
  onOpenFollowWatch,
  more,
  desktop = false,
}: {
  data: Bootstrap
  onRefresh: () => void
  refreshing: boolean
  onOpenAlerts: () => void
  unseenAlerts: number
  onOpenSearch?: () => void
  /** 跟风观察（只读观察板）：强封板→次日跟风 / 出货不顺利→诱多证伪 */
  onOpenFollowWatch?: () => void
  /** 历史与工具菜单（复盘/扫描/档案/调权/顾问） */
  more?: MoreActions
  /**
   * 桌面客户端（无边框窗口）：顶栏兼作标题栏，右侧追加自绘窗口按钮。
   * 浏览器里恒为 false → 一个按钮都不渲染，开发体验不变。
   */
  desktop?: boolean
}) {
  const pulse = useStore((s) => s.pulse)
  const tick = useStore((s) => s.tick)
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(t)
  }, [])

  const { market, meta, phase, risk } = data
  const b = market.breadth
  const liq = market.liquidity
  // 两市成交只在这一处出现（观察池不再重复）：放量=红(强)、缩量=绿(弱)、平量=灰。
  const liqTone = liquidityTone(liq?.state, liq?.ratio)
  const weekend = [0, 6].includes(now.getDay())
  const phaseLabel = phase.segment && SEGMENT_LABEL[phase.segment]
    ? SEGMENT_LABEL[phase.segment]
    : phase.note.includes('午间休市')
    ? '午间休市'
    : phase.name === 'IDLE'
      ? (weekend ? '周末' : '盘后')
      : PHASE_LABEL[phase.name] ?? phase.name
  return (
    <header className="topline">
      <h1 className="brand" aria-label="Kagent 复盘与验证工作台">KAGENT</h1>

      <span className="chip3" data-topchip="phase" title={`${phase.note} · 下一节点 ${phase.next_check}`}>
        {phaseLabel} <b>{meta.trade_date.slice(5)}</b>
      </span>

      <span className="chip3" data-topchip="breadth" title={`结构参考（reference_only，动作看剧本）：${market.structure.type}（${market.structure.reasons.join(' / ')}）`}>
        涨停 <b className="dir-up">{b.limit_up}</b>
        <span className="sep">·</span>涨占 <b>{Math.round((b.up_ratio ?? 0) * 100)}%</b>
        <span className="sep">·</span>跌停 <b className="dir-down">{b.limit_down}</b>
      </span>

      <span
        className="chip3 k"
        data-topchip="volume"
        title={`两市成交 ${amountYi(liq?.amount_yi)} · 五日均值 ${liq?.ratio?.toFixed(2) ?? '—'}x · ${LIQ_LABEL[liqTone]} · 全市场中位 ${b.median >= 0 ? '+' : ''}${b.median?.toFixed(2)}%`}
      >
        两市成交 <b>{amountYi(liq?.amount_yi)}</b>
        <span className="sep">·</span>
        <span className={`liq ${liqTone}`}>{LIQ_LABEL[liqTone]} <b>{liq?.ratio?.toFixed(2) ?? '—'}x</b></span>
        <span className="liq-median"><span className="sep">·</span>中位 <b>{b.median >= 0 ? '+' : ''}{b.median?.toFixed(2)}%</b></span>
      </span>

      <span
        className="chip3"
        data-topchip="position"
        title={`结构基调 ${TONE_LABEL[market.tone] ?? market.tone} · 当前仓位 ${Math.round(risk.position_pct * 100)}% · 结构风控上限 ${Math.round(risk.position_cap * 100)}%（不是今日可用上限；今日上限见下方建议条）`}
      >
        仓位 <b>{Math.round(risk.position_pct * 100)}%</b> / {Math.round(risk.position_cap * 100)}%
      </span>

      <span
        className={`chip3 ${risk.tone === 'OK' ? 'ok' : 'warn'}`}
        data-topchip="risk"
        title={risk.notes.join('\n') || '风控无提示'}
      >
        ● 风控 <b>{risk.tone}</b>
      </span>

      {/* 正常数据源不在顶栏常驻（原来是「opentdx 0.2.4」）；只保留降级告警。 */}
      {meta.quality === 'degraded' && (
        <span
          className="chip3 srcchip warn"
          data-topchip="source"
          title={`降级缓存 · 来源 ${meta.source} · 采集 ${meta.collected_at} · 每 ${meta.ttl_s}s 刷新`}
        >
          ● 降级缓存
        </span>
      )}

      {pulse?.faults && pulse.faults.status === 'amber' && (
        <span className="chip3 warn" data-topchip="faults" title={pulse.faults.loud.map((f) => `${f.scope} × ${f.count}`).join('\n')}>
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

      {/* 「下一验证」「挂起」只在各自的主位（时间轴 / 整体判断栏）出现一次，
          顶栏不再重复，给控制按钮留出呼吸感。 */}
      <button
        type="button"
        className={`chip3 btn bell ${unseenAlerts > 0 ? 'hot' : ''}`}
        onClick={onOpenAlerts}
        title="实时告警（点击查看历史）"
        aria-label={`实时告警 ${unseenAlerts} 条`}
      >
        <IconBell />
        {unseenAlerts > 0 && <span className="bell-n">{unseenAlerts}</span>}
      </button>

      <span className="chip3 k hide-narrow" title={`逐笔 ${tick?.trading ? '1s' : '5s'}${tick?.t ? ` · ${tick.t}` : ''}`}>
        {now.toTimeString().slice(0, 8)}
      </span>

      {onOpenSearch && (
        <button type="button" className="chip3 btn" onClick={onOpenSearch} title="搜索标的（全市场）" aria-label="搜索标的">
          <IconSearch /><span className="hide-narrow-txt">搜索</span>
        </button>
      )}
      {onOpenFollowWatch && (
        <button
          type="button"
          className="chip3 btn hide-narrow"
          onClick={onOpenFollowWatch}
          title="跟风观察：强封板→次日跟风 / 出货不顺利→诱多证伪 / 昨日名单今日兑现 · 只读观察板"
        >
          <span className="fw-topdot" aria-hidden="true" />跟风观察
        </button>
      )}
      {more && <MoreMenu actions={more} />}
      <button
        type="button"
        className={`chip3 btn ${refreshing ? 'busy' : ''}`}
        onClick={() => { if (!refreshing) onRefresh() }}
        title="立即取数"
      >
        <span className={refreshing ? 'spin' : ''}><IconRefresh size={14} /></span>取数
      </button>

      {/* 无边框窗口：最小化 / 最大化 / 关闭。浏览器里 desktop=false，不渲染。 */}
      {desktop && <WindowControls />}
    </header>
  )
}
