/**
 * 判断摘要条（v4.1）：把判断卡里**不随时段变化的部分**抽出来，固定在主区下方。
 *
 * ## 为什么拆
 *
 * 判断卡体积大，而且五个时段都长一个样；放在最上面时，切时段只换下面几块小的，
 * 整屏看起来"没变化"（用户原话）。所以把它拆成两层：
 *
 *   ┌ 主区上部（随时段变化）  ┐  ← 竞价全景 / 持仓处置 / 明日计划 / 验证要点 / 对比图
 *   ├ 判断摘要（固定不变）    ┤  ← 这一层永远在底部，位置和内容都稳定
 *   └────────────────────────┘
 *
 * 摘要条一行一张卡：状态 · 动作词 · 置信 · 结论一行 · 下一验证；
 * 点一行仍在展开区显示完整内容（WHY/WHEN/HOW/证伪/盘内验证/对立面）。
 */

import { useMemo, useState } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { actionWord } from './judgeWords'
import { useFocus } from './useFocus'

const STATUS_RANK: Record<string, number> = {
  SUSPENDED: 0, PENDING: 1, REVISED: 2, CONFIRMED: 3, FALSIFIED: 4,
}
const STATUS_LABEL: Record<string, string> = {
  SUSPENDED: '挂起', PENDING: '待定', REVISED: '已修正', CONFIRMED: '已采信', FALSIFIED: '已证伪',
}
const rank = (j: Judgement) => (STATUS_RANK[j.status] ?? 9) * 100 - Math.round(j.confidence * 100)


/** 从页面快照里查代码对应的名称（查不到就返回空，由调用方回落显示代码） */
function nameOf(data: Bootstrap, code: string): string {
  const pools: Array<Array<{ code: string; name?: string }>> = [
    ...(data.market.theme_lines?.lines ?? []).map((l) => l.roles),
    data.market.market_emotion_leaders ?? [],
    data.market.active_amount_leaders ?? data.market.leaders ?? [],
    data.watchlist.L2 ?? [],
    data.watchlist.L3 ?? [],
    data.market.top_list ?? [],
  ]
  for (const pool of pools) {
    const hit = pool.find((x) => x.code === code)
    if (hit?.name) return hit.name
  }
  return ''
}

export function JudgeStrip({ data, onOpen }: { data: Bootstrap; onOpen: (j: Judgement) => void }) {
  const filterLineId = useFocus((s) => s.filterLineId)
  const filterLine = useMemo(
    () => (data.market.theme_lines?.lines ?? []).find((l) => l.line_id === filterLineId),
    [data.market.theme_lines, filterLineId],
  )
  const sorted = useMemo(() => {
    const base = [...data.judgements].sort((a, b) => rank(a) - rank(b))
    if (!filterLine) return base
    // 反向联动：只留与这条线相关的判断（代码有交集 或 概念名被线名包含）
    // 归属判定统一交给后端（judgement.line_ids），前端只做筛选
    const id = filterLine.line_id
    return base.filter((j) => (j.line_ids ?? []).includes(id))
  }, [data.judgements, filterLine])
  const [open, setOpen] = useState('')

  return (
    <section className="strip">
      <header className="strip-head">
        <b>判断</b>
        {filterLine ? (
          <span className="sr-filter">
            只看「{filterLine.name}」相关 · {sorted.length} 张（共 {data.judgements.length}）
            <button className="sr-filter-x" onClick={() => useFocus.getState().setFilterLine('')} title="清除过滤">
              清除
            </button>
          </span>
        ) : (
          <span className="faint">
            {sorted.length} 张 · 挂起 {sorted.filter((j) => j.status === 'SUSPENDED').length} · 固定在此，不随时段变化
          </span>
        )}
        <span className="grow" />
        <span className="faint">点一行展开 WHY / HOW / 证伪 / 盘内验证</span>
      </header>

      <div className="strip-list">
        {sorted.map((j) => {
          const w = actionWord(j)
          const isOpen = open === j.id
          return (
            <div key={j.id} className={`strip-row ${w.tone}${isOpen ? ' open' : ''}`}>
              {/*
                整行用 div[role=button] 而不是 <button>：行内还要嵌"个股 chip"按钮，
                <button> 里不能再有 <button>（React 会报 validateDOMNesting，且点击行为不可预期）。
                键盘可达性通过 tabIndex + onKeyDown 保留。
              */}
              <div
                className="sr-main"
                role="button"
                tabIndex={0}
                onClick={() => {
                  setOpen(isOpen ? '' : j.id)
                  // 让下方的板块对比图切到这条判断关心的题材（按概念名匹配，见 useFocus 注释）
                  useFocus.getState().setLinkedConcepts(isOpen ? [] : j.concepts)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    setOpen(isOpen ? '' : j.id)
                  }
                }}
                title={isOpen ? '收起' : '展开完整判断'}
              >
                <span className={`sr-st ${w.tone}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
                <span className={`sr-act ${w.tone}`}>{w.text}</span>
                <span className="sr-conf">{j.confidence.toFixed(2)}</span>
                <span className="sr-title">{j.title}</span>
                {j.codes.length > 0 && (
                  <span className="sr-codes">
                    {j.codes.slice(0, 2).map((c) => {
                      const nm = nameOf(data, c)
                      return (
                        <button
                          key={c}
                          className="sr-code"
                          title={`打开 ${nm || c} 个股模式`}
                          onClick={(e) => {
                            e.stopPropagation()   // 不要触发整行展开
                            useFocus.getState().openStock(c, nm || '')
                          }}
                        >
                          {nm || c}
                        </button>
                      )
                    })}
                    {j.codes.length > 2 && <span className="sr-code more">+{j.codes.length - 2}</span>}
                  </span>
                )}
                <span className="sr-next">{j.next_check?.slice(5, 16)}</span>
              </div>
              <button className="sr-more" onClick={() => onOpen(j)} title="打开证据链">证据</button>

              {isOpen && (
                <div className="sr-detail">
                  <p className="sr-claim">{j.claim}</p>
                  <div className="sr-grid">
                    <div><span className="k">何时</span><span className="v"><b>{j.when.at}</b> · {j.when.trigger}</span></div>
                    <div><span className="k">为何</span><span className="v">{j.why.text}</span></div>
                    <div><span className="k">如何验证</span><span className="v">{j.how.verify}</span></div>
                  </div>
                  <div className="sr-lines">
                    <span className="k">关联题材线</span>
                    {(j.line_ids ?? []).length > 0 ? (
                      (j.line_ids ?? []).map((id, i) => (
                        <button
                          key={id}
                          className="sr-line"
                          title="跳到板块对比并只看这条线相关的判断"
                          onClick={(e) => {
                            e.stopPropagation()
                            const st = useFocus.getState()
                            st.setLine(id)
                            st.setFilterLine(id)
                            st.setComparison('sector')
                          }}
                        >
                          {j.line_names?.[i] ?? id}
                        </button>
                      ))
                    ) : (
                      <span className="v faint">
                        无（判断引用：{j.concepts.length ? j.concepts.join('、') : '无概念标签'}）
                      </span>
                    )}
                  </div>
                  <div className="sr-chips">
                    {j.metrics.slice(0, 5).map((m) => (
                      <span className="mchip" key={m.label}><span>{m.label}</span><b className={m.tone}>{m.value}</b></span>
                    ))}
                  </div>
                  {j.falsify.length > 0 && (
                    <div className="sr-fal">
                      <span className="k">证伪</span>
                      {j.falsify.slice(0, 3).map((f) => <span className="fi" key={f}>{f}</span>)}
                    </div>
                  )}
                  {(j.intraday_points?.length ?? 0) > 0 && (
                    <div className="sr-intra">
                      <span className="k">盘内验证</span>
                      {j.intraday_points!.slice(0, 4).map((p) => (
                        <span className={`pv ${p.result ?? ''}`} key={p.at + p.label}>{p.at} {p.label}</span>
                      ))}
                    </div>
                  )}
                  {j.counterpart && (
                    <div className="sr-cp">
                      <span className="k">对立面</span>
                      <span>{j.counterpart.title}</span>
                      <span className="faint">置信 {j.counterpart.confidence.toFixed(2)}</span>
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}
        {sorted.length === 0 && (
          filterLine ? (
            <div className="sr-empty">
              <b>该题材线的成员与当前判断没有交集</b>
              <span>
                题材线取的是成交额前列的共动样本（如「{filterLine.name}」{filterLine.codes?.length ?? 0} 只），
                而判断引用的是涨跌结构里的小盘题材股 —— 两者成员不重叠，
                所以按线过滤为空是数据本身的结果，不是故障。
              </span>
              <button className="icobtn wide" onClick={() => useFocus.getState().setFilterLine('')}>
                查看全部 {data.judgements.length} 张判断
              </button>
            </div>
          ) : (
            <div className="cmp-empty">暂无判断</div>
          )
        )}
      </div>
    </section>
  )
}
