/**
 * 账户弹窗：显示机器码与 Sub2API 账户余额。
 *
 * 机器码就是 Sub2API API Key；本地同源 /cloud/v1/me 桥内部用机器码 Bearer
 * 读 /v1/usage；充值码兑换经本地桥调 Sub2API ``/v1/kagent/redeem``。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { CloudMe } from '../cloud'
import { cloudMachineCode, fetchCloudMe, redeemCloudCode } from '../cloud'

function fmt(n: number): string {
  return Math.max(0, Math.round(Number(n) || 0)).toLocaleString('en-US')
}

function fmtUsd(n: number): string {
  return (Number(n) || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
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
      const label = res.type === 'balance'
        ? `已到账 $${fmtUsd(res.value)}`
        : res.type === 'concurrency'
          ? `并发额度 +${fmt(res.value)}`
          : (res.message || '兑换成功')
      setNotice(label)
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
      aria-label="账户与余额"
      onClick={(e) => { if (e.target === e.currentTarget) onClose() }}
    >
      <div className="settings cloud-account" ref={panelRef} tabIndex={-1}>
        <div className="s-head">
          <div className="s-head-ident">
            <div className="s-title">
              <h3 id="cloud-account-title">账户与余额</h3>
              <div className="sub">
                Sub2API 机器码账户 · LLM 按用量扣账户余额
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
                  机器码就是 Sub2API API Key；管理员可在 Sub2API 后台按机器码账户充值。
                  也可以用管理员生成的兑换码直接兑换余额。重装/换机后机器码可能变化。
                  模型由后端分配，无需本地配置。
                </p>
              </section>

              <section className="cloud-block cloud-balance-row">
                <div>
                  <span className="cloud-k">可用余额</span>
                  <b>{fmtUsd(me.balance_usd)}</b>
                  <i>USD</i>
                </div>
                <div>
                  <span className="cloud-k">累计消耗</span>
                  <b>{fmt(me.used_tokens)}</b>
                  <i>tokens</i>
                </div>
              </section>

              <section className="cloud-block">
                <label className="cloud-k" htmlFor="cloud-redeem-code">兑换码</label>
                <div className="cloud-redeem-row">
                  <input
                    id="cloud-redeem-code"
                    className="inp"
                    value={code}
                    placeholder="输入 Sub2API 管理员生成的兑换码"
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
                    {busy ? '兑换中…' : '兑换余额'}
                  </button>
                </div>
                {notice && <p className="cloud-ok" role="status">{notice}</p>}
              </section>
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
