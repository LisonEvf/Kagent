/**
 * 整体判断（右栏 · 整天层面，D15-26）。
 *
 * 用户第 6 条：「判断条应该放**整天整体判断**，且内容可以再丰富一些，
 * 放不下就放在悬浮卡片中」。
 *
 * 所以右栏从「一行标题」升级为：
 *   - 主题标签（主线方向 / 情绪周期 / 流动性 / 大小盘风格 / 板块分化）
 *   - 动作词 + 证据分 + 当日变动
 *   - 标题 + claim 摘要（一行）
 *   - 下一验证时间
 *   - **悬停** → 悬浮卡片：完整 claim / why / 指标 / 证伪 / 下一验证
 *
 * 它只放「整天层面的整体判断」；当前时段的具体动作（持仓看空 / 建仓建议）
 * 在主图下方的 PhaseJudgement。点一行 = 打开证据链（onOpen）。
 */

import { useState } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { actionWord } from './judgeWords'

const SEQ_LABEL: Record<number, string> = {
  1: '主线方向', 2: '情绪周期', 3: '流动性', 4: '大小盘风格', 5: '板块分化',
}

const STATUS_LABEL: Record<string, string> = {
  SUSPENDED: '挂起', PENDING: '待定', REVISED: '已修正', CONFIRMED: '已采信', FALSIFIED: '已证伪',
}

export function JudgeRail({
  data,
  onOpen,
}: {
  data: Bootstrap
  onOpen: (j: Judgement) => void
}) {
  const [sort, setSort] = useSort()
  const [pop, setPop] = useState<{ id: string; top: number } | null>(null)
  const list = [...data.judgements].sort((a, b) =>
    sort === 'conf' ? b.confidence - a.confidence : a.next_check.localeCompare(b.next_check),
  )

  return (
    <>
      <div className="jr-bar">
        <div className="jr-sortgroup" role="group" aria-label="整体判断排序">
          {(['conf', 'time'] as const).map((k) => (
            <button
              key={k}
              type="button"
              className={`jr-sort ${sort === k ? 'on' : ''}`}
              aria-pressed={sort === k}
              onClick={() => setSort(k)}
            >
              {k === 'conf' ? '按证据分' : '按时间'}
            </button>
          ))}
        </div>
        <span className="grow" />
        <span className="jr-count">
          挂起 <b>{data.judgements.filter((j) => j.status === 'SUSPENDED').length}</b>
        </span>
      </div>

      {list.map((j) => {
        const w = actionWord(j)
        const delta = j.confidence_delta
        const isPop = pop?.id === j.id
        const openPop = (el: HTMLElement) => {
          const r = el.getBoundingClientRect()
          setPop({ id: j.id, top: Math.max(12, Math.min(window.innerHeight - 400, r.top - 8)) })
        }
        return (
          <div
            key={j.id}
            className={`jr-item ${w.tone}`}
            role="button"
            tabIndex={0}
            aria-expanded={isPop}
            aria-label={`${SEQ_LABEL[j.seq] ?? `判断 ${j.seq}`}，${w.text}，证据分 ${j.confidence.toFixed(2)}，${j.title}，${j.claim}，下一验证 ${j.next_check?.slice(5, 16) ?? '—'}`}
            onClick={() => onOpen(j)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onOpen(j)
              } else if (e.key === 'Escape') {
                setPop(null)
              }
            }}
            onMouseEnter={(e) => openPop(e.currentTarget)}
            onFocus={(e) => openPop(e.currentTarget)}
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                setPop((p) => (p?.id === j.id ? null : p))
              }
            }}
            onMouseLeave={() => setPop((p) => (p?.id === j.id ? null : p))}
          >
            <div className="jr-line1">
              <span className="jr-seq">{SEQ_LABEL[j.seq] ?? `判断 ${j.seq}`}</span>
              <span className={`jr-act ${w.tone}`}>{w.text}</span>
              <span className="grow" />
              <span className="jr-conf">{j.confidence.toFixed(2)}</span>
              {delta !== null && delta !== undefined && (
                <span className={`jr-delta ${delta >= 0 ? 'up' : 'down'}`}>
                  {delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}
                </span>
              )}
            </div>
            <div className="jr-title">{j.title}</div>
            <div className="jr-claim">{j.claim}</div>
            <div className="jr-meta">
              <span className={`jr-st ${w.tone}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
              <span>下一验证 {j.next_check?.slice(5, 16) ?? '—'}</span>
              <span className="grow" />
              <span className="jr-hint">悬停看全文 ↗</span>
            </div>

            {isPop && (
              <div
                className="jr-pop"
                style={{ top: pop.top }}
                onClick={(e) => { e.stopPropagation(); onOpen(j) }}
              >
                <div className="jr-pop-head">
                  <span className="jr-seq">{SEQ_LABEL[j.seq] ?? `判断 ${j.seq}`}</span>
                  <span className={`jr-act ${w.tone}`}>{w.text}</span>
                  <span className="jr-conf">{j.confidence.toFixed(2)}</span>
                  <span className="grow" />
                  <span className="faint">{j.agent}</span>
                </div>
                <div className="jr-pop-title">{j.title}</div>
                <div className="jr-pop-claim">{j.claim}</div>
                {j.why?.text && (
                  <div className="jr-pop-sec"><span className="k">为什么</span><span>{j.why.text}</span></div>
                )}
                {(j.metrics ?? []).length > 0 && (
                  <div className="jr-pop-metrics">
                    {j.metrics.slice(0, 6).map((m) => (
                      <span className="jr-pop-m" key={m.label}><i>{m.label}</i><b className={m.tone}>{m.value}</b></span>
                    ))}
                  </div>
                )}
                {(j.falsify ?? []).length > 0 && (
                  <div className="jr-pop-sec"><span className="k">证伪</span>
                    <span>{j.falsify.slice(0, 3).map((f) => <em className="jr-pop-f" key={f}>{f}</em>)}</span>
                  </div>
                )}
                <div className="jr-pop-foot">
                  <span>下一验证 {j.next_check?.slice(5, 16) ?? '—'}</span>
                  <span className="grow" />
                  <span>点击查看证据链 →</span>
                </div>
              </div>
            )}
          </div>
        )
      })}
      {data.judgements.length === 0 && (
        <div style={{ padding: 12, fontSize: 12.5, color: 'var(--faint)' }}>暂无判断</div>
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
