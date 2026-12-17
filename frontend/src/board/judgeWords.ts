/**
 * 判断的"动作词"：全站唯一的一套说法。
 *
 * 之前同一件事有三种写法（卡片写「挂起」、playbook 写「只做确认」、
 * 风控写「防守」），用户要在脑子里做一次翻译。这里定死 5 个词：
 *
 *   准备动手 / 准备撤退 / 观望·待确认 / 只做确认 / 不参与
 *
 * 映射是**纯展示逻辑**（前端按 stance + status + confidence 翻译），
 * 不改变后端任何判定与徽章写入规则。
 */

import type { Judgement } from '../types'

export type WordTone = 'up' | 'down' | 'amber' | 'cyan' | 'violet'

export interface ActionWord {
  text: string
  tone: WordTone
  /** 给 hover 卡用的一句话解释 */
  hint: string
}

export function actionWord(
  j: Pick<Judgement, 'status' | 'stance' | 'confidence'>,
  opts: { confirmOnly?: boolean } = {},
): ActionWord {
  if (j.status === 'CONFIRMED') return { text: '已采信', tone: 'cyan', hint: '下一交易日验证已通过' }
  if (j.status === 'FALSIFIED') return { text: '已证伪', tone: 'down', hint: '已由验证链判定失效' }
  if (opts.confirmOnly) return { text: '只做确认', tone: 'cyan', hint: '判定门槛 >=60% 已满足：不加仓，只确认已持有的' }
  if (j.stance === 'ATTACK' && j.confidence >= 0.6) return { text: '随时准备动手', tone: 'up', hint: '证据分过线，触发条件满足即可执行' }
  if (j.stance === 'DEFEND') return { text: '随时准备撤退', tone: 'down', hint: '结构或风控偏空，随时准备减仓/离场' }
  if (j.confidence < 0.5) return { text: '观望·待确认', tone: 'amber', hint: '证据分还不到出手阈值，等下一个验证点' }
  return { text: '观望', tone: 'violet', hint: '方向有分歧，等验证' }
}

/** 判断卡与判断条共用的颜色类名 */
export const TONE_CLASS: Record<WordTone, string> = {
  up: 'up', down: 'down', amber: 'amber', cyan: 'cyan', violet: 'violet',
}