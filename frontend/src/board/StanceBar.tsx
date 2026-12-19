/**
 * 今日操作建议（常驻顶栏下方）：**持币观望 / 持股观望 / 尽快退出 / 积极建仓** + 仓位纪律。
 *
 * ## 为什么必须常驻
 *
 * 用户的原话是"之前对今日操作的判断和建议也不见了，是持币观望还是持股观望或是
 * 尽快退出、积极建仓，以及仓位管理都应当常驻"。这一条是整个看板**唯一要先看到的东西**：
 * 先确定"今天要不要动手"，再看图、看判断。
 *
 * ## 映射规则（纯展示层，不新增判定）
 *
 * 后端 `playbook` 已经给出 `action`（OPEN / SMALL / CONFIRM_ONLY / HOLD_ONLY / NO_TRADE）、
 * `can_open_new`、`max_total`、`new_positions` 与 `gate.verdict`。这里只把
 * **动作 + 是否有持仓**翻译成四个中文档位：
 *
 *   | playbook.action | 有持仓            | 空仓              |
 *   |---|---|---|
 *   | OPEN            | 积极建仓           | 积极建仓          |
 *   | SMALL           | 积极建仓（小仓）    | 积极建仓（小仓）   |
 *   | CONFIRM_ONLY    | 持股观望           | 持币观望          |
 *   | HOLD_ONLY       | 持股观望（只管理）  | 持币观望          |
 *   | NO_TRADE        | 尽快退出           | 持币观望          |
 *
 * 闸门否决（gate.veto_card 存在）时一律降级为「尽快退出」（有持仓）/「持币观望」（空仓）。
 */

import type { ActionPayload, Bootstrap } from '../types'

export type Stance = {
  text: '积极建仓' | '持股观望' | '持币观望' | '尽快退出'
  tone: 'up' | 'cyan' | 'amber' | 'down'
  line: string
}

export function deriveStance(
  playbook: ActionPayload['playbook'] | undefined,
  hasHoldings: boolean,
): Stance {
  const action = playbook?.action ?? 'CONFIRM_ONLY'
  const veto = Boolean(playbook?.gate?.veto_card)

  if (veto) {
    return hasHoldings
      ? { text: '尽快退出', tone: 'down', line: '判断闸门否决：不加仓，持仓按止损优先处理' }
      : { text: '持币观望', tone: 'amber', line: '判断闸门否决：今天不动手' }
  }
  switch (action) {
    case 'OPEN':
      return { text: '积极建仓', tone: 'up', line: '状态与门控都放行：按计划分批建仓，单笔不超过单票上限' }
    case 'SMALL':
      return { text: '积极建仓', tone: 'up', line: '小仓试错：只在买点区间低吸，不追高' }
    case 'CONFIRM_ONLY':
      return hasHoldings
        ? { text: '持股观望', tone: 'cyan', line: '只确认不加仓：已有持仓按住止损，新仓等确认' }
        : { text: '持币观望', tone: 'amber', line: '只确认不开新仓：等关键位确认后再动手' }
    case 'HOLD_ONLY':
      return hasHoldings
        ? { text: '持股观望', tone: 'cyan', line: '只管理持仓：不新开，按 MA20 / 止损位处理' }
        : { text: '持币观望', tone: 'amber', line: '无仓可管，今天休息' }
    case 'NO_TRADE':
    default:
      return hasHoldings
        ? { text: '尽快退出', tone: 'down', line: '判定不宜参与：持仓优先离场，不等反抽' }
        : { text: '持币观望', tone: 'amber', line: '判定不宜参与：今天不动手' }
  }
}

export function StanceBar({
  data,
  action,
  hasHoldings,
  actionError,
  onRetry,
}: {
  data: Bootstrap
  action: ActionPayload | null
  hasHoldings: boolean
  actionError?: string | null
  onRetry?: () => void
}) {
  const pb = action?.playbook
  // action 还没回来时绝不能拿默认 CONFIRM_ONLY 冒充“今日建议”。
  // 冷启动 /api/v2/action 实测可慢到 ~19s；旧代码在这段时间里显示
  // “只确认不开新仓 / 上限 60%”，而真实结果是 NO_TRADE / 上限 0%。
  if (!pb) {
    return (
      <div className="stancebar loading" role="status" aria-live="polite" aria-busy={!actionError}>
        <span className="sttag">今日建议</span>
        <b className="stword">{actionError ? '暂不可用' : '加载中…'}</b>
        <span className="stline">
          {actionError
            ? '行动数据加载失败；数据回来之前不显示任何仓位建议。'
            : '正在加载今日建议与仓位纪律…'}
        </span>
        <span className="grow" />
        {actionError && onRetry && (
          <button type="button" className="icobtn wide" onClick={onRetry}>重试</button>
        )}
      </div>
    )
  }
  const s = deriveStance(pb, hasHoldings)
  const used = data.risk?.position_pct ?? 0
  const cap = pb.max_total ?? data.risk?.position_cap ?? 0
  const single = pb.new_positions?.single_pct ?? 0
  const pctUsed = Math.min(100, Math.round((used / Math.max(cap, 0.0001)) * 100))

  return (
    <div className={`stancebar ${s.tone}`}>
      <span className="sttag">今日建议</span>
      <b className="stword">{s.text}</b>
      <span className="stline">{s.line}</span>
      <span className="grow" />

      {/* 仓位纪律：常驻，任何时候都能看到"用掉多少 / 还能开多少" */}
      <span className="stpos">
        <span className="k">仓位</span>
        <span className="bar"><i style={{ width: `${pctUsed}%` }} /></span>
        <b>{Math.round(used * 100)}%</b>
        <span className="faint" title="今日可用上限（playbook.max_total）；与顶栏的结构风控上限不是同一口径">/ 今日上限 {Math.round(cap * 100)}%</span>
      </span>
      <span className="stkv">单票 ≤{Math.round(single * 100)}%</span>
      <span className="stkv">{pb.can_open_new ? `最多开 ${pb.new_positions.count} 只` : '不新开'}</span>
    </div>
  )
}
