/**
 * 区间扫描（融合方案 C4 / G2 / G3）。
 *
 * ## 这个页面解决什么
 *
 * scanner 每小时在 9 个区间边界上把全市场横向比一次量价，产出「规则命中」。
 * 但 Kagent 的决策链只关心 5 张判断卡，绝大多数命中它根本用不上。
 *
 * **这个页面的立场是：不管 Kagent 要不要，都要让用户看到。**
 *
 * 所以这里**不做任何"有效性"过滤**——后端返回多少条就显示多少条。
 * `entered_kagent` 只是一个灰色标记，表示"这条进了 Kagent 的决策链"，
 * 其余条目照常展示、照常可展开、照常可回溯。
 *
 * ## 四个区块
 *
 * 1. **今日命中**：当前选定交易日的全部命中，按区间分组
 * 2. **按规则看**：同一规则在这天触发了哪些标的
 * 3. **按标的看**：输入代码，看它近 N 个交易日的命中历史
 * 4. **数据覆盖**：历史分时够不够、回补进度（G1 的可视化）
 *
 * ## 一个关键细节
 *
 * 「没命中」和「没跑」必须区分开。扫描元信息里 `status = backend_missing`
 * 表示计算层还没就绪，此时页面显示**灰色提示**而不是空的命中列表——
 * 否则用户会以为"今天市场真的一条信号都没有"。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { useDismiss } from '../useDismiss'
import type { IvHit, IvIntervalMeta, IvScanMetaResponse, IvStatusResponse } from '../types'

const IV_ORDER = ['PRE', 'O1', 'O2', 'O3', 'M1', 'M2', 'A1', 'A2', 'A3'] as const
const IV_LABEL: Record<string, string> = {
  PRE: '集合竞价', O1: '开盘探路', O2: '开盘确认', O3: '首轮收尾',
  M1: '上午中段', M2: '午前', A1: '午后开盘', A2: '全日成本区', A3: '尾盘',
}
const DIR_LABEL: Record<string, string> = {
  bullish: '偏多', bearish: '偏空', neutral: '中性', faking: '说谎',
}

function todayStr(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  return v.toFixed(digits)
}

export function IvScanPage({ onClose, initialDay }: { onClose: () => void; initialDay?: string }) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [tab, setTab] = useState<'day' | 'rule' | 'stock' | 'data'>('day')
  // 默认看最近交易日，不是本机自然日。周六/节假日打开时 todayStr() 是
  // 2026-12-19（无数据），会让“今日命中”空得莫名其妙。
  const [hday, setHday] = useState<string>(initialDay || todayStr())
  const [hits, setHits] = useState<IvHit[]>([])
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string>('')
  const [meta, setMeta] = useState<IvScanMetaResponse | null>(null)
  const [status, setStatus] = useState<IvStatusResponse | null>(null)
  const [ruleFilter, setRuleFilter] = useState<string>('')
  const [stockCode, setStockCode] = useState<string>('')
  const [dayFilter, setDayFilter] = useState<{ iv?: string; rule?: string }>({})
  const [expanded, setExpanded] = useState<string>('')

  const loadDay = useCallback(async (d: string, f: { iv?: string; rule?: string } = {}) => {
    setLoading(true)
    setErr('')
    try {
      const [res, m] = await Promise.all([api.ivDay(d, f), api.ivScanMeta(d)])
      setHits(res.hits || [])
      setMeta(m)
      if (res.error) setErr(res.error)
      if (res.filtered) setErr('注意：当前视图已按条件筛选，不是当天全部命中')
    } catch (e) {
      setErr(String(e))
      setHits([])
    } finally {
      setLoading(false)
    }
  }, [])

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.ivStatus())
    } catch {
      setStatus(null)
    }
  }, [])

  useEffect(() => { void loadStatus() }, [loadStatus])
  useEffect(() => { if (tab === 'day' || tab === 'rule') void loadDay(hday, dayFilter) }, [tab, hday, dayFilter, loadDay])
  // 回补是静默线程：运行中每秒刷新一次状态，结束后把 last_error / 覆盖率如实显示。
  useEffect(() => {
    if (!status?.backfill?.running) return
    const t = window.setInterval(() => { void loadStatus() }, 1000)
    return () => window.clearInterval(t)
  }, [status?.backfill?.running, loadStatus])

  const loadStock = useCallback(async () => {
    if (!stockCode.trim()) return
    setLoading(true)
    setErr('')
    try {
      const res = await api.ivStock(stockCode.trim(), 20)
      setHits(res.hits || [])
      if (res.error) setErr(res.error)
    } catch (e) {
      setErr(String(e))
      setHits([])
    } finally {
      setLoading(false)
    }
  }, [stockCode])

  // 按区间分组（保持 IV_ORDER 顺序）
  const byIv = useMemo(() => {
    const m = new Map<string, IvHit[]>()
    for (const h of hits) {
      const k = h.iv_code || '?'
      if (!m.has(k)) m.set(k, [])
      m.get(k)!.push(h)
    }
    return IV_ORDER.filter((c) => m.has(c)).map((c) => [c, m.get(c)!] as const)
  }, [hits])

  const ruleList = useMemo(() => {
    const m = new Map<string, { name: string; n: number }>()
    for (const h of hits) {
      if (!h.rule_id) continue
      const cur = m.get(h.rule_id) || { name: h.rule_name || '', n: 0 }
      cur.n += 1
      m.set(h.rule_id, cur)
    }
    return [...m.entries()].sort((a, b) => b[1].n - a[1].n)
  }, [hits])

  const ruleHits = useMemo(
    () => (ruleFilter ? hits.filter((h) => h.rule_id === ruleFilter) : []),
    [hits, ruleFilter],
  )

  const coverage = status?.coverage
  const backfill = status?.backfill

  const renderHit = (h: IvHit, key: string) => {
    const isOpen = expanded === key
    return (
      <div className={`ivhit${h.sym === '' ? '' : ''}`} key={key}>
        <button className="ivhit-row" onClick={() => setExpanded(isOpen ? '' : key)}>
          <span className={`ivdir ${h.direction}`}>{DIR_LABEL[h.direction] || h.direction}</span>
          <span className="ivhit-code">{h.sym}</span>
          <span className="ivhit-dot">·</span>
          <span className="ivhit-iv">{h.iv_code}</span>
          <span className="ivhit-dot">·</span>
          <span className="ivhit-rule">{h.rule_id || '（无命中·向量快照）'}</span>
          {h.rule_name ? <span className="ivhit-name">{h.rule_name}</span> : null}
          <span className="ivhit-str">强度 {num(h.strength)}</span>
          <span className="ivhit-lvl">{h.evidence_level}</span>
          {h.entered_kagent ? <span className="ivhit-used">已进 Kagent</span> : null}
          {h.pending_missing ? <span className="ivhit-warn">数据不足</span> : null}
          {h.suppressed_extreme ? <span className="ivhit-warn">极值已削平</span> : null}
        </button>
        {isOpen && (
          <div className="ivhit-detail">
            {h.basis ? <div className="ivhit-basis">{h.basis}</div> : null}
            <div className="ivhit-grid">
              <span>z 分 {num(h.z_pts)}</span>
              <span>历史分位 {pct(h.pctl120, 0)}</span>
              <span>收盘位置 {pct(h.close_pos, 0)}</span>
              <span>上影 {pct(h.upper_shadow, 0)}</span>
              <span>下影 {pct(h.lower_shadow, 0)}</span>
              <span>实体 {pct(h.body_ratio, 0)}</span>
              <span>区间收益 {pct(h.iv_ret, 2)}</span>
              <span>触发 {h.triggered_at || '—'}</span>
            </div>
            <div className="ivhit-note">
              价格口径：差分 VWAP（非末笔价）· 区间极值需有量支撑 · 同时点基线
            </div>
          </div>
        )}
      </div>
    )
  }

  const renderDay = () => {
    const all = Object.values(meta?.intervals || {}) as IvIntervalMeta[]
    const missing = all.filter((m) => m.status !== 'ok')
    const degraded = all.filter((m) => m.status === 'ok' && m.quality === 'degraded')
    return (
      <div className="iv-body">
        {degraded.length > 0 && (
          <div className="iv-notice">
            <b>{degraded.length} 个区间降级（quality=degraded）</b>
            <span>这些区间取不到实时快照，横截面为空：量价形态可信，但相对强度/市场温度不可用。</span>
          </div>
        )}
        {missing.length > 0 && (
          <div className="iv-notice">
            <b>{missing.length} 个区间未产出结果</b>
            {missing.slice(0, 3).map((m) => (
              <span key={m.iv_code}>
                {m.iv_code}：{m.status === 'backend_missing' ? '计算层未就绪' : m.error || m.status}
              </span>
            ))}
            <span className="iv-dim">这不是"没有命中"，而是"没有跑"。</span>
          </div>
        )}
        {hits.length === 0 && !loading && (
          <div className="vl-empty">
            {meta && !meta.available
              ? '该交易日还没有扫描数据。区间扫描在每个区间边界（09:30 / 09:35 / 09:45 / 10:00 / 11:00 / 11:30 / 13:30 / 14:30 / 15:00）跑一次。'
              : '当天暂无命中记录。'}
          </div>
        )}
        {byIv.map(([code, list]) => (
          <section className="iv-sec" key={code}>
            <header className="iv-sec-head">
              <b>{code}</b>
              <span>{IV_LABEL[code] || ''}</span>
              <span className="iv-dim">{list.length} 条</span>
              <button className="sb-btn" onClick={() => setDayFilter({ iv: code })}>只看本区间</button>
            </header>
            {list.map((h, i) => renderHit(h, `${code}-${i}-${h.sym}-${h.rule_id}`))}
          </section>
        ))}
      </div>
    )
  }

  const renderRule = () => (
    <div className="iv-body">
      <div className="iv-rulelist">
        {ruleList.length === 0 && <div className="vl-empty">当天没有规则命中。</div>}
        {ruleList.map(([rid, info]) => (
          <button
            key={rid}
            className={`iv-rulechip${ruleFilter === rid ? ' on' : ''}`}
            onClick={() => setRuleFilter(ruleFilter === rid ? '' : rid)}
          >
            {rid} <span className="iv-dim">{info.name}</span> <b>{info.n}</b>
          </button>
        ))}
      </div>
      {ruleFilter && (
        <section className="iv-sec">
          <header className="iv-sec-head">
            <b>{ruleFilter}</b>
            <span className="iv-dim">{ruleHits.length} 条</span>
          </header>
          {ruleHits.map((h, i) => renderHit(h, `rule-${i}-${h.sym}`))}
        </section>
      )}
    </div>
  )

  const renderStock = () => (
    <div className="iv-body">
      <div className="iv-search">
        <input
          value={stockCode}
          onChange={(e) => setStockCode(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') void loadStock() }}
          placeholder="输入代码，如 000001 / 600519"
        />
        <button className="sb-btn primary" onClick={() => void loadStock()}>查询近 20 日</button>
      </div>
      {hits.length === 0 && !loading && <div className="vl-empty">输入代码查看该标的的区间命中历史。</div>}
      {hits.map((h, i) => renderHit(h, `stock-${i}-${h.hday}-${h.iv_code}`))}
    </div>
  )

  const renderData = () => (
    <div className="iv-body">
      <section className="iv-sec">
        <header className="iv-sec-head"><b>历史分时覆盖</b></header>
        {coverage ? (
          <>
            <div className="iv-cov">
              <div className="iv-cov-bar">
                <div className="iv-cov-fill" style={{ width: `${Math.min(100, coverage.coverage_ratio * 100)}%` }} />
              </div>
              <div>
                {coverage.hdays_available} / {coverage.hdays_required} 个交易日
                <span className={`iv-badge ${coverage.status}`}>
                  {coverage.status === 'ok' ? '充足' : coverage.status === 'backfilling' ? '回补中' : '不足'}
                </span>
              </div>
            </div>
            <p className="iv-dim">
              同时点基线需要近 20 个交易日的分时。不足时系统自动静默回补，不用你操作。
            </p>
            {coverage.missing_hdays.length > 0 && (
              <div className="iv-missing">缺口：{coverage.missing_hdays.join('、')}</div>
            )}
          </>
        ) : (
          <div className="vl-empty">区间通道不可用（{status?.error || '未知原因'}）。</div>
        )}
      </section>

      {backfill && (
        <section className="iv-sec">
          <header className="iv-sec-head"><b>回补进度</b></header>
          <div className="ivhit-grid">
            <span>运行中：{backfill.running ? '是' : '否'}</span>
            <span>当前：{backfill.current || '—'}</span>
            <span>已完成日：{backfill.done_hdays.length} / {backfill.target_hdays.length}</span>
            <span>标的：{backfill.done_symbols} / {backfill.total_symbols}</span>
            <span>失败：{backfill.failed_symbols}</span>
          </div>
          {backfill.last_error && <div className="iv-missing">最近错误：{backfill.last_error}</div>}
          <button className="sb-btn" onClick={() => { void api.ivBackfillStart().then(() => void loadStatus()) }}>
            手动触发一次回补
          </button>
        </section>
      )}
    </div>
  )

  return (
    <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="区间扫描">
      <div className="vl-panel iv-panel">
        <header className="vl-head">
          <div>
            <h3>区间扫描</h3>
            <span className="hint">
              scanner 的区间判断 · 只读 · 不做有效性过滤 · 不管 Kagent 用不用都展示
            </span>
          </div>
          <div className="vl-head-right">
            <div className="ss-tabs">
              <button className={tab === 'day' ? 'on' : ''} onClick={() => setTab('day')}>今日命中</button>
              <button className={tab === 'rule' ? 'on' : ''} onClick={() => setTab('rule')}>按规则看</button>
              <button className={tab === 'stock' ? 'on' : ''} onClick={() => setTab('stock')}>按标的看</button>
              <button className={tab === 'data' ? 'on' : ''} onClick={() => setTab('data')}>数据覆盖</button>
            </div>
            {(tab === 'day' || tab === 'rule') && (
              <>
                <input
                  className="iv-date"
                  type="date"
                  value={hday}
                  onChange={(e) => { setHday(e.target.value); setDayFilter({}) }}
                />
                {Object.keys(dayFilter).length > 0 && (
                  <button className="sb-btn" onClick={() => setDayFilter({})}>清除筛选</button>
                )}
              </>
            )}
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="iv-err">{err}</div>}
        {loading && <div className="iv-dim iv-loading">加载中…</div>}

        {tab === 'day' && renderDay()}
        {tab === 'rule' && renderRule()}
        {tab === 'stock' && renderStock()}
        {tab === 'data' && renderData()}
      </div>
    </div>
  )
}
