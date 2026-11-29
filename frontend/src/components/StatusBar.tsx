/** 状态条：阶段 / 结构判定 / 基调 / 仓位 / 风控 / 数据质量 / 全员挂起计数。 */

import { useEffect, useState } from 'react'
import type { Bootstrap } from '../types'
import { clock } from '../format'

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

export function StatusBar({
  data,
  onRefresh,
  refreshing,
  onOpenSettings,
  unseenAlerts,
  onBell,
  onCheckAlerts,
}: {
  data: Bootstrap
  onRefresh: () => void
  refreshing: boolean
  onOpenSettings: () => void
  unseenAlerts: number
  onBell: () => void
  onCheckAlerts: () => void
}) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(t)
  }, [])

  const { market, meta, phase, risk, judgements } = data
  const pending = judgements.filter((j) => j.status === 'SUSPENDED').length
  const structure = market.structure
  const weekend = [0, 6].includes(new Date().getDay())
  const phaseLabel = phase.name === 'IDLE'
    ? (weekend ? '周末休市' : '盘后空闲')
    : PHASE_LABEL[phase.name] ?? phase.name

  return (
    <header className="statusbar">
      <div className="brand">
        <b>KAGENT</b>
        <span>盯盘台</span>
      </div>

      <span className="sb-chip phase" title={phase.note}>
        <span className="dot" style={{ background: '#7f8ea3' }} />
        {phaseLabel}
        <b>数据 {meta.trade_date.slice(5)}</b>
      </span>

      <span className="sb-chip structure-pill" title={structure.reasons.join(' / ')}>
        {structure.type}
        <small>规则判定</small>
      </span>

      <span className={`sb-chip tone-lamp ${market.tone}`}>
        基调 {TONE_LABEL[market.tone] ?? market.tone}
      </span>

      <span className="sb-chip" title="情绪高潮态仓位上限 60%">
        仓位 <b>{Math.round(risk.position_pct * 100)}%</b>
        <span className="faint">/ {Math.round(risk.position_cap * 100)}%</span>
      </span>

      <span className="sb-chip" style={{
        color: risk.tone === 'WARN' ? 'var(--pending)' : risk.tone === 'BLOCK' ? 'var(--block)' : 'var(--confirmed)',
        borderColor: risk.tone === 'WARN' ? 'rgba(245,181,61,.35)' : undefined,
        background: risk.tone === 'WARN' ? 'rgba(245,181,61,.08)' : undefined,
      }}>
        <span className="dot" style={{ background: 'currentColor' }} />
        风控 {risk.tone}
      </span>

      <span className="sb-chip clickable" title={`${meta.source}；最近取数 ${clock(meta.collected_at)}`}
        onClick={onRefresh}>
        <span className={`quality-dot ${meta.quality === 'degraded' ? 'degraded' : ''}`} />
        {meta.quality === 'degraded' ? '降级缓存' : 'opentdx'}
        <span className="faint">{clock(meta.collected_at)}</span>
      </span>

      {meta.narrative && (
        <span
          className="sb-chip clickable"
          onClick={onOpenSettings}
          title={
            (meta.narrative.source === 'llm'
              ? `判断卡叙述由 ${meta.narrative.provider} · ${meta.narrative.model} 生成（只改文字，数值经数字白名单校验）`
              : `规则模板${meta.narrative.reason ? ` · ${meta.narrative.reason}` : ''}（LLM_PROVIDER=${meta.narrative.provider}）`)
            + ' · 点击更换模型'
          }
          style={meta.narrative.source === 'llm'
            ? { color: '#8fc6f5', borderColor: 'rgba(63,169,255,.3)', background: 'rgba(63,169,255,.07)' }
            : undefined}
        >
          叙述 <b>{meta.narrative.source === 'llm' ? (meta.narrative.model || 'LLM') : '模板'}</b>
          <span className="faint" style={{ fontSize: 10 }}>⚙</span>
        </span>
      )}

      <span className="sb-spacer" />

      <span className="sb-chip" style={{ color: 'var(--pending)', borderColor: 'rgba(245,181,61,.3)', background: 'rgba(245,181,61,.06)' }}
        title="判断结论挂起，等待下一交易日验证">
        <span className="dot" style={{ background: 'currentColor' }} />
        挂起 <b>{pending}</b> / {judgements.length}
      </span>

      <span
        className="sb-chip clickable"
        onClick={onBell}
        title="实时告警（SSE /api/v2/stream）：点开最新一条"
        style={unseenAlerts > 0 ? {
          color: 'var(--falsified)', borderColor: 'rgba(255,92,92,.4)',
          background: 'rgba(255,92,92,.08)',
        } : undefined}
      >
        🔔 实时 <b>{unseenAlerts}</b>
      </span>

      <span className="sb-chip mono" title="本机时间">{now.toTimeString().slice(0, 8)}</span>

      <button className="sb-btn" onClick={onCheckAlerts} title="立即评估一次告警规则">
        检查告警
      </button>

      <button className={`sb-btn ${refreshing ? 'busy' : ''}`} onClick={onRefresh}>
        <span className={refreshing ? 'spin' : ''}>↻</span> 重新取数
      </button>
    </header>
  )
}
