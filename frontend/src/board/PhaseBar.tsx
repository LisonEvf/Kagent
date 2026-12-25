/**
 * 回看条 + 自动跳声明（挂在焦点栏上方 / 内部）。
 *
 * - `ReviewBar`：只在回看模式下出现，蓝色，写明"正在回看哪个时段、哪一天"，一键返回实时；
 * - `AutoHint`：永远在焦点栏右侧，写明"现在这个视图是系统按时间自动选的"，
 *   旁边一个「不再自动跳」把主动权交回用户（40 分钟内不再自动切）。
 */

import { useFocus } from './useFocus'
import { usePhaseRecipe, RECIPES } from './usePhaseRecipe'

/** 时间轴节点 id 与时段引擎键不完全同名：三处别名要显示成人话。 */
const REVIEW_KEY_LABEL: Record<string, string> = {
  premarket: '盘前归因',
  preopen: '等开盘',
  t_window: '尾盘',
  lunch: '午间休市',
  afternoon: '午后重开',
  close_auction: '收盘竞价',
  plan: '三档预案',
}

export function ReviewBar() {
  const key = useFocus((s) => s.reviewKey)
  const day = useFocus((s) => s.reviewDay)
  const stop = useFocus((s) => s.stopReview)
  const setReviewDay = useFocus((s) => s.setReviewDay)
  if (!key) return null
  const label = REVIEW_KEY_LABEL[key] ?? RECIPES[key as keyof typeof RECIPES]?.label ?? key
  return (
    <div className="reviewbar">
      <span className="dot" />
      <b>正在回看</b>
      <span>{day} · {label}</span>
      <span className="faint">自动跳已暂停，数据为该时段的历史快照</span>
      <span className="grow" />
      <button className="icobtn wide" onClick={() => setReviewDay('')}>改为当日</button>
      <button className="icobtn wide on" onClick={() => stop()}>返回实时</button>
    </div>
  )
}

export function AutoHint() {
  const { recipe, locked, autoHint, lock, unlock } = usePhaseRecipe()
  return (
    <>
      <span className="explain3" title={recipe.why}>自动：{autoHint}</span>
      <button
        className={`icobtn wide ${locked ? 'on' : ''}`}
        onClick={() => (locked ? unlock() : lock())}
        title={locked ? '已锁定 40 分钟：点此恢复自动跳' : '手动切换后会自动锁定 40 分钟；点此立即锁定'}
      >
        {locked ? '已锁定' : '不再自动跳'}
      </button>
    </>
  )
}
