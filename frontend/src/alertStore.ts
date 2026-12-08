/**
 * 告警的"已读/已弹"持久化。
 *
 * ## 解决什么
 *
 * 旧实现把「首屏自动弹一次」记在内存变量 ``alertAutoShown`` 里，一刷新就重置
 * ——于是**每刷新一次页面，同一条告警就再弹一次**。用户反馈的正是这个。
 *
 * 另外：所有告警只取 `liveAlerts` 最后一条，没有历史可回顾，
 * 多条告警同时来的时候只能看到最后一条。
 *
 * ## 做法
 *
 * - ``seen``：已自动弹过的告警 id（跨刷新保留）。同一 id 永不再自动弹。
 * - ``history``：告警历史（跨刷新保留，最多 200 条），供"告警历史"面板回顾。
 *
 * 用 localStorage 而不是后端：告警是**客户端展示层**的状态，
 * 换台机器看到的不该是同一份"已读"标记；后端只负责产生告警。
 */

const SEEN_KEY = 'kagent.alerts.seen.v1'
const HISTORY_KEY = 'kagent.alerts.history.v1'
const MAX_SEEN = 500
const MAX_HISTORY = 200

export interface AlertHistoryItem {
  id: string
  level: string
  kind: string
  code: string
  name: string
  title: string
  subtitle: string
  why: string[]
  created_at: string
  confidence: number
  judgement_id?: string | null
  need_confirm?: boolean
  /** 首次进入本地的时刻（用于排序；后端 created_at 可能缺失/重复） */
  seenAt: number
  /** 是否已弹过 */
  popped: boolean
}

function readJSON<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

function writeJSON(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* 隐私模式/配额满：忽略，仅失去跨刷新记忆 */
  }
}

export function loadSeen(): Set<string> {
  const arr = readJSON<string[]>(SEEN_KEY, [])
  return new Set(Array.isArray(arr) ? arr : [])
}

export function markSeen(ids: string[]) {
  if (ids.length === 0) return
  const seen = loadSeen()
  let changed = false
  for (const id of ids) {
    if (id && !seen.has(id)) {
      seen.add(id)
      changed = true
    }
  }
  if (!changed) return
  const list = [...seen]
  writeJSON(SEEN_KEY, list.slice(-MAX_SEEN))
}

export function loadHistory(): AlertHistoryItem[] {
  const arr = readJSON<AlertHistoryItem[]>(HISTORY_KEY, [])
  return Array.isArray(arr) ? arr : []
}

/** 把新告警并入历史（按 id 去重，保留最新 200 条）。 */
export function pushHistory(items: AlertHistoryItem[]) {
  if (items.length === 0) return loadHistory()
  const map = new Map<string, AlertHistoryItem>()
  for (const it of loadHistory()) map.set(it.id, it)
  for (const it of items) {
    const prev = map.get(it.id)
    // 已存在时保留第一次的 seenAt / popped，只更新内容
    map.set(it.id, prev ? { ...it, seenAt: prev.seenAt, popped: prev.popped } : it)
  }
  const merged = [...map.values()].sort((a, b) => a.seenAt - b.seenAt).slice(-MAX_HISTORY)
  writeJSON(HISTORY_KEY, merged)
  return merged
}

export function markPopped(ids: string[]) {
  if (ids.length === 0) return
  const set = new Set(ids)
  const list = loadHistory().map((h) => (set.has(h.id) ? { ...h, popped: true } : h))
  writeJSON(HISTORY_KEY, list)
  markSeen(ids)
}

export function clearHistory() {
  try {
    window.localStorage.removeItem(HISTORY_KEY)
    window.localStorage.removeItem(SEEN_KEY)
  } catch {
    /* ignore */
  }
}