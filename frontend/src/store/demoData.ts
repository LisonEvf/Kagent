/**
 * 演示数据（plan §10 情景 C 主线）：覆盖 S0-S9 各态的结论卡、讨论流、证据链。
 * 结构对齐后端 pydantic 契约；真实后端上线后由 SSE 流替换本文件。
 */
import type {
  ConclusionCard,
  DiscussionMessage,
  EvidenceBundle,
  PhaseState,
  StockChip,
  TimelineNode,
} from '../types'

// ───────── 证据链（§8.3 四 TAB）─────────
export const EVIDENCE: Record<string, EvidenceBundle> = {
  'EVT-REVIEW-001': {
    eventId: 'EVT-REVIEW-001',
    agent: 'ReviewAgent',
    conclusion: '结构判定：抱团延续',
    inputs: [
      { field: 'limit_up_count', value: '12 家', collectedAt: '14:58:02', source: 'opentdx:limit_up_pool', quality: 'ok', derived: false },
      { field: 'fail_limit_rate', value: '18%', collectedAt: '14:58:03', source: 'opentdx:derived', quality: 'ok', derived: true },
      { field: 'sector_board_members', value: '机器人 +8/32', collectedAt: '14:58:05', source: 'opentdx:board_members', quality: 'warn', derived: false },
      { field: 'capital_flow_main_net', value: '+1.2 亿', collectedAt: '14:57:58', source: 'opentdx:capital_flow', quality: 'ok', derived: false },
    ],
    llm: [
      { idx: 1, text: '汇总四维证据：大盘涨停 12 家、炸板率 18%、机器人板块异动、主力资金净流入。', inputRefs: ['limit_up_count', 'fail_limit_rate', 'sector_board_members', 'capital_flow_main_net'], promptId: 'P_REVIEW_01', summary: '证据汇总' },
      { idx: 2, text: '结构判定：抱团延续。置信度 0.75。', inputRefs: ['limit_up_count', 'sector_board_members'], promptId: 'P_REVIEW_01', summary: '结构判定' },
    ],
    rules: [
      { ruleId: 'R_STRUCT', threshold: 'limit_up>=10 && fail_limit<0.25', result: 'pass', note: '12 家 & 18%' },
      { ruleId: 'R_SECTOR', threshold: '板块异动>=3 只', result: 'pass', note: '机器人 8 只' },
      { ruleId: 'R_TIMING', threshold: 'main_net>0', result: 'pass', note: '+1.2 亿' },
    ],
    verification: [
      { nodeId: 'V-001', phase: 'AFTER_HOURS_REVIEW', time: '15:02:11', badgeBefore: 'pending', badgeAfter: 'confirmed', eventId: 'EVT-REVIEW-001' },
    ],
    rawJson: '{"agent":"ReviewAgent","structure":"grouping","confidence":0.75,"rule_versions":["R_STRUCT:1.3"]}',
  },
  'EVT-AUC-002': {
    eventId: 'EVT-AUC-002',
    agent: 'AuctionAgent',
    conclusion: '竞价 pending · 龙头高开 2.1% 但量不足',
    inputs: [
      { field: 'leader_open_pct', value: '+2.1%', collectedAt: '09:24:50', source: 'opentdx:auction', quality: 'ok', derived: false },
      { field: 'auction_volume_ratio', value: '0.9x', collectedAt: '09:24:50', source: 'opentdx:auction', quality: 'warn', derived: false },
      { field: 'sector_high_open_ratio', value: '55%', collectedAt: '09:24:51', source: 'opentdx:board_members', quality: 'ok', derived: false },
    ],
    llm: [
      { idx: 1, text: '对照假设卡验证点：龙头高开达标，竞价量 0.9x 不足，板块高开 55% 达标。', inputRefs: ['leader_open_pct', 'auction_volume_ratio', 'sector_high_open_ratio'], promptId: 'P_AUCTION_01', summary: '竞价打勾' },
    ],
    rules: [
      { ruleId: 'R_AUC_OPEN', threshold: 'leader_open>=2%', result: 'pass', note: '+2.1%' },
      { ruleId: 'R_AUC_VOL', threshold: 'vol_ratio>=1.2', result: 'fail', note: '0.9x' },
    ],
    verification: [
      { nodeId: 'V-002', phase: 'AUCTION', time: '09:25:00', badgeBefore: 'confirmed', badgeAfter: 'pending', eventId: 'EVT-AUC-002', chartRef: { code: '600519', time: '09:25' } },
    ],
    rawJson: '{"agent":"AuctionAgent","result":"pending","points":{"open":"pass","volume":"fail","sector":"pass"}}',
  },
  'EVT-OPEN-003': {
    eventId: 'EVT-OPEN-003',
    agent: 'Open30Agent',
    conclusion: '❌ 开盘验证证伪 · 板块涨停 9→4 · 炸板 25%',
    inputs: [
      { field: 'sector_limit_up_before', value: '9 家', collectedAt: '09:31:00', source: 'opentdx:limit_up_pool', quality: 'ok', derived: false },
      { field: 'sector_limit_up_after', value: '4 家', collectedAt: '09:58:00', source: 'opentdx:limit_up_pool', quality: 'ok', derived: false },
      { field: 'fail_limit_rate', value: '25%', collectedAt: '09:58:00', source: 'opentdx:derived', quality: 'ok', derived: true },
      { field: 'leader_board_time', value: '晚于昨日', collectedAt: '09:58:01', source: 'opentdx:auction', quality: 'ok', derived: false },
    ],
    llm: [
      { idx: 1, text: '开盘 30 分钟核验：板块涨停 9→4（跌破 6 家阈值），炸板率 18%→25% 升破 20%，龙头封板晚于昨日。', inputRefs: ['sector_limit_up_before', 'sector_limit_up_after', 'fail_limit_rate', 'leader_board_time'], promptId: 'P_OPEN30_01', summary: '开盘核验' },
      { idx: 2, text: '裁决：falsified。证伪旧抱团卡，触发新结构「撤退」提示。', inputRefs: ['sector_limit_up_after', 'fail_limit_rate'], promptId: 'P_OPEN30_01', summary: '证伪裁决' },
    ],
    rules: [
      { ruleId: 'R_STRUCT', threshold: 'sector_limit_up>=6', result: 'fail', note: '9→4' },
      { ruleId: 'R_SECTOR', threshold: 'fail_limit_rate<0.20', result: 'fail', note: '25%' },
      { ruleId: 'R_TIMING', threshold: 'leader_board_early', result: 'fail', note: '晚于昨日' },
    ],
    verification: [
      { nodeId: 'V-003', phase: 'OPEN_VERIFY', time: '09:58:05', badgeBefore: 'confirmed', badgeAfter: 'recompute', eventId: 'EVT-OPEN-003', chartRef: { code: '600519', time: '09:58' } },
    ],
    rawJson: '{"agent":"Open30Agent","result":"falsified","failed_points":[3],"fallback":"retreat"}',
  },
  'EVT-INTRA-004': {
    eventId: 'EVT-INTRA-004',
    agent: 'IntradaySentinel',
    conclusion: '⚠ STYLE_SHIFT · 结构维度⚠+资金维度⚠',
    inputs: [
      { field: 'sector_anomaly_count', value: '机器人 4 只异动', collectedAt: '11:05:12', source: 'opentdx:board_members', quality: 'ok', derived: false },
      { field: 'size_bias_minutes', value: '35 min', collectedAt: '11:05:12', source: 'opentdx:derived', quality: 'ok', derived: true },
      { field: 'divergence_type', value: '机器人价涨+净流出', collectedAt: '11:05:13', source: 'opentdx:capital_flow', quality: 'ok', derived: false },
    ],
    llm: [],
    rules: [
      { ruleId: 'R_STRUCT', threshold: 'sector_anomaly>=3', result: 'pass', note: '4 只' },
      { ruleId: 'R_FLOW', threshold: 'size_bias>=30min', result: 'pass', note: '35 min' },
      { ruleId: 'R_FLOW_NOTE', threshold: '资金流不进入触发条件', result: 'skip', note: '仅交叉验证', flowNotTriggered: true },
    ],
    verification: [
      { nodeId: 'V-004', phase: 'INTRADAY_MONITOR', time: '11:05:15', badgeBefore: 'recompute', badgeAfter: 'pending', eventId: 'EVT-INTRA-004', chartRef: { code: '600519', time: '11:05' } },
    ],
    rawJson: '{"agent":"IntradaySentinel","kind":"style_shift","confidence":1.0,"dims":{"struct":"pass","flow":"pass"}}',
  },
  'EVT-RISK-005': {
    eventId: 'EVT-RISK-005',
    agent: 'RiskAgent',
    conclusion: '🚫 触发 R8：假设证伪禁止新开仓 · 仓位降至 40%',
    inputs: [
      { field: 'open30_result', value: 'falsified', collectedAt: '09:58:05', source: 'EVT-OPEN-003', quality: 'ok', derived: false },
      { field: 'intent_position', value: '开新仓 20%', collectedAt: '09:58:06', source: 'intent', quality: 'ok', derived: false },
    ],
    llm: [],
    rules: [
      { ruleId: 'R8', threshold: 'open30!=falsified for new long', result: 'fail', note: '证伪后禁新开仓' },
      { ruleId: 'R3', threshold: 'position<=40%', result: 'pass', note: '已降至 40%' },
    ],
    verification: [
      { nodeId: 'V-005', phase: 'OPEN_VERIFY', time: '09:58:08', badgeBefore: 'pending', badgeAfter: 'pending', eventId: 'EVT-RISK-005' },
    ],
    rawJson: '{"agent":"RiskAgent","passed":false,"blocks":["R8"],"position":0.4}',
  },
}

// ───────── 讨论流（§8.4 全日）─────────
export const DISCUSSION: DiscussionMessage[] = [
  { id: 'm1', eventId: 'EVT-REVIEW-001', agent: 'ReviewAgent', role: 'review', phase: '盘后复盘', time: '15:02', text: '结构判定：抱团延续，置信度 0.75。龙头 600519 高开 2.1%，机器人板块 +8/32。', atRefs: [], inputRef: 'EVT-REVIEW-001', ruleVersion: 'R_STRUCT:1.3', rawInput: '{"limit_up_count":12,"fail_limit_rate":0.18,"sector":"机器人+8/32","main_net":1.2e8}', unverifiable: false },
  { id: 'm2', eventId: 'EVT-REVIEW-001', agent: 'ReviewAgent', role: 'review', phase: '盘后复盘', time: '15:02', text: '② 结构判定：抱团延续。置信度 0.75。', atRefs: [], inputRef: 'EVT-REVIEW-001', ruleVersion: 'R_STRUCT:1.3', rawInput: '{"structure":"grouping","confidence":0.75}', unverifiable: false },
  { id: 'm3', eventId: 'EVT-PLAN-000', agent: 'PlanAgent', role: 'plan', phase: '预案待审', time: '16:40', text: '@ReviewAgent 采纳抱团假设，生成三档预案，验证点已写入观察池。', atRefs: ['ReviewAgent'], inputRef: 'EVT-REVIEW-001', ruleVersion: 'P_PLAN_01', rawInput: '{"scenarios":["above","inline","below"]}', unverifiable: false },
  { id: 'm4', eventId: 'EVT-FLOW-000', agent: 'FlowAgent', role: 'flow', phase: '盘后复盘', time: '16:42', text: '资金背离：机器人价涨 + 净流出。⚠ 仅标注，不触发。', atRefs: [], inputRef: 'EVT-REVIEW-001', ruleVersion: '-', rawInput: '{"type":"price_up_flow_out","confirmed":false}', unverifiable: true },
  { id: 'm5', eventId: 'EVT-AUC-002', agent: 'AuctionAgent', role: 'auction', phase: '竞价', time: '09:22', text: '龙头高开 2.1% 但有量不足（0.9x）。判定：pending。', atRefs: [], inputRef: 'EVT-AUC-002', ruleVersion: 'R_AUC_VOL:1.1', rawInput: '{"leader_open":0.021,"vol_ratio":0.9}', unverifiable: false },
  { id: 'm6', eventId: 'EVT-AUC-002', agent: 'AuctionAgent', role: 'auction', phase: '竞价', time: '09:25', text: '@PlanAgent 竞价 pending，徽章 ⏳ 待开盘验证。', atRefs: ['PlanAgent'], inputRef: 'EVT-AUC-002', ruleVersion: 'R_AUC_VOL:1.1', rawInput: '{"result":"pending"}', unverifiable: false },
  { id: 'm7', eventId: 'EVT-OPEN-003', agent: 'Open30Agent', role: 'open30', phase: '开盘验证', time: '09:45', text: '❌ 证伪！板块涨停 9→4，炸板率 25%。@RiskAgent 建议降档。', atRefs: ['RiskAgent'], inputRef: 'EVT-OPEN-003', ruleVersion: 'R_STRUCT:1.3', rawInput: '{"sector_limit_up":[9,4],"fail_limit_rate":0.25}', unverifiable: false },
  { id: 'm8', eventId: 'EVT-RISK-005', agent: 'RiskAgent', role: 'risk', phase: '开盘验证', time: '09:46', text: '🚫 触发 R8：假设证伪禁止新开仓。仓位降至 40%。', atRefs: ['Open30Agent'], inputRef: 'EVT-RISK-005', ruleVersion: 'R8:2.0', rawInput: '{"passed":false,"blocks":["R8"]}', unverifiable: false },
  { id: 'm9', eventId: 'EVT-INTRA-004', agent: 'IntradaySentinel', role: 'sentinel', phase: '盘中', time: '11:05', text: '⚠ 风格切换告警：结构维度⚠（机器人 4 只异动）+ 资金维度⚠（背离 35min）。暂停观察池开仓，转人工复核。', atRefs: [], inputRef: 'EVT-INTRA-004', ruleVersion: 'R_STRUCT:1.3/R_FLOW:1.0', rawInput: '{"dims":{"struct":"pass","flow":"pass"}}', unverifiable: false },
  { id: 'm10', eventId: 'EVT-INTRA-004', agent: 'IntradaySentinel', role: 'sentinel', phase: '盘中', time: '11:30', text: '算力板块涨停 5 家，新结构「算力试探」升级待确认。@RiskAgent 评估 R9 入池门槛。', atRefs: ['RiskAgent'], inputRef: 'EVT-INTRA-004', ruleVersion: 'R9:1.2', rawInput: '{"new_structure":"算力","limit_up":5}', unverifiable: false },
  { id: 'm11', eventId: 'EVT-RISK-006', agent: 'RiskAgent', role: 'risk', phase: '盘中', time: '11:31', text: 'R9 入池校验：异动 5 只≥3，但人工确认缺失 → 暂不入池。', atRefs: ['IntradaySentinel'], inputRef: 'EVT-INTRA-004', ruleVersion: 'R9:1.2', rawInput: '{"anomaly_count":5,"human_confirmed":false}', unverifiable: false },
  { id: 'm12', eventId: 'EVT-HUMAN-000', agent: '你', role: 'human', phase: '开盘验证', time: '09:47', text: '确认降档，持仓减半，放弃新开仓。', atRefs: [], rawInput: '{"action":"confirm_downgrade","position_cut":0.5}', unverifiable: false },
]

// ───────── 左栏观察池（§8.2 三栏 L1/L2/L3）─────────
export const WATCH_POOL: StockChip[] = [
  { code: 'SH600519', name: '贵州茅台', layer: 'L1', changePct: 1.2, role: 'leader', badge: 'confirmed', alert: false },
  { code: 'SZ300750', name: '宁德时代', layer: 'L1', changePct: -0.6, role: 'candidate', badge: 'pending' },
  { code: 'SH600519', name: '机器人板块', layer: 'L2', changePct: 2.4, role: 'leader', badge: 'recompute', alert: true },
  { code: 'SZ002371', name: '北方华创', layer: 'L2', changePct: 3.1, role: 'pioneer', badge: 'pending' },
  { code: 'SH688981', name: '中芯国际', layer: 'L2', changePct: 1.8, role: 'military', badge: 'confirmed' },
  { code: 'SZ000001', name: '平安银行', layer: 'L3', changePct: -1.1, role: 'holding', badge: 'confirmed' },
  { code: 'SH600588', name: '用友网络', layer: 'L3', changePct: 4.2, role: 'holding', badge: 'pending', alert: true },
]

// ───────── 时间轴（§8.1 ⑥ 常驻）─────────
export const TIMELINE: TimelineNode[] = [
  { id: 't1', time: '15:00', label: '盘后复盘', phase: 'AFTER_HOURS_REVIEW', active: false, tone: 'ok' },
  { id: 't2', time: '08:30', label: '盘前', phase: 'PREMARKET', active: false, tone: 'ok' },
  { id: 't3', time: '09:15', label: '竞价', phase: 'AUCTION', active: false, tone: 'warn' },
  { id: 't4', time: '09:30', label: '开盘验证', phase: 'OPEN_VERIFY', active: false, tone: 'block' },
  { id: 't5', time: '11:05', label: '盘中监控', phase: 'INTRADAY_MONITOR', active: false, tone: 'warn' },
  { id: 't6', time: '14:00', label: '做 T', phase: 'T_WINDOW', active: false, tone: 'ok' },
  { id: 't7', time: '15:00', label: '收盘日志', phase: 'CLOSE_JOURNAL', active: false, tone: 'ok' },
]

// ───────── 各态主舞台内容卡（§8.2）─────────
export const PHASE_CARDS: Record<string, ConclusionCard[]> = {
  AFTER_HOURS_REVIEW: [
    {
      id: 'card-review-001',
      agent: 'ReviewAgent',
      role: 'review',
      title: '结构假设卡 · 抱团延续',
      conclusion: '抱团结构延续，龙头 600519 领涨。',
      confidence: 0.75,
      badge: 'confirmed',
      evidenceSummary: '涨停 12 家 · 炸板率 18% · 机器人 +8/32 · 主力 +1.2 亿',
      source: 'opentdx',
      missingEvidence: false,
      falsifyConditions: ['板块涨停跌破 6 家', '炸板率升破 20%'],
      cardType: 'review',
      eventId: 'EVT-REVIEW-001',
      showEvidence: true,
      showJournal: true,
      showVerify: true,
      showAccept: true,
    },
  ],
  PLAN_READY: [
    { id: 'card-plan-above', agent: 'PlanAgent', role: 'plan', title: '超预期（above）', conclusion: '如果板块涨停≥8 且龙头封板早 → 加仓至 60%', confidence: 0.6, badge: 'pending', evidenceSummary: '条件/动作/仓位三栏', source: 'plan', missingEvidence: false, falsifyConditions: ['板块涨停跌破 6 家'], cardType: 'plan', eventId: 'EVT-PLAN-000', showEvidence: false, showJournal: false, showVerify: true, showAccept: true },
    { id: 'card-plan-inline', agent: 'PlanAgent', role: 'plan', title: '符合预期（inline）', conclusion: '如果板块涨停 6-8 家 → 维持仓位 40%', confidence: 0.7, badge: 'pending', evidenceSummary: '条件/动作/仓位三栏', source: 'plan', missingEvidence: false, falsifyConditions: ['板块涨停跌破 6 家'], cardType: 'plan', eventId: 'EVT-PLAN-000', showEvidence: false, showJournal: false, showVerify: true, showAccept: true },
    { id: 'card-plan-below', agent: 'PlanAgent', role: 'plan', title: '低于预期（below）', conclusion: '如果板块涨停<6 家 → 减仓至 20%', confidence: 0.5, badge: 'pending', evidenceSummary: '条件/动作/仓位三栏', source: 'plan', missingEvidence: false, falsifyConditions: ['炸板率升破 25%'], cardType: 'plan', eventId: 'EVT-PLAN-000', showEvidence: false, showJournal: false, showVerify: true, showAccept: true },
  ],
  OPEN_VERIFY: [
    {
      id: 'card-open-003',
      agent: 'Open30Agent',
      role: 'open30',
      title: '开盘验证 · 已证伪',
      conclusion: '抱团假设证伪，板块涨停 9→4，新结构「撤退」。',
      confidence: 0.9,
      badge: 'recompute',
      evidenceSummary: '涨停家数 9→4 · 炸板率 18%→25% · 龙头封板晚于昨日',
      source: 'opentdx',
      missingEvidence: false,
      falsifyConditions: [],
      cardType: 'verification',
      eventId: 'EVT-OPEN-003',
      showEvidence: true,
      showJournal: true,
      showVerify: true,
      showAccept: false,
    },
    {
      id: 'card-risk-005',
      agent: 'RiskAgent',
      role: 'risk',
      title: '风控裁决 · 已拦截',
      conclusion: '触发 R8：假设证伪禁止新开仓，仓位降至 40%。',
      confidence: 1.0,
      badge: 'falsified',
      evidenceSummary: 'R8 拦截 · 仓位≤40%',
      source: 'rules',
      missingEvidence: false,
      cardType: 'risk',
      eventId: 'EVT-RISK-005',
      showEvidence: true,
      showJournal: false,
      showVerify: true,
      showAccept: false,
    },
  ],
  INTRADAY_MONITOR: [
    {
      id: 'card-intra-004',
      agent: 'IntradaySentinel',
      role: 'sentinel',
      title: '风格切换告警 · STYLE_SHIFT',
      conclusion: '结构维度⚠ + 资金维度⚠ 双维度触发，暂停观察池开仓。',
      confidence: 1.0,
      badge: 'pending',
      evidenceSummary: '机器人 4 只异动 · 大小盘背离 35min · 资金背离仅验证',
      source: 'opentdx',
      missingEvidence: false,
      falsifyConditions: ['背离收敛至 30min 内', '板块异动回落至 3 只以下'],
      cardType: 'verification',
      eventId: 'EVT-INTRA-004',
      showEvidence: true,
      showJournal: false,
      showVerify: true,
      showAccept: true,
    },
  ],
  T_WINDOW: [
    {
      id: 'card-t-001',
      agent: 'TTradingAgent',
      role: 'ttrade',
      title: '做 T 建议 · 反 T（用友网络）',
      conclusion: '偏离均价 +4.2% 且量能衰减，建议反 T，仓位≤1/3，当日了结。',
      confidence: 0.72,
      badge: 'pending',
      evidenceSummary: '偏离 +4.2% · 量能萎缩 · 龙头封板',
      source: 'opentdx',
      missingEvidence: false,
      falsifyConditions: ['放量突破昨高则 T 飞不追回'],
      cardType: 't',
      eventId: 'EVT-T-001',
      showEvidence: true,
      showJournal: false,
      showVerify: true,
      showAccept: true,
    },
  ],
  CLOSE_JOURNAL: [
    {
      id: 'card-journal-001',
      agent: 'JournalAgent',
      role: 'journal',
      title: '收盘日志 · 偏差对照',
      conclusion: '预期 inline，实际 below；炸板率升、板块涨停 9→4。',
      confidence: 1.0,
      badge: 'warning',
      verifiedAt: '15:00:32',
      evidenceSummary: '偏差：炸板率升 25% · 执行无预案外交易',
      source: 'rules',
      missingEvidence: false,
      cardType: 'journal',
      eventId: 'EVT-REVIEW-001',
      showEvidence: true,
      showJournal: false,
      showVerify: false,
      showAccept: false,
    },
  ],
}

// 无结论卡的状态（主舞台为空或占位）；BLOCK/RISK_HALT 由 RiskHaltStage 渲染
export const EMPTY_PHASES: Set<PhaseState> = new Set(['IDLE', 'PREMARKET'])
