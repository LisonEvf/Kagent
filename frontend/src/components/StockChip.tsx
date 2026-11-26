/** 标的芯片 §8.6：名称+代码+可点；点击唤起核验面板。 */
import { BADGE_GLYPH } from '../types'
import type { StockChip as StockChipType } from '../types'

const LAYER_COLOR: Record<string, string> = { L1: '#ffd54f', L2: '#4fc3f7', L3: '#a1887f' }

export function StockChip({
  stock,
  onClick,
}: {
  stock: StockChipType
  onClick?: (code: string, name: string) => void
}) {
  const sign = stock.changePct === undefined ? '' : stock.changePct > 0 ? '+' : ''
  const chgCls = stock.changePct === undefined ? '' : stock.changePct > 0 ? 'up' : stock.changePct < 0 ? 'down' : ''
  return (
    <span
      className="watch-item"
      onClick={() => onClick?.(stock.code, stock.name)}
      title={`点击核验 ${stock.code}`}
    >
      {stock.alert && <span className="corner-badge">!</span>}
      <span className="layer-tag" style={{ borderColor: LAYER_COLOR[stock.layer] }}>
        {stock.layer}
      </span>
      <span className="role-dot" style={{ background: LAYER_COLOR[stock.layer] }} />
      <span className="name">{stock.name}</span>
      {stock.badge && (
        <span className="chip-badge" title={stock.badge}>
          {BADGE_GLYPH[stock.badge]}
        </span>
      )}
      <span className={`chg ${chgCls}`}>{sign}{stock.changePct}%</span>
    </span>
  )
}
