# 强弱 v2 · W3 验收记录（强势角色定义 v1）

日期：2026-12-17 · 范围：W3（统一龙头、题材线、focus）；**未做 W4+，未打开分配闸门/阈值未调**。

> 后续修订：D15-45/46 把龙头资格收紧为**实际连板 ≥2 板**；题材线内只留**一只**龙头
> （最高板中首封最早），并要求线内涨停 ≥3 才算有带动；首板/涨停不足3只的线不设龙头。
> 定义以 `STRENGTH_ROLE_ONTOLOGY.md` v1.2 为准。

## 1. 先定本体

`docs/STRENGTH_ROLE_ONTOLOGY.md` 是 v1 合同（`role_definition_version="strength-roles-v1"`）：

- **市场情绪龙头** `market_emotion_leaders`：**全市场涨停池**（去 ST/*ST、北交、无有效行情；封死涨停不排除），
  实际连板最高；最高板全部并列，同板按首封时间→成交额→code 只是展示顺序。
  无涨停/无连板事实 = `[]`，禁止用涨幅最高或成交额最大者冒充。
- **线内龙头**：同一条线内部同一规则；`line.leaders` 可为多条并列（`leader` 是兼容第一条），
  每条 role 带 `line_id`、`role_scope="line"`、`role_label="线内龙头"` 和 `reason`。
- **线内中军**：线内**未涨停**、`amount_yi ≥ MAIN_MIN_AMOUNT_YI=2.0` 的成交额最大者；
  不再用市值、不再被 `roles[:2]` 截掉。同一条线一个中军，永不与龙头同 code。
- **成交额活跃股** `active_amount_leaders`：原 `snap.leaders` 的内容（不是龙头）。
  `leaders` 仅留 deprecated 别名。

## 2. 接线

- `snap` 追加 `active_amount_leaders`、`market_emotion_leaders`、`market_emotion_leader`（单值兼容）、
  `market_emotion_leaders_meta`、`role_definition_version`。两处 bootstrap 的 `market` 同步。
- 计算从 `_rows` 全量涨停池取：`_boards_for_limit_ups` 的日K取数由 15 根改 60 根；
  市场情绪龙头与题材线共用同一 `boards_by_code`；首封时间按需补齐。
- 判断卡：`market_emotion_leaders[0]`（证据 field 改为 `market_emotion_leaders[0]`），
  `codes` 仍来自 active 榜但只是活跃股，文案不再叫龙头。
- action：`build_windows` 用市场情绪龙头；旧 `build_action` 计划来源明确写
  `plan_source="active_amount_leaders"` / `成交额活跃股计划（非龙头）`（不假装按角色选）。
- 竞价面板：`market_emotion_leaders` 与 `active_amount_leaders` 分开列出（每项有 `role_scope`/`role_label`）；
  竞价 verdict 的“龙头高开”读市场情绪龙头，不读旧 `leaders[0]`；前端 `ActionDesk` 同步。
- discussion / analyst 模板 / narrator 事实表 / archive 全部改用有 scope 的市场情绪龙头，
  活跃股事实单独标明「成交额活跃股」；archive 另存 `market_emotion_leaders`。
- L2 只认市场情绪龙头或**题材线**自己的角色：`role_scope=market_emotion|line|active_amount`，
  不再拿观察池 6 只另算一套局部先锋/中军。`LEADER_SEALED` 告警只跟 `role_scope=market_emotion`。
- 概念线：涨停身份用 `buy_price_limit`/`data.limit_rules.is_limit_up`，删 `close/high*.999`；
  给概念线补连板（复用快照 boards，cache 登记）和首封；删 `roles[:2]`。
- 稳定性：`compute_stability([])` → `(None, "历史不足，稳定性待确认")`；概念线用前 5 个已落盘日的历史同簇；
  低 cohesion（< `MIN_COHESION=.45`）标 `low_confidence=True`、`stability=None`，不进入风格切换硬信号。
- focus：缺 `chg_5d` → `None` 且不判 accel（不按 0）；accel 还要求
  `chg - 全A中位 ≥1.5pct` 且（有所属线时）`chg - 最强相关线涨幅 ≥1.5pct`。仍只排序，不进 allocations。

## 3. 2026-12-17 快照实测（强制重建后）

- `market_emotion_leaders`：**600376 首开股份，4 连板，09:30**（`status=ok, leaders_n=1`）。
  `market_emotion_leader` 同名。旧 `leaders[0]` 光库科技仍为 0 连板——它现在是成交额活跃股，
  不再是任何地方的龙头；`leaders` 前 3 active 仍按成交额（光库科技/电科网安/广和通）。
- 判断卡证据 field=`market_emotion_leaders[0]`，value=`首开股份 +10.09% / 主力 +0.31 亿`，
  `why` 文本「情绪龙头 首开股份」；`_leader_of(snap) == 首开股份`；LEADER_SEALED 告警 code=600376。
- 观察池 L2：首开股份（`role=龙头`, `role_scope=market_emotion`, label=市场情绪龙头, alert=true）；
  电科网安/广和通/鸣志电器为 `role_scope=line`（分别 TL-01/CV-04/CV-07，label=线内龙头）；
  光库科技不再是龙头（`role=观察`, `role_scope=active_amount`, label=成交额活跃股）。
  即旧快照「鸣志电器=龙头」与新卡片的区别现在由 scope 明示：鸣志是线内龙头，不再冒称全市场情绪龙头；
  全市场龙头为同板最高的首开股份。L2 每项 `role_reason` 非空，只有 1 个市场情绪龙头 alert。
- 题材线：15 条概念线中 14 条有中军；唯一无中军 CV-03 的 3 只成员全涨停（定义上没有未涨停中军可设）。
  15 条概念线 cohesion 均 < .45 → 全部 `low_confidence=True`（仍可低置信观察、不叫主线）。
  `roles` 不再截断（最大 13 条 role/线，5 条线有 2+ 龙头）；同线同 code `龙头` 与 `中军` 冲突 **0**；
  所有 role 的 `reason` 非空。市场线 3 条均有中军；历史内存重启动后稳定性= None（不伪造）。
- focus：`n=4, n_accel=3, n_lead=1, n_scanned=43, n_sealed_excluded=28,
  n_accel_missing_chg5=0, market_median=0.0`；加速项都带「超额 市场/线」数字。
- 自动分配开关保持 W1 默认：`ALLOC_AUTOMATION=0`、`REGIME_TRUSTED=0`、`SETUP_ALLOC_ENABLED=0`、
  `IV_SCORE_ENABLED=0`；`attach_strategy` 后总闸仍是 `NO_TRADE / max_total=0 / allocations=[]`。

## 4. 测试

- 新增 `tests/test_strength_roles_v1.py`：全量涨停池（非金额榜）、并列、ST/北交/无行情排除、
  无连板不造龙头、L2 scope、线内中军按成交额、概念线真实涨停/不截断/稳定性 None/line_id、focus 缺失 chg_5d 与相对超额。
- 更新旧断言：同板并列、缺连板不造龙头、无涨停不造龙头、`compute_stability([]) is None`、focus 夹具补 median。
- 定向：`test_strength_roles_v1.py` 全过；API/bootstrap/action/竞价/主题线/focus 等受影响模块均过。
- 全量（最新工作树，5 个全新进程）：`216 + 380 + 596 + 596 + 593 = 2381 passed, 2 deselected`。
  （0 failed；Windows 已知单进程 access violation，分块运行。）
- 前端：`npm run typecheck`、`npm test`（27 passed）、`npm run build` 通过。

## 5. 未做 / 保留

- W4+（market_read、legacy structure 降级、分配链等）未动。
- 未调阈值；只新增 `MAIN_MIN_AMOUNT_YI=2.0`（中军门槛）和 focus 相对超额常量 1.5pct（透明可复核）。
- 旧决策档案不改写；`leaders` 兼容字段保留但只作为 deprecated alias。旧快照仍可读。
