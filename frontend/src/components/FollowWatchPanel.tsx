/**
 * 跟风观察（Follow-Watch）· 只读观察板。
 *
 * 来源：C-0001 研究（用户原题「今天什么形态 → 明天极大概率引来跟风？ /
 * 今天出货不顺利 → 明天高开吸引跟风以出货？」）落成的每日回看板块：
 *
 *  - 强封板 · 次日跟风：今日封死涨停（连板身位 / 一字 / 封板质量 / 首封），
 *    附该分类在 C-0001 主样本里的次日高开率基准；
 *  - 出货不顺利 · 诱多证伪：今日命中六类价量代理的股票 —— 研究结论是它们
 *    次日高开率 29–33%（低于基线 38.1%），不是「高开诱多」信号；
 *  - 昨日验证：上一交易日两张名单在今天的实际兑现（高开率 / gap / 开→收 /
 *    晋级率 / 高开低走率）。
 *
 * 只读：不写观察池、不进 allocations、不产生交易指令；点击行 → 个股详情。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useDismiss } from '../useDismiss'
import { api } from '../api'
import type {
  FollowCalibration,
  FollowDistItem,
  FollowMarket,
  FollowSealItem,
  FollowVerify,
  FollowWatchDay,
} from '../types'
import { pct, pctRaw, toneOf, yi } from '../format'

const WEEKDAY = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function weekdayOf(date: string): string {
  const d = new Date(`${date}T00:00:00`)
  return Number.isNaN(d.getTime()) ? '' : WEEKDAY[d.getDay()] ?? ''
}

function rateText(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  return `${v.toFixed(digits)}%`
}

function sealClass(it: FollowSealItem): string {
  if (it.streak <= 1) return 'fw-b1'
  if (it.streak === 2) return 'fw-b2'
  if (it.streak === 3) return 'fw-b3'
  return 'fw-b4'
}

function qualityClass(q: string | null): string {
  if (q === '一字') return 'one'
  if (q === '未开板') return 'hold'
  if (q === '开板回封') return 'reseal'
  return 'none'
}

/** 一句顶栏的研究参考、以及各形态的「研究参考」小条。 */
function ResearchLadder({ cal }: { cal: FollowCalibration }) {
  const rows: Array<[string, number, string]> = [
    ['首板', cal.seal['首板'], ''],
    ['2板', cal.seal['2板'], ''],
    ['3板', cal.seal['3板'], ''],
    ['4板+', cal.seal['4板+'], ''],
    ['一字', cal.seal['一字'], '买不到'],
  ]
  return (
    <div className="fw-ladder" aria-label="C-0001 研究基准：封死涨停各身位次日高开率">
      <div className="fw-ladder-head">
        <span className="fw-ladder-title">研究基准 · 次日高开率</span>
        <span className="fw-ladder-sub">{cal.study} · {cal.sample}</span>
      </div>
      <div className="fw-ladder-rows">
        {rows.map(([k, v, note]) => (
          <span className={`fw-ladder-item${note ? ' warn' : ''}`} key={k} title={note ? `${k} ${v.toFixed(1)}%（${note}）` : `${k} ${v.toFixed(1)}%`}>
            <span className="fw-ladder-k">{k}</span>
            <span className="fw-ladder-bar"><i style={{ width: `${Math.max(4, Math.min(100, v))}%` }} /></span>
            <span className="fw-ladder-v">{v.toFixed(1)}%</span>
            {note && <span className="fw-ladder-note">{note}</span>}
          </span>
        ))}
      </div>
      <div className="fw-ladder-base">
        全市场次日高开率 <b>{cal.all.toFixed(1)}%</b>
        <span className="sep">·</span>
        六类「出货不顺利」代理 <b className="down">{Math.min(...Object.values(cal.dist)).toFixed(1)}–{Math.max(...Object.values(cal.dist)).toFixed(1)}%</b>
        <span className="fw-ladder-cap">低于基线 → 不是高开诱多信号</span>
      </div>
    </div>
  )
}

function StatsChips({ market }: { market: FollowMarket }) {
  const fr = market.fail_rate
  return (
    <div className="fw-mktchips" aria-label="当日盘面">
      <span className="fw-mchip">涨停 <b>{market.limit_up}</b></span>
      <span className="fw-mchip">炸板 <b>{market.fail_limit}</b></span>
      <span className={`fw-mchip${fr !== null && fr >= 0.25 ? ' warn' : ''}`} title="炸板 /（涨停 + 炸板）">炸板率 <b>{fr === null ? '—' : pctRaw(fr, 1)}</b></span>
      <span className="fw-mchip">最高 <b>{market.max_streak}</b> 板</span>
      <span className="fw-mchip">上涨占比 <b>{market.up_ratio === null ? '—' : pctRaw(market.up_ratio, 1)}</b></span>
      <span className="fw-mchip">中位 <b>{pct(market.median_chg_pct, 2)}</b></span>
      <span className="fw-mchip">成交 <b>{market.amount_yi === null ? '—' : market.amount_yi.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}</b> 亿</span>
    </div>
  )
}

export function FollowWatchPanel({
  onClose,
  onOpenStock,
}: {
  onClose: () => void
  onOpenStock?: (code: string, name: string) => void
}) {
  const overlayRef = useRef<HTMLDivElement>(null)
  useDismiss(overlayRef, onClose)

  const [dates, setDates] = useState<string[]>([])
  const [date, setDate] = useState('')
  const [day, setDay] = useState<FollowWatchDay | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [pat, setPat] = useState('')

  const loadDay = useCallback(async (d?: string) => {
    setBusy(true)
    try {
      const data = await api.followWatch(d || undefined)
      setDay(data)
      setDate(data.date)
      setDates(data.dates || [])
      setErr('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.followWatchDates()
        setDates(r.dates || [])
        await loadDay(r.latest || undefined)
      } catch (e) {
        setErr(String(e instanceof Error ? e.message : e))
      }
    })()
  }, [loadDay])

  // 切换日期后重置代理筛选（旧筛选可能在新一天无命中）
  useEffect(() => {
    setPat('')
  }, [date])

  const openStock = (code: string, name: string) => {
    if (onOpenStock) onOpenStock(code, name)
  }

  const seal = day?.seal ?? []
  const dist = day?.dist ?? []
  const distShown = useMemo(() => (pat ? dist.filter((x: FollowDistItem) => x.patterns.includes(pat)) : dist), [dist, pat])

  const sealStats = useMemo(() => {
    const one = seal.filter((x) => x.one_word).length
    const unopened = seal.filter((x) => x.quality === '未开板').length
    const resealed = seal.filter((x) => x.quality === '开板回封').length
    const unknown = seal.filter((x) => !x.one_word && x.quality === null).length
    return { one, unopened, resealed, unknown }
  }, [seal])

  const onRowKey = (e: React.KeyboardEvent<HTMLTableRowElement>, code: string, name: string) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      openStock(code, name)
    }
  }

  const verify: FollowVerify | null = day?.verify ?? null

  return (
    <div ref={overlayRef} className="vl-overlay" role="dialog" aria-modal="true" aria-label="跟风观察">
      <div className="vl-panel fw-panel">
        <header className="vl-head fw-head">
          <div>
            <h3>
              跟风观察
              <span className="fw-kicker">C-0001 · 只读研究观察</span>
            </h3>
            <span className="hint">
              强封板 → 次日高开跟风 · 「出货不顺利」是否真会诱多 · 昨日名单今日兑现 · 只读观察，不构成买卖建议
            </span>
          </div>
          <div className="vl-head-right">
            {day?.stale && (
              <span className="fw-stale" title={`快照已到 ${day.snapshot_date}，归档最新只到 ${day.latest}；盘后运行 scripts.build_follow_watch 更新`}>
                归档未更新（快照 {day.snapshot_date}）
              </span>
            )}
            {busy && <span className="faint">载入中…</span>}
            <select
              className="wa-date fw-date"
              aria-label="选择交易日"
              value={date}
              onChange={(e) => void loadDay(e.target.value)}
            >
              {dates.map((d) => (
                <option key={d} value={d}>
                  {d}{d === day?.latest ? '（最新）' : ''}
                </option>
              ))}
              {date && !dates.includes(date) && <option value={date}>{date}</option>}
              {!date && <option value="">—</option>}
            </select>
            <button className="sb-btn" onClick={() => void loadDay(date)} disabled={busy}>刷新</button>
            <button className="sb-btn primary" onClick={onClose}>关闭 (Esc)</button>
          </div>
        </header>

        {err && <div className="vl-err">{err}</div>}

        {!day && busy && <div className="fw-empty">正在读取跟风观察归档…</div>}
        {!day && !busy && !err && <div className="fw-empty">暂无归档。</div>}

        {day && (
          <div className="fw-body">
            {/* ── 日期 + 盘面 + 研究基准 ── */}
            <section className="fw-hero" aria-label="当日盘面与研究基准">
              <div className="fw-hero-top">
                <div className="fw-dateblock">
                  <b className="fw-datebig">{day.date}</b>
                  <span className="fw-weekday">{weekdayOf(day.date)}</span>
                  {day.date === day.latest && <span className="fw-latest">最新归档</span>}
                  <span className="fw-source" title={day.source === 'live-snapshot' ? '由 live 快照现算' : '由日线与分钟数据重算'}>
                    {day.source === 'live-snapshot' ? 'live 快照' : '日线重算'} · 生成 {day.built_at.replace('T', ' ').slice(5, 16)}
                  </span>
                </div>
                <StatsChips market={day.market} />
              </div>
              <ResearchLadder cal={day.calibration} />
              <div className="fw-takeaways">
                <span><b>如果</b>今日封死涨停 → 次日高开率 <b>{day.calibration.seal['首板'].toFixed(1)}–{day.calibration.seal['4板+'].toFixed(1)}%</b>（一字 <b>{day.calibration.seal['一字'].toFixed(1)}%</b> 但买不到）；非一字约六成，<b>不是「极大概率」</b>。</span>
                <span><b>如果</b>今日炸板 / 长上影 / 放量滞涨 / 冲高回落 → 次日高开率 <b className="down">29–33%</b>，低于基线；<b>「高开诱多」在这些形态上不成立</b>。</span>
                <span><b>如果</b>次日已高开且未再涨停 → 高开越多越易低走（&gt;5% 档 <b>{day.calibration.fade.all_gap_gt5_ex_lu.toFixed(1)}%</b> 低走）；这是事后条件，不是盘前规则。</span>
              </div>
            </section>

            {/* ── 01 强封板 · 次日跟风 ── */}
            <section className="fw-sec" aria-label="强封板·次日跟风">
              <div className="fw-sec-head">
                <div className="fw-sec-title">
                  <span className="fw-sec-no">01</span>
                  <h4>强封板 · 次日跟风</h4>
                  <span className="fw-sec-sub">
                    封死涨停 <b>{seal.length}</b> 只 · 一字 <b className="amber">{sealStats.one}</b>{sealStats.one > 0 ? '（买不到）' : ''} · 未开板 <b>{sealStats.unopened}</b> · 开板回封 <b>{sealStats.resealed}</b>
                    {sealStats.unknown > 0 ? ` · 质量未知 ${sealStats.unknown}` : ''}
                  </span>
                </div>
                <span className="fw-hint">研究参考 = 该分类历史次日高开率（分类基准，非个股预测）；点行看个股</span>
              </div>

              {seal.length === 0 ? (
                <div className="fw-empty">今天没有收盘封死涨停的股票。</div>
              ) : (
                <div className="fw-tablewrap fw-scroll fw-seal-wrap">
                  <table className="fw-table fw-seal-table">
                    <thead>
                      <tr>
                        <th className="l">股票</th>
                        <th>身位</th>
                        <th>封板质量</th>
                        <th>首封</th>
                        <th className="r">成交额</th>
                        <th className="r">量比</th>
                        <th className="r">20日涨幅</th>
                        <th className="r">研究参考 · 次日高开</th>
                      </tr>
                    </thead>
                    <tbody>
                      {seal.map((it) => (
                        <tr
                          key={it.code}
                          className="fw-row"
                          tabIndex={0}
                          title="点击查看个股"
                          onClick={() => openStock(it.code, it.name)}
                          onKeyDown={(e) => onRowKey(e, it.code, it.name)}
                        >
                          <td className="l">
                            <span className="fw-name"><b>{it.name}</b><code>{it.code}</code></span>
                            <span className="fw-tags">
                              {it.tags.filter((t) => t !== '一字·不可买' && t !== '开板回封').map((t) => (
                                <span className={`fw-tag${t === '尾盘封板' ? ' warn' : ''}`} key={t}>{t}</span>
                              ))}
                            </span>
                          </td>
                          <td>
                            <span className={`fw-badge ${sealClass(it)}`} title={`基准分档：${it.bucket}`}>
                              {it.streak <= 1 ? '首板' : `${it.streak}板`}
                            </span>
                          </td>
                          <td>
                            {it.quality ? (
                              <span className={`fw-q ${qualityClass(it.quality)}`} title={it.quality === '一字' ? '全天 h=l=c 涨停价，买不到' : '分钟收盘口径（探索性）：未开板 vs 开板回封 在 58 日窗口首板内为 62.9% vs 54.6%（剔一字）'}>
                                {it.quality}{it.quality === '开板回封' && it.open_times ? ` ×${it.open_times}` : ''}
                              </span>
                            ) : (
                              <span className="fw-q none" title="分钟数据缺失，无法判定封板质量">—</span>
                            )}
                          </td>
                          <td className="fw-mono">{it.first_seal ?? '—'}</td>
                          <td className="r">{yi(it.amount_yi)}</td>
                          <td className="r">{it.vol_ratio === null ? '—' : it.vol_ratio.toFixed(2)}</td>
                          <td className={`r ${it.chg_20d_pct === null ? '' : `t-${toneOf(it.chg_20d_pct)}`}`}>
                            {it.chg_20d_pct === null ? '—' : pct(it.chg_20d_pct, 1)}
                          </td>
                          <td className="r">
                            <span className={`fw-reftag${it.one_word ? ' warn' : ''}`} title={`${it.ref_label}（C-0001 主样本分类基准）`}>
                              {it.ref_label}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="fw-sec-foot">
                拆开看：一字板占比会把连板梯度抬高 —— 剔除一字后 首板 {day.calibration.seal_ex_one['首板'].toFixed(1)}% / 2板 {day.calibration.seal_ex_one['2板'].toFixed(1)}% / 3板 {day.calibration.seal_ex_one['3板'].toFixed(1)}% / 4板+ {day.calibration.seal_ex_one['4板+'].toFixed(1)}%（中间档差异不显著）。
                封板质量（首封/开板回封）来自分钟收盘价，属探索性线索。
              </div>
            </section>

            {/* ── 02 出货不顺利 · 诱多证伪 ── */}
            <section className="fw-sec" aria-label="出货不顺利·诱多证伪">
              <div className="fw-sec-head">
                <div className="fw-sec-title">
                  <span className="fw-sec-no">02</span>
                  <h4>出货不顺利 · 诱多证伪</h4>
                  <span className="fw-sec-sub">
                    今日命中 <b>{dist.length}</b> 只（多个形态可重叠）
                  </span>
                </div>
                <span className="fw-hint">不是「次日高开诱多」信号 · 也不是买入或卖空名单</span>
              </div>

              <div className="fw-distnote">
                研究结论：这 6 类价量形态之后，次日高开率 <b>29.1–33.3%</b>，低于全市场 <b>{day.calibration.all.toFixed(1)}%</b>；
                条件于次日已高开后的低走率（{day.calibration.fade.all_gap_pos.toFixed(1)}% 基准）也不更高。
                <span className="fw-distnote-sub">列在这里是为了<b>观察与证伪</b>「今天货出不顺 → 明天拉高开吸引跟风再出货」这个说法；不能用它来预测次日高开。</span>
              </div>

              <div className="fw-filters" role="group" aria-label="按代理形态筛选">
                <button type="button" className={`fw-fchip${pat === '' ? ' on' : ''}`} onClick={() => setPat('')}>
                  全部 <em>{dist.length}</em>
                </button>
                {day.dist_patterns.map((p) => (
                  <button
                    type="button"
                    key={p}
                    className={`fw-fchip${pat === p ? ' on' : ''}`}
                    onClick={() => setPat(pat === p ? '' : p)}
                    title={day.dist_defs[p] ?? p}
                  >
                    {p} <em>{day.dist_counts[p] ?? 0}</em>
                  </button>
                ))}
                {pat && <span className="fw-fnote">已筛：{pat}（{day.dist_defs[pat] ?? ''}）</span>}
              </div>

              {distShown.length === 0 ? (
                <div className="fw-empty">这一日没有命中该形态的股票。</div>
              ) : (
                <div className="fw-tablewrap fw-scroll">
                  <table className="fw-table fw-dist-table">
                    <thead>
                      <tr>
                        <th className="l">股票</th>
                        <th className="l">命中形态</th>
                        <th className="r">今日涨跌</th>
                        <th className="r">最高涨幅</th>
                        <th className="r">上影</th>
                        <th className="r">量比</th>
                        <th className="r">20日涨幅</th>
                        <th className="r">成交额</th>
                        <th className="r">研究参考 · 次日高开</th>
                      </tr>
                    </thead>
                    <tbody>
                      {distShown.map((it) => (
                        <tr
                          key={it.code}
                          className="fw-row"
                          tabIndex={0}
                          title="点击查看个股"
                          onClick={() => openStock(it.code, it.name)}
                          onKeyDown={(e) => onRowKey(e, it.code, it.name)}
                        >
                          <td className="l">
                            <span className="fw-name"><b>{it.name}</b><code>{it.code}</code></span>
                          </td>
                          <td className="l">
                            <span className="fw-pats">
                              {it.patterns.map((p) => (
                                <span className={`fw-tag${p === '炸板' ? ' hot' : ''}`} key={p} title={day.dist_defs[p] ?? p}>{p}</span>
                              ))}
                            </span>
                          </td>
                          <td className={`r t-${toneOf(it.chg_pct ?? 0)}`}>{pct(it.chg_pct, 2)}</td>
                          <td className="r">{it.high_chg_pct === null ? '—' : pct(it.high_chg_pct, 1)}</td>
                          <td className="r">{it.upper_shadow_pct === null ? '—' : `${it.upper_shadow_pct.toFixed(1)}%`}</td>
                          <td className="r">{it.vol_ratio === null ? '—' : it.vol_ratio.toFixed(2)}</td>
                          <td className={`r ${it.chg_20d_pct === null ? '' : `t-${toneOf(it.chg_20d_pct)}`}`}>
                            {it.chg_20d_pct === null ? '—' : pct(it.chg_20d_pct, 1)}
                          </td>
                          <td className="r">{yi(it.amount_yi)}</td>
                          <td className="r"><span className="fw-reftag dim" title="该代理形态在 C-0001 主样本的次日高开率（分类基准）">{it.ref_label}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* ── 03 昨日验证 ── */}
            <section className="fw-sec" aria-label="昨日验证">
              <div className="fw-sec-head">
                <div className="fw-sec-title">
                  <span className="fw-sec-no">03</span>
                  <h4>昨日验证</h4>
                  <span className="fw-sec-sub">
                    {verify ? `${verify.prev_date} 的两张名单 → ${day.date} 实际兑现` : '归档首日 · 没有上一交易日的名单'}
                  </span>
                </div>
                <span className="fw-hint">把「昨天列出来的」和「今天实际发生的」对账 —— 这才是关注这种形态的落点</span>
              </div>

              {!verify ? (
                <div className="fw-empty">
                  这一日是归档窗口的第一天（或上一交易日无数据），没有可验证的昨日名单。
                </div>
              ) : (
                <>
                  <div className="fw-vgrid">
                    <div className="fw-vcard">
                      <div className="fw-vhead">
                        <b>昨日涨停池</b>
                        <span>{verify.lu ? `${verify.lu.n} 只 · 匹配 ${verify.lu.matched}` : '无数据'}</span>
                      </div>
                      {verify.lu ? (
                        <>
                          <div className="fw-vstats">
                            <span>今日高开率 <b>{verify.lu.gap_up_rate === null ? '—' : pctRaw(verify.lu.gap_up_rate, 1)}</b></span>
                            <span>平均 gap <b className={`t-${toneOf(verify.lu.avg_gap_pct ?? 0)}`}>{pct(verify.lu.avg_gap_pct, 2)}</b></span>
                            <span>平均开→收 <b className={`t-${toneOf(verify.lu.avg_o2c_pct ?? 0)}`}>{pct(verify.lu.avg_o2c_pct, 2)}</b></span>
                            <span>晋级率 <b>{verify.lu.promotion_rate === null ? '—' : pctRaw(verify.lu.promotion_rate, 1)}</b>（{verify.lu.promoted_n}/{verify.lu.matched}）</span>
                            <span>条件高开低走 <b>{verify.lu.fade_rate_cond === null ? '—' : pctRaw(verify.lu.fade_rate_cond, 1)}</b></span>
                            <span>平均涨跌 <b className={`t-${toneOf(verify.lu.avg_chg_pct ?? 0)}`}>{pct(verify.lu.avg_chg_pct, 2)}</b></span>
                          </div>
                          <div className="fw-vref">
                            研究参考（按昨日身位加权）<b>{rateText(verify.lu.ref_rate)}</b>
                            <span className="sep">·</span>全市场基线 {day.calibration.all.toFixed(1)}%
                            <span className="sep">·</span>当日全市场高开率 {day.market.gap_up_rate === null ? '—' : pctRaw(day.market.gap_up_rate, 1)}
                            <span className="fw-vref-note">
                              实际 vs 参考 → 样本内正常波动，不是预测对错；条件高开低走 {verify.lu.fade_rate_cond === null ? '—' : pctRaw(verify.lu.fade_rate_cond, 1)}（当日全市场高开股 {day.market.gap_pos_fade_rate === null ? '—' : pctRaw(day.market.gap_pos_fade_rate, 1)}）
                            </span>
                          </div>
                        </>
                      ) : <div className="fw-empty sm">昨日涨停池今天没有匹配到行情。</div>}
                    </div>

                    <div className="fw-vcard">
                      <div className="fw-vhead">
                        <b>昨日「出货不顺利」代理</b>
                        <span>{verify.dist ? `${verify.dist.n} 只 · 匹配 ${verify.dist.matched}` : '无数据'}</span>
                      </div>
                      {verify.dist ? (
                        <>
                          <div className="fw-vstats">
                            <span>今日高开率 <b>{verify.dist.gap_up_rate === null ? '—' : pctRaw(verify.dist.gap_up_rate, 1)}</b></span>
                            <span>平均 gap <b className={`t-${toneOf(verify.dist.avg_gap_pct ?? 0)}`}>{pct(verify.dist.avg_gap_pct, 2)}</b></span>
                            <span>平均开→收 <b className={`t-${toneOf(verify.dist.avg_o2c_pct ?? 0)}`}>{pct(verify.dist.avg_o2c_pct, 2)}</b></span>
                            <span>条件高开低走 <b>{verify.dist.fade_rate_cond === null ? '—' : pctRaw(verify.dist.fade_rate_cond, 1)}</b></span>
                            <span>平均涨跌 <b className={`t-${toneOf(verify.dist.avg_chg_pct ?? 0)}`}>{pct(verify.dist.avg_chg_pct, 2)}</b></span>
                          </div>
                          <div className="fw-vref">
                            研究参考（按代理加权）<b>{rateText(verify.dist.ref_rate)}</b>
                            <span className="sep">·</span>全市场基线 {day.calibration.all.toFixed(1)}%
                            <span className="fw-vref-note">
                              研究结论：这些代理今日高开率仍低于基线；条件高开低走 {verify.dist.fade_rate_cond === null ? '—' : pctRaw(verify.dist.fade_rate_cond, 1)} vs 当日全市场高开股 {day.market.gap_pos_fade_rate === null ? '—' : pctRaw(day.market.gap_pos_fade_rate, 1)} → 「次日高开诱多」继续未被验证
                            </span>
                          </div>
                        </>
                      ) : <div className="fw-empty sm">昨日的代理名单没有匹配到今日行情。</div>}
                    </div>
                  </div>

                  {verify.lu_items && verify.lu_items.length > 0 && (
                    <details className="fw-fold" open>
                      <summary>昨日涨停池 · 逐只兑现（{verify.lu_items.length} 只）<span className="faint"> · 点击展开/收起</span></summary>
                      <div className="fw-tablewrap">
                        <table className="fw-table fw-vtable">
                          <thead>
                            <tr>
                              <th className="l">股票</th>
                              <th>昨日身位</th>
                              <th>昨日封板质量</th>
                              <th className="r">今日 gap</th>
                              <th className="r">今日开→收</th>
                              <th className="r">今日涨跌</th>
                              <th>今日涨停</th>
                            </tr>
                          </thead>
                          <tbody>
                            {verify.lu_items.map((it) => (
                              <tr
                                key={it.code}
                                className="fw-row"
                                tabIndex={0}
                                title="点击查看个股"
                                onClick={() => openStock(it.code, it.name)}
                                onKeyDown={(e) => onRowKey(e, it.code, it.name)}
                              >
                                <td className="l"><span className="fw-name"><b>{it.name}</b><code>{it.code}</code></span></td>
                                <td><span className={`fw-badge ${it.streak && it.streak >= 4 ? 'fw-b4' : it.streak === 3 ? 'fw-b3' : it.streak === 2 ? 'fw-b2' : 'fw-b1'}`}>{it.streak && it.streak > 1 ? `${it.streak}板` : '首板'}</span></td>
                                <td>{it.quality ? <span className={`fw-q ${qualityClass(it.quality)}`}>{it.quality}</span> : <span className="fw-q none">—</span>}</td>
                                <td className={`r t-${toneOf(it.gap_pct ?? 0)}`}>{pct(it.gap_pct, 2)}</td>
                                <td className={`r t-${toneOf(it.o2c_pct ?? 0)}`}>{pct(it.o2c_pct, 2)}</td>
                                <td className={`r t-${toneOf(it.chg_pct ?? 0)}`}>{pct(it.chg_pct, 2)}</td>
                                <td>{it.is_lu ? <span className="fw-yn yes">涨停</span> : <span className="fw-yn no">未涨停</span>}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </details>
                  )}
                </>
              )}
            </section>

            <footer className="fw-foot">
              {day.notes.map((n, i) => <div key={i}>· {n}</div>)}
              <div className="fw-foot-meta">
                口径：{day.calibration.definition} · 研究基准 {day.calibration.sample} · 归档 {day.source} · built {day.built_at.replace('T', ' ')}
              </div>
            </footer>
          </div>
        )}
      </div>
    </div>
  )
}
