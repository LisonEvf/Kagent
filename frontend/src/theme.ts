/**
 * 设计令牌（深色盯盘台）。
 * 中国市场配色：涨=红、跌=绿；判断状态：挂起=琥珀、采信=青绿、证伪=红、修正=紫。
 */
export const palette = {
  bg: '#080b11',
  panel: '#0e131b',
  panel2: '#131a24',
  panel3: '#1a2230',
  line: '#1f2836',
  lineSoft: '#17202c',
  text: '#e8eef7',
  dim: '#8b98ab',
  faint: '#5d6b7f',
  up: '#f6465d',
  down: '#0ecb81',
  flat: '#8b98ab',
  accent: '#3fa9ff',
  pending: '#f5b53d',
  confirmed: '#22c9a0',
  falsified: '#ff5c5c',
  revised: '#b57bff',
  warn: '#f5b53d',
  block: '#ff5c5c',
  flow: '#7f8ea3',
  agent: {
    review: '#4c8dff',
    plan: '#a06bff',
    flow: '#7f8ea3',
    risk: '#ff6b6b',
    auction: '#22d3ee',
    open30: '#22c55e',
    sentinel: '#f5b53d',
    journal: '#94a3b8',
    ttrade: '#fb923c',
    human: '#34d399',
  },
} as const

export const chartTheme = {
  bg: palette.panel,
  grid: '#151d29',
  text: palette.dim,
  up: palette.up,
  down: palette.down,
  line: palette.accent,
  avg: palette.pending,
  volumeUp: 'rgba(246,70,93,0.45)',
  volumeDown: 'rgba(14,203,129,0.45)',
}
