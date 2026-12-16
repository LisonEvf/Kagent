/**
 * 看板焦点状态：现在主图位在显示什么。
 *
 * ## 为什么要单独一个 store
 *
 * 主图位有**两种形态、多组参数**（看板模式：板块/大盘/资金流；个股模式：某只票 +
 * 某个页签 + 某一天）。这些状态要同时被四处读：主图区、观察池高亮、持仓带高亮、
 * 时间轴回看。塞进 `useStore`（行情数据仓库）会让数据层和视图层耦合，
 * 塞进 URL 又太重（还要能在两栏之间即时联动）。
 *
 * 所以独立一个极小的 store，并且**所有切换都走这里**，只有一个真相：
 *
 *   mode = 'board'   → 看板模式（comparison 决定比什么）
 *   mode = 'stock'   → 个股模式（code + tab + reviewDay）
 *
 * ## reviewDay（回看）
 *
 * 非空时表示"正在回看某个历史交易日"，主图与个股都按那天取数；
 * 置空 = 回到实时。这是 PR3 时间轴回看的数据基础。
 */

import { create } from 'zustand'

export type BoardComparison = 'sector' | 'index' | 'flow' | 'deck'
export type CompareRange = 'day' | 'week' | 'month'
export type StockTab = 'intraday' | 'm5' | 'volume' | 'm15' | 'm30' | 'm60' | 'daily' | 'analysis'

/**
 * 个股页的"周期切换"（仿 Binance 交易页）。
 *
 * 不再是「分时 / 日K / 筹码 / 竞价」四个概念不同的页签：
 * 筹码与竞价改成右侧**常驻**面板（它们本来就该和主图同时可见），
 * 剩下的一条是纯粹的**周期**刻度：分时（1分钟+均价）→ 5/15/30/60 分钟 → 日K。
 */
export const STOCK_TABS: Array<{ id: StockTab; label: string }> = [
  { id: 'intraday', label: '分时' },
  { id: 'm5', label: '5分' },
  { id: 'volume', label: '量能结构' },
  { id: 'm15', label: '15分' },
  { id: 'm30', label: '30分' },
  { id: 'm60', label: '60分' },
  { id: 'daily', label: '日K' },
  { id: 'analysis', label: '分析' },
]

interface FocusState {
  mode: 'board' | 'stock'
  comparison: BoardComparison
  /** 看板对比图的时间窗：1日(5根) / 5日 / 30日 */
  range: CompareRange
  /** 看板模式正在对比的题材线 id；空 = 自动选（当日涨停最多的线） */
  lineId: string
  code: string
  name: string
  tab: StockTab
  /** 回看日（YYYY-MM-DD）；'' = 实时 */
  reviewDay: string
  /** 回看的时间轴节点（用于顶部回看条与自动跳暂停）；'' = 实时 */
  reviewKey: string
  /** 叠到主图的标的（对比用，不切换对象） */
  overlay: string[]
  /** 专注：临时收起观察池与讨论 */
  zen: boolean

  showBoard: (comparison?: BoardComparison, lineId?: string) => void
  openStock: (code: string, name: string, tab?: StockTab) => void
  setTab: (tab: StockTab) => void
  setComparison: (c: BoardComparison) => void
  setRange: (r: CompareRange) => void
  setLine: (id: string) => void
  /** 判断卡页签里被右栏点中的卡（滚动定位用） */
  deckFocus: string
  /** 当前判断关联的概念名（点在图上高亮对应题材线 / 成员） */
  linkedConcepts: string[]
  /** 反向联动：图上选中的题材线（判断条据此过滤） */
  filterLineId: string
  setDeckFocus: (id: string) => void
  setLinkedConcepts: (names: string[]) => void
  setFilterLine: (id: string) => void
  setReviewDay: (day: string) => void
  startReview: (key: string, day: string) => void
  stopReview: () => void
  toggleOverlay: (code: string) => void
  setZen: (v: boolean) => void
}

export const useFocus = create<FocusState>((set, get) => ({
  mode: 'board',
  comparison: 'sector',
  range: 'week',
  lineId: '',
  deckFocus: '',
  linkedConcepts: [],
  filterLineId: '',
  code: '',
  name: '',
  tab: 'intraday',
  reviewDay: '',
  reviewKey: '',
  overlay: [],
  zen: false,

  showBoard(comparison, lineId) {
    set((s) => ({
      mode: 'board',
      comparison: comparison ?? s.comparison,
      lineId: lineId ?? s.lineId,
    }))
  },

  openStock(code, name, tab) {
    if (!code) return
    const s = get()
    set({
      mode: 'stock',
      code,
      name,
      tab: tab ?? (s.mode === 'stock' ? s.tab : 'intraday'),
      // 换标的必须清掉回看日期：否则会带着上一只票的历史日期去请求，
      // 那天该票没有数据 → 分时空白（用户实测到的"搜索后加载不出"）
      reviewDay: '',
      reviewKey: '',
    })
  },

  setTab(tab) { set({ tab }) },
  setComparison(comparison) { set({ comparison, mode: 'board' }) },
  setRange(range) { set({ range }) },
  setLine(lineId) { set({ lineId }) },
  setDeckFocus(deckFocus) { set({ deckFocus }) },
  setLinkedConcepts(linkedConcepts) { set({ linkedConcepts }) },
  setFilterLine(filterLineId) { set({ filterLineId }) },
  setReviewDay(day) { set({ reviewDay: day, reviewKey: day ? get().reviewKey : '' }) },
  startReview(key, day) { set({ reviewKey: key, reviewDay: day }) },
  stopReview() { set({ reviewKey: '', reviewDay: '' }) },

  toggleOverlay(code) {
    set((s) => ({
      overlay: s.overlay.includes(code)
        ? s.overlay.filter((c) => c !== code)
        : [...s.overlay, code].slice(-4),
    }))
  },

  setZen(zen) { set({ zen }) },
}))
