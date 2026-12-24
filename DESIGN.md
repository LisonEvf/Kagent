---
name: Kagent
description: "Night Ledger — a calm post-close research desk for A-share review."
colors:
  ink-bg: "#071118"
  paper: "#0d1a22"
  paper-raised: "#12222b"
  paper-hover: "#182b36"
  rule: "#203440"
  rule-soft: "#182b36"
  bone: "#edf3ef"
  silver: "#b8c7c5"
  muted-teal: "#91a6a8"
  signal-blue: "#7ab9ff"
  signal-blue-soft: "#bbdaff"
  copper: "#dfae5c"
  chilli-red: "#f26d78"
  jade-green: "#36c7a0"
  verdict-teal: "#39c8a7"
  rose-revision: "#d491b6"
typography:
  report-date:
    fontFamily: "'Noto Serif SC', 'Songti SC', STSong, 'SimSun', serif"
    fontSize: "30px"
    fontWeight: 600
    lineHeight: 1.08
    letterSpacing: "-0.015em"
  section-title:
    fontFamily: "'Noto Serif SC', 'Songti SC', STSong, 'SimSun', serif"
    fontSize: "19px"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "0.01em"
  body:
    fontFamily: "'Noto Sans SC', 'Segoe UI', 'Microsoft YaHei UI', sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.65
    letterSpacing: "0em"
  label:
    fontFamily: "'Noto Sans SC', 'Segoe UI', 'Microsoft YaHei UI', sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.5
    letterSpacing: "0em"
  numeric:
    fontFamily: "'Bahnschrift', 'Segoe UI', 'Noto Sans SC', sans-serif"
    fontSize: "19px"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "0.01em"
    fontFeature: "tnum"
rounded:
  xs: "6px"
  sm: "8px"
  md: "10px"
  lg: "14px"
  pill: "999px"
spacing:
  xxs: "2px"
  xs: "4px"
  sm: "6px"
  md: "8px"
  lg: "12px"
  xl: "16px"
  2xl: "20px"
  3xl: "24px"
components:
  report-sheet:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.bone}"
    rounded: "{rounded.lg}"
    padding: "0px"
  metric-ribbon:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.bone}"
    rounded: "0px"
    padding: "10px 14px"
  claim-row-active:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.bone}"
    rounded: "{rounded.md}"
    padding: "10px 8px"
  watch-row:
    backgroundColor: "{colors.ink-bg}"
    textColor: "{colors.bone}"
    rounded: "{rounded.sm}"
    padding: "7px 8px"
  insight-tab:
    backgroundColor: "{colors.ink-bg}"
    textColor: "{colors.muted-teal}"
    rounded: "0px"
    padding: "0 12px"
    height: "44px"
  insight-tab-selected:
    backgroundColor: "{colors.ink-bg}"
    textColor: "{colors.bone}"
    rounded: "0px"
    padding: "0 12px"
    height: "44px"
  action-button:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.silver}"
    rounded: "{rounded.sm}"
    padding: "0 11px"
    height: "32px"
  action-button-hover:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.bone}"
    rounded: "{rounded.sm}"
    padding: "0 11px"
    height: "32px"
---

# Design System: Kagent

## Overview

**Creative North Star: "Night Ledger / 夜航复盘账簿"**

Kagent is used after the close, when the market has stopped moving but the decisions still need to be accounted for. The interface behaves like a careful analyst's working ledger: one continuous report sheet, a measured strip of facts, dated conclusions that open in place, and a quieter right margin for judgement and discussion. The ink-blue tray, bone-white type and copper selection tick belong to that desk scene, not to a generic dark dashboard.

The category default is a wall of equally weighted rounded cards competing for the same glance. Night Ledger refuses that: the main stage is a three-column workplace where the report gets the widest surface, the observation pool stays narrow, and judgement and discussion share one tabbed margin. Density is kept, but it is ordered by line, scale and spacing instead of by another border.

**Key Characteristics:**

- Ink-blue field with flat paper layers, hairline dividers and one offset shadow on the report sheet.
- Editorial Noto Serif SC for the dated report and section titles; Noto Sans SC for controls and prose; Bahnschrift tabular numerals for measurements.
- A-share red-up / green-down semantics, with copper reserved for pending and the active tab.
- Ledger rows replace nested cards: status, action, confidence, title and next check align in fixed columns.
- One continuous sheet in the centre; right-rail tabs preserve overall judgement and team discussion without squeezing the report.

## Colors

The palette is restrained, but state-rich: ink and paper carry structure, bone and silver carry reading weight, and colour appears only where it means something.

### One colour language (统一颜色语言)

Every hue has exactly one job. The same meaning uses the same colour on the top bar, the decision bar, the ledger, the rail and the observation pool.

| Meaning | Token | Where |
|---|---|---|
| 涨 / 强 / 放量 / 偏多 | `--up` #f26d78 (Chilli Red) | 涨幅、涨停、偏多、「所以」, 放量, 涨停家数, 连板 |
| 跌 / 弱 / 缩量 / 偏空 | `--down` #36c7a0 (Jade Green) | 跌幅、跌停、偏空, 缩量, 跌停家数 |
| Current focus / selection | `--accent` #7ab9ff (Signal Blue) | 焦点框、当前时间轴节点、选中页签下划线、开关 on、hover 引用 |
| 待验证 / 待确认 / 等待 / 下一验证 | `--pending` #dfae5c (Copper) | 待验证、待确认、下一节点、「空仓等待」; hollow ○ / dashed border |
| 已采信 / 已确认 / 成功 | **Bone** `--text` + ✓, solid pill | 已采信徽章、记账成功回执 — **不占色相** |
| 已证伪 / 风险否决 / 错误 | `--falsified` #f47a7a (Falsification Red) | 已证伪、错误信息、WARN/BLOCK 风险 |
| 已修正 | `--revised` #d491b6 (Rose Revision) | 已修正状态（rail 与主账本一致） |
| 中性 / 参考 / 元数据 | `--faint` / `--dim` | 日期范围、权限徽章、结构参考、证据分、普通标签 |

- **已采信 is not teal.** Confirmed teal (#39c8a7) was nearly identical to down-green (#36c7a0), so "偏空" and "已采信" looked like the same state. Verified/confirmed states now use bone-white + ✓ + solid border; hue is reserved for exceptions (待验证 amber, 已证伪 rose, 已修正 rose-pink) and for direction.
- **Amber is only "not decided yet".** It is not used for the selected tab, the date range, the permission badge or the position gauge. Those are neutral (`--dim` / `--line`). Selection is Signal Blue everywhere; the review timeline node uses the same blue underline as "now".
- **Direction colour is always paired with a word.** 涨停 / 跌停, 放量 / 缩量 / 平量, 偏多 / 偏空 — never colour alone.
- **One fact, one place.** 涨跌停家数 and 两市成交 live in the top bar only (right of the logo chip). The observation pool L1 holds the three indexes; do not repeat market breadth there. Turnover reads `两市成交 <amount> · 放量/缩量/平量 <ratio>x`, with 放量=red and 缩量=green by the same strength rule as 偏多/偏空; the full value stays in `title`.
- **Status shapes carry the state first.** 已采信 = solid pill + ✓; 待验证 = dashed hollow pill + ○; 已证伪 = × + lower-saturation title; 已修正 = dashed + ↻; 参考 = dashed neutral. If a state can be read without its colour, the colour is doing its job.

### Primary

- **Signal Blue** (#7ab9ff): links, keyboard focus, current timeline mark, active tab/selected control and the active emphasis in controls. Soft signal (#bbdaff) is used only for text on tinted selection surfaces.

### Secondary

- **Copper** (#dfae5c): only "awaiting / not decided yet" — 待验证 / 待确认 / 下一验证 / 空仓等待 — plus the small brand tick. Never gain, decoration, selection or permission.
- **Chilli Red** (#f26d78) and **Jade Green** (#36c7a0): A-share gain and loss, always paired with sign or wording; also strength of liquidity (放量 red / 缩量 green).
- **Falsification Red** (#f47a7a) and **Rose Revision** (#d491b6): falsified and revised judgement states; **verified** uses bone text + ✓ (no hue).

### Neutral

- **Ink Blue** (#071118): page and rail ground.
- **Paper** (#0d1a22): report sheet and primary controls; **Paper Raised** (#12222b) and **Paper Hover** (#182b36) are tonal steps, not gradients.
- **Rule** (#203440) and **Rule Soft** (#182b36): structural hairlines. Rules are lighter than text and never doubled around the same block.
- **Bone** (#edf3ef): primary copy and values; **Silver** (#b8c7c5): supporting prose; **Muted Teal** (#91a6a8): labels and metadata. All three clear 4.5:1 on every paper tone.

**The Meaning Rule.** Red and green never decorate; they carry direction/strength. Copper means waiting, blue means action or focus, bone means accepted. If a state can be read without its colour, the colour is doing its job.

**The Quiet Ground Rule.** Keep the field flat. Depth comes from tonal paper layers and rules, plus the one soft shadow below the report sheet; no neon halos, decorative gradients or glass blur.

## Typography

**Display / Body / Numeric Fonts:** Noto Serif SC for the report date and section titles, Noto Sans SC for interface and prose, Bahnschrift for tabular measurements. All three are local system faces with explicit fallbacks; no display face is downloaded for an operational screen.

### Hierarchy

- **Report date** (Noto Serif SC, 30px, 600, 1.08 line-height, -0.015em tracking): the single editorial anchor at the head of a report; 32px is acceptable at wide desktop sizes.
- **Section title** (Noto Serif SC, 19px, 600, 1.4): report and panel section headings. It is intentionally the only serif used inside the work area besides the date.
- **Body** (Noto Sans SC, 14px, 400, 1.65): claims, discussion text, evidence and instructions. Primary reading copy stays at 14px even at 1366×768.
- **Label** (Noto Sans SC, 12px, 500, 1.5): metadata, tags, tab counts and control captions. Twelve pixels is the visible floor on the main board.
- **Numeric** (Bahnschrift, 14–19px, 600, tabular numerals): KPI values, prices, confidence and timestamps. Digits align vertically; the face is used for measurement, not as a technical costume for prose.

## Layout

The application shell is three rows over a three-column workspace: a 48px top bar, an auto-height decision bar (61px at 1366, 195px at 390) and a 36px timeline above `minmax(0, 1fr)`.

- At 1440px the workspace is 252px observation pool / flexible report / 332px insight rail. At 1366px it becomes 244 / flexible / 320; from 1800px it opens to 288 / flexible / 372; 1500–1799px uses 264 / flexible / 344.
- The report uses 16–18px outer padding, 20px inner sheet padding, 10–12px row rhythm and 14–16px block separation. Dense tables are allowed to run materially wider than prose.
- The right rail holds both 整体判断 and 团队讨论 as tabs within one column. This is a structural move, not a collapse state: the main report gains roughly 200px at 1366px.
- Below 1180px the workspace stacks in reading order: stage, observation pool, insight rail. The centre still leads with 执行边界 then 为什么这样判断, so narrow screens reach intent and reasons before evidence; below 760px judgement rows wrap and secondary top-bar figures leave the bar. The document must never scroll horizontally.

**The Report First Rule.** Preserve at least 800px for the centre report at the primary desktop sizes; bring secondary rails in as columns only as space allows. A sidebar never wins a width argument with the report.

## Information Hierarchy & Reliability Grammar (conclusion-first)

The default screen is conclusion + conditions. Evidence is summoned, never resident.

- **Five layers.** L0 one main conclusion: the top decision bar (`下一交易日 12-24 · 空仓等待，不买`) with why chips, permission badge and “什么会改变”. L1 intent details: 执行边界 (现在做 / 现在不做) then 为什么这样判断 (倾向 + 所以). L2 watch & verification: 验证与观察 (A 盘中重点盯 / B 计划观察 / 下一验证). L3 evidence/data: why, metrics, evidence fields, minute events, change tables — folded or hover/focus. L4 audit: settlement detail, self-evaluation, calibration, raw JSON. Nothing at L3/L4 sits in the first view by default.
- **Three axes must stay separate.** (1) 主结论 / 操作意图: 空仓等待，不买 / 尽快退出 / 分批建仓 … only in the top decision bar. (2) 模式 / 权限: 研究观察 · 自动分配暂停 / 可开新仓 0 — an independent badge, never an action word. (3) 倾向 / 作用: 偏空 / 偏多 / 背景 for each judgement, plus that card’s own `takeaway` as 所以 (e.g. `不买；高标反弹不追。`, `反弹不追；等 10:00 验证。`, `只是板块分化；不追轮动。`); missing legacy `takeaway` falls back to the tendency map (`不买；反弹不追。` / `可关注；等买点 / 确认。` / `不构成开仓理由。`). `takeaway` never carries probabilities, position sizes or execution prices.
- **Reliability is a row badge, not a group.** Verification state (已采信 / 待验证 / 已证伪 / 已修正) never becomes an action word. Judgements are grouped by 倾向: 偏空 → 偏多 → 背景; inside a group 已采信 → 待验证, then evidence score. 已证伪 goes in a separate last group and is “不作为依据”. Evidence score is the raw `证据 0.43`, marked non-probability; never a percentage. Historical hit rate is audit-only while n<30.
- **Status visual grammar.** Use placement, icon shape, border style and weight before hue: 已采信 = ✓ + solid **bone-white** pill (no hue); 待验证 = hollow/dashed copper pill and lighter title (never a red or brighter card); 已证伪 = low-saturation ×; 已修正 = dashed rose-pink + ↻; 参考 = dashed neutral, outside the ledger. Confirmed must never borrow the down-green hue (it was nearly identical to 偏空's green); the rail uses the same tones as the centre ledger.
- **Evidence is passive.** Hover or :focus-visible on a judgement row opens a read-only summary (`role=tooltip`, `pointer-events:none`) with claim, why, metrics, falsify/confirm and key evidence fields/source/quality. Click/Enter opens EvidenceDrawer; a separate `摘要` button pins the summary for touch and keyboard. The summary does not repeat text already visible in the row. `依据 8 项`, structure reasons and `复盘审计` are triggers into the same layer.
- **Always visible.** In each judgement row: status badge, 所以, evidence score (raw), next validation time, falsify count. In the top decision bar: scope (下一交易日 12-24), conclusion word, why chips, permission, what would change. Never hide the validation time or truncate the score. The hover summary is never the only path to evidence.
- **First screen (1366×768).** Decision bar (61px, two rows) → report header → 执行边界 (现在做 / 现在不做, 依据 behind a trigger) → 为什么这样判断 (偏空 first; five rows, all collapsed) → 验证与观察 (下一验证 + 盘中重点盯 / 计划观察) → 证据与过程 (closed: 盘中时间线, 历史复盘结算, 系统自评/校准, 较上一日变化).
- **Review mode.** While reviewing an archived slot (timeline 10:00 etc) the top decision bar is replaced by `正在回看 | 10:00 盘中监控 ... | 返回实时`; the latest call is hidden so it cannot masquerade as the snapshot. The frozen PhaseReport (its own archived verdict and 执行边界) is the only conclusion on screen. Returning live restores the decision bar. Archive `entered_why` that predates D16-03 renders `只做竞价确认` as `只看 · 不买` at display time; stored archive text is not rewritten.
- **Time words follow the trading day.** At offhours use `复盘日 12-23` for the review and `下一交易日 12-24` for execution; never say 今天 / 今日上限 for tomorrow’s action. During the session the decision bar switches to `今日`. `研究观察 · 自动分配暂停` is a permission state, not a stance.
- **Two watch lists, never one buy list.** `盘中重点盯` is `bootstrap.focus` (sealed limit-ups removed; accelerating / theme-leading; watch only). `计划观察` is `action.plans` (today all sealed: do not chase; watch for 开板回踩). Research / non-executable mode badges plans `只看 · 不买`, renames `买点/止损/目标` to `回踩观察区/失效位/目标参考`, and headers say `不是买入清单`.
- **No second evidence ribbon.** The old six-cell metric ribbon is redundant with the top bar; its numbers live in the 复盘审计 popover or a folded data row. Rule-basement, PlansPanel and VerifyPanel duplicates are gone; plans appear once under 验证与观察. `action.windows` / `verification.stages` thresholds are not quoted in the review main path — the top “what would change” uses the first falsify condition of the leading DEFEND judgement.

## Elevation & Depth

The interface is deliberately flat. Structure is drawn with tonal paper steps and 1px rules; the report sheet and the period/navigation card are the only recurring lifted surfaces.

**Shadow Vocabulary**

- `sheet` — `0 16px 36px rgba(2, 8, 12, .22)`: under the continuous report sheet and its phase-report peer.
- `popover` — `0 18px 50px rgba(0, 0, 0, .42)`: under the fixed full-text judgement popover and modal-scale surfaces.
- `drawer` — `-24px 0 70px rgba(0, 0, 0, .48)`: only on slide-over drawers.

Shadows always have an offset and a soft blur. Zero-offset colour halos are not elevation; remove them.

## Shapes

Corners are restrained and purposeful: 14px for report sheets and modal frames, 10px for inner cards and expanded claim bodies, 8px rows and controls, 6px compact chips. Pills (999px) belong to status chips and tabs where the shape communicates a state. Borders are single 1px rules; a coloured strip down one side of a rounded box is banned in every state. Icons use one 1.5px stroke family.

## Components

- **Top bar / navigation.** 48px ink bar with a 15px tracked KAGENT wordmark, then the only copy of market breadth (`涨停 35 · 涨占 13% · 跌停 35`, up red / down green) and of turnover (`两市成交 1.32 万亿 · 平量 0.95x`; 放量 red / 缩量 green / 平量 neutral) in 13px UI text and Bahnschrift numbers, plus 32px bordered action chips. The position chip is neutral (it is not a warning). Hover steps to Paper; focus uses the 2px Signal Blue outline. Secondary figures (中位, source, clock) hide before 1900px instead of clipping.
- **Decision bar.** The one persistent main conclusion, two rows high (61px at 1366). Row 1: neutral `下一交易日 12-24 · 周四`, serif 22px `空仓等待，不买` in stance colour, why chips (`结构 撤退 / 情绪 退潮 / 量能 0.95x / 上涨占比 13%`), then the independent neutral `研究观察 · 自动分配暂停` permission badge (mode is not "pending"). Row 2: `什么会改变` from the leading DEFEND judgement’s falsify condition, neutral `研究模式：仍不自动开仓`, `共 17 条要点`, then the position gauge and `可开新仓 / 当前持仓`. Holding cards sit beside it; they are true buttons with an 8px radius, a full tinted border for their zone, and a visible hover state.
- **Closing-bell timeline.** 36px ruler of seven 13px nodes. Hover fills Paper; the current node gets an inset Signal Blue underline and a blue time; the next node is copper. The selected review node is marked with the same blue underline as "now" (selection = blue, pending = copper). Nothing animates on scroll.
- **Report sheet.** One 14px-radius paper surface. A 28px serif date, a neutral 结构参考 pill, the valid 较上日 changes and a 复盘审计 ⓘ trigger form a 56–64px header. 执行边界 (do / avoid, no repeated verdict or headline; the top decision bar is the only verdict) follows immediately, then 为什么这样判断, 验证与观察 and the collapsed 证据与过程 blocks. Sections are separated by horizontal rules, not nested cards. There is no six-cell metric ribbon.
- **Judgement ledger (为什么这样判断).** Grouped by 倾向: 偏空 2 → 偏多 → 背景 3; 已证伪 is a separate last group. Each row is a full-width button: title; then status badge + `所以` + evidence score (raw, non-probability) + next validation + falsify count; a sibling `摘要` button pins the evidence summary. Status stays per row (已采信 4 / 待验证 1); within a group, confirmed before pending. Rows are default all collapsed; hover/focus opens the read-only summary with 倾向 + 所以 at the top; click/Enter opens EvidenceDrawer. The active row keeps the Signal Blue focus ring; no claim prose, why or metrics live inside the row.
- **Settlement ledger.** Folded under 证据与过程; the header reads 已结算 / 成立 / 错 / 换挡 / 严格命中. Expanded, compact dated rows read `label expected → actual verdict` on one baseline; the first three show, then all (currently 16) via 展开全部 N 条. Hit/miss/changed colours ride on the verdict word, not a stripe.
- **Insight rail.** 44px header with two 14px tabs (整体判断, 团队讨论). 整体判断 mirrors the main ledger: 偏空 → 偏多 → 背景; 已证伪 last; row = status mark + title + status word + evidence score + next validation. No action word, no claim and no 所以 in the rail. Hover/focus opens the same evidence summary; click opens EvidenceDrawer. Discussion messages read at 14px with 1.65 line-height.
- **Observation pool.** 44px header; section eyebrows at 12px, theme-line titles at 13px medium with single-line ellipsis and full text in `title`; stock rows are 48px buttons with 14px names, 14px tabular change and 12px code/amount metadata. Hover fills Paper; selected rows get a Signal Blue tinted full border. Toggles and sort select are 28px high.
- **Controls and overlays.** Buttons and inputs use 8px radius and 30–32px height; text fields and the search bar have 14px modal frames. Modals and drawers reuse Paper/Ink, 14px frames and the drawer shadow. Status tags are pills; no control relies on hover alone for keyboard access.

## Do's and Don'ts

### Do:
- Keep the report sheet wider than both rails at 1366px and above: 244px left and 320px right are the 1366 limits.
- Use `#f26d78` for rising A-share moves and `#36c7a0` for falling moves, always with sign or direction words.
- Follow the One colour language: red/green = direction or strength (涨/跌, 放量/缩量), amber = not decided yet (待验证/待确认/等待), blue = selection/focus, bone + ✓ = 已采信/已确认/成功, rose = falsified/error, rose-pink = revised. Never use amber for metadata/tabs/permissions, and never use teal for 已采信.
- Keep the main board's visible type at 12px or larger; body reading copy stays 14px.
- Use 1px rules, tonal paper steps and whitespace to separate sections; reserve the report shadow for the sheet.
- Write control names from the product's own language: 整体判断, 团队讨论, 复盘报告, 时段报告, 证据链.
- Preserve the visible 2px `:focus-visible` Signal Blue outline and the `prefers-reduced-motion` fallback.
- Put the next-trading-day intent in the top decision bar: `下一交易日 12-24 · 空仓等待，不买`, with why chips, permission badge and “什么会改变”. Then 执行边界 → 为什么这样判断 → 验证与观察.
- Use direct verbs for intent: `空仓等待，不买 / 空仓等确认 / 持有等确认 / 只管理持仓 / 尽快退出 / 分批建仓`. Use `偏空 / 偏多 / 背景` only for judgement tendency.
- Keep `研究观察 · 自动分配暂停` as a permission badge; never turn it into an action word. At offhours use `下一交易日 12-24` / `执行日上限`; never `今天` / `今日上限`.
- Group judgements by 倾向 (偏空 → 偏多 → 背景); keep 已采信/待验证/已证伪 as row badges; every judgement says `所以`. `已经证伪` is separate and not used as a reason.
- Scope 已采信 to "today's verification points all hit"; never present evidence score as a probability, a win rate or a percentage.

### Don't:
- Don't use purple or lavender gradients, gradient text, neon halos or glass blur; the dark palette is ink-blue, not neon-on-black.
- Don't repeat market breadth or turnover inside the observation pool or phase-report header — the top bar is the single home for 涨跌停家数 and 两市成交 (archive review numbers stay as "当时").
- Don't use side accent bars on cards, rows, callouts or tabs; status lives in pills, words and full borders.
- Don't give every section its own rounded card or nest a card inside another card.
- Don't put long prose in 11px or smaller type, and don't solve density by truncating a confidence value or hiding a validation time.
- Don't replace the rule structure with an LLM tone or add a third semantic layer for trading direction; this is a reading surface, not an order ticket.
- Don't reorder or hide facts on narrow screens without leaving the same data available in the stacked layout.
- Don't show evidence rows, minute timelines, settlement tables or self-evaluation in the default first view.
- Don't put claim prose, why/metrics, or a second status word in the right-rail index.
- Don't use `持币观望 / 随时准备撤退 / 观望·待确认 / 只做竞价确认` as main-path words; they mix stance, action and permission. Don't say `今天不动手` after the close.
- Don't quote `action.windows` or `verification.stages` thresholds in the review main path when they conflict with the judgement card’s falsify / confirm; use the judgement card.
- Don't present `focus` and `plans` as one buy list: 盘中重点盯 (not sealed; watch only) and 计划观察 (sealed; wait for 开板回踩) are different lists.
