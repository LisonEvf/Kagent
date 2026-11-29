/** 下一交易日验证清单：把「挂起判断」和「验证节点」连成闭环（plan §8.2 S4/S5 对照条）。 */

import type { VerificationPlan } from '../types'

const STAGE_HINT: Record<string, string> = {
  auction: '09:15–09:25',
  open30: '09:30–10:00',
  intraday: '10:00–15:00',
}

export function VerificationPlanCard({ plan }: { plan: VerificationPlan }) {
  return (
    <section className="panel" style={{ marginTop: 12 }}>
      <div className="panel-head">
        <h4>下一交易日验证清单</h4>
        <span className="hint">
          挂起 → 验证 → 徽章（徽章只由验证 Agent 写入，plan §4）
        </span>
      </div>
      <div className="panel-body">
        <div className="vplan-grid">
          {plan.stages.map((st) => (
            <div className="vstage" key={st.stage} style={{ marginBottom: 0 }}>
              <div className="vh">
                <b>{st.label}</b>
                <span className="faint">{STAGE_HINT[st.stage] ?? st.at}</span>
                <span className="at">⏳ pending</span>
              </div>
              <div className="vb">
                {st.points.map((p) => (
                  <div className="vpoint" key={p.text} title={p.text}>
                    <span className="st">⏳</span>
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {p.text}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
        <div className="vplan-foot">
          <span>假设 <b className="mono">{plan.hypothesis_id}</b></span>
          <span>规则 <span className="mono">{plan.rule_version}</span></span>
          <span className="faint">{plan.note}</span>
          <span style={{ marginLeft: 'auto' }}>下一节点 <b className="mono">{plan.next_check}</b></span>
        </div>
      </div>
    </section>
  )
}
