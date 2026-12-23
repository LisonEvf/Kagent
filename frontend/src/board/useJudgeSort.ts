/** 判断排序偏好：主区账本与右栏索引共用同一偏好（localStorage + 自定义事件）。 */

import { useEffect, useState } from 'react'

const KEY = 'kagent.judgeSort.v1'
const EVT = 'kagent:judge-sort'

function read(): 'conf' | 'time' {
  try {
    return window.localStorage.getItem(KEY) === 'time' ? 'time' : 'conf'
  } catch {
    return 'conf'
  }
}

export function useJudgeSort(): ['conf' | 'time', (next: 'conf' | 'time') => void] {
  const [v, setV] = useState<'conf' | 'time'>(() => read())

  useEffect(() => {
    const sync = () => setV(read())
    window.addEventListener(EVT, sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener(EVT, sync)
      window.removeEventListener('storage', sync)
    }
  }, [])

  const set = (next: 'conf' | 'time') => {
    try { window.localStorage.setItem(KEY, next) } catch { /* 隐私模式忽略 */ }
    window.dispatchEvent(new Event(EVT))
    setV(next)
  }
  return [v, set]
}
