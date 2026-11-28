/** 证据链抽屉 §8.3：右侧 480px，四 TAB（自动输入/LLM推理/规则命中/验证记录）。
 * 底部原始 JSON。验证记录带 chartRef 可点击跳转核验面板。
 * E4 四小补：TAB2 引用可点（跳 input 并滚动）、TAB4 逐条带 event_id、
 * TAB1 采集延迟 &gt;5s 标黄、底部复制/存疑按钮。 */
import { useEffect, useRef, useState } from 'react'
import { useStore } from '../store/useStore'
import type { EvidenceTab } from '../types'
import type { EvidenceBundle } from '../types'

const TABS: { id: EvidenceTab; label: string }[] = [
  { id: 'input', label: '自动捕获输入' },
  { id: 'llm', label: 'LLM 推理' },
  { id: 'rules', label: '规则命中' },
  { id: 'verification', label: '验证记录' },
]

// E4：HH:MM:SS → 秒数，用于计算相邻采集时间间隔。
function timeToSeconds(t: string): number {
  const parts = t.split(':').map((p) => parseInt(p, 10))
  if (parts.length < 3 || parts.some((n) => Number.isNaN(n))) return NaN
  return parts[0] * 3600 + parts[1] * 60 + parts[2]
}

export function EvidenceDrawer({
  bundle,
  onClose,
  onJump,
}: {
  bundle: EvidenceBundle
  onClose: () => void
  onJump: (code: string, time: string) => void
}) {
  // E3：默认 TAB 由 store.evidenceTab 决定（点 ⚠️ 徽章开验证记录 TAB）。
  const evidenceTab = useStore((s) => s.evidenceTab)
  const [tab, setTab] = useState<EvidenceTab>(evidenceTab)
  useEffect(() => {
    setTab(evidenceTab)
  }, [evidenceTab])
  const closeRef = useRef<HTMLButtonElement>(null)

  // E4：点 TAB2 引用 → 切到 input TAB 并滚动到对应行。
  // 注意：手动切 TAB 只改本地 tab、不改 store.evidenceTab，故此处须显式 setTab('input')，
  // 否则 evidenceTab 本就为 'input' 时同步 effect 不触发、本地 tab 不会切回。
  const scrollToField = (field: string) => {
    useStore.getState().openEvidence(bundle, 'input')
    setTab('input')
    requestAnimationFrame(() => {
      const el = document.querySelector(`.ev-input tr[data-field="${field}"]`) as HTMLElement | null
      el?.scrollIntoView({ block: 'center' })
    })
  }

  // E4：复制原始 JSON 到剪贴板，带「已复制」反馈。
  const [copied, setCopied] = useState(false)
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(bundle.rawJson)
    } catch {
      // 部分环境剪贴板不可用：降级到临时 textarea。
      const ta = document.createElement('textarea')
      ta.value = bundle.rawJson
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      ta.remove()
    }
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1200)
  }

  // E4：存疑标记（本地态，点击翻转视觉状态）。
  const [flagged, setFlagged] = useState(false)

  // 焦点管理 + Esc 关闭（§6 焦点边界；native dialog 语义）
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null
    closeRef.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      prev?.focus()
    }
  }, [onClose])

  return (
    <>
      <div className="drawer-overlay" onClick={onClose} />
      <div className="drawer" aria-modal="true" aria-labelledby="ev-drawer-title" role="dialog">
        <div className="drawer-head">
          <span id="ev-drawer-title" className="title">证据链 · {bundle.agent}</span>
          <span style={{ flex: 1 }} />
          <span style={{ color: '#5f6368', fontSize: 12 }}>{bundle.conclusion}</span>
          <button ref={closeRef} className="close" onClick={onClose} aria-label="关闭证据抽屉">×</button>
        </div>

        <div className="drawer-tabs">
          {TABS.map((t) => (
            <div key={t.id} className={`tab ${tab === t.id ? 'active' : ''}`} onClick={() => setTab(t.id)}>
              {t.label}
            </div>
          ))}
        </div>

        <div className="drawer-body">
          {tab === 'input' && (
            <div className="ev-input" role="region" aria-label="自动捕获输入表" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th>字段</th>
                    <th>值</th>
                    <th>采集时间</th>
                    <th>数据源</th>
                    <th>quality</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.inputs.map((inp, i) => {
                    // E4：相邻采集间隔 &gt;5s 视为延迟，标黄（derived 优先标灰）。
                    const prev = i > 0 ? bundle.inputs[i - 1] : null
                    const delay = prev ? timeToSeconds(inp.collectedAt) - timeToSeconds(prev.collectedAt) : NaN
                    const delayed = Number.isFinite(delay) && delay > 5
                    const rowCls = inp.derived ? 'derived-val' : delayed ? 'delay-val' : inp.quality === 'warn' ? 'warn-val' : ''
                    return (
                      <tr key={i} className={rowCls} data-field={inp.field}>
                        <td>{inp.field}{inp.derived ? ' (derived)' : ''}</td>
                        <td>{inp.value}</td>
                        <td>{inp.collectedAt}</td>
                        <td style={{ fontSize: 11, color: '#5f6368' }}>{inp.source}</td>
                        <td className={inp.quality === 'ok' ? 'q-ok' : inp.quality === 'warn' ? 'q-warn' : 'q-bad'}>
                          {inp.quality}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              <div style={{ fontSize: 11, color: '#9aa0a6', padding: '4px 8px' }}>
                异常值高亮：延迟 &gt;5s 标黄，derived 标灰（§8.3）
              </div>
            </div>
          )}

          {tab === 'llm' && (
            <div>
              {bundle.llm.length === 0 ? (
                <div style={{ color: '#9aa0a6' }}>无 LLM 推理（纯规则判定）</div>
              ) : (
                bundle.llm.map((s) => (
                  <div key={s.idx} className="ev-llm-step">
                    <div>①{s.idx} {s.text}</div>
                    <div className="refs">引用输入：
                      {s.inputRefs.map((ref, j) => (
                        // E4：引用可点，点击跳 input TAB 并滚动到对应字段。
                        <span key={j} className="ref-link" onClick={() => scrollToField(ref)} title="跳转到输入">{ref}</span>
                      ))}
                    </div>
                    <div style={{ fontSize: 11, color: '#9aa0a6' }}>prompt_id: {s.promptId}</div>
                  </div>
                ))
              )}
            </div>
          )}

          {tab === 'rules' && (
            <div>
              {bundle.rules.map((r, i) => (
                <div key={i} className="ev-rule">
                  <span className="rid">{r.ruleId}</span>
                  <span>阈值：{r.threshold}</span>
                  <span style={{ marginLeft: 'auto' }} className={r.result === 'pass' ? 'res-pass' : r.result === 'fail' ? 'res-fail' : 'res-skip'}>
                    {r.result === 'pass' ? '通过' : r.result === 'fail' ? '失败' : '跳过'}
                  </span>
                  {r.flowNotTriggered && <span style={{ color: '#546e7a', fontSize: 11 }}>（资金流不进入触发条件）</span>}
                </div>
              ))}
            </div>
          )}

          {tab === 'verification' && (
            <div>
              {bundle.verification.map((v) => (
                // E4：逐条带 event_id；chartRef 可点跳转核验面板。
                <div key={v.nodeId} className="ev-verify" onClick={() => v.chartRef && onJump(v.chartRef.code, v.chartRef.time)}>
                  <span>{v.time}</span>
                  <span style={{ flex: 1 }}>{v.phase}</span>
                  <span>{v.badgeBefore} → {v.badgeAfter}</span>
                  <span className="ev-event-id">{v.eventId}</span>
                  {v.chartRef && <span className="chart-ref">📈 {v.chartRef.code} @ {v.chartRef.time}</span>}
                </div>
              ))}
              <div style={{ fontSize: 11, color: '#9aa0a6', marginTop: 8 }}>每条带 event_id 和徽章变更；点击跳转 K 线/分时</div>
            </div>
          )}
        </div>

        <div className="drawer-foot">
          <div className="drawer-actions">
            <button type="button" className="btn" onClick={handleCopy}>{copied ? '已复制 ✓' : '复制 JSON'}</button>
            <button type="button" className={`btn ${flagged ? 'btn-flagged' : ''}`} onClick={() => setFlagged((f) => !f)}>
              {flagged ? '已存疑 ⚠️' : '存疑'}
            </button>
          </div>
          <div style={{ marginBottom: 4, color: '#5f6368' }}>原始 JSON · {bundle.eventId}</div>
          <div className="raw-json">{bundle.rawJson}</div>
        </div>
      </div>
    </>
  )
}
