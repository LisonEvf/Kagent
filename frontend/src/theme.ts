/**
 * 主题：语义化配色（plan §8.7）。
 * 动画只用于徽章状态变更（脉冲一次）；不做持续性动画。
 */
export const palette = {
  // 语义色
  pass: '#2e7d32',        // 通过/采信 绿
  passBg: 'rgba(46,125,50,0.12)',
  warn: '#ed6c00',        // 警告/待定 黄
  warnBg: 'rgba(237,108,0,0.12)',
  block: '#d32f2f',       // 拦截/证伪 红
  blockBg: 'rgba(211,47,47,0.12)',
  flow: '#546e7a',        // 资金背离 灰蓝
  corrected: '#9e9e9e',   // 已修正 灰
  ink: '#1a1a1a',
  inkS: '#5f6368',        // 次级文字
  inkSS: '#9aa0a6',       // 三级文字
  line: '#e0e0e0',        // 边框
  surface: '#ffffff',
  surfaceAlt: '#f7f8fa',
  panel: '#0f1216',       // 暗色侧栏底
  panelAlt: '#161a20',
  iconBar: '#20262e',

  // 角色色（讨论流 §8.4）
  roleReview: '#1565c0',  // 复盘 蓝
  rolePlan: '#7b1fa2',    // 预案 紫
  roleFlow: '#00838f',    // 验证 青
  roleRisk: '#d32f2f',    // 风控 红
  roleHuman: '#2e7d32',   // 人工 绿
  roleCapital: '#546e7a', // 资金 灰
} as const

export type Palette = typeof palette

export const statusTone: Record<string, { label: string; color: string; dot: string }> = {
  ATTACK: { label: '攻', color: palette.block, dot: palette.block },
  DEFEND: { label: '守', color: palette.pass, dot: palette.pass },
  OBSERVE: { label: '观', color: palette.warn, dot: palette.warn },
} as const

export const riskTone: Record<string, string> = {
  OK: palette.pass,
  WARN: palette.warn,
  BLOCK: palette.block,
} as const
