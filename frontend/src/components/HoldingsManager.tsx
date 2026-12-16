/**
 * 持仓管理：本地手工持仓的查看 / 录入 / 删除。
 *
 * Night Ledger v6 把旧的 ActionDesk 从主界面移走后，「录入持仓 / 删除」也
 * 一起丢了入口——后端 `/api/v2/holdings` 明明支持 DELETE，用户却找不到按钮。
 * 这里用原生 <dialog> 把这条管理路径接回看板：删除是两步确认，默认聚焦「取消」，
 * 避免误触；录入和删除后都会重新拉 action，持仓带 / 持仓处置随之刷新。
 *
 * 这里改的是「本地持仓」data/settings/holdings.json（供卖出侧计划使用），
 * 不是纸面账户的模拟成交。
 */

import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../api'
import { useStore } from '../store/useStore'
import { pct, toneOf } from '../format'
import '../holdings-manager.css'

const EMPTY_FORM = { code: '', cost: '', shares: '', bought_at: '' }

export function HoldingsManager({ onClose }: { onClose: () => void }) {
  const action = useStore((s) => s.action)
  const holdings = action?.holdings ?? []

  const dialogRef = useRef<HTMLDialogElement>(null)
  const [confirmCode, setConfirmCode] = useState('')
  const [busyCode, setBusyCode] = useState('')
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)
  const [err, setErr] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const d = dialogRef.current
    if (d && !d.open) d.showModal()
    return () => {
      if (d?.open) d.close()
    }
  }, [])

  const reload = async () => {
    const st = useStore.getState()
    await st.loadAction()
    await st.loadAuction()
  }

  const remove = async (code: string, name: string) => {
    setBusyCode(code)
    setErr('')
    setNotice('')
    try {
      await api.removeHolding(code)
      await reload()
      setConfirmCode('')
      setNotice(`已删除 ${name || code}（${code}）`)
      useStore.getState().notify(`已删除持仓 ${code}（仅本地）`)
    } catch (e: unknown) {
      setErr(`删除失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBusyCode('')
    }
  }

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const code = form.code.trim()
    const cost = Number(form.cost)
    const shares = Number(form.shares)
    if (!/^\d{6}$/.test(code)) { setErr('代码须为 6 位数字'); return }
    if (!(cost > 0)) { setErr('成本价须大于 0'); return }
    if (!Number.isInteger(shares) || shares <= 0) { setErr('股数须为正整数'); return }

    setSaving(true)
    setErr('')
    setNotice('')
    try {
      await api.addHolding({
        code, cost, shares,
        bought_at: form.bought_at || undefined,
      })
      await reload()
      setForm(EMPTY_FORM)
      setNotice(`已录入 ${code}（仅本地，不同步券商）`)
      useStore.getState().notify(`已录入持仓 ${code}（仅本地，不同步券商）`)
    } catch (e: unknown) {
      setErr(`录入失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setSaving(false)
    }
  }

  // StrictMode 会先跑一遍 effect cleanup（close() 会派发 close 事件）。若把原生
  // onClose 直接接到 setShowHoldings(false)，弹窗会刚开就被关掉：Esc（cancel）
  // 因此自己处理——阻止原生关闭，让父级卸载整个弹层。
  return (
    <dialog
      ref={dialogRef}
      className="hm-dialog"
      aria-labelledby="hm-title"
      aria-describedby="hm-desc"
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose() }}
    >
      <header className="hm-head">
        <div>
          <h1 id="hm-title">持仓管理</h1>
          <span className="hint">手工录入的本地持仓 · 用于持仓卖出侧，不接券商</span>
        </div>
        <button type="button" className="sb-btn hm-close" onClick={onClose} autoFocus>关闭</button>
      </header>

      <div className="hm-body">
        <p id="hm-desc" className="hm-note">
          这里是「录入持仓」——保存在 data/settings/holdings.json，仅本机有效；
          与「纸面账户」的模拟成交是两套账，互不影响。录错可随时删除。
        </p>

        {err && <div className="hm-msg bad" role="alert">{err}</div>}
        {notice && <div className="hm-msg ok" role="status">{notice}</div>}

        <section aria-labelledby="hm-list-title">
          <div className="hm-sec-h" id="hm-list-title">
            已录入持仓 <span className="faint">{holdings.length} 笔</span>
          </div>
          {holdings.length === 0 ? (
            <div className="hm-empty">当前没有持仓。录入后会出现在顶栏持仓带与卖出侧计划里。</div>
          ) : (
            <ul className="hm-list">
              {holdings.map((h) => (
                <li className="hm-row" key={h.code}>
                  <div className="hm-info">
                    <div className="hm-name">
                      <b>{h.name || h.code}</b>
                      <span className="faint mono">{h.code}</span>
                      {h.close > 0 && (
                        <span className={`hm-pnl mono ${toneOf(h.pnl_pct)}`}>{pct(h.pnl_pct)}</span>
                      )}
                    </div>
                    <div className="hm-meta faint mono">
                      {h.shares} 股 · 成本 {h.cost.toFixed(2)} · 现价 {h.close > 0 ? h.close.toFixed(2) : '—'}
                      {h.bought_at ? ` · 建仓 ${h.bought_at}` : ' · 未记建仓日'}
                    </div>
                  </div>
                  <div className="hm-actions">
                    {confirmCode === h.code ? (
                      <>
                        <span className="hm-confirm" role="status">确认删除？</span>
                        <button
                          type="button"
                          className="jbtn stop"
                          onClick={() => void remove(h.code, h.name)}
                          disabled={busyCode === h.code}
                        >{busyCode === h.code ? '删除中…' : '确认删除'}</button>
                        <button
                          type="button"
                          className="jbtn"
                          onClick={() => setConfirmCode('')}
                          disabled={busyCode === h.code}
                          autoFocus
                        >取消</button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="jbtn"
                        onClick={() => { setConfirmCode(h.code); setNotice(''); setErr('') }}
                        disabled={busyCode !== ''}
                        aria-label={`删除持仓 ${h.name || h.code} ${h.code}`}
                      >删除</button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="hm-add-title">
          <div className="hm-sec-h" id="hm-add-title">录入持仓 <span className="faint">新增 / 按代码覆盖</span></div>
          <form className="hm-form" onSubmit={(e) => void submit(e)} noValidate>
            <label className="hm-field hm-code">
              <span>代码</span>
              <input
                className="inp" inputMode="numeric" maxLength={6} placeholder="6 位代码"
                value={form.code}
                onChange={(e) => setForm({ ...form, code: e.target.value.replace(/\D/g, '').slice(0, 6) })}
              />
            </label>
            <label className="hm-field">
              <span>成本价</span>
              <input
                className="inp" type="number" min="0" step="0.01" placeholder="0.00"
                value={form.cost}
                onChange={(e) => setForm({ ...form, cost: e.target.value })}
              />
            </label>
            <label className="hm-field">
              <span>股数</span>
              <input
                className="inp" type="number" min="1" step="100" placeholder="100"
                value={form.shares}
                onChange={(e) => setForm({ ...form, shares: e.target.value })}
              />
            </label>
            <label className="hm-field">
              <span>建仓日（可选）</span>
              <input
                className="inp" type="date"
                value={form.bought_at}
                onChange={(e) => setForm({ ...form, bought_at: e.target.value })}
              />
            </label>
            <button type="submit" className="sb-btn primary hm-save" disabled={saving}>
              {saving ? '保存中…' : '保存持仓'}
            </button>
          </form>
          <div className="hm-hint faint">
            建仓日只用于 T+1 门控（当日建仓今日不可卖）；不填则视为未记录。
          </div>
        </section>
      </div>
    </dialog>
  )
}
