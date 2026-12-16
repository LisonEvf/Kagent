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

### Primary

- **Signal Blue** (#7ab9ff): links, keyboard focus, current timeline mark and the active emphasis in controls. Soft signal (#bbdaff) is used only for text on tinted selection surfaces.

### Secondary

- **Copper** (#dfae5c): pending states, the selected right-rail tab and the small brand tick. It marks "awaiting confirmation", never gain or decoration.
- **Chilli Red** (#f26d78) and **Jade Green** (#36c7a0): A-share gain and loss, always paired with sign or wording.
- **Verdict Teal** (#39c8a7) and **Falsification Red** (#f47a7a): accepted and falsified judgement states; **Rose Revision** (#d491b6) carries a revised state without returning to violet.

### Neutral

- **Ink Blue** (#071118): page and rail ground.
- **Paper** (#0d1a22): report sheet and primary controls; **Paper Raised** (#12222b) and **Paper Hover** (#182b36) are tonal steps, not gradients.
- **Rule** (#203440) and **Rule Soft** (#182b36): structural hairlines. Rules are lighter than text and never doubled around the same block.
- **Bone** (#edf3ef): primary copy and values; **Silver** (#b8c7c5): supporting prose; **Muted Teal** (#91a6a8): labels and metadata. All three clear 4.5:1 on every paper tone.

**The Meaning Rule.** Red and green never decorate; they carry direction. Copper means waiting, blue means action or focus, teal means accepted. If a state can be read without its colour, the colour is doing its job.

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

The application shell is three fixed rows over a three-column workspace: a 48px top bar, 44px decision band and 36px timeline above `minmax(0, 1fr)`.

- At 1440px the workspace is 252px observation pool / flexible report / 332px insight rail. At 1366px it becomes 244 / flexible / 320; from 1800px it opens to 288 / flexible / 372; 1500–1799px uses 264 / flexible / 344.
- The report uses 16–18px outer padding, 20px inner sheet padding, 10–12px row rhythm and 14–16px block separation. Dense tables are allowed to run materially wider than prose.
- The right rail holds both 整体判断 and 团队讨论 as tabs within one column. This is a structural move, not a collapse state: the main report gains roughly 200px at 1366px.
- Below 1180px the workspace stacks in reading order: stage, observation pool, insight rail. Below 760px KPI tiles fall to two columns, claim rows wrap and secondary top-bar figures leave the bar. The document must never scroll horizontally.

**The Report First Rule.** Preserve at least 800px for the centre report at the primary desktop sizes; bring secondary rails in as columns only as space allows. A sidebar never wins a width argument with the report.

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

- **Top bar / navigation.** 48px ink bar with a 15px tracked KAGENT wordmark, separated market facts in 13px UI text, Bahnschrift numbers, and 32px bordered action chips. Hover steps to Paper; focus uses the 2px Signal Blue outline. Secondary figures hide before 1500px instead of clipping.
- **Decision band.** 44px band: a serif 22px recommendation word in its state colour, a plain 13px qualifier, then position gauge and holding cards. Holding cards are true buttons with an 8px radius, a full tinted border for their zone, and a visible hover state.
- **Closing-bell timeline.** 36px ruler of seven 13px nodes. Hover fills Paper; the current node gets an inset Signal Blue underline and a blue time; the next node is copper. The selected review node is marked with a copper underline. Nothing animates on scroll.
- **Report sheet.** One 14px-radius paper surface. The 30px serif date and structure pill lead; reasons wrap beneath; a six-cell metric ribbon with hairline vertical dividers follows; sections are separated by horizontal rules, not nested cards. KPI numbers are Bahnschrift 19px; secondary units stay 12px.
- **Claim ledger.** Full-width buttons on a six-column grid: status pill, action word, confidence, title, next validation and chevron. Rows are 46px tall at 1440px; the active row opens to a tonal 10px-radius body with a 14px claim, 12px falsification chips and an inline evidence link. Hover raises the row by tone only; keyboard focus keeps a visible 2px ring.
- **Settlement ledger.** Compact dated rows; each dimension reads `label expected → actual verdict` on one baseline. The first three rows are shown; a 30px bordered button expands to six. Hit/miss/changed colours ride on the verdict word, not a stripe.
- **Insight rail.** 44px header with two 14px tabs (整体判断, 团队讨论). The active tab is 600 weight, Bone text and a copper underline; counts are 12px Bahnschrift. The panel below is the same height as the report area and scrolls independently. Judgement entries are focusable role-button rows with an expanded 420px popover at wide sizes; discussion messages read at 14px with 1.65 line-height.
- **Observation pool.** 44px header; section eyebrows at 12px, theme-line titles at 13px medium with single-line ellipsis and full text in `title`; stock rows are 48px buttons with 14px names, 14px tabular change and 12px code/amount metadata. Hover fills Paper; selected rows get a Signal Blue tinted full border. Toggles and sort select are 28px high.
- **Controls and overlays.** Buttons and inputs use 8px radius and 30–32px height; text fields and the search bar have 14px modal frames. Modals and drawers reuse Paper/Ink, 14px frames and the drawer shadow. Status tags are pills; no control relies on hover alone for keyboard access.

## Do's and Don'ts

### Do:
- Keep the report sheet wider than both rails at 1366px and above: 244px left and 320px right are the 1366 limits.
- Use `#f26d78` for rising A-share moves and `#36c7a0` for falling moves, always with sign or direction words.
- Keep the main board's visible type at 12px or larger; body reading copy stays 14px.
- Use 1px rules, tonal paper steps and whitespace to separate sections; reserve the report shadow for the sheet.
- Write control names from the product's own language: 整体判断, 团队讨论, 复盘报告, 时段报告, 证据链.
- Preserve the visible 2px `:focus-visible` Signal Blue outline and the `prefers-reduced-motion` fallback.

### Don't:
- Don't use purple or lavender gradients, gradient text, neon halos or glass blur; the dark palette is ink-blue, not neon-on-black.
- Don't use side accent bars on cards, rows, callouts or tabs; status lives in pills, words and full borders.
- Don't give every section its own rounded card or nest a card inside another card.
- Don't put long prose in 11px or smaller type, and don't solve density by truncating a confidence value or hiding a validation time.
- Don't replace the rule structure with an LLM tone or add a third semantic layer for trading direction; this is a reading surface, not an order ticket.
- Don't reorder or hide facts on narrow screens without leaving the same data available in the stacked layout.
