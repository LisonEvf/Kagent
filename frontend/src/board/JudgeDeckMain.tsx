/**
 * 主位判断卡（v4 主视图）。
 *
 * ## 为什么改
 *
 * 上一版把「板块对比 / 大盘」两张**信息量不大**的折线图放在主位，占掉 1070×640；
 * 而真正需要反复读的判断（结论 / 证据 / 证伪 / 时间窗）反而排在右栏 32px 一行里。
 * 用户的原话：*"板块对比、大盘对比这种信息量不大的信息用图展示占据了太多空间，
 * 判断卡反而藏得太深了"*。
 *
 * 所以主位默认就是判断卡，并且：
 *   1. **按"该先读哪张"排序**：挂起 > 已采信 > 已证伪；同状态内置信度从高到低；
 *   2. **首屏必须看全**：卡片按 3 列自适应铺开，一屏能看到全部判断的标题+结论+动作；
 *   3. 这张卡是**紧凑版**（标题/结论/动作/置信/指标/证伪），完整版（WHY/HOW/盘内验证/
 *      复盘先验/打分分解）在点开后展开——不再需要去别处找"完整卡片"。
 */

import { useMemo, useState } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { actionWord } from './judgeWords'

const STATUS_RANK: Record<string, number> = {
  SUSPENDED: 0, PENDING: 1, REVISED: 2, CONFIRMED: 3, FALSIFIED: 4,
}

const STATUS_LABEL: Record<string, string> = {
  SUSPENDED: '挂起', PENDING: '待定', REVISED: '已修正', CONFIRMED: '已采信', FALSIFIED: '已证伪',
}

function rank(j: Judgement): number {
  return (STATUS_RANK[j.status] ?? 9) * 100 - Math.round(j.confidence * 100)
}

export function JudgeDeckMain({
  data,
  onOpen,
}: {
  data: Bootstrap
  onOpen: (j: Judgement) => void
}) {
  const [expanded, setExpanded] = useState<string>('')
  const sorted = useMemo(() => [...data.judgements].sort((a, b) => rank(a) - rank(b)), [data.judgements])
  const suspended = sorted.filter((j) => j.status === 'SUSPENDED').length

  return (
    <div className="deckmain">
      <div className="deckmain-head">
        <b>判断卡</b>
        <span className="faint">
          {sorted.length} 张 · 挂起 {suspended} · 按「该先读哪张」排序（挂起 → 采信 → 证伪，同级看置信）
        </span>
        <span className="grow" />
        <span className="faint">点卡片展开证据 / 证伪 / 时间窗</span>
      </div>

      <div className="deckmain-grid">
        {sorted.map((j) => {
          const w = actionWord(j)
          const open = expanded === j.id
          const delta = j.confidence_delta
          return (
            <article
              key={j.id}
              className={`judgecard ${w.tone}${open ? ' open' : ''}`}
              onClick={() => { setExpanded(open ? '' : j.id); onOpen(j) }}
              title={open ? '点击收起' : '点击展开完整判断'}
            >
              <header>
                <span className={`st ${w.tone}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
                <span className={`act ${w.tone}`}>{w.text}</span>
                <span className="conf" title="置信度">
                  {j.confidence.toFixed(2)}
                  {delta !== null && delta !== undefined && (
                    <em className={delta >= 0 ? 'up' : 'down'}>{delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}</em>
                  )}
                </span>
                <span className="grow" />
                <span className="meta">{j.agent}</span>
              </header>

              <h3>{j.title}</h3>
              <p className="claim">{j.claim}</p>

              <div className="chiprow">
                {j.metrics.slice(0, 4).map((m) => (
                  <span className="mchip" key={m.label}>
                    <span>{m.label}</span>
                    <b className={m.tone}>{m.value}</b>
                  </span>
                ))}
              </div>

              {open && (
                <>
                  <div className="fang">{j.why.text}</div>
                  <div className="w3r">
                    <div><span className="k">何时</span><span className="v"><b>{j.when.at}</b> · {j.when.trigger}</span></div>
                    <div><span className="k">如何验证</span><span className="v">{j.how.verify}</span></div>
                  </div>
                  {j.falsify.length > 0 && (
                    <div className="falr">
                      <span className="k">证伪</span>
                      {j.falsify.slice(0, 3).map((f) => <span className="fi" key={f}>{f}</span>)}
                    </div>
                  )}
                  {(j.intraday_points?.length ?? 0) > 0 && (
                    <div className="intrar">
                      <span className="k">盘内验证</span>
                      {j.intraday_points!.slice(0, 4).map((p) => (
                        <span className={`pv ${p.result ?? ''}`} key={p.at + p.label} title={p.criterion}>
                          {p.at} {p.label}
                        </span>
                      ))}
                    </div>
                  )}
                  {j.counterpart && (
                    <div className="cptr">
                      <span className="k">对立面</span>
                      <span className="cp-title">{j.counterpart.title}</span>
                      <span className="faint">置信 {j.counterpart.confidence.toFixed(2)}</span>
                    </div>
                  )}
                  <div className="expfoot">
                    <span>证据 {j.evidence.length} · 验证 {j.confirm.length} · 下一验证 {j.next_check.slice(5, 16)}</span>
                  </div>
                </>
              )}

              {!open && (
                <footer>
                  <span className="next">下一验证 {j.next_check.slice(5, 16)}</span>
                  <span className="metrics-inline">
                    {j.metrics[0] && <>{j.metrics[0].label} <b className={j.metrics[0].tone}>{j.metrics[0].value}</b></>}
                  </span>
                </footer>
              )}
            </article>
          )
        })}
      </div>
      {sorted.length === 0 && <div className="cmp-empty">暂无判断</div>}
    </div>
  )
}