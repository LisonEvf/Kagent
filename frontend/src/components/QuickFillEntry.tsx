/**
 * 个股快速录入：在看盘面时直接把这笔成交记账，不用离开核验面板。
 *
 * ## 解决什么
 *
 * 原来成交回单只有「粘贴 CSV 批量导入」和「清空」。实际使用中最常发生的动作是：
 * **看着某只票的分时，刚成交了一笔，顺手记下来。** 为此切到行动台、打开 CSV 面板、
 * 手写一行再导入，代价太高；于是记账这件事就被跳过了——而回单是后续偏差分析、
 * 凯利估计的输入，漏记等于分析失真。
 *
 * ## 设计取舍
 *
 * - **代码和方向预填**：从当前核验面板的标的带过来，方向默认买入；
 * - **时间取当前**，但可改（补记昨天/上午的成交）；
 * - 回车即提交（价格/数量填好时），减少一次点击；
 * - 重复提交会被后端识别并**明确提示"已存在"**，而不是静默吞掉。
 */

import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'

function nowTime(): string {
  const d = new Date()
  // ⚠️ 只精确到**分钟**。成交时间秒级精度对回单没有意义，
  // 而把秒放进 key 会导致"同一笔记录提交两次"被视为两条不同记录
  // （每次提交时间戳都不同）——去重形同虚设，而这正是最容易重复录入的场景。
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function today(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export function QuickFillEntry({
  code,
  name,
  defaultPrice,
  onSaved,
}: {
  code: string
  name?: string
  /** 预填价格（当前价 / 计划价），可改 */
  defaultPrice?: number
  onSaved?: () => void
}) {
  const [date, setDate] = useState(today())
  const [side, setSide] = useState<'buy' | 'sell'>('buy')
  const [price, setPrice] = useState('')
  // A 股买入必须 100 股整数倍；默认给 100，省掉一次输入
  const [shares, setShares] = useState('100')
  const [time, setTime] = useState(nowTime())
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')

  // 换标的时重置价格预填（数量保留：同一账户常用同一手数）
  useEffect(() => {
    setPrice(defaultPrice && defaultPrice > 0 ? String(defaultPrice) : '')
    setMsg('')
    setErr('')
  }, [code, defaultPrice])

  const submit = useCallback(async () => {
    const p = Number(price)
    const s = Number(shares)
    if (!(p > 0)) { setErr('请填成交价'); return }
    if (!(s > 0) || !Number.isInteger(s)) { setErr('请填整数股数'); return }
    if (side === 'buy' && s < 100) { setErr('买入至少 100 股'); return }
    if (side === 'buy' && s % 100 !== 0) { setErr('买入数量必须是 100 的整数倍'); return }
    setBusy(true)
    setErr('')
    try {
      const r = await api.fillAddOne({
        date, code, side, price: p, shares: s, time, name, note: note || undefined,
      })
      setMsg(r.duplicate ? '这条成交已存在（未重复记账）' : '已记账')
      setNote('')
      setTime(nowTime())
      onSaved?.()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [date, code, side, price, shares, time, name, note, onSaved])

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void submit()
    }
  }

  return (
    <div className="qf" onKeyDown={onKeyDown}>
      <div className="qf-row">
        <span className="qf-code mono">{code}</span>
        <span className="qf-name">{name || ''}</span>
        <div className="qf-side">
          <button className={side === 'buy' ? 'on buy' : ''} onClick={() => setSide('buy')}>买入</button>
          <button className={side === 'sell' ? 'on sell' : ''} onClick={() => setSide('sell')}>卖出</button>
        </div>
        <input className="qf-in" type="date" value={date} onChange={(e) => setDate(e.target.value)}
          aria-label="成交日期" />
        <input className="qf-in mono" type="time" step="1" value={time}
          onChange={(e) => setTime(e.target.value)} aria-label="成交时间" />
      </div>
      <div className="qf-row">
        <input className="qf-in mono" placeholder="价格" inputMode="decimal"
          value={price} onChange={(e) => setPrice(e.target.value)} aria-label="成交价" />
        <input className="qf-in mono" placeholder="股数" inputMode="numeric"
          step={100} value={shares} onChange={(e) => setShares(e.target.value)}
          onFocus={() => { if (!shares) setShares('100') }} aria-label="成交数量" />
        <button className="qf-step" onClick={() => setShares(String(Math.max(100, (Number(shares) || 0) + 100)))} title="加 100 股">+100</button>
        <button className="qf-now" onClick={() => setTime(nowTime())} title="用当前时间">现在</button>
        <input className="qf-in qf-note" placeholder="备注（可选）"
          value={note} onChange={(e) => setNote(e.target.value)} aria-label="备注" />
        <button className="qf-submit" disabled={busy} onClick={() => void submit()}>
          {busy ? '记账中…' : '记账 ↵'}
        </button>
      </div>
      {msg && <div className="qf-msg">{msg}</div>}
      {err && <div className="qf-err">{err}</div>}
    </div>
  )
}