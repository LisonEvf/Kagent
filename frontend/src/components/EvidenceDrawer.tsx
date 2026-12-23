/**
 * 证据链抽屉（plan §8.3 四 TAB）：自动输入 / LLM 推理 / 规则命中 / 验证记录。
 * 白盒要求：每个输入带采集时间、数据源、quality、derived；LLM 每步可追到字段名。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { EvidenceTab, IvHit, Judgement } from '../types'
import { evidenceScore, reliabilityOf, tendencyOf } from '../board/judgeWords'

const TABS: Array<{ id: EvidenceTab; label: string }> = [
  { id: 'input', label: '自动输入' },
  { id: 'llm', label: '推理链' },
  { id: 'rules', label: '规则命中' },
  { id: 'verify', label: '验证记录' },
  { id: 'iv', label: '区间扫描' },
]

export function EvidenceDrawer({
  judgement,
  tab,
  onTab,
  onClose,
  onDecide,
  onOpenChart,
}: {
  judgement: Judgement
  tab: EvidenceTab
  onTab: (t: EvidenceTab) => void
  onClose: () => void
  onDecide: (action: 'doubt') => void
  /** 打开该标的的分时分析（跳转） */
  onOpenChart?: (code: string) => void
}) {
  const [showRaw, setShowRaw] = useState(false)
  const [copied, setCopied] = useState(false)
  const panelRef = useRef<HTMLElement>(null)
  const returnFocusRef = useRef<HTMLElement | null>(null)
  const raw = useMemo(() => JSON.stringify(judgement, null, 2), [judgement])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  // 无障碍焦点：打开时把焦点移进抽屉，Tab / Shift+Tab 在抽屉内循环，关闭后回到触发按钮。
  useEffect(() => {
    const el = panelRef.current
    if (!el) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (previous) returnFocusRef.current = previous
    el.focus({ preventScroll: true })

    const focusables = () => Array.from(el.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )).filter((node) => node.getClientRects().length > 0)

    const onTab = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return
      const items = focusables()
      if (items.length === 0) { e.preventDefault(); return }
      const first = items[0]
      const last = items[items.length - 1]
      const activeEl = document.activeElement
      const idx = activeEl instanceof HTMLElement ? items.indexOf(activeEl) : -1
      if (idx === -1) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
      } else if (e.shiftKey && idx === 0) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && idx === items.length - 1) {
        e.preventDefault()
        first.focus()
      }
    }

    el.addEventListener('keydown', onTab)
    return () => {
      el.removeEventListener('keydown', onTab)
      const previousEl = returnFocusRef.current
      if (previousEl?.isConnected) previousEl.focus({ preventScroll: true })
    }
  }, [])

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(raw)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }

  const counts: Record<EvidenceTab, number> = {
    input: judgement.evidence.length,
    llm: judgement.breakdown.length + 1,
    rules: judgement.rules.length,
    verify: (judgement.verify_points?.length ?? 0) + judgement.falsify.length + judgement.confirm.length,
    // 区间扫描条数是异步查的（按标的跨 20 日），打开 TAB 时才加载，角标不预取
    iv: 0,
  }

  return (
    <>
      <div className="backdrop" onClick={onClose} />
      <aside
        ref={panelRef}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label="证据链"
        tabIndex={-1}
      >
        <div className="dr-head">
          <div className="ttl">
            <h3>{judgement.title}</h3>
            <div className="sub">
              <span>{judgement.agent}·{judgement.agent_role}</span>
              <span className="mono">{judgement.id}</span>
              <span className={`cf-status ${reliabilityOf(judgement.status).tone}`}>
                <i aria-hidden="true">{reliabilityOf(judgement.status).icon}</i>
                {reliabilityOf(judgement.status).label}
              </span>
              {judgement.status !== 'FALSIFIED' && (
                <span className={`evp-tend tend-${tendencyOf(judgement.stance).tone}`}>{tendencyOf(judgement.stance).label}</span>
              )}
              <span>证据分 <b>{evidenceScore(judgement).toFixed(2)}</b>（非概率）</span>
            </div>
          </div>
          <button className="dr-close" onClick={onClose} aria-label="关闭">×</button>
        </div>

        <div className="tabs">
          {TABS.map((t) => (
            <button key={t.id} className={`tab ${tab === t.id ? 'on' : ''}`} onClick={() => onTab(t.id)}>
              {t.label}<span className="n">{counts[t.id]}</span>
            </button>
          ))}
        </div>

        <div className="dr-body">
          {tab === 'input' && <InputTab j={judgement} />}
          {tab === 'llm' && <LlmTab j={judgement} />}
          {tab === 'rules' && <RulesTab j={judgement} />}
          {tab === 'verify' && <VerifyTab j={judgement} />}
          {tab === 'iv' && (
            <IvTab code={(judgement.codes && judgement.codes[0]) || ''} onOpenChart={onOpenChart} />
          )}

          {showRaw && (
            <div style={{ marginTop: 12 }}>
              <div className="faint" style={{ fontSize: 12, marginBottom: 4 }}>
                原始 JSON · {judgement.id}
              </div>
              <pre className="rawjson">{raw}</pre>
            </div>
          )}
        </div>

        <div className="dr-foot">
          <button className="jbtn" onClick={() => setShowRaw((v) => !v)}>
            {showRaw ? '收起原始 JSON' : '原始 JSON'}
          </button>
          <button className="jbtn" onClick={copy}>{copied ? '已复制' : '复制'}</button>
          <button className="jbtn" onClick={() => onDecide('doubt')}>标记存疑</button>
          <span style={{ marginLeft: 'auto' }}>
            缺证据不渲染徽章 · 资金流仅交叉验证
          </span>
        </div>
      </aside>
    </>
  )
}

function InputTab({ j }: { j: Judgement }) {
  return (
    <>
      <table className="ev-table">
        <thead>
          <tr>
            <th style={{ width: '26%' }}>字段</th>
            <th style={{ width: '31%' }}>值</th>
            <th style={{ width: '21%' }}>采集</th>
            <th>数据源 / 质量</th>
          </tr>
        </thead>
        <tbody>
          {j.evidence.map((e) => (
            <tr key={e.field}>
              <td className="field">{e.field}</td>
              <td className="val">
                {e.value}
                <div className="ev-why">{e.why}</div>
              </td>
              <td className="mono" style={{ fontSize: 12, color: 'var(--faint)', whiteSpace: 'normal' }}>
                {e.when}
              </td>
              <td>
                <div style={{ fontSize: 12, color: 'var(--dim)' }}>{e.source}</div>
                <div style={{ display: 'flex', gap: 4, marginTop: 3 }}>
                  <span className={`q-badge ${e.quality}`}>quality:{e.quality}</span>
                  {e.derived && <span className="q-badge derived">derived</span>}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="llm-meta">
        <b>白盒口径</b>：每行独立记录 source / collected_at / quality / derived；
        异常值（延迟 &gt;5s）标黄，派生值标灰。资金流字段仅用于交叉验证，不进入触发条件（plan §1.2-2）。
      </div>
    </>
  )
}

function LlmTab({ j }: { j: Judgement }) {
  const steps = j.breakdown.map((b, i) => ({
    i: i + 1,
    text: `${b.label}：${b.note} → 归一分 ${b.score.toFixed(2)}，权重 ${Math.round(b.weight * 100)}%，`
      + `贡献 ${(b.score * b.weight).toFixed(3)}。`,
    refs: [j.why.refs[i] ?? j.why.refs[0] ?? ''],
  }))
  steps.push({
    i: steps.length + 1,
    text: `加权合成证据分 ${j.confidence.toFixed(3)}（历史同公式重算，见证据分曲线；不是概率）；`
      + `当前验证状态：${reliabilityOf(j.status).label}（${reliabilityOf(j.status).note}）；下一验证 ${j.next_check}。`,
    refs: ['confidence_history', 'verification'],
  })

  return (
    <>
      {steps.map((s) => (
        <div className="llm-step" key={s.i}>
          <div className="idx">{s.i}</div>
          <div>
            <div className="tx">{s.text}</div>
            <div className="rf">
              {s.refs.filter(Boolean).map((r) => <code key={r}>{r}</code>)}
            </div>
          </div>
        </div>
      ))}
      <div className="llm-meta">
        <div>
          <b>叙述来源</b>：
          {j.narrative_source === 'llm'
            ? `LLM 生成（${j.llm?.provider ?? '—'} · ${j.llm?.model ?? '—'}）`
            : '规则模板'}
        </div>
        <div>
          <b>prompt</b>：{j.llm?.prompt_id ?? 'P_JUDGE_02'} · {j.llm?.prompt_version ?? 'v1.0'}
          {j.llm?.latency_ms != null && <span> · {j.llm.latency_ms}ms</span>}
          {j.llm?.cached && <span> · 缓存命中</span>}
        </div>
        <div>
          <b>降级</b>：
          {j.fallback_used
            ? <span className="flag"> fallback_used=true{j.llm?.reason ? ` · ${j.llm.reason}` : ''}（数值与推理仍来自数据，不编造字段）</span>
            : ' 未触发'}
        </div>
        <div><b>校验</b>：schema · field_refs · forbidden_words · <b>数字白名单</b> · consistency</div>
        <div><b>边界</b>：LLM 不判定结构类型、不做阈值比较、不输出仓位数字；结构由规则引擎给出。</div>
        <div><b>何时</b>：{j.when.at} — {j.when.detail}</div>
        <div><b>如何计算</b>：{j.how.method}</div>
      </div>
    </>
  )
}

function RulesTab({ j }: { j: Judgement }) {
  return (
    <>
      {j.rules.map((r) => (
        <div className="rule-row" key={r.id}>
          <div className="rid">{r.id}</div>
          <span className={`res ${r.ok === true ? 'pass' : r.ok === false ? 'fail' : 'skip'}`}>
            {r.ok === true ? 'pass' : r.ok === false ? 'fail' : 'skip'}
          </span>
          <div className="dt">{r.detail}</div>
        </div>
      ))}
      <div className="llm-meta">
        <b>规则引擎优先</b>：LLM 输出若与规则结论冲突，以规则为准并标 <code>conflict=true</code>（plan §16.1）。
        阈值变更需人工确认后生效。
      </div>
    </>
  )
}

function VerifyTab({ j }: { j: Judgement }) {
  const vp = j.verify_points ?? []
  const resultLabel = (r: string): string => (
    r === 'hit' ? '命中' : r === 'miss' ? '未命中' : r === 'unknown' ? '未到期/未知' : r
  )
  return (
    <>
      <div className="faint" style={{ fontSize: 12, marginBottom: 8 }}>
        下一验证 {j.next_check} · 已采信 = 当日全部确认点命中，不是次日已验证
      </div>
      {vp.length > 0 && (
        <div className="vstage">
          <div className="vh"><b>当日验证点</b><span className="faint">验证引擎 {j.status_since ? String(j.status_since).replace('T', ' ').slice(5, 16) : ''}</span></div>
          <div className="vb">
            {vp.map((p, i) => (
              <div className="vpoint" key={`${p.key || p.text}-${i}`}>
                <span className="st">{p.kind === 'falsify' ? '证伪' : '确认'}</span>
                <span>{p.text}</span>
                <span className="val">{resultLabel(String(p.result))}{p.actual != null ? ` · ${String(p.actual)}` : ''}</span>
              </div>
            ))}
          </div>
        </div>
      )}
      {j.falsify.length > 0 && (
        <div className="vstage">
          <div className="vh"><b>次日证伪</b><span className="faint">以判断卡为准</span></div>
          <div className="vb">
            {j.falsify.map((f, i) => (
              <div className="vpoint" key={`f-${i}`}><span className="st">证伪</span><span>{f}</span></div>
            ))}
          </div>
        </div>
      )}
      {j.confirm.length > 0 && (
        <div className="vstage">
          <div className="vh"><b>次日确认</b><span className="faint">以判断卡为准</span></div>
          <div className="vb">
            {j.confirm.map((c, i) => (
              <div className="vpoint" key={`c-${i}`}><span className="st">确认</span><span>{c}</span></div>
            ))}
          </div>
        </div>
      )}
      {vp.length === 0 && j.falsify.length === 0 && j.confirm.length === 0 && (
        <div className="cmp-empty">暂无验证清单</div>
      )}
      <div className="llm-meta">
        旧规则验证计划与判断卡阈值不一致时，以判断卡的 falsify / confirm 为准；
        徽章只由验证 Agent 写入；证伪不覆盖原卡，保留原结论。
      </div>
    </>
  )
}

/**
 * 区间扫描（融合方案 C5）：该标的在近 20 个交易日的区间命中历史。
 *
 * 与「规则命中」TAB 的区别：那个是**这张判断卡**引用了哪些规则；
 * 这个是该标的在 scanner 的 9 个区间里**被判定成什么**——不管本卡引没引用。
 */
function IvTab({ code, onOpenChart }: { code: string; onOpenChart?: (c: string) => void }) {
  const [rows, setRows] = useState<IvHit[] | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (!code) return
    let alive = true
    api.ivStock(code, 20)
      .then((r) => { if (alive) setRows(r.hits || []) })
      .catch((e) => { if (alive) { setErr(String(e)); setRows([]) } })
    return () => { alive = false }
  }, [code])

  if (!code) return <div className="vl-empty">这张卡没有绑定个股代码。</div>
  if (err) return <div className="iv-err">{err}</div>
  if (rows === null) return <div className="iv-dim">加载中…</div>
  if (rows.length === 0) {
    return (
      <div className="vl-empty">
        {code} 近 20 个交易日没有区间命中记录。
        <div className="iv-dim">也可能是这段时间区间扫描没跑（计算层未就绪），两者在「区间扫描 → 数据覆盖」里可以区分。</div>
      </div>
    )
  }
  return (
    <>
      <div className="faint" style={{ fontSize: 12, marginBottom: 8 }}>
        {code} · 近 20 个交易日 · {rows.length} 条 · 含未进入本卡决策的命中
        {onOpenChart && (
          <button
            className="sb-btn"
            style={{ marginLeft: 8 }}
            onClick={() => onOpenChart(code)}
            title="打开该标的的分时分析：周期切换 / 历史 / 量价筹码竞价 / 规则标注"
          >
            看分时 →
          </button>
        )}
      </div>
      <div className="iv-body">
        {rows.map((h, i) => (
          <div className="ivhit" key={`${h.hday}-${h.iv_idx}-${h.rule_id}-${i}`}>
            <div className="ivhit-row">
              <span className="ivhit-iv">{h.hday} {h.iv_code}</span>
              <span className={`ivdir ${h.direction}`}>{h.direction}</span>
              <span className="ivhit-rule">{h.rule_id || '向量快照'}</span>
              {h.rule_name ? <span className="ivhit-name">{h.rule_name}</span> : null}
              <span className="ivhit-str">z {h.z_pts === null ? '—' : h.z_pts.toFixed(2)}</span>
              <span className="ivhit-lvl">{h.evidence_level}</span>
              {h.entered_kagent ? <span className="ivhit-used">已进 Kagent</span> : null}
            </div>
          </div>
        ))}
      </div>
    </>
  )
}
