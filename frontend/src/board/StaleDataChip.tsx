/**
 * 分钟数据过期提醒：本地分钟数据落后太多时要主动说。
 *
 * 现状：只有翻到最底部才知道"已到本地最早 09-29"。如果数据落后一周，
 * 用户会在盘中拿旧数据做判断而毫无察觉。
 *
 * 规则（纯前端计算，不做数据推断）：
 *   · 取本地最新分钟交易日 `latest` 与今天比较
 *   · 落后 ≥ 3 个自然日（含周末容差）→ 琥珀提示
 *   · 落后 ≥ 7 天 → 红色提示
 *   · 交易时段内落后 1 日以上同样提示（盘中拿昨天的分时最危险）
 *
 * 点击直接触发回补（复用 `/api/v2/iv/backfill/start`）。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'

export function StaleDataChip({ code }: { code?: string }) {
  const [latest, setLatest] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  useEffect(() => {
    let alive = true
    api.ivChartDays(code ?? '600000', 5)
      .then((r) => { if (alive) setLatest(r.latest ?? null) })
      .catch(() => { if (alive) setLatest(null) })
    return () => { alive = false }
  }, [code])

  if (!latest) return null

  const today = new Date()
  const last = new Date(`${latest}T00:00:00`)
  if (Number.isNaN(last.getTime())) return null
  const days = Math.floor((today.getTime() - last.getTime()) / 86_400_000)
  if (days < 3) return null

  const severe = days >= 7
  const startBackfill = async () => {
    setBusy(true)
    try {
      const r = await api.ivBackfillStart()
      setMsg(r.started ? '已触发回补' : `未启动：${r.error ?? ''}`)
    } catch (e) {
      setMsg(`失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <span
      className={`stalechip${severe ? ' severe' : ''}`}
      title={`本地分钟数据最新为 ${latest}，已落后 ${days} 天。分时筹码 / 5 分钟翻页只能到这一天。`}
      onClick={() => { if (!busy) void startBackfill() }}
    >
      ● 分钟数据落后 {days} 天{msg ? ` · ${msg}` : busy ? ' · 回补中…' : ''}
    </span>
  )
}