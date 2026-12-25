/**
 * 判断卡轮询对账。
 *
 * `/api/v2/judgements` 只返回轻量字段（置信度/状态/叙述等），不是完整卡；
 * 所以同一批 ID 可以做字段覆盖，但成员变化（新增/删除）必须交给
 * bootstrap 重新取完整卡，不能把半张卡拼进列表。
 */

import type { Judgement } from '../types'

export type JudgementUpdate = Partial<Judgement> & Pick<Judgement, 'id'>

export function reconcileJudgements(
  current: Judgement[],
  incoming: JudgementUpdate[],
): { judgements: Judgement[]; membershipChanged: boolean } {
  const currentIds = new Set(current.map((j) => j.id))
  const incomingById = new Map(incoming.map((j) => [j.id, j]))
  const incomingIds = new Set(incomingById.keys())
  const membershipChanged =
    currentIds.size !== incomingIds.size ||
    [...currentIds].some((id) => !incomingIds.has(id)) ||
    incoming.length !== incomingById.size

  if (membershipChanged) {
    return { judgements: current, membershipChanged: true }
  }

  return {
    judgements: current.map((card) => {
      // 轻量接口不返回的字段可能是 undefined：不能把完整卡原有字段擦掉。
      const update = Object.fromEntries(
        Object.entries(incomingById.get(card.id) ?? {}).filter(([, value]) => value !== undefined),
      )
      return { ...card, ...update, id: card.id }
    }),
    membershipChanged: false,
  }
}
