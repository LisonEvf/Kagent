/**
 * 卡片折叠状态（判断卡 / 决策卡共用）。
 *
 * ## 为什么要持久化
 *
 * 折叠是**工作习惯**，不是一次性动作：你习惯把「已证伪的卡」收起来、
 * 只盯挂起中的卡；刷新页面后如果又全展开，等于每次都要重新收一遍。
 *
 * 所以状态存 localStorage。但有一个例外必须处理——**默认展开**：
 * 用户从没见过的新卡不应该被上一轮的折叠习惯吞掉，否则"折叠过全部"之后
 * 新生成的判断会直接看不到。因此只对**用户显式折叠过**的卡记忆状态。
 *
 * ## 为什么用「按 id 记录」而不是「按位置」
 *
 * 判断卡 id 是稳定的（`J-2026xxxx-N`），位置不稳定（盘中会重新排序）。
 * 按位置记会导致折叠状态在排序变化后错位到别的卡上。
 */

import { useCallback, useEffect, useState } from 'react'

const STORAGE_KEY = 'kagent.collapsed.v1'

function read(): Record<string, boolean> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) return {}
    const obj = JSON.parse(raw) as unknown
    return obj && typeof obj === 'object' && !Array.isArray(obj)
      ? (obj as Record<string, boolean>)
      : {}
  } catch {
    return {}
  }
}

function write(map: Record<string, boolean>) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(map))
  } catch {
    /* 隐私模式 / 配额满：忽略，折叠仍在本会话生效 */
  }
}

export function useCollapse(scope: string) {
  const [map, setMap] = useState<Record<string, boolean>>(() => read())

  // 其他标签页改动时同步（多开窗口不至于状态分叉）
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_KEY) setMap(read())
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  const keyOf = useCallback((id: string) => `${scope}:${id}`, [scope])

  const isCollapsed = useCallback(
    (id: string) => Boolean(map[keyOf(id)]),
    [map, keyOf],
  )

  const toggle = useCallback((id: string) => {
    setMap((prev) => {
      const k = `${scope}:${id}`
      const next = { ...prev, [k]: !prev[k] }
      write(next)
      return next
    })
  }, [scope])

  /** 批量折叠/展开本 scope 下的全部卡片（"全部收起/展开"按钮用）。 */
  const setAll = useCallback((ids: string[], collapsed: boolean) => {
    setMap((prev) => {
      const next = { ...prev }
      for (const id of ids) next[`${scope}:${id}`] = collapsed
      write(next)
      return next
    })
  }, [scope])

  const anyCollapsed = useCallback(
    (ids: string[]) => ids.some((id) => Boolean(map[keyOf(id)])),
    [map, keyOf],
  )

  return { isCollapsed, toggle, setAll, anyCollapsed }
}