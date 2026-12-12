/**
 * 用 ResizeObserver 量容器的真实像素尺寸，给 SVG 图表用。
 *
 * ## 为什么不是 100% 宽的自适应 SVG
 *
 * 早期几个 SVG 图用了 `width:100% + viewBox + preserveAspectRatio="none"`，
 * 在窄屏上会把线宽、文字一起拉伸变形（截图里字被压扁就是这么来的）。
 * 图表要"图随容器、字不随容器变"，必须拿到像素尺寸后自己算坐标。
 */
import { useEffect, useRef, useState } from 'react'

export function useSize<T extends HTMLElement>() {
  const ref = useRef<T | null>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver((entries) => {
      const r = entries[0]?.contentRect
      if (!r) return
      // 取整，避免亚像素抖动导致的重复渲染
      const w = Math.round(r.width)
      const h = Math.round(r.height)
      setSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }))
    })
    ro.observe(el)
    const r = el.getBoundingClientRect()
    setSize({ w: Math.round(r.width), h: Math.round(r.height) })
    return () => ro.disconnect()
  }, [])

  return { ref, ...size }
}