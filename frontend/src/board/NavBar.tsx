/**
 * 导航（看板第二行）：一页一件事。
 *
 * 旧布局的问题是**没有"页"的概念** —— 所有东西都堆在一个主舞台上向下滚，
 * 十来个工具入口挤在标题右侧。这里先立骨架：五个页签 + 工具区。
 *
 * PR1 阶段页签是**占位**（`pointer-events:none`），因为真正的页面拆分在
 * PR2/PR3 做；现在只把"有哪几页"这件事定死，避免又回到一锅粥。
 */

const PAGES: Array<{ id: string; label: string; on?: boolean }> = [
  { id: 'board', label: '看板', on: true } as const,
  { id: 'pool', label: '观察池' },
  { id: 'feed', label: '团队讨论' },
  { id: 'pulse', label: '市场脉冲' },
  { id: 'verify', label: '验证清单' },
] as const

export function NavBar({}) {
  return (
    <nav className="nav3" aria-label="主导航">
      {PAGES.map((p) => (
        <button key={p.id} className={`navtab ${p.on ? 'on' : 'dim'}`} disabled={!p.on}>
          {p.label}
        </button>
      ))}
      <span className="grow" />
      <button className="navtab dim" disabled title="历史记忆 / 复盘 / 扫描 / 分时分析（PR2 接入）">工具 ▾</button>
    </nav>
  )
}