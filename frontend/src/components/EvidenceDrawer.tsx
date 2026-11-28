/** 证据链抽屉 §8.3：右侧 480px，四 TAB（自动输入/LLM推理/规则命中/验证记录）。
 * 底部原始 JSON。验证记录带 chartRef 可点击跳转核验面板。 */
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
                  {bundle.inputs.map((inp, i) => (
                    <tr key={i} className={inp.derived ? 'derived-val' : inp.quality === 'warn' ? 'warn-val' : ''}>
                      <td>{inp.field}{inp.derived ? ' (derived)' : ''}</td>
                      <td>{inp.value}</td>
                      <td>{inp.collectedAt}</td>
                      <td style={{ fontSize: 11, color: '#5f6368' }}>{inp.source}</td>
                      <td className={inp.quality === 'ok' ? 'q-ok' : inp.quality === 'warn' ? 'q-warn' : 'q-bad'}>
                        {inp.quality}
                      </td>
                    </tr>
                  ))}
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
                    <div className="refs">引用输入：{s.inputRefs.join('、')}</div>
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
                <div key={v.nodeId} className="ev-verify" onClick={() => v.chartRef && onJump(v.chartRef.code, v.chartRef.time)}>
                  <span>{v.time}</span>
                  <span style={{ flex: 1 }}>{v.phase}</span>
                  <span>{v.badgeBefore} → {v.badgeAfter}</span>
                  {v.chartRef && <span className="chart-ref">📈 {v.chartRef.code} @ {v.chartRef.time}</span>}
                </div>
              ))}
              <div style={{ fontSize: 11, color: '#9aa0a6', marginTop: 8 }}>每条带 event_id 和徽章变更；点击跳转 K 线/分时</div>
            </div>
          )}
        </div>

        <div className="drawer-foot">
          <div style={{ marginBottom: 4, color: '#5f6368' }}>原始 JSON · {bundle.eventId}</div>
          <div className="raw-json">{bundle.rawJson}</div>
        </div>
      </div>
    </>
  )
}
