/**
 * 决策条（常驻顶栏下方）——全页唯一的主结论。
 *
 * 用户口径（D16-03）：结论要明确、意图要直白；先回答
 *   哪个交易日 → 做什么 → 为什么 → 什么会改变 → 权限 / 仓位。
 *
 * 三个轴必须分开：
 *   - 主结论 / 操作意图：空仓等待，不买 / 尽快退出 / 分批建仓 …（本组件的 stword）
 *   - 模式 / 权限：研究观察 · 自动分配暂停（method_guard；独立 badge，不当动作词）
 *   - 倾向 / 作用：偏空 / 偏多 / 背景（在判断卡里，由 judgeWords.tendencyOf 派生）
 *
 * 纯展示层：只翻译后端 action.playbook / slot_conclusion / 判断卡 falsify，
 * 不新增判定、不改阈值、不构成执行指令。
 */

import type { ActionPayload, Bootstrap, SlotConclusion } from '../types'

export type StanceTone = 'up' | 'cyan' | 'amber' | 'down'

export type Stance = {
  text: string
  tone: StanceTone
  line: string
}

const WEEKDAY = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function weekdayOf(date?: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || '')
  if (!m) return ''
  return WEEKDAY[new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))).getUTCDay()] ?? ''
}

function shortDate(date?: string): string {
  return date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date.slice(5) : (date || '')
}

/** 主结论词：直白的人话动词；research 权限另做 badge，不混进来。 */
export function deriveStance(
  playbook: ActionPayload['playbook'] | undefined,
  hasHoldings: boolean,
): Stance {
  const action = playbook?.action ?? 'CONFIRM_ONLY'
  const veto = Boolean(playbook?.gate?.veto_card)

  if (veto) {
    return hasHoldings
      ? { text: '尽快退出', tone: 'down', line: '判断闸门否决：不加仓，持仓按止损优先处理' }
      : { text: '空仓等待，不买', tone: 'amber', line: '判断闸门否决：下一交易日不买' }
  }
  switch (action) {
    case 'OPEN':
      return hasHoldings
        ? { text: '分批加仓', tone: 'up', line: '状态与门控都放行：按计划分批，单笔不超过上限' }
        : { text: '分批建仓', tone: 'up', line: '状态与门控都放行：按计划分批建仓，单笔不超过上限' }
    case 'SMALL':
      return hasHoldings
        ? { text: '小仓加仓', tone: 'up', line: '小仓试错：只在买点区间低吸，不追高' }
        : { text: '小仓试错', tone: 'up', line: '小仓试错：只在买点区间低吸，不追高' }
    case 'CONFIRM_ONLY':
      return hasHoldings
        ? { text: '持有等确认', tone: 'cyan', line: '只确认不加仓：已有持仓看住止损，新仓等确认' }
        : { text: '空仓等确认', tone: 'amber', line: '只确认不开新仓：等关键位确认后再动手' }
    case 'HOLD_ONLY':
      return hasHoldings
        ? { text: '只管理持仓', tone: 'cyan', line: '只管理持仓：不新开，按 MA20 / 止损位处理' }
        : { text: '空仓等待，不买', tone: 'amber', line: '无仓可管：下一交易日不买' }
    case 'NO_TRADE':
    default:
      return hasHoldings
        ? { text: '尽快退出', tone: 'down', line: '判定不宜参与：持仓优先离场，不等反抽' }
        : { text: '空仓等待，不买', tone: 'amber', line: '判定不宜参与：下一交易日不买' }
  }
}

type WhyItem = { k: string; v: string }

/** 首屏“为什么”只取 4 个宏观读数，来自后端 slot_conclusion.basis / numbers。 */
function deriveWhy(sc: SlotConclusion | null | undefined, pb: ActionPayload['playbook'] | undefined): WhyItem[] {
  const basis = sc?.basis ?? []
  const basisV = (k: string) => basis.find((b) => b.k === k)?.v
  const first = (v?: string) => (v || '').split(' · ')[0].trim()
  const num = (k: string): number | null => {
    const v = sc?.numbers?.[k]
    return typeof v === 'number' && Number.isFinite(v) ? v : null
  }
  if (sc) {
    const out: WhyItem[] = []
    const structure = first(basisV('结构参考'))
    const sentiment = first(basisV('情绪'))
    const liquidity = first(basisV('量能'))
    const up = num('up_ratio')
    if (structure) out.push({ k: '结构', v: structure })
    if (sentiment) out.push({ k: '情绪', v: sentiment })
    if (liquidity) out.push({ k: '量能', v: liquidity })
    if (up != null) out.push({ k: '上涨占比', v: `${Math.round(up * 100)}%` })
    if (out.length > 0) return out
  }
  if (!pb) return []
  const fallback: WhyItem[] = []
  if (pb.regime?.label) fallback.push({ k: '状态', v: pb.regime.label })
  if (pb.gate?.label) fallback.push({ k: '门控', v: pb.gate.label })
  return fallback
}

/**
 * “什么会改变”：只用判断卡自己的 falsify（主口径），不再引用旧 windows / verification 的冲突阈值。
 * 取最靠前的防守判断（优先已采信），用它的第一条证伪条件作为“反过来的信号”。
 */
function deriveChange(data: Bootstrap): { text: string; title: string; total: number } | null {
  const js = data.judgements ?? []
  const total = js.reduce((n, j) => n + (j.falsify?.length ?? 0) + (j.confirm?.length ?? 0), 0)
  const primary = js.find((j) => j.stance === 'DEFEND' && j.status === 'CONFIRMED')
    ?? js.find((j) => j.stance === 'DEFEND')
    ?? js[0]
  const raw = primary?.falsify?.[0]
  if (!raw) return total > 0 ? { text: `下一验证开始，共 ${total} 条确认 / 证伪点`, title: '', total } : null
  const text = raw.replace(/^\d{4}-\d{2}-\d{2}\s*/, '').trim()
  return { text: `${text} → 才重新评估`, title: primary?.title ?? '', total }
}

export function StanceBar({
  data,
  action,
  hasHoldings,
  holdingsCount,
  actionError,
  onRetry,
  reviewing = false,
  reviewingLabel,
  onReturnLive,
}: {
  data: Bootstrap
  action: ActionPayload | null
  hasHoldings: boolean
  holdingsCount?: number
  actionError?: string | null
  onRetry?: () => void
  /** 回看某个历史时段时：顶栏不再拿“最新决策”冒充当时结论 */
  reviewing?: boolean
  reviewingLabel?: string
  onReturnLive?: () => void
}) {
  const pb = action?.playbook
  if (reviewing) {
    return (
      <div className="stancebar decision-brief review-mode" role="region" aria-label="正在回看">
        <div className="db-row db-row1">
          <span className="sttag">正在回看</span>
          {reviewingLabel && <b className="db-review-title">{reviewingLabel}</b>}
          <span className="stline">当前显示该时段冻结报告；顶栏最新决策暂不显示，避免拿此刻充当当时。</span>
          <span className="grow" />
          {onReturnLive && (
            <button type="button" className="db-live-btn" onClick={onReturnLive}>返回实时</button>
          )}
        </div>
      </div>
    )
  }
  // action 还没回来时绝不能拿默认 CONFIRM_ONLY 冒充“主结论”。
  // 冷启动 /api/v2/action 实测可慢到 ~19s；数据回来之前不显示任何仓位建议。
  if (!pb) {
    return (
      <div className="stancebar loading" role="status" aria-live="polite" aria-busy={!actionError}>
        <span className="sttag">决策</span>
        <b className="stword">{actionError ? '暂不可用' : '加载中…'}</b>
        <span className="stline">
          {actionError
            ? '行动数据加载失败；数据回来之前不显示任何仓位建议。'
            : '正在加载决策与仓位纪律…'}
        </span>
        <span className="grow" />
        {actionError && onRetry && (
          <button type="button" className="icobtn wide" onClick={onRetry}>重试</button>
        )}
      </div>
    )
  }

  const s = deriveStance(pb, hasHoldings)
  const sc = action?.slot_conclusion ?? null
  const why = deriveWhy(sc, pb)
  const change = deriveChange(data)
  const nextDay = action?.next_trading_day
  const isNextDay = Boolean(nextDay && nextDay !== data.meta.trade_date)
  const scopeDate = isNextDay ? nextDay : data.meta.trade_date
  const scopeLabel = `${isNextDay ? '下一交易日' : '今日'} ${shortDate(scopeDate)}${weekdayOf(scopeDate) ? ` · ${weekdayOf(scopeDate)}` : ''}`

  const mgActive = Boolean(pb.method_guard?.active) || /研究观察|自动分配暂停/.test(pb.action_label || '')
  const permission = mgActive
    ? (pb.action_label || '研究观察 · 自动分配暂停')
    : pb.can_open_new
      ? `可开新仓 ${pb.new_positions?.count ?? 0} 只`
      : '不开新仓'

  const used = data.risk?.position_pct ?? 0
  const cap = pb.max_total ?? data.risk?.position_cap ?? 0
  const pctUsed = Math.min(100, Math.round((used / Math.max(cap, 0.0001)) * 100))
  const hCount = holdingsCount ?? (hasHoldings ? 1 : 0)

  return (
    <div className={`stancebar decision-brief ${s.tone}`} role="region" aria-label={isNextDay ? '下一交易日决策' : '今日决策'}>
      <div className="db-row db-row1">
        <span className="sttag db-scope">{scopeLabel}</span>
        <b className="stword" title={s.line}>{s.text}</b>
        {why.length > 0 ? (
          <span className="db-why" aria-label="为什么">
            {why.map((w) => (
              <span className="db-why-item" key={w.k}><i>{w.k}</i><b>{w.v}</b></span>
            ))}
          </span>
        ) : (
          <span className="stline">{s.line}</span>
        )}
        <span className="grow" />
        <span className={`db-perm${mgActive ? ' amber' : ''}`} title={pb.method_guard?.summary || '当前执行权限'}>
          {mgActive && <i aria-hidden="true">◇</i>}
          {permission}
        </span>
      </div>

      <div className="db-row db-row2">
        {change && (
          <span className="db-change" title={change.title ? `来自「${change.title}」的证伪条件` : undefined}>
            <span className="db-change-k">什么会改变</span>
            <span className="db-change-v">{change.text}</span>
            {mgActive && <span className="db-change-caveat">研究模式：仍不自动开仓</span>}
            {change.total > 0 && <span className="db-change-total">共 {change.total} 条要点 · 见下方验证与观察</span>}
          </span>
        )}
        <span className="grow" />
        <span className="stpos" title={`可用上限（playbook.max_total）${Math.round(cap * 100)}%；与顶栏的结构风控上限不是同一口径`}>
          <span className="k">仓位</span>
          <span className="bar"><i style={{ width: `${pctUsed}%` }} /></span>
          <b>{Math.round(used * 100)}%</b>
          <span className="faint">/ 执行日上限 {Math.round(cap * 100)}%</span>
        </span>
        <span className="stkv">可开新仓 {pb.can_open_new ? (pb.new_positions?.count ?? 0) : 0}</span>
        <span className="stkv">当前持仓 {hCount}</span>
      </div>
    </div>
  )
}
