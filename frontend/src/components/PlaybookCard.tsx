/**
 * 今日决策卡（PlaybookCard）：行动台之前的第一句话——**今天做什么，开多大，能不能买到**。
 *
 * 回答的是「消息很全、但我不知道该做什么」这个问题。四段结构：
 *   ① 结论条：动作（开仓/小仓试错/只做确认/只处理持仓/不开新仓）+ 总仓上限 + 单票上限
 *   ② 为什么：市场状态（结构市 / 无主线轮动）+ 判断门控（哪张卡说了算）+ 仓位算式
 *   ③ 明天做什么：可执行标的（买点/止损/凯利仓位）+ 买不到的标的（谁拦的、为什么）
 *   ④ 替代与自检：龙头封死时的同主线候选 + 开盘前 checklist
 *
 * 所有数值都来自 /api/v2/action 的 playbook（后端纯规则计算），前端不做二次判断。
 */

import type { Playbook } from '../types'

const ACTION_TONE: Record<string, string> = {
  OPEN: 'attack',
  SMALL: 'observe',
  CONFIRM_ONLY: 'pending',
  HOLD_ONLY: 'defend',
  NO_TRADE: 'defend',
}

const REGIME_TONE: Record<string, string> = {
  STRUCTURE: 'attack',
  ROTATION: 'pending',
  TREND: 'observe',
  DEFENSE: 'defend',
  DATA_MISSING: 'pending',
}

const VERDICT_TONE: Record<string, string> = {
  OPEN: 'attack',
  CONFIRM_ONLY: 'pending',
  HOLD_ONLY: 'defend',
  CONFLICT: 'pending',
}

export function PlaybookCard({
  playbook,
  onOpenStock,
}: {
  playbook?: Playbook | null
  onOpenStock?: (code: string, name: string) => void
}) {
  if (!playbook) return null
  const pb = playbook
  const rg = pb.regime
  const gate = pb.gate
  const alts = pb.alternatives?.items ?? []
  const setups = pb.alternatives?.setups?.items ?? []
  const altWatchOnly = Boolean(pb.alternatives?.watch_only)

  return (
    <section className={`panel playbook tone-${ACTION_TONE[pb.action] ?? 'observe'}`}>
      <div className="panel-head">
        <h4>今日决策</h4>
        <span className="hint">
          先回答「做什么 · 开多大 · 能不能买到」，再往下看判断卡与计划
        </span>
      </div>

      <div className="pb-body">
        {/* ① 结论条 */}
        <div className="pb-hero">
          <div className={`pb-action ${ACTION_TONE[pb.action] ?? 'observe'}`}>
            <span className="lbl">今天</span>
            <b>{pb.action_label}</b>
            <span className="mode">· {pb.mode_label}</span>
          </div>
          <div className="pb-nums">
            <div><span>总仓上限</span><b className="mono">{Math.round(pb.max_total * 100)}%</b></div>
            <div><span>最多开</span><b className="mono">{pb.new_positions.count} 只</b></div>
            <div><span>单票</span><b className="mono">{Math.round(pb.new_positions.single_pct * 100)}%</b></div>
            <div>
              <span>可开新仓</span>
              <b className={pb.can_open_new ? 'ok' : 'no'}>{pb.can_open_new ? '是' : '否'}</b>
            </div>
          </div>
        </div>
        <p className="pb-headline">{pb.headline}</p>
        {pb.hysteresis_held && (
          <p className="pb-note">档位维持：仓位在分档边界附近波动，按上一档执行，避免一天内反复改主意。</p>
        )}

        {/* ①b 板块暴露（D11-08）：3 只同主线各 20% 等于一次 60% 的方向性下注 */}
        {(pb.sector_exposure ?? []).length > 0 && (
          <div className="pb-sec">
            <div className="pb-sec-t">
              板块暴露
              {(pb.sector_trims ?? []).length > 0 && <span className="pb-warn"> · 已按上限裁剪</span>}
            </div>
            <div className="pb-expo">
              {(pb.sector_exposure ?? []).map((g) => (
                <div className="pb-expo-row" key={g.group} title={(g.codes ?? []).join('、')}>
                  <span className="k">{g.label}</span>
                  <span className="bar"><i style={{ width: `${Math.min(100, g.weight * 100)}%` }} /></span>
                  <b className="mono">{Math.round(g.weight * 100)}%</b>
                </div>
              ))}
            </div>
            {(pb.sector_trims ?? []).length > 0 && (
              <ul className="pb-evidence">
                {(pb.sector_trims ?? []).slice(0, 3).map((t) => (
                  <li key={t.code}>{t.name}：{Math.round(t.before * 100)}% → {Math.round(t.after * 100)}%（{t.reason}）</li>
                ))}
              </ul>
            )}
          </div>
        )}

        {/* ② 为什么 */}
        <div className="pb-why">
          <div className={`pb-chip ${REGIME_TONE[rg.state] ?? 'observe'}`} title={rg.desc}>
            <span className="k">市场状态</span>
            <b>{rg.label}</b>
            <span className="mono">分 {rg.score >= 0 ? '+' : ''}{rg.score.toFixed(2)} · 证据分 {rg.confidence.toFixed(2)}</span>
          </div>
          <div className={`pb-chip ${VERDICT_TONE[gate.verdict] ?? 'observe'}`} title={gate.reason}>
            <span className="k">判断门控</span>
            <b>{gate.label}</b>
            <span className="mono">系数 ×{gate.factor.toFixed(2)}</span>
          </div>
          <div className="pb-gate-reason">{gate.reason}</div>
        </div>
        {rg.evidence.length > 0 && (
          <ul className="pb-evidence">
            {rg.evidence.slice(0, 4).map((e) => <li key={e}>{e}</li>)}
          </ul>
        )}

        {/* ③ 明天做什么 */}
        <div className="pb-sec">
          <div className="pb-sec-t">明天做什么</div>
          <ol className="pb-plan">
            {pb.next_day_plan.map((p) => <li key={p}>{p}</li>)}
          </ol>
        </div>

        {pb.blocked.length > 0 && (
          <div className="pb-sec">
            <div className="pb-sec-t bad">买不到的标的（不挂单、不追一字）</div>
            <div className="pb-blocked">
              {pb.blocked.map((b) => (
                <div className="pb-block" key={b.code}>
                  <b>{b.name}</b>
                  <span className="cd mono">{b.code}</span>
                  <span className={`lv ${b.level === 'SEALED' || b.level === 'ONE_WORD' ? 'stop' : 'warn'}`}>
                    {b.label}
                  </span>
                  <span className="why">{b.reason}</span>
                  {b.next_day_note && <span className="note">{b.next_day_note}</span>}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* ④ 入场模板命中 + 替代与自检 */}
        {setups.length > 0 && (
          <div className="pb-sec">
            <div className="pb-sec-t">
              入场模板命中
              <span className="faint">
                {Object.entries(pb.alternatives?.setups?.by_kind ?? {})
                  .map(([k, v]) => `${k} ${v}`).join(' · ')}
                {' · '}扫描 {pb.alternatives?.setups?.scanned_n ?? 0} 只
                {' · '}通过 {pb.alternatives?.setups?.passed_n ?? setups.length} 只
                {altWatchOnly
                  ? ' · 当前仅观察（不允许开仓）'
                  : ' · RR≥2，仍需盘中确认'}
              </span>
            </div>
            <div className="pb-alts">
              {setups.map((s) => (
                <button className="pb-alt" key={s.code}
                  onClick={() => onOpenStock?.(s.code, s.name)}>
                  <div className="row1">
                    <b>{s.name}</b>
                    <span className="cd mono">{s.code}</span>
                    <span className="faint">{s.kind}</span>
                    <span className={`ch mono ${s.chg >= 0 ? 'up' : 'down'}`}>
                      {s.chg >= 0 ? '+' : ''}{s.chg.toFixed(2)}%
                    </span>
                    <span className="score mono">{s.score.toFixed(0)}</span>
                  </div>
                  <div className="row2">
                    RR {s.risk_reward.toFixed(2)} · 买点 {s.entry.toFixed(2)} · 止损 {s.stop.toFixed(2)} · 目标 {s.target.toFixed(2)}
                    {s.actionability ? ` · ${s.actionability.label}` : ''}
                  </div>
                </button>
              ))}
            </div>
            {pb.alternatives?.setups?.note && (
              <div className="pb-reject">{pb.alternatives.setups.note}</div>
            )}
            {(pb.alternatives?.setups?.output_truncated_n ?? 0) > 0 && (
              <div className="pb-reject">
                另有 {pb.alternatives?.setups?.output_truncated_n} 只命中未展示
              </div>
            )}
          </div>
        )}

        {alts.length > 0 && (
          <div className="pb-sec">
            <div className="pb-sec-t">
              {altWatchOnly ? '同主线观察候选（当前剧本不允许开仓）' : '同主线可购买候选'}{' '}
              <span className="faint">{pb.alternatives?.basis}</span>
            </div>
            <div className="pb-alts">
              {alts.map((a) => (
                <button className="pb-alt" key={a.code}
                  onClick={() => onOpenStock?.(a.code, a.name)}>
                  <div className="row1">
                    <b>{a.name}</b>
                    <span className="cd mono">{a.code}</span>
                    <span className={`ch mono ${a.chg >= 0 ? 'up' : 'down'}`}>
                      {a.chg >= 0 ? '+' : ''}{a.chg.toFixed(2)}%
                    </span>
                    <span className="score mono">{a.score.toFixed(0)}</span>
                  </div>
                  <div className="row2">
                    {a.reasons.slice(0, 3).join(' · ')}
                  </div>
                </button>
              ))}
            </div>
            {pb.alternatives?.rejected_sample && pb.alternatives.rejected_sample.length > 0 && (
              <div className="pb-reject">
                被淘汰：{pb.alternatives.rejected_sample.join('；')}
              </div>
            )}
          </div>
        )}

        <div className="pb-sec">
          <div className="pb-sec-t">开盘前自检</div>
          <div className="pb-checklist">
            {pb.checklist.map((c, i) => (
              <div className="pb-check" key={`${c.phase}-${c.item}-${i}`}>
                <span className="ph">{c.phase}</span>
                <span className="it">{c.item}</span>
                <span className={`v mono ${c.state === 'pending' ? 'faint' : ''}`}>{c.value}</span>
                <span className="tg mono">{c.target}</span>
              </div>
            ))}
          </div>
        </div>

        {pb.gaps.length > 0 && (
          <div className="pb-gaps">
            {pb.gaps.map((g) => <span key={g}>⚠ {g}</span>)}
          </div>
        )}
      </div>
    </section>
  )
}