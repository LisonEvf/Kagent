/** 左栏 ③ WatchPool §8.1 三栏：L1 大盘情绪 · L2 主线核心 · L3 持仓与候选。
 * 盘中折叠为图标条；折叠后左侧带角标（§8.2 折叠规则）。 */
import { useStore } from '../store/useStore'
import { StockChip } from './StockChip'
import { WATCH_POOL } from '../store/demoData'

const LAYER_TITLE: Record<string, string> = {
  L1: 'L1 大盘情绪',
  L2: 'L2 主线核心',
  L3: 'L3 持仓与候选',
}

export function WatchPool() {
  const { leftCollapsed, leftCorner, openVerify } = useStore()

  return (
    <aside className="watchpool" aria-label="观察池">
      {leftCollapsed && leftCorner > 0 && <span className="corner-badge" title="有未读事件">{leftCorner}</span>}
      {(['L1', 'L2', 'L3'] as const).map((layer) => (
        <div key={layer}>
          <div className="layer-title">{LAYER_TITLE[layer]}</div>
          {WATCH_POOL.filter((s) => s.layer === layer).map((s) => (
            <StockChip key={s.code + s.name} stock={s} onClick={openVerify} />
          ))}
        </div>
      ))}
    </aside>
  )
}
