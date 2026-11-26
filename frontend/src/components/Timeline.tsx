/** 时间轴 §8.1 ⑥ 常驻 高64：盘后复盘 → 盘前 → 竞价 → 开盘验证 → 盘中 → 做T → 收盘日志。
 * 点击节点切换主舞台状态（§8.2 各态）。 */
import { useStore } from '../store/useStore'
import { TIMELINE } from '../store/demoData'

const TONE_COLOR: Record<string, string> = { ok: '#2e7d32', warn: '#ed6c00', block: '#d32f2f' }

export function Timeline() {
  const { phase, setPhase } = useStore()
  return (
    <nav className="timeline" aria-label="交易日时间轴">
      {TIMELINE.map((node, i) => (
        <span key={node.id} style={{ display: 'contents' }}>
          <button
            className={`tl-node ${node.phase === phase ? 'active' : ''}`}
            onClick={() => setPhase(node.phase)}
            aria-current={node.phase === phase ? 'step' : undefined}
            title={node.label}
          >
            <span className="tl-time">{node.time}</span>
            <span className="tl-label">{node.label}</span>
            <span className="tl-dot" style={{ background: TONE_COLOR[node.tone ?? 'ok'] || '#ccc' }} />
          </button>
          {i < TIMELINE.length - 1 && <span className="tl-connector" />}
        </span>
      ))}
    </nav>
  )
}
