/**
 * 设计令牌（深色盯盘台）。
 * 中国市场配色：涨=红、跌=绿；判断状态：挂起=琥珀、采信=青绿、证伪=红、修正=紫。
 */
export const palette = {
  bg: '#071118',
  panel: '#0d1a22',
  panel2: '#12222b',
  panel3: '#182b36',
  line: '#203440',
  lineSoft: '#182b36',
  text: '#edf3ef',
  dim: '#b8c7c5',
  faint: '#91a6a8',
  up: '#f26d78',
  down: '#36c7a0',
  flat: '#b8c7c5',
  accent: '#7ab9ff',
  pending: '#dfae5c',
  confirmed: '#39c8a7',
  falsified: '#f47a7a',
  revised: '#d491b6',
  warn: '#dfae5c',
  block: '#f47a7a',
  flow: '#9ab0b7',
  agent: {
    review: '#7ab9ff',
    plan: '#d491b6',
    flow: '#9ab0b7',
    risk: '#f47a7a',
    auction: '#56cfe1',
    open30: '#39c8a7',
    sentinel: '#dfae5c',
    journal: '#9babb2',
    ttrade: '#e8a05c',
    human: '#56cfa4',
  },
} as const

export const chartTheme = {
  bg: palette.panel,
  grid: '#1a2c38',
  text: palette.dim,
  up: palette.up,
  down: palette.down,
  line: palette.accent,
  avg: palette.pending,
  volumeUp: 'rgba(242,109,120,0.42)',
  volumeDown: 'rgba(54,199,160,0.42)',
}
