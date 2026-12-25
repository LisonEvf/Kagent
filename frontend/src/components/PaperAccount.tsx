/**
 * 纸面账户（PaperAccount）：系统按剧本自动模拟成交，并把亏损**归因**成教训。
 *
 * 这一栏的核心不是盈亏数字，而是归因：
 *   - 「模式内亏损」——规则内允许的止损，**不该改参数**；
 *   - 「被盘中走势欺骗」——诱多/开板/冲高回落，**该收紧入场**；
 *   - 「执行偏差」——剧本说别开仓却买了，**该修纪律**；
 *   - 「运气」——缺数据，样本剔除。
 * 只按盈亏调参，会把正确的方法用错误的样本惩罚掉——所以这里永远显示归因，而不是只显示赚亏。
 *
 * 教训一律是**提案**（requires_human_confirm），不会自动改任何阈值。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import type { PaperAccount as PaperAccountPayload } from '../types'
import { pct, pctRaw, toneOf } from '../format'

const CAT_TONE: Record<string, string> = {
  PATTERN_LOSS: 'observe',
  DECEPTION: 'warn',
  EXECUTION_SLIP: 'bad',
  LUCK: 'faint',
}

export function PaperAccount({ onClose }: { onClose: () => void }) {
  const [acct, setAcct] = useState<PaperAccountPayload | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = async () => {
    try {
      const next = await api.paper()
      setAcct(next)
      setErr('')
    } catch (e: unknown) {
      setErr(String(e instanceof Error ? e.message : e))
    }
  }
  useEffect(() => { void load() }, [])

  const runNow = async () => {
    setBusy(true)
    setErr('')
    try {
      const res = await api.paperRun()
      if (!res.ok) throw new Error(res.reason || '纸面执行失败')
      await load()
    } catch (e: unknown) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const reset = async () => {
    if (!window.confirm('重置纸面账户？会清空全部模拟成交与已平仓记录（不影响真实数据）。')) return
    setBusy(true)
    setErr('')
    try {
      await api.paperReset()
      await load()
    } catch (e: unknown) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const st = acct?.stats
  const review = acct?.review
  const cats = review?.summary.by_category ?? {}
  const lessons = review?.lessons.lessons ?? []

  return (
    <div className="pa-wrap" aria-busy={busy}>
      <div className="pa-head">
        <div>
          <h4>纸面账户</h4>
          <span className="hint">
            系统按剧本自动模拟成交（不下单、不接券商）；亏损按归因分类，教训只出提案
          </span>
        </div>
        <div className="pa-head-right">
          {acct?.last_run && (
            <span className="faint">
              最近执行 {acct.last_run} · {acct.log[acct.log.length - 1]?.action ?? '—'}
            </span>
          )}
          <button type="button" className="sb-btn" disabled={busy} onClick={() => void runNow()}>
            {busy ? '执行中…' : '立即执行一次'}
          </button>
          <button type="button" className="sb-btn" disabled={busy} onClick={() => void reset()}>重置</button>
          <button type="button" className="sb-btn primary" onClick={onClose}>返回历史</button>
        </div>
      </div>

      {err && <div className="hist-err" role="alert">{err}</div>}
      {acct?.state_warning && (
        <div className="hist-err" role="status">{acct.state_warning}</div>
      )}

      {/* 一句话解释：为什么（没）买——不让用户自己从规则里反推 */}
      {acct?.why_idle?.text && (
        <div className={`pa-why ${acct.why_idle.blocked ? 'blocked' : 'ready'}`}>
          <b>{acct.why_idle.tag ?? (acct.why_idle.blocked ? '当前不买' : '当前可买')}</b>
          <span>{acct.why_idle.text}</span>
          {acct.why_idle.code === 'PLAYBOOK_FORBID' && (
            <em>这不是故障：剧本的判断现在就是「别动」</em>
          )}
        </div>
      )}

      {!acct && !err && <div className="hist-empty">加载中…</div>}

      {st && (
        <div className="pa-stats">
          <div className="hs">
            <span className="k">权益</span>
            <b className="mono">{st.equity.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}</b>
            <span className="s">初始 {st.initial_cash.toLocaleString('zh-CN')}</span>
          </div>
          <div className="hs">
            <span className="k">总收益</span>
            <b className={`mono ${toneOf(st.total_return_pct)}`}>{pct(st.total_return_pct)}</b>
            <span className="s">已实现 {st.realized_pnl.toFixed(0)} · 浮盈 {st.unrealized_pnl.toFixed(0)}</span>
          </div>
          <div className="hs">
            <span className="k">胜率 / 盈亏比</span>
            <b className="mono">
              {st.win_rate === null ? '—' : pctRaw(st.win_rate, 0)}
              {st.payoff_b !== null && <i className="b">b={st.payoff_b.toFixed(2)}</i>}
            </b>
            <span className="s">{st.closed_n} 笔已平仓 · {st.fills_n} 笔成交</span>
          </div>
          <div className={`hs ${st.max_drawdown > 0.1 ? 'warn' : ''}`}>
            <span className="k">最大回撤</span>
            <b className="mono down">{pctRaw(st.max_drawdown, 1)}</b>
            <span className="s">{st.open_positions.length} 只持仓</span>
          </div>
        </div>
      )}

      {st && st.open_positions.length > 0 && (
        <div className="pa-sec">
          <div className="pa-sec-t">
            当前持仓 <span className="faint">{st.open_positions.length} 只 · 现价盯市，未实现盈亏计入权益</span>
          </div>
          <div className="pa-table-wrap">
          <table className="dd-table pa-positions">
            <thead>
              <tr><th>标的</th><th>建仓</th><th>股数</th><th>成本</th><th>现价</th><th>市值</th><th>浮动盈亏</th></tr>
            </thead>
            <tbody>
              {st.open_positions.map((p) => {
                const costValue = p.cost * p.shares
                const ret = costValue > 0 ? (p.unrealized_pnl / costValue) * 100 : null
                return (
                  <tr key={p.code}>
                    <td>{p.name}<span className="faint mono"> {p.code}</span></td>
                    <td className="mono">{p.opened_at.slice(5)}</td>
                    <td className="mono">{p.shares}</td>
                    <td className="mono">{p.cost.toFixed(2)}</td>
                    <td className="mono">{p.last_price.toFixed(2)}</td>
                    <td className="mono">{p.market_value.toFixed(0)}</td>
                    <td className={`mono ${toneOf(p.unrealized_pnl)}`}>
                      {p.unrealized_pnl.toFixed(0)}
                      {ret !== null && <span className="faint">（{pct(ret)}）</span>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          </div>
        </div>
      )}

      {/* 教训：这是本栏的重点 */}
      {review && (
        <div className="pa-sec">
          <div className="pa-sec-t">
            教训归因 <span className="faint">{review.summary.headline}</span>
          </div>
          <div className="pa-cats">
            {Object.entries(cats).map(([k, v]) => (
              <div className={`pa-cat ${CAT_TONE[k] ?? ''}`} key={k}>
                <div className="row1">
                  <b>{v.label}</b>
                  <span className="mono">n={v.n}</span>
                  <span className={`mono ${toneOf(v.avg_ret_pct ?? 0)}`}>
                    {v.avg_ret_pct === null ? '—' : pct(v.avg_ret_pct)}
                  </span>
                  <span className={`act ${v.actionable ? 'on' : 'off'}`}>
                    {v.actionable ? '该改' : '不该改参数'}
                  </span>
                </div>
                {v.samples.slice(0, 3).map((s) => (
                  <div className="row2" key={`${s.code}-${s.close_date}`}>
                    {s.name} {pct(s.ret_pct)} · {s.evidence[0] ?? s.note}
                  </div>
                ))}
              </div>
            ))}
            {Object.keys(cats).length === 0 && <div className="dd-empty">还没有已平仓样本</div>}
          </div>

          <div className="pa-sec-t" style={{ marginTop: 10 }}>
            改进提案 <span className="faint">
              全部需要人工确认，系统不会自动改任何阈值（门槛 {review.lessons.gates.min_samples} 笔）
            </span>
          </div>
          <div className="pa-lessons">
            {lessons.map((l) => (
              <div className={`pa-lesson ${l.sufficient ? 'ok' : 'weak'}`} key={l.kind + l.statement}>
                <div className="row1">
                  <b>{l.label}</b>
                  <span className={`gate ${l.sufficient ? 'on' : 'off'}`}>
                    {l.sufficient ? '样本够' : `样本 ${l.samples} 笔`}
                  </span>
                </div>
                <div className="row2">{l.statement}</div>
                {l.suggestion && <div className="row3">→ {l.suggestion}</div>}
                {l.evidence.length > 0 && <div className="row4">{l.evidence.join('；')}</div>}
              </div>
            ))}
            {lessons.length === 0 && <div className="dd-empty">暂无提案</div>}
          </div>
        </div>
      )}

      {/* 成交与平仓 */}
      <div className="pa-sec">
        <div className="pa-sec-t">成交记录（每笔都带「为什么买」）</div>
        <div className="pa-table-wrap">
        <table className="dd-table">
          <thead>
            <tr><th>日期</th><th>标的</th><th>方向</th><th>价格</th><th>股数</th><th>费用</th><th>剧本</th><th>依据</th></tr>
          </thead>
          <tbody>
            {(acct?.fills ?? []).slice(-20).reverse().map((f) => (
              <tr key={f.id}>
                <td className="mono">{f.date.slice(5)}</td>
                <td>{f.name}<span className="faint mono"> {f.code}</span></td>
                <td className={f.side === 'buy' ? 'up' : 'down'}>{f.side === 'buy' ? '买' : '卖'}</td>
                <td className="mono">{f.price.toFixed(2)}</td>
                <td className="mono">{f.shares}</td>
                <td className="mono">{f.fee.toFixed(0)}</td>
                <td className="mono faint">{f.playbook_action || '—'}</td>
                <td>{f.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
        {(acct?.fills?.length ?? 0) === 0 && (
          <div className="dd-empty">
            还没有成交。系统只在剧本允许、且标的确可买入时才会模拟买入——
            没有成交本身就是「剧本让你别动」的证据。
          </div>
        )}
      </div>

      {(acct?.closed?.length ?? 0) > 0 && (
        <div className="pa-sec">
          <div className="pa-sec-t">已平仓</div>
          <div className="pa-table-wrap">
          <table className="dd-table">
            <thead>
              <tr><th>标的</th><th>买入</th><th>卖出</th><th>收益</th><th>盈亏</th><th>卖出原因</th></tr>
            </thead>
            <tbody>
              {acct!.closed.slice().reverse().map((t) => (
                <tr key={`${t.code}-${t.close_date}`}>
                  <td>{t.name}</td>
                  <td className="mono">{t.open_date.slice(5)} @{t.open_price.toFixed(2)}</td>
                  <td className="mono">{t.close_date.slice(5)} @{t.close_price.toFixed(2)}</td>
                  <td className={`mono ${toneOf(t.ret_pct)}`}>{pct(t.ret_pct)}</td>
                  <td className={`mono ${toneOf(t.pnl)}`}>{t.pnl.toFixed(0)}</td>
                  <td>{t.reason_close}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}

      <div className="pa-note">
        纸面账户只用于产生样本与教训：它不下单、不接券商，也不影响真实成交回单。
        教训永不会自动改参数——改阈值必须人工确认并记入 DECISIONS。
      </div>
    </div>
  )
}
