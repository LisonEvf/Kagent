/**
 * 盘中聚焦关注：值得关注标的并列实时分时图。
 *
 * 每张卡三件事一眼可见：
 *   1. 实时分时（复用 /api/v2/stock 的 intraday，20s 刷新，自动去重缓存）；
 *   2. 重点关注原因（后端 focus_watch 的 why，原样展示，不改口径）；
 *   3. 关键线段（frontend 规则挑出的最大涨幅窗口；仅作为理由的辅助证据）。
 *
 * 点击标题进入个股详情；图表本身保留十字光标，不用整卡点击遮挡交互。
 */

import { useEffect, useMemo } from 'react'
import type { FocusItem, IntradayPoint } from '../types'
import { IntradayChart } from './IntradayChart'
import { findFocusSegment, type FocusKeySegment } from './focusChartModel'
import { useFocus } from './useFocus'
import { prefetchStock, useStock } from './useStockCache'
import { toneOf } from '../format'

const REFRESH_MS = 20_000

function pctText(v: number): string {
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`
}

function FocusChartCard({ item }: { item: FocusItem }) {
  const detail = useStock(item.code)
  const open = () => useFocus.getState().openStock(item.code, item.name)
  const points: IntradayPoint[] = detail?.intraday ?? []
  const segment: FocusKeySegment | null = useMemo(
    () => findFocusSegment(points, item.signals),
    [points, item.signals],
  )
  const quality = detail?.data_quality?.quality

  return (
    <article className="focus-chart-card">
      <header className="fcc-head">
        <button type="button" className="fcc-title" onClick={open}
          aria-label={`${item.name} ${item.code}，查看个股详情`}>
          <b>{item.name}</b>
          <code>{item.code}</code>
        </button>
        <span className={`fcc-chg ${toneOf(item.chg)}`}>{pctText(item.chg)}</span>
        <span className="wa-focus-tag">{item.signal_labels.join(' + ') || '聚焦'}</span>
        <span className="fcc-score faint" title="聚焦排序分，不是胜率">分 {Math.round(item.score)}</span>
      </header>

      <div className="fcc-chart">
        {points.length >= 2 ? (
          <IntradayChart
            points={points}
            preClose={detail?.quote?.pre_close}
            height={232}
            highlight={segment}
          />
        ) : (
          <div className="fcc-empty">
            {detail ? '当前没有可用的分时数据' : '读取实时分时…'}
          </div>
        )}
      </div>

      <div className="fcc-seg">
        {segment ? (
          <>
            <span className="fcc-seg-k">关键线段</span>
            <b className="mono">{segment.start}–{segment.end}</b>
            <span className="fcc-seg-gain">{pctText(segment.gainPct)}</span>
            <span className="fcc-seg-method faint">{segment.method}</span>
          </>
        ) : (
          <span className="faint">分时点不足或没有连续上行，暂不标关键线段。</span>
        )}
        <span className="fcc-live faint" title={detail?.data_quality?.collected_at || ''}>
          {quality === 'degraded' ? '行情降级 · ' : ''}自动刷新 20s
        </span>
      </div>

      <div className="fcc-why">
        <div className="fcc-why-title">值得关注的原因</div>
        <ul>
          {item.why.map((w, i) => <li key={i}>{w}</li>)}
        </ul>
      </div>
    </article>
  )
}

export function FocusChartDeck({ items }: { items: FocusItem[] }) {
  const codes = items.map((it) => it.code)
  const key = codes.join(',')

  useEffect(() => {
    if (!codes.length) return
    // 缓存 TTL 是 15s；每 20s 预取一次即可让每张图都拿到最新一笔。
    const timer = window.setInterval(() => {
      for (const code of codes) void prefetchStock(code)
    }, REFRESH_MS)
    return () => window.clearInterval(timer)
    // key 已完整表达 codes，避免每个轮询轮次重建定时器
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  if (!items.length) return null
  return (
    <div className="focus-chart-deck" aria-label="值得关注标的实时分时">
      {items.map((item) => <FocusChartCard key={item.code} item={item} />)}
    </div>
  )
}
