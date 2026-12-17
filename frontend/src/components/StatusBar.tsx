/** 状态条：阶段 / 结构判定 / 基调 / 仓位 / 风控 / 数据质量 / 全员挂起计数。 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { IvCoverage } from '../types'
import type { Bootstrap } from '../types'
import { clock } from '../format'
import { useStore } from '../store/useStore'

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

const TONE_LABEL: Record<string, string> = { ATTACK: '攻', DEFEND: '守', OBSERVE: '观' }

export function StatusBar({
  data,
  onRefresh,
  refreshing,
  onOpenSettings,
  unseenAlerts,
  onBell,
  onCheckAlerts,
  onOpenIvScan,
}: {
  data: Bootstrap
  onRefresh: () => void
  refreshing: boolean
  onOpenSettings: () => void
  unseenAlerts: number
  onBell: () => void
  onCheckAlerts: () => void
  onOpenIvScan?: () => void
}) {
  const lastSync = useStore((s) => s.lastSync)
  const pulse = useStore((s) => s.pulse)
  const tick = useStore((s) => s.tick)
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(t)
  }, [])

  // 区间通道覆盖：5 分钟轮询一次（回补是小时级的，不需要更密）
  const [ivCoverage, setIvCoverage] = useState<IvCoverage | null>(null)
  useEffect(() => {
    let alive = true
    const load = () => {
      api.ivStatus()
        .then((r) => { if (alive) setIvCoverage(r.coverage) })
        .catch(() => { if (alive) setIvCoverage(null) })
    }
    load()
    const t = window.setInterval(load, 5 * 60 * 1000)
    return () => { alive = false; window.clearInterval(t) }
  }, [])

  const { market, meta, phase, risk, judgements } = data
  const pending = judgements.filter((j) => j.status === 'SUSPENDED').length
  const structure = market.structure
  const weekend = [0, 6].includes(new Date().getDay())
  // 数据年龄以「采集时间」为准（诚实反映行情新旧）；UI 刷新时间放 tooltip
  const collected = new Date(meta.collected_at)
  const dataAge = Number.isNaN(collected.getTime())
    ? null
    : Math.max(0, Math.round((now.getTime() - collected.getTime()) / 1000))
  const uiAge = lastSync ? Math.max(0, Math.round((now.getTime() - lastSync) / 1000)) : null
  const stale = dataAge !== null && dataAge > (pulse?.trading ? 60 : 300)
  const tickAge = tick?.t
    ? Math.max(0, Math.round((now.getTime() - new Date(`${meta.trade_date}T${tick.t}`).getTime()) / 1000))
    : null
  const tickStale = tickAge !== null && tickAge > (tick?.trading ? 5 : 12)
  const phaseLabel = phase.note.includes('午间休市')
    ? '午间休市'
    : phase.name === 'IDLE'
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

      <span className="sb-chip structure-pill"
        title={`结构参考（reference_only，不是动作）：${structure.reasons.join(' / ')}`}>
        {structure.type}
        <small>结构参考</small>
      </span>

      <span className={`sb-chip tone-lamp ${market.tone}`}>
        结构基调 {TONE_LABEL[market.tone] ?? market.tone}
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

      <span
        className="sb-chip clickable"
        title={
          `${meta.source}；采集 ${clock(meta.collected_at)}`
          + (pulse ? `；脉冲 ${pulse.interval_s}s/次（seq ${pulse.seq}）` : '')
          + (uiAge !== null ? `；UI 最近刷新 ${uiAge}s 前` : '')
          + '；点击立即取数'
        }
        onClick={onRefresh}
        style={stale ? { color: 'var(--pending)', borderColor: 'rgba(245,181,61,.35)' } : undefined}
      >
        <span className={`quality-dot ${meta.quality === 'degraded' ? 'degraded' : ''}`} />
        {meta.quality === 'degraded' ? '降级缓存' : 'opentdx'}
        <span className="faint">{clock(meta.collected_at)}</span>
        {dataAge !== null && (
          <span className={stale ? '' : 'faint'} style={{ fontFamily: 'var(--mono)' }}>
            数据 {dataAge}s 前
          </span>
        )}
      </span>

      {['AUCTION', 'OPEN_VERIFY', 'INTRADAY_MONITOR', 'T_WINDOW'].includes(phase.name) && (
        <span className={`sb-chip auto-refresh${pulse?.lunch_break ? ' lunch' : ''}`}
          title={
            pulse?.lunch_break
              ? `午间休市降频：脉冲 ${pulse?.interval_s ?? 300}s/次（盘中 30s），且暂停 LLM 调用（阶段分析/叙述重算），13:00 自动恢复`
              : `后台数据脉冲自动刷新：竞价 20s / 开盘 30s / 盘中 30s（纯规则评估）；LLM 叙述按行情指纹重算，午休停用`
          }>
          <span className="dot live" />
          {pulse?.lunch_break ? `午休 ${pulse?.interval_s ?? 300}s` : '自动刷新'}
        </span>
      )}

      {/* D11-01：被吞掉的失败必须可见——否则分不清「规则说不做」和「代码坏了」 */}
      {pulse?.faults && pulse.faults.status === 'amber' && (
        <span
          className="sb-chip warn"
          title={
            '反复失败（被 except 接住、但已记账）：\n'
            + pulse.faults.loud.map((f) => `${f.scope} × ${f.count}`).join('\n')
            + '\n\n最近一条：' + (
              pulse.faults.recent.length > 0
                ? pulse.faults.recent[pulse.faults.recent.length - 1].message
                : '—'
            )
          }
          style={{ color: 'var(--pending)', borderColor: 'rgba(245,181,61,.45)' }}
        >
          <span className="dot" style={{ background: 'var(--pending)' }} />
          降级 <b>{pulse.faults.total}</b>
        </span>
      )}

      <span
        className="sb-chip"
        title={
          tick
            ? `逐笔层：seq ${tick.seq} · ${tick.t} · ${tick.quality}`
              + `（${tick.trading ? '交易中 1s' : '休市 5s'}）`
            : '逐笔层未启动'
        }
        style={tickStale ? { color: 'var(--pending)', borderColor: 'rgba(245,181,61,.35)' } : undefined}
      >
        <span className="dot" style={{ background: tick?.trading ? 'var(--up)' : 'var(--faint)' }} />
        逐笔 <b>{tick?.trading ? '1s' : '5s'}</b>
        {tickAge !== null && (
          <span className={tickStale ? '' : 'faint'} style={{ fontFamily: 'var(--mono)' }}>
            {tickAge}s 前
          </span>
        )}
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
          <span className="faint" style={{ fontSize: 12 }}>⚙</span>
        </span>
      )}

      <span className="sb-spacer" />

      {/* 区间通道数据覆盖（融合方案 C7 / G1）：分时不够时扫描会降级，必须让人看见 */}
      {ivCoverage && (
        <span
          className="sb-chip clickable"
          onClick={onOpenIvScan || (() => {})}
          title={
            `区间扫描：历史分时 ${ivCoverage.hdays_available}/${ivCoverage.hdays_required} 个交易日\n` +
            (ivCoverage.status === 'ok'
              ? '覆盖充足，同时点基线可用'
              : ivCoverage.status === 'backfilling'
                ? '回补进行中，基线样本会逐步成熟'
                : '覆盖不足：部分区间只能输出「待定」，不会猜')
          }
          style={ivCoverage.status === 'ok' ? undefined : {
            color: 'var(--pending)', borderColor: 'rgba(245,181,61,.3)',
            background: 'rgba(245,181,61,.06)',
          }}
        >
          区间数据 <b>{ivCoverage.hdays_available}</b>/{ivCoverage.hdays_required}
          {ivCoverage.status === 'backfilling' ? ' ⟳' : ''}
        </span>
      )}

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
        检查
      </button>

      <button className={`sb-btn ${refreshing ? 'busy' : ''}`} onClick={onRefresh}>
        <span className={refreshing ? 'spin' : ''}>↻</span> 取数
      </button>
    </header>
  )
}
