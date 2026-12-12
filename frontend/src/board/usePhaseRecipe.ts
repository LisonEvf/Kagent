/**
 * 时段引擎（PR3）：什么时间该盯什么，自动跳到那个视图。
 *
 * ## 为什么需要它
 *
 * 开盘前要看的是"计划 vs 实际"，竞价要看"全市场强弱分布"，盘中要看"板块个股对比"，
 * 尾盘要看"持仓还留不留"。如果每次都让用户自己去点三下，他会在最关键的 5 分钟里
 * 点鼠标。所以把「时段 → 视图档案」写成表，进页面时按当前时钟自动落位。
 *
 * ## ⚠️ 时段必须与后端 `session_phase()` 完全一致
 *
 * 曾经这里自己写了一套边界（09:15–09:30 就算竞价），结果**盘前 08:40 打开系统时
 * 前端认为"竞价中"、后端 `phase.name` 还是 `PREMARKET`**，时间轴高亮落在「竞价验证」，
 * 而竞价数据其实是昨天的 —— 用户看到的就是"还没到竞价时间却停在竞价栏"。
 *
 * 现在规则只有一条：**以后端 `phase.name` 为准**（`/api/v2/bootstrap` → `phase.name`）。
 * 前端自算只用于"后端没给 phase 时"的兜底，且边界逐条对照 `session_phase()`：
 *
 *   < 08:30      盘前（清晨）
 *   08:30–09:15  盘前
 *   09:15–09:30  竞价
 *   09:30–10:00  开盘 30 分钟
 *   10:00–11:30  盘中
 *   11:30–13:00  午休（沿用盘中视图）
 *   13:00–14:00  盘中
 *   14:00–14:57  尾盘
 *   14:57–15:00  收盘
 *   ≥15:00       盘后
 */

import { useEffect, useRef, useState } from 'react'
import type { Bootstrap } from '../types'
import { useFocus, type BoardComparison } from './useFocus'

export type PhaseKey = 'auction' | 'open30' | 'intraday' | 'tail' | 'close' | 'offhours'

export type Recipe = {
  key: PhaseKey
  /** 中文名，显示在焦点栏 */
  label: string
  /** 进页面时默认切到哪个对比 */
  comparison: BoardComparison
  /** 一句话解释"为什么现在看这个" */
  why: string
}

const LOCK_MS = 40 * 60 * 1000

/** 后端 phase.name → 前端 PhaseKey（唯一权威映射） */
const BACKEND_PHASE: Record<string, PhaseKey> = {
  AUCTION: 'auction',
  OPEN_VERIFY: 'open30',
  INTRADAY_MONITOR: 'intraday',
  T_WINDOW: 'tail',
  CLOSE_JOURNAL: 'close',
  AFTER_HOURS_REVIEW: 'offhours',
  PLAN_READY: 'offhours',
  PREMARKET: 'offhours',
  IDLE: 'offhours',
}

/** 时段档案表：改这里 = 改"什么时候该看什么" */
export const RECIPES: Record<PhaseKey, Recipe> = {
  auction: { key: 'auction', label: '竞价', comparison: 'sector', why: '全市场高开与涨停溢价，决定开不开仓' },
  open30: { key: 'open30', label: '开盘 30 分', comparison: 'sector', why: '判断卡 + 板块对比，看抱团是否延续' },
  intraday: { key: 'intraday', label: '盘中', comparison: 'sector', why: '判断卡 + 板块对比 + 持仓' },
  tail: { key: 'tail', label: '尾盘', comparison: 'sector', why: '持仓要不要减、留不留过夜' },
  close: { key: 'close', label: '收盘', comparison: 'sector', why: '明日计划 vs 今日实际' },
  offhours: { key: 'offhours', label: '盘前/盘后', comparison: 'sector', why: '明日计划 vs 今日实际' },
}

function hhmm(d: Date): string {
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/**
 * 按时钟判断时段（**兜底用**：后端给了 `phase.name` 就不用它）。
 * 边界与 `kagent/live/service.py::session_phase` 逐条对齐。
 */
export function phaseOf(now = new Date()): PhaseKey {
  if (now.getDay() === 0 || now.getDay() === 6) return 'offhours'
  const t = Number(hhmm(now).replace(':', ''))
  if (t < 830) return 'offhours'        // 08:30 前：清晨，未进盘前流程
  if (t < 915) return 'offhours'        // 08:30–09:15 盘前
  if (t < 930) return 'auction'         // 09:15–09:30 竞价
  if (t < 1000) return 'open30'
  if (t < 1130) return 'intraday'
  if (t < 1300) return 'intraday'       // 午休沿用盘中
  if (t < 1400) return 'intraday'
  if (t < 1457) return 'tail'
  if (t < 1500) return 'close'
  return 'offhours'
}

/** 后端 phase.name 优先，前端时钟兜底 */
export function resolvePhase(backendPhase: string | undefined, now = new Date()): PhaseKey {
  if (backendPhase && BACKEND_PHASE[backendPhase]) return BACKEND_PHASE[backendPhase]
  return phaseOf(now)
}

/**
 * 时段引擎 hook：返回当前档案、锁定状态，并负责在合适的时候自动切换视图。
 */
export function usePhaseRecipe(data?: Bootstrap | null) {
  const backendPhase = data?.phase?.name
  const [phase, setPhase] = useState<PhaseKey>(() => resolvePhase(backendPhase))
  const [lockedUntil, setLockedUntil] = useState(0)
  const reviewKey = useFocus((s) => s.reviewKey)
  const mode = useFocus((s) => s.mode)
  const setComparison = useFocus((s) => s.setComparison)

  // 后端 phase 变化（每 15s 轮询会带回新值）→ 立刻跟随；否则每分钟按时钟兜底
  useEffect(() => { setPhase(resolvePhase(backendPhase)) }, [backendPhase])
  useEffect(() => {
    const t = window.setInterval(() => setPhase(resolvePhase(backendPhase)), 30_000)
    return () => window.clearInterval(t)
  }, [backendPhase])

  /**
   * 自动跳的触发条件（曾经写错成 `comparison !== want`）：
   * 只要用户选的不是"这个时段的默认值"就会被强行改回去 —— 于是「判断卡」
   * 这类非档案页签一点就被弹回「板块对比」，看起来像页签坏了。
   *
   * 现在只在两种情况下自动落位：
   *   ① 时段发生变化（跨过 09:15 / 09:30 / 10:00 / 14:00 等边界）；
   *   ② 用户从未手动选过。
   */
  const lastPhase = useRef<PhaseKey | null>(null)
  const userPicked = useRef(false)

  useEffect(() => {
    if (reviewKey) return
    if (mode === 'stock') return
    if (Date.now() < lockedUntil) return
    const phaseChanged = lastPhase.current !== phase
    lastPhase.current = phase
    if (!phaseChanged && userPicked.current) return
    // 只在"时段变了"或"用户还没选过"时落位；用户点过的页签不再被改写
    const want = RECIPES[phase].comparison
    const cur = useFocus.getState().comparison
    ;(window as unknown as { __focusDebug?: unknown }).__focusDebug = {
      phase, want, cur, phaseChanged, userPicked: userPicked.current,
    }
    if (cur !== want) setComparison(want)
  }, [phase, mode, lockedUntil, reviewKey, setComparison])

  /** 用户点页签时调用：记住"这是人选的"，并锁 40 分钟 */
  const noteUserPick = () => {
    userPicked.current = true
    setLockedUntil(Date.now() + LOCK_MS)
  }

  const unlocked = () => setLockedUntil(0)
  const locked = Date.now() < lockedUntil

  return {
    phase,
    recipe: RECIPES[phase],
    locked,
    lock: noteUserPick,
    unlock: unlocked,
    autoHint: reviewKey ? '回看中（自动跳已暂停）' : `${RECIPES[phase].label} · 默认${labelOf(RECIPES[phase].comparison)}`,
  }
}

function labelOf(c: BoardComparison): string {
  return c === 'deck' ? '判断卡' : c === 'sector' ? '板块对比' : c === 'index' ? '大盘' : '资金流'
}