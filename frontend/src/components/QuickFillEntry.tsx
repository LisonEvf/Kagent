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
 * - 重复提交会被后端识别并**明确提示"已存在"**，而不是静默吞掉；
 * - **成功/重复都必须看得见**：以前保存后立刻 setFillOpen(false) 把表单连
 *   「已记账」提示一起卸掉，也没有刷新回单状态 —— 用户点完只看到表单消失，
 *   自然报「录入买卖未能录入成功」。现在保留表单与回执，并在下方列出本票
 *   最近成交（读回填的 key，同一份数据）；
 * - **行情刷新不能重写用户输入**：价格预填只在换标的 / 用户没改过价格时生效。
 *   此前 useEffect 依赖 defaultPrice，后台行情一更新就把手填的成交价改回去。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type FillRow as ApiFillRow } from '../api'
import { useStore } from '../store/useStore'
import { fillReceiptText, validateFillDraft } from './quickFillRules'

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
  onSaved?: (r: { duplicate: boolean; record?: ApiFillRow }) => void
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
  const [msgTone, setMsgTone] = useState<'ok' | 'warn'>('ok')
  const [err, setErr] = useState('')
  const [recent, setRecent] = useState<ApiFillRow[]>([])

  // 用户改过价格 / 时间后，行情刷新或重新聚焦不再覆盖输入。
  const priceEdited = useRef(false)
  const timeEdited = useRef(false)

  // 换标的时重置价格预填（数量保留：同一账户常用同一手数）
  useEffect(() => {
    priceEdited.current = false
    timeEdited.current = false
    setPrice(defaultPrice && defaultPrice > 0 ? String(defaultPrice) : '')
    setTime(nowTime())
    setMsg('')
    setErr('')
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在换标的时重置
  }, [code])

  // 行情 / 缓存晚到或刷新：只在用户还没动过价格时补预填。
  useEffect(() => {
    if (priceEdited.current) return
    setPrice((cur) => (cur && Number(cur) > 0 ? cur : defaultPrice && defaultPrice > 0 ? String(defaultPrice) : ''))
  }, [defaultPrice])

  // 本票最近成交（证明这笔已经落库）；读不到只是少了参考，不拦记账。
  const refreshRecent = useCallback(async () => {
    if (!code) { setRecent([]); return }
    try {
      const r = await api.fills()
      const mine = (r.items ?? []).filter((x) => x.code === code)
      setRecent(mine.slice(-3).reverse())
    } catch {
      /* 最近成交是辅助信息，失败不打断录入 */
    }
  }, [code])

  useEffect(() => { void refreshRecent() }, [refreshRecent, msg])

  const priceRef = useRef<HTMLInputElement>(null)
  const sharesRef = useRef<HTMLInputElement>(null)
  const dateRef = useRef<HTMLInputElement>(null)
  const timeRef = useRef<HTMLInputElement>(null)

  const submit = useCallback(async () => {
    const draftTime = timeEdited.current ? time : nowTime()
    const bad = validateFillDraft({ side, price, shares, date, time: draftTime })
    if (bad) {
      setErr(bad)
      setMsg('')
      // 提交失败把焦点送回出错的字段（键盘用户不用再摸回输入框）
      if (bad.includes('成交价')) priceRef.current?.focus()
      else if (bad.includes('数量') || bad.includes('股数')) sharesRef.current?.focus()
      else if (bad.includes('日期')) dateRef.current?.focus()
      else if (bad.includes('时间')) timeRef.current?.focus()
      return
    }
    setBusy(true)
    setErr('')
    try {
      const p = Number(price)
      const s = Number(shares)
      const r = await api.fillAddOne({
        date, code, side, price: p, shares: s, time: draftTime, name, note: note || undefined,
      })
      if (r.duplicate) {
        setMsgTone('warn')
        setMsg(`这条成交已存在（未重复记账）：${fillReceiptText({ side, code, name, price: p, shares: s, date, time: draftTime })}`)
      } else {
        setMsgTone('ok')
        setMsg(`已记账：${fillReceiptText({ side, code, name, price: p, shares: s, date, time: draftTime })}`)
        setNote('')
        setTime(nowTime())
        timeEdited.current = false
        // 刷新全局回单状态，别让"录进去了"只在当前这一次响应里成立
        const st = useStore.getState()
        void st.loadFills()
        void st.loadAction()
      }
      if (Array.isArray(r.items)) {
        setRecent(r.items.filter((x) => x.code === code).slice(-3).reverse())
      } else {
        void refreshRecent()
      }
      onSaved?.({ duplicate: Boolean(r.duplicate), record: r.record })
    } catch (e) {
      setMsg('')
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [date, code, side, price, shares, time, name, note, onSaved, refreshRecent])

  return (
    <form
      className="qf"
      noValidate
      onSubmit={(e) => { e.preventDefault(); void submit() }}
      onKeyDown={(e) => {
        // 输入框里 Enter = 提交；IME 选词时的 Enter 不是提交（中文备注最常踩这个坑）。
        // 焦点在按钮上时让浏览器按原生行为处理（卖出 / +100 / 现在 / 提交按钮各有各的）。
        if (e.key !== 'Enter') return
        if (!(e.target instanceof HTMLInputElement)) return
        if ((e.nativeEvent as KeyboardEvent).isComposing) return
        e.preventDefault()
        void submit()
      }}
    >
      <div className="qf-row">
        <span className="qf-code mono">{code}</span>
        <span className="qf-name">{name || ''}</span>
        <div className="qf-side" role="group" aria-label="买卖方向">
          <button type="button" className={side === 'buy' ? 'on buy' : ''} aria-pressed={side === 'buy'} onClick={() => setSide('buy')}>买入</button>
          <button type="button" className={side === 'sell' ? 'on sell' : ''} aria-pressed={side === 'sell'} onClick={() => setSide('sell')}>卖出</button>
        </div>
        <input ref={dateRef} name="date" className="qf-in" type="date" value={date} onChange={(e) => setDate(e.target.value)}
          aria-label="成交日期" aria-invalid={Boolean(err) && err.includes('日期')} />
        <input ref={timeRef} name="time" className="qf-in mono" type="time" step="1" value={time}
          onChange={(e) => { setTime(e.target.value); timeEdited.current = true }} aria-label="成交时间"
          aria-invalid={Boolean(err) && err.includes('时间')} />
      </div>
      <div className="qf-row">
        <input ref={priceRef} name="price" className="qf-in mono" placeholder="价格" inputMode="decimal"
          value={price} onChange={(e) => { setPrice(e.target.value); priceEdited.current = true }} aria-label="成交价"
          aria-invalid={Boolean(err) && err.includes('成交价')} />
        <input ref={sharesRef} name="shares" className="qf-in mono" placeholder="股数" inputMode="numeric"
          value={shares} onChange={(e) => setShares(e.target.value)}
          onFocus={() => { if (!shares) setShares('100') }} aria-label="成交数量"
          aria-invalid={Boolean(err) && (err.includes('数量') || err.includes('股数'))} />
        <button type="button" className="qf-step" onClick={() => setShares(String(Math.max(100, (Number(shares) || 0) + 100)))} title="加 100 股">+100</button>
        <button type="button" className="qf-now" onClick={() => { setTime(nowTime()); timeEdited.current = true }} title="用当前时间">现在</button>
        <input name="note" className="qf-in qf-note" placeholder="备注（可选）"
          value={note} onChange={(e) => setNote(e.target.value)} aria-label="备注" />
        <button type="submit" className="qf-submit" disabled={busy}>
          {busy ? '记账中…' : '记账 ↵'}
        </button>
      </div>
      {msg && (
        <div className={`qf-msg ${msgTone}`} role="status" aria-live="polite">{msg}</div>
      )}
      {err && <div className="qf-err" role="alert">{err}</div>}
      {recent.length > 0 && (
        <div className="qf-recent" aria-label="本票最近成交">
          <span className="qf-recent-h">本票最近成交</span>
          {recent.map((f) => (
            <span className="qf-recent-item" key={f.key ?? `${f.date}-${f.time ?? ''}-${f.side}-${f.price}-${f.shares}`}>
              <span className="faint">{String(f.date).slice(5)} {f.time || ''}</span>
              <b className={f.side === 'buy' ? 'up' : 'down'}>{f.side === 'buy' ? '买' : '卖'}</b>
              <span className="mono">{f.price} × {f.shares} 股</span>
            </span>
          ))}
        </div>
      )}
    </form>
  )
}
