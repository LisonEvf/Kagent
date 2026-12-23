/**
 * 判断的"动作词"：全站唯一的一套说法。
 *
 * 重要：**验证状态（status）与行动倾向（stance）是两根轴。**
 * 旧实现遇到 CONFIRMED 就直接 return「已采信」，把「随时准备撤退 / 观望·待确认 /
 * 观望」这些真正决定今天怎么做的词吞掉了，结果 5 条判断里只有挂起的那条有动作。
 * 现在 actionWord 只回答"倾向是什么"；状态由 reliabilityOf(status) 单独回答。
 *
 * 映射是**纯展示逻辑**（前端按 stance + 证据分阈值翻译），
 * 不改变后端任何判定与徽章写入规则。
 */

import type { Judgement, JudgementStatus } from '../types'

export type WordTone = 'up' | 'down' | 'amber' | 'cyan' | 'violet'

export interface ActionWord {
  text: string
  tone: WordTone
  /** 给 hover 卡用的一句话解释 */
  hint: string
}

/**
 * 行动倾向（观点层，次位）。
 * 不读取 status —— 已采信/待验证只影响"这条判断有多可信"，
 * 不改变 stance 本身表达的倾向。FALSIFIED 判断由 UI 单独收进已证伪组，
 * 不展示 actionWord。
 */
export function actionWord(
  j: Pick<Judgement, 'stance' | 'confidence'>,
  opts: { confirmOnly?: boolean } = {},
): ActionWord {
  if (opts.confirmOnly) {
    return { text: '只做确认', tone: 'cyan', hint: '门控只做确认：不加仓，只处理持仓' }
  }
  if (j.stance === 'ATTACK' && j.confidence >= 0.6) {
    return { text: '随时准备动手', tone: 'up', hint: '倾向偏多且证据分过线，触发条件满足即可执行' }
  }
  if (j.stance === 'DEFEND') {
    return { text: '随时准备撤退', tone: 'down', hint: '倾向防守：结构或风控偏空，按纪律处理持仓' }
  }
  if (j.confidence < 0.5) {
    return { text: '观望·待确认', tone: 'amber', hint: '倾向观察，证据分还不到出手阈值' }
  }
  return { text: '观望', tone: 'violet', hint: '方向有分歧，等验证' }
}

/** 判断卡与判断条共用的颜色类名 */
export const TONE_CLASS: Record<WordTone, string> = {
  up: 'up', down: 'down', amber: 'amber', cyan: 'cyan', violet: 'violet',
}

// ───────────────────────── 倾向 / 作用（读者先问的“所以呢”） ─────────────────────────

export type TendencyKey = 'bearish' | 'bullish' | 'background'
export type TendencyTone = 'down' | 'up' | 'neutral'

export interface TendencyInfo {
  key: TendencyKey
  /** 行/组上的词：偏空 / 偏多 / 背景 */
  label: string
  tone: TendencyTone
  /** 组头副标题：支持防守，不买 / 支持关注机会 / 不构成开仓理由 */
  note: string
  /** 行内“所以”：固定展示映射，不新增判断，不读取 status */
  soWhat: string
}

const TENDENCY: Record<TendencyKey, TendencyInfo> = {
  bearish: {
    key: 'bearish', label: '偏空', tone: 'down',
    note: '支持防守，不买', soWhat: '不买；反弹不追。',
  },
  bullish: {
    key: 'bullish', label: '偏多', tone: 'up',
    note: '支持关注机会', soWhat: '可关注；等买点 / 确认。',
  },
  background: {
    key: 'background', label: '背景', tone: 'neutral',
    note: '不构成开仓理由', soWhat: '不构成开仓理由。',
  },
}

export function tendencyOf(stance: string | null | undefined): TendencyInfo {
  if (stance === 'DEFEND') return TENDENCY.bearish
  if (stance === 'ATTACK') return TENDENCY.bullish
  return TENDENCY.background
}

export interface TendencyGroupView<T> {
  key: TendencyKey
  info: TendencyInfo
  items: T[]
}

const TENDENCY_ORDER: TendencyKey[] = ['bearish', 'bullish', 'background']
const STATUS_RANK: Record<ReliabilityGroup, number> = { confirmed: 0, pending: 1, falsified: 2 }

type Groupable = Pick<Judgement, 'status' | 'stance' | 'seq' | 'confidence' | 'next_check'> & { evidence_strength?: number | null }

/**
 * 判断卡主分组：按倾向（偏空 → 偏多 → 背景），不再按验证状态分组。
 *
 * 为什么：验证状态回答“这条有多可信”，读者先问的是“这条让我怎么做”。
 * 今天 `板块分化 0.68`（背景）原本排第一，`情绪退潮`（偏空、待验证）排最后；
 * 状态改为每行徽章，组内仍 已采信 → 待验证；已证伪单独列出，不进入“所以”分组。
 */
export function groupJudgementsByTendency<T extends Groupable>(
  list: T[],
  sort: 'conf' | 'time' = 'conf',
): { groups: TendencyGroupView<T>[]; falsified: T[] } {
  const buckets: Record<TendencyKey, T[]> = { bearish: [], bullish: [], background: [] }
  const falsified: T[] = []
  for (const j of list) {
    const rg = reliabilityOf(j.status).group
    if (rg === 'falsified') falsified.push(j)
    else buckets[tendencyOf(j.stance).key].push(j)
  }

  const byTime = (a: T, b: T) => (a.next_check || '').localeCompare(b.next_check || '')
  const byEvidence = (a: T, b: T) => evidenceScore(b) - evidenceScore(a)
  const liveSort = (a: T, b: T) => {
    const sr = STATUS_RANK[reliabilityOf(a.status).group] - STATUS_RANK[reliabilityOf(b.status).group]
    if (sr !== 0) return sr
    const d = sort === 'time' ? byTime(a, b) : byEvidence(a, b)
    return d !== 0 ? d : a.seq - b.seq
  }
  for (const k of TENDENCY_ORDER) buckets[k].sort(liveSort)
  falsified.sort((a, b) => {
    const d = sort === 'time' ? byTime(a, b) : byEvidence(a, b)
    return d !== 0 ? d : a.seq - b.seq
  })

  return {
    groups: TENDENCY_ORDER.filter((k) => buckets[k].length > 0).map((k) => ({
      key: k, info: TENDENCY[k], items: buckets[k],
    })),
    falsified,
  }
}

// ───────────────────────── 验证状态（事实层，主视觉） ─────────────────────────

export type ReliabilityGroup = 'confirmed' | 'pending' | 'falsified'
export type ReliabilityTone = 'confirmed' | 'pending' | 'falsified' | 'revised'

export interface ReliabilityInfo {
  /** 分到哪一组：已采信 → 待验证 → 已证伪 */
  group: ReliabilityGroup
  tone: ReliabilityTone
  label: string
  icon: string
  /** 组头说明：把"已采信"的边界写清楚，不让它冒充"次日已验证 / 历史命中率高" */
  note: string
}

const RELIABILITY: Record<JudgementStatus, ReliabilityInfo> = {
  CONFIRMED: {
    group: 'confirmed', tone: 'confirmed', label: '已采信', icon: '✓',
    note: '今日验证点全中 · 非次日已验证',
  },
  SUSPENDED: {
    group: 'pending', tone: 'pending', label: '待验证', icon: '○',
    note: '确认点尚未全中 · 等下一验证',
  },
  PENDING: {
    group: 'pending', tone: 'pending', label: '待验证', icon: '○',
    note: '确认点尚未全中 · 等下一验证',
  },
  REVISED: {
    group: 'pending', tone: 'revised', label: '已修正', icon: '↻',
    note: '原判断已修正 · 仍待验证',
  },
  FALSIFIED: {
    group: 'falsified', tone: 'falsified', label: '已证伪', icon: '×',
    note: '已被验证点证伪',
  },
}

const FALLBACK_RELIABILITY: ReliabilityInfo = {
  group: 'pending', tone: 'pending', label: '待验证', icon: '○',
  note: '验证状态未知',
}

export function reliabilityOf(status: JudgementStatus | string | undefined): ReliabilityInfo {
  return RELIABILITY[status as JudgementStatus] ?? FALLBACK_RELIABILITY
}

const GROUP_ORDER: ReliabilityGroup[] = ['confirmed', 'pending', 'falsified']

/** 证据分 = evidence_strength；旧字段 confidence 同值。不是概率，也不做 %。 */
export function evidenceScore(j: Pick<Judgement, 'confidence'> & { evidence_strength?: number | null }): number {
  const v = j.evidence_strength
  return typeof v === 'number' && Number.isFinite(v) ? v : j.confidence
}

export interface ReliabilityGroupView<T extends Pick<Judgement, 'status' | 'seq' | 'confidence' | 'next_check'> & { evidence_strength?: number | null }> {
  group: ReliabilityGroup
  info: ReliabilityInfo
  items: T[]
}

/**
 * 按验证状态分组；默认组内按证据分降序（可切按时间）。
 * **禁止跨状态按证据分混排**：0.44 的待验证不能排到 0.43 的已采信前面。
 * 已证伪组保留但排在最后；无条目时返回空数组由调用方决定是否显示。
 */
export function groupJudgements<T extends Pick<Judgement, 'status' | 'seq' | 'confidence' | 'next_check'> & { evidence_strength?: number | null }>(
  list: T[],
  sort: 'conf' | 'time' = 'conf',
): ReliabilityGroupView<T>[] {
  const buckets: Record<ReliabilityGroup, T[]> = { confirmed: [], pending: [], falsified: [] }
  for (const j of list) buckets[reliabilityOf(j.status).group].push(j)

  for (const g of GROUP_ORDER) {
    buckets[g].sort((a, b) => {
      if (sort === 'time') {
        const t = (a.next_check || '').localeCompare(b.next_check || '')
        if (t !== 0) return t
      }
      const d = evidenceScore(b) - evidenceScore(a)
      return d !== 0 ? d : a.seq - b.seq
    })
  }

  return GROUP_ORDER.filter((g) => buckets[g].length > 0).map((g) => {
    const first = buckets[g][0]
    return { group: g, info: reliabilityOf(first.status), items: buckets[g] }
  })
}

/** 供摘要卡/行内展示的证据分标签（始终保留原值，不截断） */
export function scoreText(j: Pick<Judgement, 'confidence'> & { evidence_strength?: number | null }): string {
  return evidenceScore(j).toFixed(2)
}
