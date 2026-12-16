/**
 * 分析轨迹面板：把「模型看到了什么、回了什么、走了哪些弯路」摊开给人看。
 *
 * 用户明确要求：「我需要看到分析的轨迹：发送了什么提示词、调用了什么工具」。
 *
 * 四个分区：
 *   ① 取数调用（程序替模型做的数据动作）
 *   ② 提示词（system + user，可展开全文）
 *   ③ 模型响应原文（**失败时尤其重要** —— 不存原始输出就永远查不到为什么被判错）
 *   ④ 校验过程（每次尝试的结论）
 */

import { useState } from 'react'
import type { AnalysisTrace } from '../types'

const FAILURE_LABEL: Record<string, string> = {
  numeric: '数字被判编造',
  forbidden: '含禁止词',
  json: '输出不是 JSON',
  truncated: '输出被截断',
  empty: '模型返回空内容',
  provider: '调用失败/超时',
  action: 'action 非法',
  falsify: '证伪条件缺失',
  confidence: '置信度越界',
  consistency: '计划自相矛盾',
  schema: '字段缺失',
  other: '其他',
}

function Section({
  title, badge, children, defaultOpen = false,
}: {
  title: string
  badge?: React.ReactNode
  children: React.ReactNode
  defaultOpen?: boolean
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="tr-sec">
      <button className="tr-head" onClick={() => setOpen(!open)}>
        <span className="arrow">{open ? '▾' : '▸'}</span>
        <span className="t">{title}</span>
        {badge}
      </button>
      {open && <div className="tr-body">{children}</div>}
    </div>
  )
}

export function TracePanel({ trace }: { trace: AnalysisTrace | null }) {
  if (!trace) {
    return (
      <div className="sa-card empty">
        暂无轨迹。轨迹从本次更新后开始记录，此前的分析没有保存提示词与模型原文。
      </div>
    )
  }

  const failed = trace.final_source !== 'llm'

  return (
    <div className="tr-card">
      <div className="tr-top">
        <span className={`sa-src ${failed ? 'bad' : 'ok'}`}>
          {failed ? `降级·${FAILURE_LABEL[trace.failure_kind] ?? (trace.failure_kind || '未知')}` : 'LLM 结论'}
        </span>
        <span className="num">{trace.model || '—'}</span>
        <span className="num">{(trace.latency_ms / 1000).toFixed(1)}s</span>
        <span className="num">
          提示 {trace.prompt_tokens} / 输出 {trace.completion_tokens} tokens
        </span>
        {trace.reasoning_chars > 0 && (
          <span className="num faint">思考 {trace.reasoning_chars} 字符</span>
        )}
        <span className="faint" style={{ marginLeft: 'auto', fontSize: 12 }}>
          {String(trace.at).replace('T', ' ').slice(5, 19)}
        </span>
      </div>

      {/* ① 取数调用 */}
      <Section title="取数调用" badge={<span className="tr-badge">{trace.tool_calls.length}</span>} defaultOpen>
        {trace.tool_calls.length === 0 ? (
          <div className="faint">无记录</div>
        ) : (
          <div className="tr-tools">
            {trace.tool_calls.map((t, i) => (
              <div className="tr-tool" key={t.name + i}>
                <span className={`dot ${t.ok ? 'ok' : 'bad'}`} />
                <span className="nm">{t.name}</span>
                {t.note && <span className="nt">{t.note}</span>}
              </div>
            ))}
          </div>
        )}
        <div className="tr-hint">
          说明：单票分析**不让模型自己调工具**（小模型会陷入工具循环），
          所有数据由程序预取后以事实表形式一次性喂入。上面是程序替它做的取数动作。
        </div>
      </Section>

      {/* ② 提示词 */}
      <Section
        title="发送的提示词"
        badge={<span className="tr-badge">{trace.prompt_chars} 字符{trace.prompt_truncated ? '（已截断）' : ''}</span>}
      >
        <div className="tr-label">System</div>
        <pre className="tr-pre">{trace.system_prompt}</pre>
        <div className="tr-label">User（含事实表）</div>
        <pre className="tr-pre">{trace.user_prompt}</pre>
      </Section>

      {/* ③ 模型原文 */}
      <Section
        title="模型响应原文"
        badge={
          <span className="tr-badge">
            {trace.response_chars} 字符
            {trace.response_truncated ? '（已截断）' : ''}
            {trace.parsed_ok ? '' : ' · 未被采纳'}
          </span>
        }
        defaultOpen={failed}
      >
        {trace.raw_response ? (
          <pre className="tr-pre">{trace.raw_response}</pre>
        ) : (
          <div className="faint">模型没有返回内容（可能是空响应或调用失败）</div>
        )}
        {failed && trace.raw_response && (
          <div className="tr-hint warn">
            本次输出**未被采纳**，以上是模型实际写的内容——对照校验结论可以看出它哪里错了。
          </div>
        )}
      </Section>

      {/* ④ 校验过程 */}
      <Section
        title="校验过程"
        badge={<span className="tr-badge">{trace.attempts.length} 次尝试</span>}
        defaultOpen={failed}
      >
        {trace.attempts.length === 0 ? (
          <div className="faint">无记录</div>
        ) : (
          <div className="tr-attempts">
            {trace.attempts.map((a) => (
              <div className="tr-att" key={`${a.attempt}-${a.stage}`}>
                <span className={`dot ${a.ok ? 'ok' : 'bad'}`} />
                <span className="n">#{a.attempt}</span>
                <span className="st">{a.stage}</span>
                <span className="dt">{a.detail}</span>
              </div>
            ))}
          </div>
        )}
      </Section>
    </div>
  )
}