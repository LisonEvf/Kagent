/**
 * 模型接入（LLM 设置弹窗）：像 DSH 一样在 UI 里选 provider / 填 base_url+key / 测试 / 保存即生效。
 * 只影响判断卡的叙述文本；结构、证据分、规则命中、风控不经过 LLM。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { IconSliders } from '../board/Icons'
import { useStore } from '../store/useStore'
import type { LlmConfigPayload, LlmPreset } from '../api'

interface Form {
  preset: string
  provider: string
  base_url: string
  api_key: string
  model: string
  gateway_url: string
  gateway_token: string
  temperature: number
  timeout_s: number
  max_tokens: number
  clearKey: boolean
}

const EMPTY: Form = {
  preset: 'offline', provider: 'offline', base_url: '', api_key: '', model: '',
  gateway_url: '', gateway_token: '', temperature: 0.2, timeout_s: 300, max_tokens: 16000,
  clearKey: false,
}

export function LlmSettings() {
  const settingsOpen = useStore((s) => s.settingsOpen)
  const cfg = useStore((s) => s.llmConfig)
  const presets = useStore((s) => s.llmPresets)
  const busy = useStore((s) => s.llmBusy)
  const test = useStore((s) => s.llmTest)
  const close = useStore((s) => s.closeSettings)
  const save = useStore((s) => s.saveLlm)
  const testConn = useStore((s) => s.testLlm)
  const models = useStore((s) => s.llmModels)
  const modelsBusy = useStore((s) => s.llmModelsBusy)
  const modelsError = useStore((s) => s.llmModelsError)
  const fetchModels = useStore((s) => s.fetchLlmModels)
  const reset = useStore((s) => s.resetLlm)

  const [form, setForm] = useState<Form>(EMPTY)
  const [showKey, setShowKey] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const panelRef = useRef<HTMLDivElement>(null)
  const outsideDownRef = useRef(false)

  useEffect(() => {
    if (!cfg) return
    const match = presets.find(
      (p) => p.provider === cfg.provider && (p.base_url === cfg.base_url || (!p.base_url && !cfg.base_url)),
    )
    setForm({
      preset: match?.id ?? 'custom',
      provider: cfg.provider,
      base_url: cfg.base_url,
      api_key: '',
      model: cfg.model,
      gateway_url: cfg.gateway_url,
      gateway_token: '',
      temperature: cfg.temperature,
      timeout_s: cfg.timeout_s,
      max_tokens: cfg.max_tokens,
      clearKey: false,
    })
    setShowKey(false)
  }, [cfg, presets])

  useEffect(() => {
    if (!settingsOpen) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [settingsOpen, close])

  // 打开时把焦点领进弹窗，Tab / Shift+Tab 不逃到背景；关闭后回到「模型」触发按钮。
  useEffect(() => {
    if (!settingsOpen) return
    const el = panelRef.current
    if (!el) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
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
      if (previous?.isConnected) previous.focus({ preventScroll: true })
    }
  }, [settingsOpen])

  const preset = useMemo(() => presets.find((p) => p.id === form.preset), [presets, form.preset])
  const isGateway = form.provider === 'gateway'
  const isOffline = form.provider === 'offline'

  if (!settingsOpen) return null

  const applyPreset = (p: LlmPreset) => {
    setForm((f) => ({
      ...f,
      preset: p.id,
      provider: p.provider,
      base_url: p.base_url || f.base_url,
      model: p.model || f.model,
    }))
  }

  const payload = (): LlmConfigPayload => ({
    provider: form.provider,
    base_url: form.base_url.trim(),
    api_key: form.api_key.trim(),
    clear_api_key: form.clearKey,
    model: form.model.trim(),
    gateway_url: form.gateway_url.trim(),
    gateway_token: form.gateway_token.trim(),
    temperature: form.temperature,
    timeout_s: form.timeout_s,
    max_tokens: form.max_tokens,
  })

  const statusLabel = cfg
    ? (cfg.provider === 'offline'
      ? '未接入（规则模板）'
      : `${cfg.provider} · ${cfg.model || '—'}${cfg.has_api_key ? ` · key ${cfg.api_key_masked}` : ''}`)
    : '加载中…'

  return (
    <>
      <div
        className="settings-wrap"
        role="dialog"
        aria-modal="true"
        aria-label="模型接入"
        aria-labelledby="llm-settings-title"
        aria-describedby="llm-settings-scope"
        onPointerDown={(e) => { outsideDownRef.current = e.target === e.currentTarget }}
        onClick={(e) => {
          if (outsideDownRef.current && e.target === e.currentTarget) close()
          outsideDownRef.current = false
        }}
      >
        <div className="settings" ref={panelRef} tabIndex={-1}>
          <div className="s-head">
            <div className="s-head-ident">
              <span className="s-mark" aria-hidden="true"><IconSliders size={18} /></span>
              <div className="s-title">
                <h3 id="llm-settings-title">模型接入</h3>
                <div className="sub">
                  当前：<b>{statusLabel}</b>
                  <span className={`src ${cfg?.source ?? ''}`}>
                    {cfg?.source === 'runtime' ? '运行时配置' : cfg?.source === 'env' ? '环境变量' : '默认'}
                  </span>
                </div>
              </div>
            </div>
            <button type="button" className="dr-close" onClick={close} aria-label="关闭">×</button>
          </div>

          <div className="s-scope" id="llm-settings-scope">
            <span className="s-scope-k">改动范围</span>
            <span>只改判断卡 5 个文本字段（标题 / 结论 / 何时 / 为何 / 如何）</span>
            <span className="s-scope-dot" aria-hidden="true">·</span>
            <span>结构、证据分、规则命中、风控不经过 LLM</span>
            <span className="s-scope-dot" aria-hidden="true">·</span>
            <span>失败自动回退规则模板</span>
          </div>

          <div className="s-body">
            <aside className="s-presets">
              <div className="s-label">服务商</div>
              {presets.map((p) => (
                <button key={p.id} type="button"
                  className={`s-preset ${form.preset === p.id ? 'on' : ''}`}
                  onClick={() => applyPreset(p)}>
                  <span>{p.name}</span>
                  {p.id === 'offline' && <i className="offline">不调用</i>}
                </button>
              ))}
            </aside>

            <div className="s-form">
              {isGateway ? (
                <>
                  <label className="fld">
                    <span>网关地址</span>
                    <input className="inp" value={form.gateway_url}
                      placeholder="http://127.0.0.1:8080"
                      onChange={(e) => setForm({ ...form, gateway_url: e.target.value })} />
                  </label>
                  <label className="fld">
                    <span>网关 Token</span>
                    <input className="inp" type="password" value={form.gateway_token}
                      placeholder={cfg?.gateway_token_set ? '已保存，留空保持不变' : '可留空'}
                      onChange={(e) => setForm({ ...form, gateway_token: e.target.value })} />
                  </label>
                </>
              ) : (
                <label className="fld">
                  <span>Base URL</span>
                  <input className="inp" value={form.base_url} disabled={isOffline}
                    placeholder="https://api.deepseek.com/v1"
                    onChange={(e) => setForm({ ...form, base_url: e.target.value, preset: 'custom' })} />
                </label>
              )}

              <label className="fld">
                <span>API Key</span>
                <div className="keyrow">
                  <input className="inp" value={form.api_key} disabled={isOffline}
                    type={showKey ? 'text' : 'password'}
                    placeholder={cfg?.has_api_key ? `已保存 ${cfg.api_key_masked}，留空保持不变` : 'sk-...'}
                    onChange={(e) => setForm({ ...form, api_key: e.target.value })} />
                  <button type="button" className="ghost" onClick={() => setShowKey((v) => !v)} disabled={isOffline}>
                    {showKey ? '隐藏' : '显示'}
                  </button>
                </div>
                {cfg?.has_api_key && !form.clearKey && (
                  <button type="button" className="link" onClick={() => setForm({ ...form, clearKey: true, api_key: '' })}>
                    清除已保存的 key
                  </button>
                )}
                {form.clearKey && <span className="warnline">保存后将清空 key</span>}
              </label>

              <div className="fld">
                <span>模型</span>
                <div className="modelrow">
                  <input className="inp" value={form.model} disabled={isOffline}
                    list="llm-models" placeholder={preset?.model || 'deepseek-chat'}
                    onChange={(e) => setForm({ ...form, model: e.target.value })} />
                  <button type="button" className="ghost" disabled={isOffline || busy || modelsBusy}
                    onClick={() => void fetchModels(payload())}
                    title="调用 /models 拉取服务端可用模型">
                    {modelsBusy ? '获取中…' : '获取可用模型'}
                  </button>
                </div>
                <datalist id="llm-models">
                  {(preset?.models ?? []).map((m) => <option key={m} value={m} />)}
                </datalist>
                {models.length > 0 && (
                  <div className="modelpick">
                    <div className="mp-hint">共 {models.length} 个可用模型（点击填入）</div>
                    <div className="mp-list">
                      {models.map((m) => (
                        <button key={m.id} type="button"
                          className={`mp-chip ${form.model === m.id ? 'on' : ''}`}
                          onClick={() => setForm({ ...form, model: m.id, preset: 'custom' })}>
                          {m.id}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {modelsError && <div className="warnline">获取失败：{modelsError}</div>}
              </div>

              <button type="button" className="link" onClick={() => setAdvanced((v) => !v)}>
                {advanced ? '收起高级参数' : '高级参数（温度 / 超时 / 输出上限）'}
              </button>
              {advanced && (
                <div className="adv">
                  <label className="fld">
                    <span>温度 {form.temperature.toFixed(1)}</span>
                    <input type="range" min={0} max={1} step={0.1} value={form.temperature}
                      onChange={(e) => setForm({ ...form, temperature: Number(e.target.value) })} />
                  </label>
                  <label className="fld">
                    <span>超时（秒）</span>
                    <input className="inp" type="number" min={3} max={600} value={form.timeout_s}
                      onChange={(e) => setForm({ ...form, timeout_s: Number(e.target.value) })} />
                  </label>
                  <label className="fld">
                    <span>输出上限 tokens</span>
                    <input className="inp" type="number" min={128} max={65536} step={64} value={form.max_tokens}
                      onChange={(e) => setForm({ ...form, max_tokens: Number(e.target.value) })} />
                  </label>
                </div>
              )}

              {test && (
                <div className={`testbox ${test.ok ? 'ok' : 'bad'}`}>
                  {test.ok ? (
                    <>
                      <b>连接成功</b> · {test.latency_ms}ms · {test.model}
                      {test.sample && <div className="sample">返回：{test.sample}</div>}
                    </>
                  ) : (
                    <>
                      <b>连接失败</b>
                      <div className="sample">{test.error}</div>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="s-foot">
            <button type="button" className="sb-btn" onClick={() => void reset()} disabled={busy}>恢复默认</button>
            <button type="button" className="sb-btn" onClick={() => void testConn(payload())} disabled={busy || isOffline}>
              {busy ? '处理中…' : '测试连接'}
            </button>
            <button type="button" className="sb-btn primary" disabled={busy || isOffline}
              onClick={async () => { if (await save(payload())) close() }}>
              保存并应用
            </button>
          </div>
        </div>
      </div>
    </>
  )
}
