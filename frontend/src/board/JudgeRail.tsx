/**
 * 判断条（看板第三栏，270px）：全局判断的"一眼备份"。
 *
 * ## 和图上锚点的分工
 *
 * - **锚点**贴在图里，只在看那张图时才看得到，负责"这条判断现在指向哪个价位"；
 * - **判断条**常驻右栏，负责"现在一共有哪几条判断、几条在等验证、哪条变了"。
 *
 * 两者共用同一个动作词表（见 `actionWord`），避免出现"图上写着观望、
 * 列表里写着挂起"这种同一件事三种说法的情况。
 *
 * ## 为什么每行只给 32—40px
 *
 * 详细原因（WHEN/WHY/HOW、证据、证伪条件）全部在悬停卡里。
 * 卡片本体（`JudgementCard`）保持不动，PR4 会把它的详情部分抽成 popover 复用。
 */

import { useState } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { actionWord } from './judgeWords'

export function JudgeRail({
  data,
  onOpen,
}: {
  data: Bootstrap
  onOpen: (j: Judgement) => void
}) {
  const [sort, setSort] = useSort()
  const list = [...data.judgements].sort((a, b) =>
    sort === 'conf' ? b.confidence - a.confidence : a.next_check.localeCompare(b.next_check),
  )

  return (
    <>
      <div
        style={{
          display: 'flex', alignItems: 'center', gap: 4, padding: '4px 8px',
          borderBottom: '1px solid var(--line-soft)', fontSize: 10,
        }}
      >
        {(['conf', 'time'] as const).map((k) => (
          <button
            key={k}
            className={`navtab ${sort === k ? 'on' : 'dim'}`}
            style={{ height: 18, padding: '0 6px', fontSize: 10, pointerEvents: 'auto', cursor: 'pointer' }}
            onClick={() => setSort(k)}
          >
            {k === 'conf' ? '按置信' : '按时间'}
          </button>
        ))}
        <span className="grow" style={{ flex: 1 }} />
        <span className="faint" style={{ fontFamily: 'var(--mono)' }}>
          挂起 {data.judgements.filter((j) => j.status === 'SUSPENDED').length}
        </span>
      </div>
      {list.map((j) => {
        const w = actionWord(j)
        const delta = j.confidence_delta
        return (
          <div key={j.id} className={`jk3 ${w.tone}`} onClick={() => onOpen(j)} title={`${w.text} · ${w.hint}
${j.claim}`}>
            <span className="st" />
            <span className="tt">{j.title}</span>
            <span className="mm">
              <em>{w.text}</em>
              <span>{j.confidence.toFixed(2)}</span>
              {delta !== null && delta !== undefined && (
                <span className={delta >= 0 ? 'up' : 'down'}>
                  {delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}
                </span>
              )}
              <span style={{ marginLeft: 'auto' }}>{j.next_check?.slice(5, 16) ?? '—'}</span>
            </span>
          </div>
        )
      })}
      {data.judgements.length === 0 && (
        <div style={{ padding: 12, fontSize: 11, color: 'var(--faint)' }}>暂无判断</div>
      )}
    </>
  )
}

function useSort() {
  // 排序偏好不该跨刷新丢：和折叠状态一样存 localStorage
  const KEY = 'kagent.judgeSort.v1'
  const [v, setV] = useState<'conf' | 'time'>(() => {
    try {
      const raw = window.localStorage.getItem(KEY)
      return raw === 'time' ? 'time' : 'conf'
    } catch {
      return 'conf'
    }
  })
  const set = (next: 'conf' | 'time') => {
    setV(next)
    try { window.localStorage.setItem(KEY, next) } catch { /* 隐私模式忽略 */ }
  }
  return [v, set] as const
}