/**
 * 持仓带：顶栏第二行常驻，把持仓从「左栏最底下」提到「一直看得见」。
 *
 * ## 为什么上顶
 *
 * 持仓是**唯一会直接亏钱的状态**，却原来埋在左栏 L3（要滚动才看得到），
 * 而顶栏放了 14 个只读数据 chip。优先级明显反了：
 * 持仓应该在视野里一直存在，市场数字反而可以进 tooltip。
 *
 * ## 交互
 *
 * - 单击持仓片 → 主舞台切到该票（PR2 接主图，当前先打开核验面板）；
 * - 长条右端 `⧉` → 把这个票**叠加**到当前主图（对比用，不切对象）；
 * - 悬停 → `title` 给出成本 / 现价 / 距止损 / 建议动作的完整说明；
 * - 空仓时**整行不渲染**（不是渲染一行空占位）：交易空仓期节省 28px。
 *
 * ## 左缘色条的含义
 *
 * 红=已进入止盈区；绿=已跌破止损；琥珀=距止损 ≤2%；灰=正常。
 * 这四个状态是**纯前端按数值算**的，不引入任何新的后端语义。
 */

import type { HoldingPlan } from '../types'
import { pct, toneOf } from '../format'

type Zone = 'profit' | 'near' | 'stop' | 'normal'

function zoneOf(h: HoldingPlan): Zone {
  // 盘前 close=0：不是"跌破止损"，是"还没有行情"
  if (!(h.close > 0)) return 'normal'
  if (h.pnl_pct >= 15) return 'profit'
  if (typeof h.stop === 'number' && h.stop > 0 && (h.close - h.stop) / h.stop <= 0.02) return 'near'
  return 'normal'
}

const ZONE_LABEL: Record<Zone, string> = {
  profit: '止盈区',
  near: '距止损 ≤2%',
  stop: '已破止损',
  normal: '正常',
}

export function PositionStrip({
  holdings,
  activeCode,
  onOpen,
  onOverlay,
  onManage,
}: {
  holdings: HoldingPlan[]
  /** 正在主舞台显示的标的（高亮对应持仓片） */
  activeCode?: string
  onOpen: (code: string, name: string) => void
  onOverlay?: (code: string, name: string) => void
  /** 打开持仓管理（录入 / 删除；管理入口必须在空仓时也能到达，由「更多」菜单兜底） */
  onManage?: () => void
}) {
  if (!holdings || holdings.length === 0) return null
  const noQuote = holdings.every((h) => !(h.close > 0))
  const totalPnl = holdings.reduce((s, h) => s + (h.pnl_amount ?? 0), 0)

  return (
    <div className="posstrip" role="list" aria-label="持仓">
      <span className="lbl">持仓 {holdings.length}</span>
      <span className="chip3 k" title="持仓合计浮动盈亏">
        合计 <b className={noQuote ? 'faint' : toneOf(totalPnl)}>{noQuote ? '待开盘' : `${totalPnl >= 0 ? '+' : ''}${totalPnl.toFixed(2)}`}</b>
      </span>
      {onManage && (
        <button type="button" className="chip3 btn pos-manage" onClick={onManage}
          title="管理本地持仓：录入 / 删除（已录错的持仓可在这里删掉）">
          管理
        </button>
      )}
      {holdings.map((h) => {
        const zone = zoneOf(h)
        return (
          <button
            type="button"
            key={h.code}
            role="listitem"
            className={`poscard zone-${zone}${activeCode === h.code ? ' on' : ''}`}
            onClick={() => onOpen(h.code, h.name)}
            title={
              `${h.name} ${h.code}\n成本 ${h.cost?.toFixed(2)} · 现价 ${h.close?.toFixed(2)} · ${h.shares} 股\n`
              + `盈亏 ${pct(h.pnl_pct)}（${h.pnl_amount >= 0 ? '+' : ''}${h.pnl_amount?.toFixed(2)}）\n`
              + `止损 ${h.stop?.toFixed(2)}（距 ${h.close > 0 ? (((h.close - h.stop) / h.close) * 100).toFixed(1) : '—'}%）· ${ZONE_LABEL[zone]}\n`
              + `建议：${h.action || '—'}\n${h.reason || ''}`
            }
          >
            <span className="edge" />
            <span className="nm">{h.name}</span>
            
            <span className="stop">
              盈亏 <b className={toneOf(h.pnl_pct ?? 0)}>{pct(h.pnl_pct)}</b>
              <span className="sep"> · </span>止 {h.stop?.toFixed(2) ?? '—'}
            </span>
            {onOverlay && (
              <button
                type="button"
                className="poscard-overlay"
                onClick={(e) => { e.stopPropagation(); onOverlay(h.code, h.name) }}
                title="叠加到主图对比（不切换对象）"
              >
                ⧉
              </button>
            )}
          </button>
        )
      })}
    </div>
  )
}
