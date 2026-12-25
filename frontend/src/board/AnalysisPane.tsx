/**
 * 个股「分析」页签（补全版）。
 *
 * 之前只是一个"一键分析"按钮 + 一张卡片，缺了：
 *   · 历史存档列表（每次分析都会归档，应该能翻）
 *   · 分析轨迹（提示词 / 模型原文 / 取数调用，用于怀疑"结论是怎么来的"时）
 *
 * 三段式：
 *   ① 结论卡（StockAnalysisCard，复用旧组件）
 *   ② 存档列表（AnalysisTimeline，点一条读出完整记录）
 *   ③ 轨迹（TracePanel），默认折叠，避免干扰阅读
 *
 * 所有数据都走已有 store / api：`stockAnalysis`、`stockAnalysisHistory`、
 * `openArchiveRecord`、`latestTrace`，不新增后端接口。
 */

import { useEffect, useState } from 'react'
import { api } from '../api'
import { useStore } from '../store/useStore'
import { StockAnalysisCard, AnalysisTimeline } from '../components/StockAnalysisCard'
import { SelfContextPanel } from '../components/SelfContextPanel'
import { TracePanel } from '../components/TracePanel'
import { VolumeStructurePanel } from '../components/VolumeStructurePanel'
import { IvInferPane } from './IvInferPane'
import type { AnalysisTrace } from '../types'

export function AnalysisPane({ code, day }: { code: string; day?: string }) {
  const analysis = useStore((s) => s.stockAnalysis)
  const history = useStore((s) => s.stockAnalysisHistory)
  const running = useStore((s) => s.analysisRunning)
  const error = useStore((s) => s.analysisError)
  const run = useStore((s) => s.runStockAnalysis)
  const load = useStore((s) => s.loadStockAnalysis)
  const archive = useStore((s) => s.archiveRecord)
  const archiveLoading = useStore((s) => s.archiveLoading)
  const openArchive = useStore((s) => s.openArchiveRecord)
  const closeArchive = useStore((s) => s.closeArchiveRecord)

  const [trace, setTrace] = useState<AnalysisTrace | null>(null)
  const [traceOpen, setTraceOpen] = useState(false)
  const [traceLoading, setTraceLoading] = useState(false)

  useEffect(() => { void load(code) }, [code, load])

  const loadTrace = async () => {
    setTraceOpen(true)
    if (traceLoading) return
    setTraceLoading(true)
    try {
      const r = await api.latestTrace(code)
      setTrace(r.ok ? (r.trace ?? null) : null)
    } catch {
      setTrace(null)
    } finally {
      setTraceLoading(false)
    }
  }

  return (
    <div className="analysis-wrap">
      <div className="analysis-bar">
        <button className="icobtn wide on" disabled={running} onClick={() => void run(code)}>
          {running ? '分析中…' : '⚡ 一键分析'}
        </button>
        <button className="icobtn wide" onClick={() => void loadTrace()}>轨迹</button>
        <span className="faint">结论只做复核；规则兜底时卡片会标注「规则版」</span>
      </div>

      <StockAnalysisCard analysis={analysis} running={running} error={error} />

      {/* 量能结构从独立页签并入分析：与结论/存档/推演在同一滚动区里。 */}
      <div className="analysis-sec" id="volume-structure">
        <VolumeStructurePanel code={code} day={day} />
      </div>

      <div className="analysis-sec">
        <div className="analysis-sec-h">
          <b>历史存档</b>
          <span className="faint">{history.length} 条 · 点开看完整记录</span>
        </div>
        <AnalysisTimeline items={history} onOpen={(id) => void openArchive(id)} />
      </div>

      {(archive || archiveLoading) && (
        <div className="analysis-sec">
          <div className="analysis-sec-h">
            <b>存档详情</b>
            <button className="icobtn wide" onClick={() => closeArchive()}>关闭</button>
          </div>
          {archiveLoading
            ? <div className="cmp-empty">读取中…</div>
            : <StockAnalysisCard analysis={archive} running={false} error={null} />}
        </div>
      )}

      {traceOpen && (
        <div className="analysis-sec">
          <div className="analysis-sec-h">
            <b>分析轨迹</b>
            <span className="faint">提示词 / 模型原文 / 取数调用</span>
            <button className="icobtn wide" onClick={() => setTraceOpen(false)}>收起</button>
          </div>
          {traceLoading ? <div className="cmp-empty">读取中…</div> : <TracePanel trace={trace} />}
        </div>
      )}

      {/* 多日推演：连续多日规则变化 + 位置 → 资金意图与博弈点。
          与分析结论并列但独立：它是「过程」，不是新结论。 */}
      <div className="analysis-sec">
        <div className="analysis-sec-h">
          <b>多日推演</b>
          <span className="faint">连续多日的规则变化 + 位置 · 只给候选方向，不出买卖</span>
        </div>
        <IvInferPane code={code} />
      </div>

      {/* 自持上下文（D15-21）：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验。
          只读状态聚合，与上面「多日推演」并列；不预测、不出买卖。 */}
      <div className="analysis-sec">
        <div className="analysis-sec-h">
          <b>自持上下文</b>
          <span className="faint">情绪 · 规则概率（未校准）· 分时强弱 · 多日博弈 · 经验</span>
        </div>
        <SelfContextPanel code={code} />
      </div>
    </div>
  )
}
