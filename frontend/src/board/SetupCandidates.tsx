/**
 * 入场模板命中 / 同主线候选（D15-30）。
 *
 * 数据来自 `action.playbook.alternatives`：
 *   - `setups.items`  = 中军蓄势 / 回踩确认（RR≥2，已按 score 排序）
 *   - `items`         = 同主线 selection 候选（旧前端未展示）
 *   - `watch_only`    = 当前剧本不允许开仓 / 预算 0 → 只能观察，不是买入指令
 *
 * 全部是「候选」，不是买入信号：真正可买还要过盘中 entry_gate 7 闸 + 剧本预算。
 * 这些数字由后端纯规则给出，前端不做二次判断。
 */

import type { ActionPayload, CandidateRadarEvent, CandidateRadarItem } from '../types'
import { pct, toneOf } from '../format'
import { useFocus } from './useFocus'

type SetupItem = NonNullable<
  NonNullable<NonNullable<ActionPayload['playbook']>['alternatives']['setups']>['items']
>[number]
type AltItem = NonNullable<
  NonNullable<NonNullable<ActionPayload['playbook']>['alternatives']['items']>
>[number]

function openVolume(code: string, name: string) {
  useFocus.getState().openStock(code, name, 'analysis')
  // 分析页较长：从「量能结构」入口进来时直接滚到合并后的量能 section。
  const jump = (left: number) => {
    const el = document.getElementById('volume-structure')
    if (el) { el.scrollIntoView({ block: 'start' }); return }
    if (left > 0) window.setTimeout(() => jump(left - 1), 80)
  }
  window.setTimeout(() => jump(5), 60)
}

function SetupLine({ s, watchOnly, radar }: {
  s: SetupItem
  watchOnly: boolean
  radar?: CandidateRadarItem
}) {
  const zone = s.entry_zone?.length === 2
    ? `${s.entry_zone[0].toFixed(2)}–${s.entry_zone[1].toFixed(2)}`
    : s.entry.toFixed(2)
  const tradable = Boolean(s.actionability?.tradable && !s.actionability?.entry_unreachable)
  return (
    <div className="candline">
      <span className="nm">{s.name}</span>
      <span className="cd mono">{s.code}</span>
      <span className="kd">{s.kind}</span>
      <span className={`mono ${toneOf(s.chg)}`}>{pct(s.chg)}</span>
      <span className="mono rr">RR {s.risk_reward.toFixed(2)}</span>
      <span className="mono">买点 {zone}</span>
      <span className="mono">止损 {s.stop.toFixed(2)}</span>
      <span className="mono">目标 {s.target.toFixed(2)}</span>
      <span className="mono">分 {s.score.toFixed(0)}</span>
      {radar && (
        <span className={`radartag ${radar.zone_state}`} title={`候选雷达：${radar.zone_label}${radar.blocked ? '（剧本禁止）' : ''}`}>
          {radar.zone_label}
        </span>
      )}
      {radar?.is_new_today && <span className="radartag new">新进</span>}
      {radar?.blocked && <span className="radartag blocked">剧本禁止</span>}
      {radar?.allocated && (
        <span className="radartag allocated">已分配 {Math.round((radar.allocation_weight ?? 0) * 100)}%</span>
      )}
      {s.actionability && (
        <span className={`candtag ${watchOnly || !tradable ? 'warn' : 'ok'}`} title={s.actionability.label}>
          {watchOnly ? '观察' : s.actionability.label}
        </span>
      )}
      <button type="button" className="candlink" title="在个股页打开「量能结构」"
        onClick={() => openVolume(s.code, s.name)}>量能结构</button>
    </div>
  )
}

function AltLine({ a }: { a: AltItem }) {
  return (
    <div className="candline">
      <span className="nm">{a.name}</span>
      <span className="cd mono">{a.code}</span>
      <span className={`mono ${toneOf(a.chg)}`}>{pct(a.chg)}</span>
      <span className="mono">量比 {a.vol_ratio.toFixed(2)}</span>
      <span className="mono">分 {a.score.toFixed(0)}</span>
      <span className="faint cand-why">{a.reasons.slice(0, 2).join(' · ')}</span>
      <button type="button" className="candlink" title="在个股页打开「量能结构」"
        onClick={() => openVolume(a.code, a.name)}>量能结构</button>
    </div>
  )
}

export function SetupCandidates({
  action,
  limit = 6,
  showAlternatives = true,
}: {
  action: ActionPayload | null
  limit?: number
  showAlternatives?: boolean
}) {
  const alt = action?.playbook?.alternatives
  if (!alt) return null
  const setups = alt.setups?.items ?? []
  const alts = alt.items ?? []
  if (setups.length === 0 && alts.length === 0) return null
  const watchOnly = Boolean(alt.watch_only)
  const pb = action?.playbook
  const st = alt.setups
  const radar = action?.candidate_radar
  const radarByCode = new Map((radar?.items ?? []).map((x) => [x.code, x]))
  const radarEvents: CandidateRadarEvent[] = radar?.events ?? []
  const kinds = Object.entries(st?.by_kind ?? {}).map(([k, v]) => `${k} ${v}`).join(' · ')
  return (
    <div className="candblock">
      {setups.length > 0 && (
        <>
          <div className="candblock-h">
            <b>入场模板候选 · 雷达</b>
            <span className="faint">
              {kinds && `${kinds} · `}粗筛 {st?.coarse_n ?? '—'} · 精算 {st?.scanned_n ?? '—'}
              {' · '}命中 {st?.passed_n ?? setups.length}
              {radar && ` · 买点区 ${radar.summary.n_in_zone} · 接近 ${radar.summary.n_near_zone} · 新进 ${radar.summary.n_new_today}`}
              {watchOnly ? ' · 仅观察（当前不允许开仓）' : ' · RR≥2，仍需盘中确认'}
            </span>
          </div>
          {radar && (
            <div className={`radarbar${radar.blocked ? ' blocked' : ''}`}>
              <div className="radarbar-h">
                <span className="radar-dot" />
                <b>{radar.summary.headline}</b>
                <span className="faint">只读 · 独立于观察池/自选 · 不是买入建议</span>
                {radar.summary.n_allocated > 0 && (
                  <span className="faint">已分配 {radar.summary.n_allocated} 只 / 总权重 {Math.round((radar.summary.allocated_weight ?? 0) * 100)}%</span>
                )}
              </div>
              <div className="radarbar-sub">
                {radar.blocked_reason}
                {radar.observed_at ? ` · 观察于 ${radar.observed_at.slice(11, 19)}` : ' · 等待下一轮脉冲'}
                {radar.baseline_only ? ' · 首轮基线（不补发新进）' : ''}
              </div>
              {radarEvents.length > 0 && (
                <div className="radarevents">
                  {radarEvents.slice(-3).reverse().map((e, i) => (
                    <span key={`${e.at}-${e.code}-${e.kind}-${i}`} className={`radarevent ${e.kind}`}>
                      {e.at} {e.name} {e.message}{e.blocked ? ' · 剧本禁止' : ''}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
          {watchOnly && (
            <div className="cand-note">
              当前剧本「{pb?.action_label ?? pb?.action ?? '—'}」、总仓上限 {Math.round((pb?.max_total ?? 0) * 100)}%：
              以下只是候选，不是买入指令；要动手需等剧本转为允许开仓且盘中确认通过。
            </div>
          )}
          <div className="candlist">
            {setups.slice(0, limit).map((s) => (
              <SetupLine key={s.code} s={s} watchOnly={watchOnly} radar={radarByCode.get(s.code)} />
            ))}
          </div>
          {setups.length > limit && (
            <details className="candmore">
              <summary>展开全部 {setups.length} 只模板命中</summary>
              <div className="candlist">
                {setups.map((s) => (
                  <SetupLine key={`all-${s.code}`} s={s} watchOnly={watchOnly} radar={radarByCode.get(s.code)} />
                ))}
              </div>
            </details>
          )}
          {(st?.output_truncated_n ?? 0) > 0 && (
            <div className="cand-note">另有 {st?.output_truncated_n} 只命中未展示。</div>
          )}
        </>
      )}

      {showAlternatives && alts.length > 0 && (
        <>
          <div className="candblock-h" style={{ marginTop: setups.length > 0 ? 10 : 0 }}>
            <b>{watchOnly ? '同主线观察候选' : '同主线可购买候选'}</b>
            <span className="faint">{alt.basis}</span>
          </div>
          <div className="candlist">
            {alts.map((a) => <AltLine key={a.code} a={a} />)}
          </div>
        </>
      )}
    </div>
  )
}
