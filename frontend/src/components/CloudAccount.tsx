/**
 * 云端账户弹窗：显示机器码（充值凭据）与 Token 余额，用充值码兑换 Token。
 *
 * 只有在云端模式下才会从「更多」菜单打开（见 BoardApp 的 cloudAccount）。
 * 数据来自 /cloud/v1/me、/cloud/v1/usage、/cloud/v1/redeem（带 HttpOnly cookie）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { CloudMe, CloudUsageItem } from '../cloud'
import { cloudMachineCode, fetchCloudMe, fetchCloudUsage, redeemCloudCode } from '../cloud'

function fmt(n: number): string {
  return Math.max(0, Math.round(Number(n) || 0)).toLocaleString('en-US')
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    /* WebView2 在 http 下可能没有 clipboard API —— 回退 textarea */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.cssText = 'position:fixed;left:-999px;top:0;opacity:0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  } catch {
    return false
  }
}

export function CloudAccount({ onClose }: { onClose: () => void }) {
  const [me, setMe] = useState<CloudMe | null>(null)
  const [usage, setUsage] = useState<CloudUsageItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [copied, setCopied] = useState(false)
  const panelRef = useRef<HTMLDivElement>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const m = await fetchCloudMe()
      setMe(m)
      setUsage(await fetchCloudUsage(10))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    panelRef.current?.focus({ preventScroll: true })
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const doCopy = async () => {
    if (!me) return
    if (await copyText(me.machine_code)) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } else {
      setError('复制失败，请手动选中机器码复制')
    }
  }

  const doRedeem = async () => {
    const value = code.trim()
    if (!value || busy) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const res = await redeemCloudCode(value)
      setNotice(`已到账 ${fmt(res.added_tokens)} Token，当前余额 ${fmt(res.balance_tokens)} Token`)
      setCode('')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const fallbackCode = !me ? cloudMachineCode() : ''

  return (
    <div
      className="settings-wrap cloud-account-wrap"
      role="dialog"
      aria-modal="true"
      aria-label="账户与充值"
      onClick={(e) => { if (e.target === e.currentTarget) onClose() }}
    >
      <div className="settings cloud-account" ref={panelRef} tabIndex={-1}>
        <div className="s-head">
          <div className="s-head-ident">
            <div className="s-title">
              <h3 id="cloud-account-title">账户与充值</h3>
              <div className="sub">
                云端网关 · 机器码账户 · LLM 按 token 消耗扣余额
              </div>
            </div>
          </div>
          <button type="button" className="dr-close" onClick={onClose} aria-label="关闭">×</button>
        </div>

        <div className="s-body cloud-account-body">
          {loading && <p className="cloud-note">正在读取云端账户…</p>}
          {error && <p className="cloud-error" role="alert">{error}</p>}

          {me && (
            <>
              <section className="cloud-block">
                <div className="cloud-k">本机机器码</div>
                <div className="cloud-machine-row">
                  <code className="cloud-machine">{me.machine_code}</code>
                  <button type="button" className="cloud-btn" onClick={() => void doCopy()}>
                    {copied ? '已复制' : '复制'}
                  </button>
                </div>
                <p className="cloud-note">
                  把机器码发给管理员，即可按机器码充值 Token。重装/换机后机器码可能变化。
                </p>
              </section>

              <section className="cloud-block cloud-balance-row">
                <div>
                  <span className="cloud-k">可用余额</span>
                  <b>{fmt(me.balance_tokens)}</b>
                  <i>tokens</i>
                </div>
                <div>
                  <span className="cloud-k">累计消耗</span>
                  <b>{fmt(me.used_tokens)}</b>
                  <i>tokens</i>
                </div>
              </section>

              <section className="cloud-block">
                <label className="cloud-k" htmlFor="cloud-redeem-code">充值码</label>
                <div className="cloud-redeem-row">
                  <input
                    id="cloud-redeem-code"
                    className="inp"
                    value={code}
                    placeholder="RCH-XXXX-XXXX-XXXX-XXXX"
                    onChange={(e) => setCode(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') void doRedeem() }}
                    spellCheck={false}
                    autoComplete="off"
                  />
                  <button
                    type="button"
                    className="cloud-btn primary"
                    disabled={busy || !code.trim()}
                    onClick={() => void doRedeem()}
                  >
                    {busy ? '兑换中…' : '兑换 Token'}
                  </button>
                </div>
                {notice && <p className="cloud-ok" role="status">{notice}</p>}
              </section>

              {usage.length > 0 && (
                <section className="cloud-block">
                  <div className="cloud-k">最近 LLM 消耗</div>
                  <table className="cloud-usage">
                    <thead>
                      <tr><th>时间</th><th>模型</th><th>prompt</th><th>completion</th><th>合计</th></tr>
                    </thead>
                    <tbody>
                      {usage.map((u) => (
                        <tr key={u.id}>
                          <td title={u.ts}>{u.ts.replace('T', ' ').replace('Z', '').slice(5, 16)}</td>
                          <td title={u.provider}>{u.model || '—'}</td>
                          <td>{fmt(u.prompt_tokens)}</td>
                          <td>{fmt(u.completion_tokens)}</td>
                          <td><b>{fmt(u.total_tokens)}</b></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </section>
              )}
            </>
          )}

          {!me && !loading && fallbackCode && (
            <p className="cloud-note">本机机器码：<code>{fallbackCode}</code></p>
          )}
        </div>
      </div>
    </div>
  )
}
