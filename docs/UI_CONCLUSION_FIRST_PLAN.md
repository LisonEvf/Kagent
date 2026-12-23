# Kagent 信息层级改造方案：结论优先，证据被动

> 状态：**已按推荐方案实施（2026-12-23）**。基线：tag `archive/pre-conclusion-first-2026-12-23`（commit `b8416dd`）。
> 下文第 1–8 节保留审查时的现状数据，作为改前对照；实施结果与改后实测见 §9。
> 审查快照：2026-12-23 盘后（真实 `/api/v2/bootstrap`、`/action`、`/review` 数据）。
> 视口：1366×768（主验收）、1440×900、1920×911；浏览器：真实 Chrome。
> 可复核截图/原始数据：`var/ui-review/audit-*`、`var/ui-review/hierarchy-*`。

## 0. 一句话结论

当前不是“证据太多”，而是 **证据没有层级，且和结论抢同一个视图**：

- 1366×768 下，复盘报告默认高 **4480px（约 7.9 屏）**，其中约 **85%** 是过程、证据、审计、计划细节；
  `今日复盘结论` 要到 **第 3.2 屏** 才出现，`当前时段具体判断` 在 **第 8 屏**。
- 同一个结论/证据在同一屏重复 2–5 次；`已采信` 在 1366 首屏出现 **16 次**（4 条 × 状态词 + 动作词 × 主区/右栏）。
- 可靠性词全部挤在 `tone` + `actionWord` 一个通道里：`已采信` 把方向动作词吞掉，`挂起` 与 `已采信` 几乎是同一种青绿色，`证据分` 只是一个没有单位的 `0.43`，历史命中率同时存在 0% / 100% / 75% / 38% 四种口径。

**改法：结论上移、证据降层、可靠度单独成语法，并且先删重复。**

> 证据不是“删掉”或“藏起来”，而是从“常驻正文”变成 **摘要可见、证据可召唤、全量可到达**：
> 行内只留结论与可执行条件；悬停/聚焦弹出证据摘要；点击进入证据链抽屉；过程与审计默认折叠。

---

## 1. 现状实测：问题有多具体

### 1.1 报告被证据/审计撑满

1366×768：主区 `.focusbody3` 可视高 565px，`.rvrep` 高 4480px。

| 区块 | 高 | 字数 | 实际属于 |
|---|---:|---:|---|
| `rv-head`（日期/结构/审计摘要/结构理由） | 128 | 207 | 元信息 + 审计 + 理由 |
| `sc-card`（时段结论） | 370 | 695 | 结论；其中「依据」占 100px / 305 字 |
| `rv-tiles`（6 指标） | 84 | 95 | 数据；其中 5/6 格与顶栏同值 |
| `rv-insight`（超跌反弹参考） | 30 | 47 | 参考 |
| `mnr`（盘中时间线） | 1177 | 1600 | 证据：18/255 条事件 + 3 段叙事 |
| `今日复盘结论` | 461 | 514 | 结论 + 首条判断原文（展开 177px） |
| `历史复盘结算` | 568 | 495 | 审计 |
| `系统自评·自我提升` | 275 | 430 | 审计 |
| `较上一有效复盘的变化` | 481 | 555 | 7 行里只有 2 行有效 |
| `xrow`（收盘该做什么） | 904 | 1214 | 计划/规则/验证；候选 508 字、309px |
| `pjudge`（rvrep 之外） | 280 | 651 | 当前时段动作；与 xrow 重复 |

按“块内文字占比 × 块高”粗分（1366，含 pjudge）：

| 层 | 占比 |
|---|---:|
| 结论/动作 | 24.2% |
| 条件/验证 | 9.6% |
| 证据/数据 | **45.7%** |
| 审计 | **20.5%** |

1920×911 更明显：证据/数据 48.8%、审计 23.9%，结论/动作仅 19.0%。

### 1.2 滚到结论要多久

| 视口 | `.rvrep` 高 | 主区可视高 | `今日复盘结论` 顶 | 到顶需滚 | `pjudge` 顶 | 到顶需滚 |
|---|---:|---:|---:|---:|---:|---:|
| 1366×768 | 4480 | 565 | 1803 | **3.19 屏**（需滚 2.19 屏） | 4508 | **7.98 屏** |
| 1440×900 | 4462 | 697 | 1807 | 2.59 屏（需滚 1.59） | 4492 | 6.45 屏 |
| 1920×911 | 3972 | 708 | 1661 | 2.35 屏（需滚 1.35） | 4002 | 5.65 屏 |

1366 第一屏实际内容：`rv-head` 128 + `sc-card` 370 + `rv-tiles` 上半 52 = 550/565px；
五条整体判断只在右栏出现 3 整 + 第 4 条大半（1920 为 4 整 + 第 5 条大半）。

### 1.3 重复：同一屏里“已采信 已采信”

| 重复项 | 现状 | 位置 |
|---|---|---|
| 市场快照 | 顶栏 6 个数中 5 个与 `rv-tiles` 同值（涨停 35 / 涨占 13% / 跌停 35 / 量能 0.95x / 中位 -2.43%）；`0.95x` 全文 6 次、`13,190` 3 次 | `TopBar.tsx` ↔ `ReviewReport.tsx:111-118` |
| 判断标题 | 主区 5 行 + 右栏 5 卡 + 悬浮卡；`next_check` 4 处；`已采信` 16 次 | `ReviewReport.tsx:135-169` ↔ `JudgeRail.tsx:73-157` |
| 状态词 | 4 条 CONFIRMED 同时渲染 `rv-st` 与 `actionWord` → `已采信 已采信`（主区 8 次、右栏另 8 次） | `ReviewReport.tsx:147-148`、`JudgeRail.tsx:101,113` |
| 结构理由 | `rv-reasons` 里“撤退：炸板率… 或 上涨… 或 跌停…”与 `sc-basis` 第一条逐字重复 | `ReviewReport.tsx:101-105`、`SlotConclusion.tsx:87-98` |
| “做/不做” | `sc-do` 3+5 条 / `WindowChecklist` 3+1 条 / `pjudge` 约束 = `sc-do` 前 2 条原文 → 3 处 | `SlotConclusion.tsx:76-85`、`PhaseExtras.tsx:147-187`、`PhaseJudgement.tsx:96,155-160` |
| 计划标的 | 同一 3 只（九阳/东信/证通）出现 5 处：`sc-avoid`、`sc-basis`、`PlansPanel`×3、`blocked`×3、`pjudge`×3 | `SlotConclusion` / `PhaseExtras.tsx:189-234` / `PhaseJudgement.tsx:74-92` |
| 验证阈值 | `VerifyPanel` 与首条 `falsify` 两套阈值并存：高开 ≥50% vs ≥60%；芯片涨停 ≥6 vs ≥9；另加“科创50 转正/量能 1.0x” | `PhaseExtras.tsx:236-254`、`ReviewReport.tsx:158` |
| 审计 | `rv-audit` 145 字 + 结算 header 69 字 + 自评 430 字 + 结算 568px，互相同源 | `ReviewReport.tsx:99-105,172-228` |
| 变化 | 7 行里 5 行“未知/不可比”，占 481px | `ReviewReport.tsx:230-254` |

### 1.4 可靠性语义：现在有三套东西在打架

1. **`已采信` 不是“次日已验证”。**
   `verify.py:282-300` 的规则是：证伪点过半 → FALSIFIED；**全部 confirm 点 hit** → CONFIRMED；否则 SUSPENDED。
   当前 J-01 的 4 个 `verify_points` 是 `miss, miss, hit, hit`，照样 CONFIRMED；
   求值时间是当日 19:44 收盘快照，而 `next_check` 仍是 2026-12-24 09:15。
   也就是说：**已采信 = 当日盘内确认点全中，是“当前阶段成立”，不是次日结论被验证，更不是历史命中率高。**
   现在界面把它渲染成 `✅ 已采信`，`actionWord` 的 hint 还写“下一交易日验证已通过”，会让人误读。

2. **`已采信` 与 `挂起` 几乎同色，且挂起反而更像“动作”。**
   实测 1366：4 条 CONFIRMED 的 `已采信` 是 `rgb(57,200,167)`；J-02 的 `挂起 / 随时准备撤退` 是 `rgb(54,199,160)`（`--down` 绿）。
   两者都青绿；J-02 的 `挂起` 仅是第三行灰色小 pill，而“随时准备撤退”在第一行。
   而 4 条 CONFIRMED 全部显示“已采信”，反而没有动作词。

3. **CONFIRMED 吞掉了方向动作词。**
   `judgeWords.ts:28` 对 CONFIRMED 直接 `return '已采信'`，绕过 stance。
   当前实际映射：

   | 判断 | 状态 | stance | 证据分 | 现在显示的动作 | 按 stance 应有的动作 |
   |---|---|---|---:|---|---|
   | J-01 主线转弱 | CONFIRMED | DEFEND | 0.43 | 已采信 | 随时准备撤退 |
   | J-02 情绪退潮 | SUSPENDED | DEFEND | 0.44 | 随时准备撤退 | 随时准备撤退 |
   | J-03 量能持平 | CONFIRMED | OBSERVE | 0.37 | 已采信 | 观望·待确认 |
   | J-04 权重抗跌 | CONFIRMED | OBSERVE | 0.49 | 已采信 | 观望·待确认 |
   | J-05 板块分化 | CONFIRMED | OBSERVE | 0.68 | 已采信 | 观望 |

   结果：**5 条里只有 1 条显示方向**，而那唯一一条还是挂起。

4. **`证据分` 是证据极端度，不是概率，也没有校准。**
   `scoring.py:120-134`：`confidence = 0.30 + 0.60 × |加权有符号分|`；
   当前 `confidence_calibration = {n: 15, sufficient: false, calibrated: null}`。
   界面裸显 `0.68 / 0.43`，没有“证据分”标签（右栏仅有 `证据分` 在 aria-label 中），容易被读成胜率。
   `evidence_strength` 与 deprecated 的 `confidence` 同值；`counterpart.display_complement` 明确不是另一面胜率，也不该出现在首屏。

5. **历史可信度有四套数，全在附近：**
   - `/review.settlement_stats.accuracy = 0%`（可用 1 天，严格命中 0/1）
   - `outcome.canonical.hit_rate = 100%`（3 确认 / 0 证伪，n=3，未达 30，Wilson 区间 44–100%）
   - 旧盘前/盘中 eod = 75%（n=4，仅审计）
   - `review_context.accuracy = 0.375`（全站近 8 次，5 条卡同值，且 5 条“换挡”不计入分母）

   这些不是同一个口径，却都出现在“复盘结果/系统自评/判断上下文”附近。**在 n<30 时，任何“命中率”都不应做卡片级背书。**

6. **默认排序把挂起顶到了前面。**
   `JudgeRail.tsx:39-41` 默认按 `confidence` 降序：J5 .68 → J4 .49 → **J2 .44（挂起）** → J1 .43 → J3 .37。
   结果“猜测中”的 J2 排在第 3，高于两条已采信。

7. **参考词太多且被涂成结论色。**
   当前同屏：`结构参考`（琥珀）、`研究观察 · 自动分配暂停`（`.sc-verdict.none` 被着 `--confirmed` 青绿）、`超跌反弹参考`、`研究参考`、`低凝聚`、`待确认`、`仅参考`。
   13 条题材线中，12 条 `stability=null` → 被 `(stability ?? 0) < 0.5` 打上“待确认”；11 条 `low_confidence` 打“低凝聚”。
   这些是“信息不足/参考”信号，不是“待验证结论”，现在却和“已采信/待验证”共用视觉强度。

### 1.5 现有的 hover 卡还不能承载“证据被动展示”

`JudgeRail` 已有悬浮卡，但实测（1366/1440/1920 + 390 触屏）发现：

- **底部被裁**：`JudgeRail.tsx:71` 用 `innerHeight - 400` 估高，实际卡高 339–453px；1366/1440/1920 下第 2、3 条的卡底到 821/953/964，超出视口 53px；被裁的恰是“下一验证 / 点击查看证据链”。`.jr-pop` 无 `max-height`/`overflow`。
- **鼠标够不到卡**：`.jr-pop` 与行之间有 18px 空洞（行左缘 1046、卡右缘 1028）；1px 慢移就 `mouseleave` 卸载，只有大步跳进去才存活 → “点击查看证据链 →”正常指针不可用。
- **键盘/滚动漂移**：focus 第 1 条后 PageDown，rail 已滚动但 pop 停在旧 top；无 scroll/resize 监听。
- **关闭回弹**：关 drawer 把焦点还给行 → 又触发 `onFocus` 弹出卡；`aria-expanded` 却由 hover 驱动，语义不对。
- **触屏无等价路径**：tap 直接开 drawer，无摘要预览；≤1180 时右栏已在文末（1024 下 y≈5383，390 下 y≈8818）。
- **嵌套弹层错位**：drawer → 区间扫描 → “看分时”时 `.vl-overlay`(z60) 被 `.backdrop`(z90)/`.drawer`(z100) 盖住，两个 `aria-modal=true`，Esc 同关。
- **内容重复**：卡里已显示 2 行 claim（42px），hover 卡又重复 claim；所谓“悬停看全文”其实只是把同一段再说一遍，并没有把证据从卡片里移走。

> 结论：**“悬浮”不是给现有卡片加个层就行；要把信息分层和交互状态一起重做。**

### 1.6 其他证据重灾面

- **跟风观察**：1366 面板内 26,371 字、325 行（35 强封板 + 254 诱多 + 36 验证）；`02 出货不顺利` 单段 19,820 字、254 行一次性渲染进 DOM。hero 176 字的 3 条 takeaway 是唯一结论，下面 89.6% 是表格证据；研究结论还在 hero、ladder、各段 note 重复。
- **关注标的弹窗**：进入即自动弹；`动作建议` 直接显示原始键 `open_chart / accept / doubt / ignore`；LLM 判断块把 title+claim 全量铺开，再压 6 个统计卡。
- **观察池**：13 条线里 11 条“低凝聚”、12 条“待确认”，逐行重复标签，和主区的可靠度语法不统一。

---

## 2. 目标：四层信息，一条默认规则

### 2.1 四层

| 层 | 内容 | 默认 | 证据怎么看到 |
|---|---|---|---|
| **L0 结论/动作** | 今日建议（顶栏）；5 条整体判断；时段结论的“现在做/不做”；明日观察位 | 常显 | — |
| **L1 条件/验证** | 验证状态、行动倾向、证据分原值、下一验证时间、证伪/确认条件 | 常显/一行 | 摘要与原文同屏；完整在 popover |
| **L2 证据/数据** | why、metrics、evidence 明细、分钟事件、变化表、研究样本 | 折叠/按需 | hover/focus 摘要 → 点击证据链抽屉 → 展开全量 |
| **L3 审计** | 结算明细、系统自评、校准、原始触发理由、raw JSON | 折叠 | 审计 popover / 折叠区 / drawer |

**默认规则：没有 hover、没有点击时，屏幕只承担 L0 + L1（以及折叠行的标题）。**
L2/L3 不删除，只是不主动占据视图。

### 2.2 首页首屏（1366×768，主区 565px 可视）

```
┌ 复盘报告 ─────────────────────────────────────────────────────────────┐
│ 2026-12-23 周三   结构参考 · 撤退 ⓘ        较上日：结构 高潮→撤退       │  ≈56px
│                                              复盘审计 ⓘ（历史 1 天 · 样本不足）│
│                                                                       │
│ 今日复盘结论              ✓ 已采信 4 · 今日验证点全中   ○ 待验证 1      │  ≈300px
│  ✓ 板块分化：海峡西岸 强于 无人驾驶        观望          证据 0.68  下一验证 12-24 09:15  摘要 ⓘ │
│  ✓ 权重抗跌 > 小盘，资金转向确定性          观望·待确认   证据 0.49  下一验证 12-24 14:00  摘要 ⓘ │
│  ✓ 主线转弱：芯片、机器人概念、粤港澳        随时准备撤退  证据 0.43  下一验证 12-24 09:15  摘要 ⓘ │
│  ✓ 量能持平（0.95x），存量博弈              观望·待确认   证据 0.37  下一验证 12-24 10:30  摘要 ⓘ │
│  ○ 情绪退潮中，反弹易夭折                   随时准备撤退  证据 0.44  下一验证 12-24 10:00  摘要 ⓘ │
│                                                                       │
│ 时段结论   不开新仓，空仓等待（规则派生）         依据 8 项 ⓘ            │  ≈230px
│  现在做（3）                     现在不做（5）                         │
│  …                               …                                     │
│                                                                       │
│ 下一步     下一验证 12-24 09:15 · 竞价 3 点       明日观察位 3 只 · 仅观察  ▸ │ ≈150px
│                                                                       │
│ 证据与过程（默认折叠）                                                  │
│  ▸ 盘中时间线   240 分钟 · 6 主线 · 255 事件 · ⚠ 快照 35 / 分钟 34      │
│  ▸ 历史复盘结算 已结算 1 天 · 严格命中 0%（0/1）· 样本不足               │
│  ▸ 系统自评 / 校准   n=3/30 · 证据不足                                 │
│  ▸ 较上一日变化  仅 2 项有效变化                                        │
└───────────────────────────────────────────────────────────────────────┘
```

- 1366 第一屏 = 日头 + 5 条结论 + 时段结论开头；**不再出现**分钟时间线、6 指标条、结算表。
- 1920×911：以上全部 + 折叠行的摘要也进入首屏。
- `今日复盘结论` **不再默认展开首条**；hover/focus 摘要，点击行开证据抽屉，点“摘要”固定摘要卡。
- 右栏 `整体判断` 降为 **轻量索引**（状态图标 + 标题 + 证据分/下一验证，可选保留动作词）；
  不再承载完整 claim 与第二遍“已采信”。滚动证据时它始终可见；点击可定位/打开主区对应行。
  （若你更想只留一份，也可以让右栏只保留团队讨论——见 §8 待拍板。）
- `≤1180`：主区仍先给 `今日复盘结论`，保证窄屏不用滚到文末才看到结论；右栏不再另起一套。

### 2.3 折叠区展开后

- **盘中时间线**：展开 → 6 个题材 tab + 3 段叙事 + 事件流 18 条/页；`展开全部 255 条` 才追加。保留质量提示；事件 ID、分钟口径脚注放最底。
- **历史复盘结算**：展开 → 最近 3 条，最多 6 条；严格命中率定义保留。默认只显示一行摘要。
- **系统自评 / 校准**：折叠进 `复盘审计`；只展示一个口径（见 §3.5）。
- **较上一日变化**：常显 2 条有效变化（结构 情绪高潮→撤退；证据分 0.827→0.483）；5 条“未知/不可比”与 3 条启示收进折叠。
- **规则底稿 / 数据快照 / 参考**：`结构理由 / 依据 8 项 / 超跌反弹参考 / 6 指标` 全部进 popover 或折叠行；不在主区平铺。

### 2.4 逐项去重 / 迁移清单

| 项目 | 处置 |
|---|---|
| `rv-tiles` | **删**（5/6 与顶栏重复）；炸板率、平均证据分移入「数据快照」popover / 日头小字 |
| `rv-head` 的 145 字 audit、`rv-reasons` | 收进「复盘审计 ⓘ」与「结构 ⓘ」popover；日头压到 56–64px |
| `sc-basis` 8 项 | **折叠**为「依据 8 项 ⓘ」；popover 内分「依据 / 约束 / 状态」三组（见 §4.3） |
| `MinuteReview` | 移到 `证据与过程` 折叠区首位；默认折叠；不再位于结论之前 |
| 主区 `今日复盘结论` | **置顶**（日头后第一块）；状态分组；默认全收起；去掉 `已采信 已采信` |
| 右栏 `JudgeRail` | 降为索引；去掉 claim/完整卡；保留 hover/focus 摘要与点击证据链；状态分组与主区同序 |
| `WindowChecklist` | 盘后**删**（`sc-do/avoid` 已给结论）；盘中 PhaseReport 保留 `details` |
| `pjudge` 约束 | 删（与 `sc-do` 重复）；`pjudge` 的 plan 行并入「下一步」 |
| `PlansPanel` + `pjudge` plans | 合并成唯一「明日观察位 3 只」紧凑行；`blocked` 重复行删；长 note 进摘要 |
| `SetupCandidates` | 折进「同主线候选 5 只 ▸」；默认不渲染全部候选卡 |
| `VerifyPanel` + `falsify` | 合并成一个「下一验证」入口；**先统一阈值**（见 §5 注） |
| `历史结算` / `自评` / `变化` | 各自折叠为一行摘要；审计细节展开/抽屉 |
| `rv-insight`（超跌） | 移「参考」折叠区，或并入依据 popover |
| `AttentionModal` | 不再自动打断；动作 key 中文化；判断块用同一结论卡语法，证据进摘要（P1） |
| `FollowWatchPanel` | 3 条 takeaway 置顶；三张表改 tab + 默认 10 行；254 行不一次渲染；ladder/note 去重（P1） |
| `WatchPoolRail` 低凝聚/待确认 | 合并为一个「待确认」提示；不逐行重复双标签；改为 hover 说明（P1） |

---

## 3. 可靠性语法：把 5 个轴拆开

### 3.1 轴与显示

| 轴 | 数据 | 文案/显示 | 位置 | 禁止 |
|---|---|---|---|---|
| **验证状态**（唯一主视觉，事实） | `status` | CONFIRMED「已采信」/ SUSPENDED「待验证」/ FALSIFIED「已证伪」/ REVISED「已修正」 | 分组头 + 行首图标 + 状态文本；主区最先读 | 不当动作词；不出现两次；不用 `--down` 绿；不以颜色单独表达 |
| **行动倾向**（观点，次位） | `stance` + 证据分阈值 | 准备动手 / 准备撤退 / 观望·待确认 / 观望 / 只做确认 / 不参与 | 行内第二列；方向色；CONFIRMED 也照常显示 | 不被 status 覆盖；不把“已采信”当动作 |
| **证据强度**（公式分，非概率） | `evidence_strength`（= `confidence`） | `证据 0.43`（原值，可见）；hover 写「证据分，不是概率；n=15/30 未校准」 | 行尾小号 mono；摘要卡 | 不写 %；不叫置信度/胜率；不做大号数字；不截断原值 |
| **历史可信度**（群体统计，非个体） | `outcome.canonical` / `review` / `review_context` | 样本不足：「n=3/30」；只有 n≥30 才显示命中率+CI | 「复盘审计」popover/折叠区 | 不把 0%/100%/75%/38% 并列；n<30 不背书卡片；`changed` 计入分母前先写清 |
| **参考性**（不入决策） | `reference_only` / `is_decision=false` / `low_confidence` | 「仅参考 · 不入评分/仓位」「研究参考 · 非个股预测」「待确认」 | 单独「参考」折叠区；中性虚线 pill | 不放进结论组；不涂 `--confirmed` / `--pending`；不借证据分样式 |
| **来源** | `agent` / rule / research | 规则 / 判断（LLM） / 研究 | 摘要卡、抽屉 | 不把 LLM 观点写成规则结论 |

### 3.2 状态 → 视觉（只用现有 token）

| 状态 | 组位置 | 行首 | 标题 | 行动词 | 其他 |
|---|---|---|---|---|---|
| 已采信 CONFIRMED | 第一组 | **✓** 实心，`--confirmed` + 浅底 | 15–16px / 600 / `--text` | 方向色 600 | 证据分/下一验证常显；hover 摘要 |
| 待验证 SUSPENDED | 第二组（在已采信之后） | **○** 空心/虚线，`--pending` 或 `--faint` | 15px / 500 / `--dim` | 方向色但常规 400–500 | 不用红色、不更亮；可加「确认点尚未全中」 |
| 已证伪 FALSIFIED | 第三组（折叠/末位） | **×**，`--falsified` 低饱和 | 可读，不删除线 | 不显示行动 | 保留原结论与证伪时间 |
| 已修正 REVISED | 并入待验证组 | ↻ | 可读 | 按 stance | 保留原→新 |
| 已参考/研究 | 不进入结论组 | 无勾选 | 12–13px `--faint` | 无 | 单独「参考」 |

**原则：可靠性用“位置 + 图标形状 + 边框形态 + 字重”表达，颜色只做辅助。**
尤其 `--confirmed`（57,200,167）与 `--down`（54,199,160）当前几乎同色，不能靠色相区分“已采信”和“看空动作”。

### 3.3 排序与分组

1. 主区、右栏统一：**已采信 → 待验证 → 已证伪/已修正（末位/折叠）**。
2. 组内：默认按证据分降序（可切“按时间”）；**不做跨状态按证据分混排**。
   （当前 J2 挂起 0.44 排到 J1 已采信 0.43 前，是默认 `sort='conf'` 的副作用；改后 J2 归「待验证」组。）
3. 计数从「挂起 1」改「待验证 1」；不再单列“最终结论”。
4. 参考类不参与排序。
5. 验证函数只在 `status` 变化时改变组；数字刷新不跳动位置。

### 3.4 当前 5 条的真值 → 目标显示

**现在（真实渲染）**

```
已采信 已采信 0.43 主线转弱：芯片、机器人概念、粤港澳 高标分化   下一验证 12-24 09:15
挂起   随时准备撤退 0.44 情绪退潮中，反弹易夭折                 下一验证 12-24 10:00
已采信 已采信 0.37 量能持平（0.95x），存量博弈                 下一验证 12-24 10:30
已采信 已采信 0.49 权重抗跌 > 小盘，资金转向确定性             下一验证 12-24 14:00
已采信 已采信 0.68 板块分化：海峡西岸 强于 无人驾驶             下一验证 12-24 09:15
```

**目标（证据收起、状态分组、动作词恢复）**

```
✓ 已采信 4 · 今日验证点全中（非次日已验证）
  ✓ 板块分化：海峡西岸 强于 无人驾驶       观望          证据 0.68   下一验证 12-24 09:15 · 证伪 3 · 摘要 ⓘ
  ✓ 权重抗跌 > 小盘，资金转向确定性         观望·待确认   证据 0.49   下一验证 12-24 14:00 · 证伪 2 · 摘要 ⓘ
  ✓ 主线转弱：芯片、机器人概念、粤港澳       随时准备撤退  证据 0.43   下一验证 12-24 09:15 · 证伪 3 · 摘要 ⓘ
  ✓ 量能持平（0.95x），存量博弈             观望·待确认   证据 0.37   下一验证 12-24 10:30 · 证伪 2 · 摘要 ⓘ
○ 待验证 1 · 确认点尚未全中
  ○ 情绪退潮中，反弹易夭折                 随时准备撤退  证据 0.44   下一验证 12-24 10:00 · 证伪 2 · 摘要 ⓘ
```

（组内按证据分排序；上表顺序为 0.68 → 0.49 → 0.43 → 0.37。）

**「已采信」的边界文案**（组头 hover/副标题）：
> 已采信 = 当日全部确认点命中且证伪点未过半；不等于次日验证通过，也不等于历史命中率高。
> 当前为 J-01 2/4 验证点命中即 CONFIRMED（confirm 2/2、falsify 0/2）。历史样本不足（n<30）见「复盘审计」。

**建议文案选择**（待拍板）：保留「已采信」+ 组头说明；或直接改成「今日已确认」/「待验证」。
两者都行，但不能只写「已采信」而不限定“今日盘内确认”。

### 3.5 证据分 / 历史的呈现

- 行内：`证据 0.43`（不做大号数字；旁边 hover 说明“不是概率”）。
- 摘要卡：`证据分 0.68（非概率；当前未校准，n=15/30）` + 原始公式一句话。
- 历史：只保留「复盘审计」一个入口。里面按口径分块：
  - **复盘结算**：可用 1/17 天；严格命中 0/1；`changed` 单列不计入。
  - **判断校准**：canonical n=3/30，证据不足；只有 `sufficient=true` 才显示命中率/Wilson/Brier/ECE。
  - **旧口径**：75% (n=4) 标「旧盘前/盘中 eod，仅审计，不计成绩」。
- 不把 0% 或 100% 当作卡片级“可靠度徽章”。

---

## 4. 被动证据的交互规范

### 4.1 触发分层

| 触发 | 结果 | 备注 |
|---|---|---|
| hover（鼠标）≥120ms 在判断行/依据入口 | **摘要卡**（只读 tooltip） | 不抢点击；无按钮；`pointer-events:none`；`role=tooltip` |
| Tab 聚焦到行/入口 | 同一摘要卡 | 用 `:focus-visible`，不要鼠标点也弹；`aria-describedby` 关联 |
| 点击行 / Enter / Space | 打开 **EvidenceDrawer**（全量证据链） | 原行为保留；`aria-haspopup="dialog"` |
| 点击行尾「摘要」按钮 | **固定摘要卡**（可交互） | `aria-expanded` + `aria-controls`；卡内可放 `<button>查看证据链 →</button>`、关闭 |
| 触屏 tap 行 | 开 drawer | 不依赖 long-press；拿不到 hover |
| 触屏 tap「摘要」 | 固定摘要卡 | 首屏也可看到证据摘要 |
| 点击「依据 8 项 ⓘ」「复盘审计 ⓘ」 | 固定 popover | 同一套摘要卡组件 |
| 滚动 / resize（hover 卡） | 关闭或重算位置 | 优先关闭，保留行高亮；**不能漂移** |
| Esc | 先关摘要卡；无卡时关 drawer；回焦触发元素 | 焦点回填时抑制 onFocus，不自动重开 |

### 4.2 摘要卡内容（判断）

1. 状态 · 行动倾向 · 证据分（**标明不是概率**）· 作者/来源
2. 标题（一句结论）
3. **判断原文**（`claim`，保留“可能/更像/待验证”的原语气；这一块就是“疑似/猜测”的原文，不把它混进标题）
4. 为什么（`why.text`）+ 关键指标（`metrics`，最多 4–6 个）
5. 证伪 / 确认（`falsify` 前 2–3 条、`confirm` 前 2 条）
6. 关键证据摘要：字段、值、采集时间、来源、quality（前 3–4 条）+ “共 N 条 · quality ok N/N”
7. 下一验证 + 「点击此行看证据链 →」（固定卡里才是真按钮）

**行内必须常显（不能只藏在 hover 里）**：状态、动作、证据分原值、下一验证、证伪条数。
证据明细可以被动，但“证伪 3 条”的入口必须始终可发现。

### 4.3 依据（slot conclusion）摘要卡

把现在的 8 个 basis 分三组，默认只留一个「依据 8 项 ⓘ」：

- **依据**：结构参考、情绪、量能、宽度（4 项，带 note；结构理由从 `rv-reasons` 合并进来）
- **约束**：门控、仓位、计划（3 项）
- **状态**：防御 · 赚钱效应消失 / 证据分 0.60 / 规则派生说明（1 项 + 脚注）

这样“依据”里的重复项（与顶栏/rv-head 同值）只在 popover 出现，不占正文高度。

### 4.4 几何 / 焦点 / ARIA（必须一起修）

- **定位**：portal 到 `body`；实测卡高，top 用 `clamp(12, anchor.top, innerHeight - cardH - 12)`；如果放不下就 flip 到下方；`max-height: calc(100dvh - 24px); overflow:auto`。不写死 `innerHeight - 400`。
- **宽度**：沿用 420px（`theme-v6.css:798-808`）；1366 下确认右边界不超；`right: calc(var(--w-judge) + 18px)` 只用于定位，不用于“可点击”。
- **滚动**：hover 卡在 scroll(capture)/resize 时关闭；pin 卡随锚点重算或关闭。滚动事件用 rAF。
- **层级**：摘要卡 z 低于 `.drawer`/backdrop，不能盖住 modal；修 `.vl-overlay` 与 drawer 的 z 冲突（drawer 内再开 `看分时` 时只留顶层 dialog）。
- **焦点**：drawer 关闭回焦时 `suppressFocusPopover` 标记；Esc 只关顶层；Tab 在 drawer 内循环（已验证有效，保留）；背景 `inert`。
- **语义**：行本体是 `aria-haspopup="dialog"` 的按钮，不再挂 `aria-expanded`；「摘要」是兄弟按钮，`aria-expanded`/`aria-controls` 只属于它；摘要卡 `role=tooltip`（hover/focus 只读）；pin 卡用 `role=dialog` 或 `region` + 可交互按钮。
- **触屏**：不依赖 hover；点击目标 ≥44px（尤其「摘要」「证据链」）；390×844 下把摘要卡 clamp 在视口内。
- **动效**：120–160ms opacity + 4px；不做高度动画；`prefers-reduced-motion` 下为 0.01ms（已有全局规则，验收确认）。
- **性能**：同一时刻只挂一张卡；hover 仅 `pointerType==='mouse'`；按需挂 capture scroll/resize；行组件 memo 或把 hover 状态隔离，避免整列表重渲染。
- **长度**：摘要卡最多 6–8 段，超长给“查看证据链”；不是把 drawer 整个塞进 tooltip。

### 4.5 现有 bug 优先级

1. 先修“底部裁切 / 18px 够不到 / 回焦重开 / aria-expanded 误用”；否则做“被动证据”只会把现有 bug 放大。
2. 再迁移 EvidenceDrawer 内嵌弹层的 z-index / 顶层 Esc / inert。
3. 最后接 FollowWatch 的双滚动容器（`.fw-body` + 内层 `.fw-tablewrap`），避免新增滚动陷阱。

---

## 5. 逐文件改造清单

> 全部只动前端展示层；不新增接口、不改判定阈值与后端状态机。

| 文件 | 改动 | 优先级 |
|---|---|---|
| `frontend/src/board/judgeWords.ts` | **拆轴**：`actionWord` 不再因 CONFIRMED/FALSIFIED 早退；动作永远由 stance + 证据分阈值决定；新增 `reliabilityLabel(status)`；FALSIFIED 不映射 `down` 绿；`confirmOnly` 单独走行动层 | P0 |
| `frontend/src/board/ReviewReport.tsx` | 头部压缩；`今日复盘结论` 置顶、分组、默认全收起、去 `已采信 已采信`；删除 `rv-tiles`/`rv-insight`/`rv-audit`/`rv-reasons` 平铺；`MinuteReview` 移入折叠区；结算/自评/变化折叠；`PhaseExtras` 只留“下一步” | P0 |
| `frontend/src/board/JudgeRail.tsx` | 改成轻量索引；按状态分组；默认组内证据分排序；去掉 claim；hover 摘要改为只读 tooltip；加“摘要”pin、点击 drawer；修定位/滚动/回焦/ARIA | P0 |
| `frontend/src/board/MinuteReview.tsx` | 受控/默认折叠；未展开不渲染事件；展开后主题/叙事/18 条事件；按钮 `aria-expanded`；状态文案改成“证据过程” | P0 |
| `frontend/src/board/SlotConclusion.tsx` | 依据 8 项折叠为「依据 8 项 ⓘ」popover；分「依据/约束/状态」；压缩 headline/scope/verdict；脚注进审计 | P0 |
| `frontend/src/board/PhaseExtras.tsx` | 盘后删 `WindowChecklist`；`PlansPanel` 与 `pjudge` 合并为唯一“明日观察位”；`VerifyPanel` 与 falsify 合并；`SetupCandidates` 折叠 | P0/P1 |
| `frontend/src/board/PhaseJudgement.tsx` | 去掉重复 constraint；plan 行改用同一紧凑组件；长 note 进摘要；`pjudge` 移到“下一步”位置 | P1 |
| `frontend/src/board/PhaseReport.tsx` | 同构：先结论，再“盯这些标的”，规则底稿/look/focus 候选/指数小图默认折叠；不与 pjudge 双份 | P1 |
| `frontend/src/board/EvidenceDrawer.tsx` | 状态/动作/证据分与主区同语法；tabs 补 `role=tablist/tab/aria-selected`；修 drawer 内再开浮层的 z-index/顶层 Esc；回焦抑制 | P1 |
| `frontend/src/components/AttentionModal.tsx` | `actions` 原始 key 中文化（open_chart→打开 K 线等）；不再自动弹（或降为角标）；判断块用结论卡语法；证据进摘要 | P1 |
| `frontend/src/components/FollowWatchPanel.tsx` | 3 条 takeaway 置顶为唯一结论；三张表 tab；默认 top10 + 展开全部；254 行不一次渲染；ladder/研究结论去重；双滚动容器整改 | P1 |
| `frontend/src/board/WatchPoolRail.tsx` | `stability=null` 不再误标「待确认」；低凝聚/待确认合并；标签改为 hover 说明或一行提示 | P1 |
| `frontend/src/theme-v6.css` / `minute-review.css` | 新分组/折叠/摘要卡/行样式；删除首条展开相关；响应式 ≥1180 / ≤1180；减少同屏 pill 种类 | P0 |
| `frontend/src/components/EvidencePopover.tsx`（新） | 从 `JudgeRail` 抽出单例 portal 摘要卡；支持 hover/focus/pin、flip/clamp、scroll 关闭、focus suppress | P0 |
| `frontend/src/components/Disclosure.tsx`（新，或原生 `<details>` 统一样式） | 证据折叠行：`summary` 摘要（数字/计数/质量）+ `aria-expanded`；避免 5 套手写折叠 | P0 |
| `frontend/src/types.ts` | 补 `evidence_strength` / `evidence_strength_delta` / `confidence_calibration` 类型（若摘要卡要展示）；不改后端 | P1 |
| `frontend/smoke-test.mjs` | 旧断言 `.rv-claim.open` 默认展开、`.rv-tile` 计数会失效；改测新首屏/默认折叠/分组/摘要；补 console error 监听 | P0 |
| `frontend/scripts/ui-review.mjs` 或新 `ui-hierarchy.mjs` | 加：首屏元素清单、`.rvrep` 默认高度、证据折叠态、`已采信 已采信` 次数为 0、hover/focus/geometry/touch 等验收（见 §7） | P0 |
| `DESIGN.md` | 增加「信息层级与可靠度语法」：四层、状态视觉、证据被动展示、不能藏下一验证/证据分原值；更新首屏顺序 | P1 |

**不做**：不改后端 `verify.py` 的 status 阈值；不改 `confidence` 公式/校准门槛；不改 `judgement.falsify` 数据本身。
但 **`VerifyPanel` 与 `falsify` 的阈值冲突是展示/数据一致性问题**，实施前需定一个为准（建议以 `judgement.falsify/confirm` 为准，另一套收进“规则底稿”）。

---

## 6. 分阶段落地

### P0a（约 0.5–1 天）：先让“最上面那条”正确

1. 拆 `judgeWords` 的状态/动作轴；`已采信 已采信` 消失；5 条动作词恢复。
2. 主区 `今日复盘结论` 置顶、按状态分组、默认全收起、去掉重复状态词。
3. 右栏 `JudgeRail` 去掉 claim，改成紧凑索引/摘要；排序按组；pending 不再像确认。
4. 删/折叠 `rv-tiles`、`rv-audit`、`rv-insight`。

> 这一阶段不改后端；已经能让“可靠结论明显强于待验证”，并能看到真实动作（撤退/观望）。

### P0b（约 1–1.5 天）：把证据真正降层

1. `MinuteReview`、历史结算、系统自评、变化移入默认折叠区。
2. `SlotConclusion` 依据折叠成 popover。
3. 合并 `PlansPanel`/`pjudge`→唯一“下一步”；删重复 `WindowChecklist`。
4. 统一 `VerifyPanel` 与 `falsify` 的阈值/入口。
5. 重写 hover/focus 摘要卡（含 viewport 适配、pin、回焦抑制）与确认 EvidenceDrawer 入口。

### P1（约 1–1.5 天）：把同一语法推广到其他证据面

1. `AttentionModal`（动作词中文化、非自动打断、摘要）。
2. `FollowWatchPanel`（结论置顶、三表 tab、top10/懒渲染、去重）。
3. `PhaseReport`、`WatchPoolRail`、`PhaseJudgement` 一致性。
4. 统一审计入口（结算/自评/校准/历史）。

### P2（约 0.5 天）：清理与验收

1. 删除未被引用的旧判断组件（`JudgeStrip`、`JudgeDeckMain`、`BoardPanels` 等确认无引用后清理）。
2. 更新 `DESIGN.md` / `smoke-test.mjs` / 新增 Playwright 层级验收。
3. 记录改前/改后数字（见 §7）与截图。

> 估算为作者估算，不含设计返工；实际按你确认的范围调整。

---

## 7. 验收标准（可量化）

### 7.1 层级 / 去重

- [ ] 1366×768 首屏（不 hover、不滚轮）同时出现：日头、「今日复盘结论」**5 条**、以及「时段结论」标题；**不出现** 分钟事件流/6 指标条/结算表。
- [ ] `.rvrep` 默认高度（全收起）≤ **1600px**（目标约 1000–1200px）；当前 4480px。
- [ ] 首屏可见内容中，结论+条件块面积占比 ≥ **50%**；当前四层粗分中结论+条件只约 34%，证据+审计约 66%。
- [ ] 全文 `已采信 已采信` 连续出现次数 = **0**；每个判断状态只出现一次；`next_check` 的独立展示不超过 2 处（行内 + 顶栏/下一验证入口）。
- [ ] 5 条判断的**动作词全部可见**（当前 1/5）；按修正后的 `actionWord`：
      J-01 随时准备撤退 / J-02 随时准备撤退 / J-03 观望·待确认 / J-04 观望·待确认 / J-05 观望。
- [ ] 当前快照下，`已采信` 组 4 条、`待验证` 组 1 条；J-02 不再排在已采信之前；pending 行无 `--confirmed` 青绿 pill。
- [ ] `rv-tiles`/`WindowChecklist`/`PlansPanel` 在盘后主区不再可见；同一 3 只计划标的不在主区出现 5 次。
- [ ] `MinuteReview`、结算、自评、变化在初始态均为折叠/摘要行；点击可展开且内容完整（255 事件仍可“展开全部”）。
- [ ] 证据分仍显示原值（例如 `证据 0.68`），不截断、不写成 %；下一验证时间在行内可见；证伪入口可见。

### 7.2 被动证据 / 交互 / 可访问性

- [ ] hover 任一判断行 120ms 出现摘要卡；移开消失；Tab 聚焦出现同一卡；点击行/Enter 打开 EvidenceDrawer。
- [ ] 5 条逐步 hover：`left≥0, top≥0, right≤innerWidth, bottom≤innerHeight`（当前第 2/3 条 bottom=821/953/964，会挂）。
- [ ] 鼠标 1px 步进移出/跨行：不会出现“18px 空洞导致卡消失后无法点链接”；hover 卡只读、无 button；不干扰点击。
- [ ] 点「摘要」→ pin；`aria-expanded=true` + `aria-controls` 指向卡；Esc/点外/再点关闭并回焦。
- [ ] focus 行 → PageDown / resize：摘要卡不漂移（关闭或重算），不只留旧 top。
- [ ] 关闭 drawer 后不自动重开摘要卡；Esc 只关顶层；drawer 内再开「看分时」时只有顶层可见。
- [ ] 390×844：tap 行→drawer、关闭后无残留摘要；tap「摘要」→卡在视口内；可点「查看证据链」；按钮命中 ≥44px。
- [ ] `prefers-reduced-motion` 下卡无过渡/高度动画；focus-visible 2px Signal Blue 保留。
- [ ] 1366/1440/1920 无页面级横向溢出；console error / pageerror 0。

### 7.3 其他面（P1）

- [ ] `FollowWatchPanel` 首屏展示 3 条结论 + 单表 top10；`tbody` 初始渲染行数 < 60（当前 325）；可切 tab、可展开全部 254；双滚动容器已整改。
- [ ] `AttentionModal` 不再自动弹；`动作建议` 无 `open_chart/accept/doubt/ignore` 原始 key。
- [ ] 13 条题材线中 `stability=null` 的 12 条不再全部显示「待确认」；低凝聚/待确认合计显示 ≤ 每线 1 个提示。

### 7.4 自动化

- [ ] `npm run typecheck`、`npm run build` 通过。
- [ ] 更新 `frontend/smoke-test.mjs`：主路径（首屏 5 条、分组、hover 摘要、EvidenceDrawer、团队讨论、个股、搜索、告警）全过。
- [ ] 新 Playwright 检查（建议 `frontend/scripts/ui-hierarchy.mjs`）覆盖 §7.1–7.3 的关键断言与截图；保留 `ui-review.mjs` 的 1366/1440/1920 截图。
- [ ] 后端只读回归（现有 pytest 中 judgement/verify/review 相关）保持通过；本轮不改后端。

---

## 8. 需要你拍板的 4 件事

1. **「已采信」要不要改名/加限定？**
   推荐：保留词，但组头必须写「今日验证点全中（非次日已验证）」；若愿意更直白，可改「今日已确认」/「待验证」。
2. **五条判断的单一主位**
   推荐：主区 `今日复盘结论` 做“详细账本”（置顶、分组），右栏 `整体判断` 降为轻量索引（不再重复 claim/动作/已采信）；两者不各放一套完整卡。
   （备选：右栏只留团队讨论，结论完全收进主区——更干净，但改动更大。）
3. **是否同意删掉这些重复块**
   推荐：删 `rv-tiles`、`rv-audit` 平铺、`WindowChecklist`、`PlansPanel`（并入“下一步”）；`VerifyPanel` 合并进 falsify 入口。若你想保留任一项，请指出。
4. **跟风观察的优先级**
   推荐：P0 先改主看板；`FollowWatch` 放 P1。**如果你这次说的“杂乱”主要就是跟风观察面板**，我把它提到 P0 先改（结论置顶、三表 tab、254 行不一次渲染）。

---

## 9. 实施记录（2026-12-23）

**基线存档**：实施前把当时工作区（含未提交改动）提交为 `b8416dd`，并打 tag
`archive/pre-conclusion-first-2026-12-23`。`.censorate/` 与 `data/calibration.pre_round2.json`
是本地工具状态/备份，未进入该存档。

### 9.1 已落地

- **可靠性拆轴**：`judgeWords.ts` 的 `actionWord` 不再被 status 吞掉；新增
  `reliabilityOf(status)` / `groupJudgements()`。状态分组 `已采信 → 待验证 → 已证伪`；
  `证据分` 独立原值展示（非概率）。
- **主区**：`ReviewReport.tsx` 重排为 `日头 → 今日复盘结论（置顶）→ 时段结论 → 下一步 →
  证据与过程（默认折叠）`。`今日复盘结论` 默认全收起；新增 `JudgementLedger.tsx`；
  删除 `rv-tiles`、`rv-insight` 平铺、`rv-audit` 平铺、`WindowChecklist`、`PlansPanel`、
  `VerifyPanel` 在主区的重复。
- **右栏**：`JudgeRail.tsx` 改为轻量索引，去掉 claim/why/metrics 与第二遍「已采信」；
  与主区共享排序，点击开 EvidenceDrawer，hover/focus 开摘要。
- **证据摘要层**：新增 `EvidenceLayer.tsx`（单例 portal、hover/focus、pin、Esc、点外、
  滚动关闭、viewport clamp/flip、回焦抑制）与 `JudgementEvidence.tsx`（判断原文、why、
  metrics、证伪/确认、字段/来源/quality、非概率边界）。`摘要` 按钮是独立可聚焦按钮。
- **时段结论**：`SlotConclusion.tsx` 的 8 项依据收进「依据 8 项 ⓘ」popover（依据 / 约束 / 状态）；
  `研究观察 · 自动分配暂停` 改为中性 reference 样式；不再把规则派生着成 `--confirmed`。
- **盘中时间线**：`MinuteReview.tsx` 默认折叠为一行（分钟/主线/事件/质量提示），展开才渲染；
  18 条/页 + 展开全部 255 条；`SelfImprovementPanel` 嵌入折叠区；历史结算默认 3 条、展开到全部（当前 16 条）。
- **下一步**：新增 `NextSteps.tsx`，合并下一验证 / 验证要点 / 明日观察位 / 持仓处置；
  `PhaseWorkspace` 不再在报告下方重复 `pjudge`；`PhaseReport` 的「现在盯这些标的」上移；
  `EvidenceDrawer` 的验证 TAB 改为以判断卡 `verify_points / falsify / confirm` 为准。
- **跟风观察**：`FollowWatchPanel.tsx` + `follow-watch.css`：3 条 takeaways 置顶；三张表 tab；
  默认 top10；展开才挂全量；单滚动容器；研究基准折叠。初始 tbody **325 → 10**，面板文本
  **26,371 → 2,076** 字。
- **关注弹窗 / 观察池**：`AttentionModal.tsx` 动作 key 中文化（无 `open_chart` 等 raw key）、
  判断块默认折叠 claim、状态/证据分按新语法；`BoardApp` 自动弹窗改为仅 `danger` 级别
  （warn/info 留顶栏角标）；`WatchPoolRail.tsx` 标签 **23 → 11** 枚，`stability=null` 不再误标待确认。
- **样式**：新增 `conclusion-first.css`（在 theme-v6/minute-review 之后加载）；更新 `DESIGN.md`
  的 Information Hierarchy & Reliability Grammar、Report sheet / Claim ledger / Settlement ledger /
  Insight rail 描述；`main.tsx` 引入新样式。

### 9.2 改后实测（2026-12-23 盘后，真实后端）

| 指标 | 改前 | 改后 |
|---|---:|---:|
| 1366×768 `.rvrep` 默认高度 | 4480px | **1422px** |
| 1920×911 `.rvrep` 默认高度 | 3972px | **1354px** |
| 1366 全页可见文本（body innerText） | 8558 字 | **2996 字** |
| `今日复盘结论` 起点（1366，相对 focusbody） | 1803px / 第 3.19 屏 | **71px / 第 1 屏** |
| 右栏可见判断 | 4 条需滚动 | **5 条全显（596/596）** |
| 同屏 `已采信` | 16 次 | **3 次**（主区组头 + 右栏组头 + 页脚说明） |
| `已采信 已采信` 连续重复 | 4 行 | **0** |
| 可见动作词 | 1/5 | **5/5** |
| 默认展开的证据区 | 时间线 1177px + 结算/自评/变化/计划等 | **0 个 fold body** |
| hover 摘要卡 | 第 2/3 条越界 53px、18px 空洞、滚动漂移 | 5 条主区 + 5 条右栏均 `fits`（1366/1440/1920） |
| 跟风观察初始 tbody | 325 行 | **10 行** |
| 跟风观察面板文本 | 26,371 字 | **2,076 字** |
| 观察池待确认标签 | 23 枚 | **11 枚** |

> 1440×900：`.rvrep` 1422px、rail 728/728 全显；390×844：无横向溢出、pin 卡 366×739 在视口内、
tap 行开 drawer。完整断言见 `frontend/scripts/ui-hierarchy.mjs`。

### 9.3 验证

- `npm run typecheck` 通过；`npm test` **32 passed**；`npm run build` 通过
  （CSS 293.16kB / JS 490.11kB）。
- `node frontend/scripts/ui-hierarchy.mjs`（1366 / 1920 / 390，真实 dev server）全部通过；
- 更新后的 `frontend/smoke-test.mjs` 对构建产物 preview（4173）+ 真实后端通过：5 行、分组
  4/1、5 个动作词、hover / pin / Esc / drawer / 折叠 / 搜索 / 告警历史正常、0 错误。
- 跟风观察 50/50 检查通过（`var/ui-review/fw-verify.cjs`）。
- 后端只读相关回归 `tests/test_verify_memory.py tests/test_slot_conclusion.py tests/test_review_digest.py`
  → **104 passed**（本轮未改后端）。
- 独立只读 diff 复审无 P0；已修：审计 popover 不再写死过期样本数；键盘 pin 后 Enter 跳个股会自动关摘要
  （锚点卸载检测）；验证要点计数与内容一致（17/17）；历史结算可展开到全部 16 条；只有 danger 才自动弹、
  warn/info 不消耗自动弹窗机会；验证时间去掉 ISO T。

### 9.4 有意留到后续

- `PhaseReport` 的 look / focus 候选 / 指数小图尚未全部默认折叠（本轮已把「现在盯这些标的」
  提到结论之后，并移除重复 pjudge；复杂回看/竞价面板保持原样，避免回归）。
- 未引用的旧判断组件（`JudgeStrip.tsx`、`JudgeDeckMain.tsx`、`PhaseJudgement.tsx`）留在仓库，
  等下一轮确认无外部引用后再删。
- 下一验证时间仍会在顶栏 / 行内 / 下一步出现（属于条件信息，不是证据；本轮未强行归一）。
- 未改后端状态机、证据分公式、校准阈值与 `falsify` 数据；`VerifyPanel` 旧阈值在回看/收藏入口
  仅作为规则底稿保留，复盘主区不再展示。

---

## 附：本次审查的证据位置

- 截图/量化原始数据：`var/ui-review/audit-1366-top.png`、`audit-1366-claims.png`、`audit-1440-*`、`audit-1920-*`、`audit-detail-1366.json`、`audit-follow-1366.json`
- 本次补充截图：`var/ui-review/hierarchy-1366-clean.png`（首屏）、`hierarchy-1366-mnr.png`（盘中时间线）、`hierarchy-1366-claims.png`、`hierarchy-1366-xrow.png`、`hierarchy-1366-pjudge.png`、`follow-watch-1366-top.png`
- 关键源码行：
  - `frontend/src/board/ReviewReport.tsx:90-258`
  - `frontend/src/board/JudgeRail.tsx:39-157`
  - `frontend/src/board/judgeWords.ts:24-35`
  - `frontend/src/board/MinuteReview.tsx:88-202`
  - `frontend/src/board/SlotConclusion.tsx:59-104`
  - `frontend/src/board/PhaseExtras.tsx:147-255`
  - `frontend/src/board/PhaseJudgement.tsx:96-160`
  - `frontend/src/components/FollowWatchPanel.tsx:240-390`
  - `frontend/src/components/AttentionModal.tsx:56,83-134`
  - `kagent/live/verify.py:282-300`
  - `frontend/src/theme-v6.css:448-659,763-814`
