"""单票分析器（P_STOCK_01 的执行层）。

## 一次分析 = 五步

```
① 取数       service.stock(code) + market_snapshot()      ← 失败也不抛，走规则兜底
② 事实表     stock_facts.build_stock_facts(...)            ← 同时产出数字白名单
③ 预算闸门   Budget.can_call(code, priority)                ← 手动/自动两套闸门
④ LLM         providers.build_provider().complete()         ← 失败走规则兜底
⑤ 校验链     JSON → 字段 → 数字白名单 → 禁止词 → falsify     ← 任一失败降级
```

## 三条设计取舍（都踩过坑）

**① 手动触发不受 `min_interval_s` 限制，但仍受每小时/每日上限约束。**
用户点「一键分析」就该立刻有结果，不能被 60 秒间隔挡住；但连点十次也不该打爆预算——
所以只放松「同一标的间隔」，不放松「全局频次」。

**② 结构类型/情绪阶段不给 LLM 判定权。**
事实表里给定，prompt 明令只能转述（见 ``prompts/stock_analysis.py``）。
这是 plan §0 硬边界，和判断卡同一口径。

**③ 降级必须可观测。**
``source="rules"`` + ``fallback_used=True`` + ``failed_checks`` 写明每一步失败原因，
UI 据此显示「这是规则版不是 LLM 结论」。静默降级是本项目反复出现过的问题，不能再犯。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import Any

from kagent.contracts.stock_analysis import StockAnalysis
from kagent.llm.providers import ProviderError, build_provider
from kagent.live.narrator import check_numbers, looks_truncated, _salvage_json
from kagent.live.stock_facts import FactSheet, build_stock_facts
from kagent.prompts.stock_analysis import (
    FIELD_LIMITS,
    MAX_DONT_DO,
    MAX_FACTORS,
    MAX_FALSIFY,
    PROMPT_ID,
    PROMPT_VERSION,
    STOCK_FORBIDDEN,
    SYSTEM_PROMPT,
    VALID_ACTIONS,
    build_user_prompt,
    hint_for,
)
from kagent.rules.thresholds import threshold_config


# ---------------------------------------------------------------- 预算


class AnalysisBudget:
    """单票分析的三重闸门（与阶段分析的日预算分开计）。

    - 全局每小时上限（``hourly_budget``）
    - 全局每日上限（``daily_budget``）
    - 同一标的的最小间隔（``manual`` 触发可跳过）
    """

    HOUR = 3600.0

    def __init__(self) -> None:
        self._calls: list[float] = []
        self._last_by_code: dict[str, float] = {}
        self._day = datetime.now().strftime("%Y-%m-%d")
        self._day_calls = 0
        self._lock = threading.RLock()
        self.denied = 0

    def _prune(self, now: float) -> None:
        cutoff = now - self.HOUR
        self._calls = [t for t in self._calls if t > cutoff]

    def _roll_day(self) -> None:
        today = datetime.now().strftime("%Y-%m-%d")
        if today != self._day:
            self._day, self._day_calls = today, 0

    def can_call(self, code: str, priority: str = "watch") -> tuple[bool, str]:
        """:param priority: ``manual`` = 用户主动触发，跳过同标的间隔限制。"""
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._roll_day()

            daily = int(threshold_config("stock_analysis.daily_budget", 120) or 120)
            if self._day_calls >= daily:
                self.denied += 1
                return False, f"单票分析已达每日上限（{self._day_calls}/{daily}）"

            hourly = int(threshold_config("stock_analysis.hourly_budget", 40) or 40)
            if len(self._calls) >= hourly:
                self.denied += 1
                return False, f"单票分析已达每小时上限（{len(self._calls)}/{hourly}）"

            if priority != "manual":
                gap = float(threshold_config("stock_analysis.watch_min_interval_s", 300) or 300)
                last = self._last_by_code.get(code)
                if last is not None and (now - last) < gap:
                    self.denied += 1
                    wait = int(gap - (now - last))
                    return False, f"{code} 距上次自动分析不足 {int(gap)}s（还需 {wait}s）"
            return True, ""

    def record(self, code: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._roll_day()
            self._calls.append(now)
            self._last_by_code[code] = now
            self._day_calls += 1

    def stats(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._roll_day()
            return {
                "hour_calls": len(self._calls),
                "hour_limit": int(threshold_config("stock_analysis.hourly_budget", 40) or 40),
                "day_calls": self._day_calls,
                "day_limit": int(threshold_config("stock_analysis.daily_budget", 120) or 120),
                "denied": self.denied,
                "tracked_codes": len(self._last_by_code),
            }

    def reset(self) -> None:
        with self._lock:
            self._calls.clear()
            self._last_by_code.clear()
            self._day_calls = 0
            self.denied = 0


# ---------------------------------------------------------------- 校验


def _extract_json(text: str) -> dict[str, Any] | None:
    """从模型输出里抽取 JSON（容忍 ```json 围栏 / 前后废话）。"""
    if not text:
        return None
    salvaged = _salvage_json(text)
    if salvaged is None:
        return None
    try:
        data = json.loads(salvaged)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _tools_enabled() -> bool:
    """是否允许模型在分析过程中调用工具。

    v1 时期禁用（本地 3B 模型会陷入工具循环），实测确认当前 deepseek-flash
    完整支持 tool calling 后改为默认开启。可用阈值键
    ``stock_analysis.enable_tools`` 关闭（离线/小模型场景）。
    """
    try:
        return bool(int(threshold_config("stock_analysis.enable_tools", 1) or 0))
    except (TypeError, ValueError):
        return True


def _classify_failure(errs: list[str]) -> str:
    """把校验失败归类，供 UI 用不同颜色/文案提示。

    之前所有失败都只显示一句"数字不在事实表内"，用户无法区分
    「是模型胡编」还是「我们的白名单太严」——这两者的处置完全不同。
    """
    joined = " ".join(errs or [])
    if "编造" in joined or "数字不在事实表" in joined:
        return "numeric"
    if "禁止词" in joined:
        return "forbidden"
    if "不是 JSON" in joined or "JSON" in joined:
        return "json"
    if "截断" in joined:
        return "truncated"
    if "空内容" in joined:
        return "empty"
    if "超时" in joined or "调用失败" in joined or "网络" in joined:
        return "provider"
    if "不在事实表" in joined:
        return "numeric"
    for key, kind in (("action", "action"), ("falsify", "falsify"),
                      ("confidence", "confidence"), ("p_bull", "consistency"),
                      ("目标位", "consistency"), ("止损位", "consistency"),
                      ("盈亏比", "consistency"), ("judgement", "schema"),
                      ("verdict", "schema")):
        if key in joined:
            return kind
    return "other"


def _f_close(stock: dict[str, Any] | None) -> float:
    """现价（用于交易计划的一致性校验）。"""
    try:
        return float(((stock or {}).get("quote") or {}).get("close") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _split_by_unit(text: str) -> list[tuple[bool, str]]:
    """按句拆分并按「是否百分比/倍数语境」分类。返回 [(is_percent, 句子)]。

    v2 的核心取舍：**同一个数字在不同语境下真伪判断完全不同**。
    「涨了 88.88%」可能是从事实表两个价算出来的（合法推论）；
    「主力流入 88.88 亿」几乎不可能恰好凑出来（编造）。
    所以校验必须看单位，而不是把整段文本丢进同一个宽松/严格的检查里。

    判定为"百分比语境"的关键词：%、倍、分位、偏离、占比、涨跌幅、pct。
    """
    import re

    pct_marks = ("%", "％", "倍", "分位", "偏离", "占比", "涨幅", "跌幅", "pct")
    out: list[tuple[bool, str]] = []
    for seg in re.split(r"[。；;\n]", text):
        seg = seg.strip()
        if not seg:
            continue
        out.append((any(m in seg for m in pct_marks), seg))
    # 没有任何单位语境的碎片也按"金额口径"处理（严格）
    return out or [(False, text)]


def validate_payload(payload: dict[str, Any], allowed: set[str],
                     close: float = 0.0,
                     facts_lines: list[str] | None = None) -> tuple[dict[str, Any], list[str]]:
    """字段校验 + 数字三色治理 + 禁止词 + 一致性。返回 (清洗后的字段, 错误列表)。

    ## 数字三色

    v1 用一把白名单校验**所有**数字，把"目标位 / 止损 / 盈亏比"这类
    **判断**也当成"编造数据"拦截了——模型根本没机会说"我觉得能到 1650"。
    v2 拆开：

    - **引用/推算**（structure/money/judgement 等正文）→ 严格走白名单；
    - **预期**（plan.target_price / stop_loss / rrr / kelly_pct）→ 跳过白名单，
      只做**内部一致性**检查（止损该在现价下方、目标该在上方、盈亏比为正）。
    """
    errs: list[str] = []

    action = str(payload.get("action") or "").strip().lower()
    if action not in VALID_ACTIONS:
        errs.append(f"action 非法：{action!r}（允许 {'/'.join(VALID_ACTIONS)}）")
        # 必须归一化：否则 error 报了、clean 里仍是非法值，下游 pydantic 会抛
        action = "watch"

    try:
        conf = float(payload.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
        errs.append("confidence 非数值")
    if not 0.0 <= conf <= 1.0:
        errs.append(f"confidence 越界：{conf}")
        conf = max(0.0, min(1.0, conf))

    # p_bull 是可选的；缺省时用 confidence 兜底，避免 v1 输出被判不合规
    try:
        p_bull = float(payload.get("p_bull", conf))
    except (TypeError, ValueError):
        p_bull = conf
    p_bull = max(0.0, min(1.0, p_bull))

    clean: dict[str, Any] = {"action": action, "confidence": round(conf, 3),
                             "p_bull": round(p_bull, 3)}
    for key, limit in FIELD_LIMITS.items():
        val = str(payload.get(key) or "").strip()
        if not val and key in ("structure", "money", "judgement", "verdict"):
            errs.append(f"{key} 为空")
        clean[key] = val[:limit]

    # 多空因素（可选，但给了就清洗）
    for key in ("bull_factors", "bear_factors", "dont_do"):
        raw = payload.get(key)
        if isinstance(raw, str):
            raw = [raw]
        cap = MAX_DONT_DO if key == "dont_do" else MAX_FACTORS
        clean[key] = [str(x).strip()[:160] for x in (raw or []) if str(x).strip()][:cap]

    # ---- 交易计划（预期，不受白名单约束）----
    plan_notes: list[str] = []
    plan_raw = payload.get("plan") or {}
    if not isinstance(plan_raw, dict):
        plan_raw = {}
    try:
        target = float(plan_raw.get("target_price") or 0)
    except (TypeError, ValueError):
        target = 0.0
    try:
        stop = float(plan_raw.get("stop_loss") or 0)
    except (TypeError, ValueError):
        stop = 0.0
    try:
        rrr = float(plan_raw.get("rrr") or 0)
    except (TypeError, ValueError):
        rrr = 0.0
    try:
        kelly = float(plan_raw.get("kelly_pct") or 0)
    except (TypeError, ValueError):
        kelly = 0.0
    # 仓位可以是 0~1 的小数或 0~100 的百分数，统一成百分数再裁到 0~100
    if 0 < kelly <= 1:
        kelly *= 100
    kelly = max(0.0, min(100.0, kelly))


    # 一致性（比白名单更有价值：它检查的是**判断内部是否自洽**）
    if close > 0 and action in ("buy", "watch"):
        if target > 0 and target <= close:
            errs.append(f"目标位 {target:.2f} 不高于现价 {close:.2f}（做多计划应向上）")
        if stop > 0 and stop >= close:
            errs.append(f"止损位 {stop:.2f} 不低于现价 {close:.2f}（做多止损应向下）")
        # 盈亏比：**由价位反算并覆盖**，而不是把整条分析作废。
        # 模型自己算错 RRR 很常见（实测宁德时代报 1.46，按价位算是 3.34）。
        # 这个数纯粹是 (target-close)/(close-stop) 的算术结果，没有主观空间——
        # 纠正它不会损失模型的判断，反而让"凯利仓位"用上正确的分母。
        if target > 0 and stop > 0 and target > stop and close > stop:
            implied = (target - close) / (close - stop)
            # 容差收紧到 15%：盈亏比是纯算术，差 15% 以上就说明模型算错了。
            # （原来用 0.6，实测 1.46 vs 0.95 差 54% 都没触发校正——阈值形同虚设。）
            if rrr <= 0 or abs(rrr - implied) / max(implied, 1e-9) > 0.15:
                plan_notes.append(
                    f"盈亏比已按价位校正：模型给 {rrr:.2f}，按目标/止损反算为 {implied:.2f}")
                rrr = implied

    clean["plan"] = {
        "entry": str(plan_raw.get("entry") or "")[:200],
        "target_price": round(target, 2),
        "stop_loss": round(stop, 2),
        "rrr": round(abs(rrr), 2),
        "kelly_pct": round(kelly, 1),
        "size_reason": str(plan_raw.get("size_reason") or "")[:200],
    }
    # 校正说明单独放，**不放进 failed_checks**——那会让 UI 误以为分析失败降级。
    # 也不放进 plan（AnalysisPlan 是固定字段的契约，多一个键会构造失败）。
    if plan_notes:
        clean["plan_notes"] = plan_notes
    if action == "buy" and p_bull < 0.4:
        errs.append(f"action=buy 但 p_bull={p_bull:.2f}（多头概率过低，结论不自洽）")

    falsify_raw = payload.get("falsify")
    if isinstance(falsify_raw, str):
        falsify_raw = [falsify_raw]
    falsify = [str(x).strip() for x in (falsify_raw or []) if str(x).strip()][:MAX_FALSIFY]
    if not falsify:
        errs.append("falsify 为空（证伪条件必填）")
    clean["falsify"] = falsify

    # 禁止词：单票分析用的是"不可证伪表述"这一套，不是叙述层的买入/卖出
    joined = " ".join([clean.get(k, "") for k in FIELD_LIMITS]
                      + clean["bull_factors"] + clean["bear_factors"]
                      + clean.get("dont_do", []) + falsify)
    for word in STOCK_FORBIDDEN:
        if word in joined:
            errs.append(f"含禁止词：{word}")
            break

    # 数字白名单：只校验正文（引用 + 推算），**不校验 plan 里的预期**
    #
    # **按单位分流**（v2 关键设计）：
    # 同一个数字既可能是合法推论，也可能是编造——
    #   88.88% 可以是「(440-233)/233*100 的距离百分比」（合法推论），
    #   88.88 亿 则是凭空捏造的金额（必须拦）。
    # 判别依据是**上下文单位**，所以把每个字段/因素**各自**送去做分流校验。
    # ⚠️ 不能先把所有字段拼成一个长字符串再分流：只要其中有一处 "100%"，整段都会被
    #    判成百分比语境，金额类的编造就漏网了（踩过）。
    bad_all: list[str] = []
    bad_where: list[str] = []
    _sources = ([(k, clean.get(k, "")) for k in FIELD_LIMITS]
                + [(k, " ".join(clean.get(k) or [])) for k in ("bull_factors", "bear_factors")]
                + [("falsify", " ".join(falsify))])
    for field_name, source_text in _sources:
        for is_pct, seg in _split_by_unit(str(source_text)):
            # 百分数/倍数语境：允许基于事实的推算；其余口径：只认事实表原值
            ok, bad = check_numbers([seg], allowed,
                                    facts=facts_lines if is_pct else None)
            if not ok:
                bad_all.extend(bad)
                # 带上**字段名 + 原文片段**：只说"6000 不在事实表"用户没法自查；
                # 说清"在 verdict 里写了『主力托单 6000 手』"才能一眼看出问题。
                bad_where.append(f"{field_name}「{seg[:40]}」")
    if bad_all:
        detail = "；".join(bad_where[:3])
        errs.append(
            f"数字不在事实表内（疑似编造）：{', '.join(sorted(set(bad_all)))}"
            + (f" —— 出现在 {detail}" if detail else "")
        )

    return clean, errs


# ---------------------------------------------------------------- 分析器


class StockAnalyst:
    """单票分析器。线程安全（结果由调用方决定是否落盘）。"""

    def __init__(self, service=None, provider=None, budget: AnalysisBudget | None = None) -> None:
        self._service = service
        self._provider = provider
        self.budget = budget or AnalysisBudget()
        self._lock = threading.RLock()
        self._seq = 0
        self.total_ok = 0
        self.total_fallback = 0
        self.last_error = ""

    # ---- 依赖懒加载（便于测试注入 / LLM 配置热切换后重建）----
    def service(self):
        if self._service is None:
            from kagent.live.api import get_service

            self._service = get_service()
        return self._service

    def provider(self):
        if self._provider is None:
            self._provider = self._build_provider()
        return self._provider

    def _build_provider(self):
        """按当前配置构建 provider，并允许单票分析单独覆盖超时。

        ``stock_analysis.timeout_s`` 为 None 时完全跟随全局 ``llm_request_timeout_s``；
        设了值就为单票分析单独放宽/收紧——单票分析比判断卡叙述短，
        通常不需要叙述那么长的等待，但也可能因为长上下文而更久。
        """
        from copy import copy

        from kagent.llm import settings_store
        from kagent.llm.providers import build_provider

        # settings_store.effective() 返回 SimpleNamespace（**不是** dataclass），
        # 所以不能用 dataclasses.replace —— 用 copy + setattr 通用地覆盖单个字段。
        cfg = copy(settings_store.effective())
        # 与 _effective_timeout() 共用同一口径，避免"构建时用 A、报错时说 B"
        cfg.llm_request_timeout_s = self._effective_timeout()
        return build_provider(cfg)

    def reload_provider(self) -> None:
        """UI 里换了模型以后调用（与 PhaseAnalyst.reload_provider 语义一致）。"""
        with self._lock:
            self._provider = None

    # ---- 主入口 ----
    def analyze(self, code: str, *, trigger: str = "manual", force: bool = False,
                holding: dict | None = None) -> StockAnalysis:
        """分析一只票。**永不抛异常**——失败一律返回 ``source="rules"`` 的记录。"""
        code = str(code or "").strip()
        if not code:
            return self._fallback(code, "", "代码为空", trigger=trigger)

        stock, snap, fetch_err = self._fetch(code)
        if stock is None:
            return self._fallback(code, "", fetch_err or "取数失败", trigger=trigger)

        name = str(stock.get("name") or "")
        as_of = str(snap.get("as_of") or stock.get("as_of") or "")
        # 历史判定（来自 .hermes 会话存档）：给模型"上次怎么说、后来怎样"的对照素材。
        # 失败静默——历史不可用绝不应影响当前分析。
        # 注意：hermes_rows 在降级路径里也会被引用（写进 history_used），
        # 所以必须在 try 之前就绑定默认值，否则降级分支会 UnboundLocalError。
        hermes_rows: list[dict] = []
        try:
            from kagent.live import session_archive

            hermes_rows = session_archive.history_for(code, limit=4)
        except Exception:  # noqa: BLE001
            hermes_rows = []
        hermes_lines = [f"{r['date']}：{r['text']}" for r in hermes_rows]

        facts = self._build_facts(stock, snap, holding, hermes_history=hermes_lines)

        # ---- 闸门 ----
        allowed, why = self.budget.can_call(code, priority=trigger)
        if not allowed and not force:
            self.total_fallback += 1
            return self._fallback(code, name, why, trigger=trigger,
                                  stock=stock, facts=facts)

        # ---- LLM ----
        provider = self.provider()
        if getattr(provider, "name", "") == "offline":
            self.total_fallback += 1
            return self._fallback(code, name, "LLM 未配置（provider=offline）",
                                  trigger=trigger, stock=stock, facts=facts)

        last_errs: list[str] = []
        latency = 0
        model = ""
        # ---- 轨迹采集（用户要求"看到发送的提示词、调用了什么"）----
        # 关键：**失败时也要保留原始输出**。之前校验失败只留一句 failed_checks，
        # 排查"为什么被判编造"时根本看不到模型到底写了什么——这正是
        # 「点了一键分析没看到分析文本」的根因之一。
        user_prompt = self._user_prompt(facts, trigger)
        trace_attempts: list[dict[str, Any]] = []
        last_text = ""
        last_finish = ""
        last_prompt_tokens = 0
        last_completion_tokens = 0
        last_reasoning_chars = 0
        # 校验失败重试一次（与 LLMClient 同口径）。
        # **注意**：循环内只做 break/continue，绝不能在循环里 return ——
        # 曾经写成"校验失败 continue、循环结束后顺序执行到成功分支的返回"，
        # 于是坏输出被当成合法结论返回（非法 action 一路传到 pydantic 才炸）。
        # 工具集：让模型在分析过程中按需补充数据（v3.1 放开）。
        # 只有当 provider 真的支持 tools 时才传——离线/网关 provider 会忽略。
        tool_reg = None
        if _tools_enabled():
            try:
                from kagent.live.analysis_tools import build_registry

                tool_reg = build_registry(self.service(), code)
            except Exception:  # noqa: BLE001 - 工具不可用不影响主流程
                tool_reg = None
        tool_schemas = tool_reg.schemas() if tool_reg is not None else None

        for attempt in range(2):          # noqa: B007 - attempt 仅用于日志语义
            # ---- 带工具的多轮对话 ----
            # 模型可能先要求查数据，拿到结果后再要一次，直到给出结论。
            # 有界：工具次数由 ToolRegistry 限死（默认 6 次），轮次上限 4 轮，
            # 防止 v1 时期的"工具循环出不来结论"重演。
            msgs: list[dict[str, Any]] = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ]
            res: Any = None
            call_error = ""
            # 预算分配（踩过的坑）：如果每轮都给满 16000，工具轮次的推理模型
            # 会把预算全花在思考上，等真正要出 JSON 时已经没有余量 → 空返回。
            # 所以：**中间的工具轮次给较小预算**（够决定调什么工具即可），
            # 最后一轮（不再给 tools）给满预算用于产出完整 JSON。
            for _round in range(4):
                is_final_round = _round >= 3
                # **每一轮都给满预算**。教训：
                # 曾假设"给了 tools 的轮次只会返回短小的调用指令，用小预算即可"，
                # 实测 completion_tokens 直接吃到 3000 上限、思考 7096 字符——
                # 推理模型在任何一轮都可能先做长推理，小预算必然截断。
                # 预算的意义是"防失控"，不是"省钱"；这里一律给满。
                budget = self._output_budget()
                try:
                    res = provider.complete(
                        msgs,
                        temperature=float(threshold_config("stock_analysis.temperature", 0.6) or 0.6),
                        max_tokens=budget,
                        json_mode=True,
                        tools=tool_schemas if (tool_schemas and not is_final_round) else None,
                    )
                except TypeError:
                    # 老 provider 不支持 tools 参数 → 退回无工具调用
                    try:
                        res = provider.complete(
                            msgs,
                            temperature=float(threshold_config("stock_analysis.temperature", 0.6) or 0.6),
                            max_tokens=self._output_budget(),
                            json_mode=True,
                        )
                    except ProviderError as exc:
                        call_error = f"LLM 调用失败：{exc}"
                        break
                    except Exception as exc:  # noqa: BLE001
                        call_error = f"LLM 异常：{type(exc).__name__}: {exc}"
                        break
                except ProviderError as exc:
                    # 超时/网络/鉴权**重试无意义**——重试只会让用户再等一个完整超时周期。
                    call_error = f"LLM 调用失败：{exc}"
                    break
                except Exception as exc:  # noqa: BLE001 - 第三方实现可能抛任何异常
                    call_error = f"LLM 异常：{type(exc).__name__}: {exc}"
                    break

                if not getattr(res, "tool_calls", None):
                    break
                # 模型要求调工具：执行 → 以 role=tool 回灌 → 再问一次
                msgs.append({
                    "role": "assistant",
                    "content": res.text or "",
                    "tool_calls": [{"id": tc.get("id") or f"call_{i}",
                                    "type": "function",
                                    "function": {"name": tc.get("name", ""),
                                                 "arguments": json.dumps(
                                                     tc.get("arguments", {}), ensure_ascii=False)}}
                                   for i, tc in enumerate(res.tool_calls)],
                })
                for i, tc in enumerate(res.tool_calls):
                    result_text = (
                        tool_reg.execute(tc.get("name", ""), tc.get("arguments", {}))
                        if tool_reg is not None
                        else json.dumps({"error": "NO_TOOLS"}, ensure_ascii=False)
                    )
                    msgs.append({"role": "tool",
                                 "tool_call_id": tc.get("id") or f"call_{i}",
                                 "content": result_text})
                if tool_reg is not None and tool_reg.exhausted:
                    # 工具次数用尽：要求模型就地收口，不再继续查
                    msgs.append({"role": "user",
                                 "content": "工具调用次数已达上限，请基于现有信息立即给出最终 JSON 结论。"})
                    break
                if _round >= 2:
                    # 已用掉 3 轮查数据：也必须收口了，否则预算与时间都不够
                    msgs.append({"role": "user",
                                 "content": "请立即基于以上全部信息给出最终 JSON 结论，不要再调用工具。"})
                    break

            if call_error or res is None:
                last_errs = [call_error or "LLM 未返回响应"]
                trace_attempts.append({"attempt": attempt + 1, "stage": "call",
                                       "ok": False, "detail": last_errs[0][:300]})
                break

            latency = int(getattr(res, "latency_ms", 0) or 0)
            model = str(getattr(res, "model", "") or "")
            text = str(getattr(res, "text", "") or "")
            last_text = text
            last_finish = str(getattr(res, "finish_reason", "") or "")
            last_prompt_tokens = int(getattr(res, "prompt_tokens", 0) or 0)
            last_completion_tokens = int(getattr(res, "completion_tokens", 0) or 0)
            last_reasoning_chars = len(str(getattr(res, "reasoning_text", "") or ""))

            # 推理模型把预算花在思考上 → content 为空；截断 → JSON 不完整。
            # 这两种都不是"模型给了个坏 JSON"，要明确区分，否则用户换模型的动机都看不清。
            if getattr(res, "empty_content", False):
                last_errs = ["模型返回空内容（推理模型可能把预算花在思考上）："
                             "检查 llm_max_output_tokens 或换更强的模型"]
                trace_attempts.append({"attempt": attempt + 1, "stage": "content",
                                       "ok": False, "detail": last_errs[0]})
                break
            if getattr(res, "truncated", False) or looks_truncated(text):
                last_errs = ["输出被 max_tokens 截断：调大 llm_max_output_tokens"]
                trace_attempts.append({"attempt": attempt + 1, "stage": "content",
                                       "ok": False, "detail": last_errs[0],
                                       "chars": len(text)})
                continue

            payload = _extract_json(text)
            if payload is None:
                last_errs = [f"输出不是 JSON：{text[:80]}"]
                trace_attempts.append({"attempt": attempt + 1, "stage": "json",
                                       "ok": False, "detail": last_errs[0],
                                       "chars": len(text)})
                continue

            clean, errs = validate_payload(payload, facts.allowed, close=_f_close(stock),
                                                 facts_lines=facts.lines)
            if errs:
                last_errs = errs
                trace_attempts.append({"attempt": attempt + 1, "stage": "validate",
                                       "ok": False, "detail": "；".join(errs)[:400],
                                       "chars": len(text)})
                continue

            self.budget.record(code)
            self.total_ok += 1
            trace_attempts.append({"attempt": attempt + 1, "stage": "validate",
                                   "ok": True, "detail": "通过", "chars": len(text)})
            from kagent.contracts.stock_analysis import AnalysisPlan

            rec_id = self._next_id(code)
            self._emit_trace(
                trace_id=rec_id, code=code, user_prompt=user_prompt, facts=facts,
                raw_response=last_text, parsed_ok=True, finish_reason=last_finish,
                prompt_tokens=last_prompt_tokens, completion_tokens=last_completion_tokens,
                reasoning_chars=last_reasoning_chars, attempts=trace_attempts,
                final_source="llm", failure_kind="", model=model, latency_ms=latency,
                stock=stock, tool_runs=(tool_reg.runs if tool_reg is not None else []),
            )
            return StockAnalysis(
                id=rec_id,
                code=code, name=name, market=str(stock.get("market") or ""),
                as_of=as_of, at=datetime.now().isoformat(timespec="seconds"),
                trigger=trigger,                      # type: ignore[arg-type]
                action=clean["action"], confidence=clean["confidence"],
                p_bull=clean["p_bull"],
                verdict=clean["verdict"], structure=clean["structure"],
                divergence=clean["divergence"], buy_sell_point=clean["buy_sell_point"],
                sentiment=clean["sentiment"],
                money=clean["money"], pattern=clean["pattern"],
                bull_factors=clean["bull_factors"], bear_factors=clean["bear_factors"],
                judgement=clean["judgement"],
                plan=AnalysisPlan(**clean["plan"]),
                dont_do=clean.get("dont_do", []),
                reason=clean["reason"], falsify=clean["falsify"],
                history_used=[{"date": r["date"], "text": r["text"]} for r in hermes_rows],
                facts=facts.refs, facts_text=facts.lines,
                source="llm", fallback_used=False, failed_checks=[],
                plan_notes=clean.get("plan_notes", []),
                model=model, latency_ms=latency,
                prompt_id=PROMPT_ID, prompt_version=PROMPT_VERSION,
                trace_id=rec_id,
            )

        # 两次都没过（或直接 break）→ 降级。这里是**唯一**的非成功出口。
        self.total_fallback += 1
        self.last_error = "；".join(last_errs)[:300] or "LLM 未产出可用结果"
        rec = self._fallback(code, name, self.last_error, trigger=trigger,
                             stock=stock, facts=facts)
        # 失败也必须留轨迹：这是排查"为什么降级"的唯一抓手
        self._emit_trace(
            trace_id=rec.id, code=code, user_prompt=user_prompt, facts=facts,
            raw_response=last_text, parsed_ok=False, finish_reason=last_finish,
            prompt_tokens=last_prompt_tokens, completion_tokens=last_completion_tokens,
            reasoning_chars=last_reasoning_chars, attempts=trace_attempts,
            final_source="rules", failure_kind=_classify_failure(last_errs),
            model=model, latency_ms=latency, stock=stock,
            tool_runs=(tool_reg.runs if tool_reg is not None else []),
        )
        rec.trace_id = rec.id
        return rec

    # ---- 轨迹 ----
    def _emit_trace(self, *, trace_id: str, code: str, user_prompt: str, facts: Any,
                    raw_response: str, parsed_ok: bool, finish_reason: str,
                    prompt_tokens: int, completion_tokens: int, reasoning_chars: int,
                    attempts: list[dict[str, Any]], final_source: str, failure_kind: str,
                    model: str, latency_ms: int, stock: dict | None,
                    tool_runs: list[Any] | None = None,
                    final_prompt: str = "") -> None:
        """生成并落盘轨迹。**永不抛异常**——轨迹失败不能影响分析结果返回。"""
        try:
            from kagent.contracts.analysis_trace import AnalysisTrace, ToolCallRecord
            from kagent.live import trace_memory

            # ① 程序预取（事实表）——这些永远发生
            calls = [
                ToolCallRecord(name="prefetch.stock", args={"code": code}, ok=True,
                               note="个股行情 / 250 根日K / 资金流 / 板块（opentdx）"),
                ToolCallRecord(name="prefetch.flow_layers", args={"code": code},
                               ok=bool(getattr(facts, "lines", None)),
                               note="三层资金（openkph）：不可用时体现在事实表缺口段"),
                ToolCallRecord(name="prefetch.history", args={"code": code}, ok=True,
                               note="历史判定检索（.hermes 会话存档）"),
                ToolCallRecord(name="prefetch.derived", args={"bars": len((stock or {}).get("kline") or [])},
                               ok=True, note="缠论 / 均线 / 资金 / 信号的派生计算"),
            ]
            # ② 模型主动发起的工具调用（v3.1 放开 tool calling）
            for r in (tool_runs or []):
                calls.append(ToolCallRecord(
                    name=f"llm.{r.name}", args=dict(r.args or {}), ok=bool(r.ok),
                    latency_ms=int(r.latency_ms or 0), bytes=int(r.result_chars or 0),
                    note=("命中缓存，未重复查询" if getattr(r, "cached", False)
                          else (r.error or "模型主动查询")),
                ))
            trace = AnalysisTrace.build(
                trace_id=trace_id, code=code,
                system_prompt=SYSTEM_PROMPT, user_prompt=user_prompt,
                facts_text="\n".join(getattr(facts, "lines", []) or []),
                raw_response=raw_response, parsed_ok=parsed_ok,
                finish_reason=finish_reason, prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens, reasoning_chars=reasoning_chars,
                tool_calls=calls, attempts=attempts,
                final_source=final_source, failure_kind=failure_kind,
                model=model, latency_ms=latency_ms,
            )
            trace_memory.append(trace)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults

            faults.record("stock_analysis.trace", exc, kind="persist_failed")

    # ---- 内部 ----
    def _fetch(self, code: str) -> tuple[dict | None, dict, str]:
        try:
            svc = self.service()
        except Exception as exc:  # noqa: BLE001
            return None, {}, f"服务不可用：{exc}"
        stock: dict | None = None
        try:
            stock = svc.stock(code)
        except Exception as exc:  # noqa: BLE001
            return None, {}, f"个股行情不可用：{type(exc).__name__}: {exc}"
        if not stock or not (stock.get("quote") or {}).get("close"):
            return None, {}, "个股行情为空（代码错误或数据源未返回）"
        try:
            snap = svc.market_snapshot()
        except Exception:  # noqa: BLE001 - 市场快照缺失不阻断个股分析
            snap = {}
        return stock, snap or {}, ""

    @staticmethod
    def _build_facts(stock: dict, snap: dict, holding: dict | None,
                     hermes_history: list[str] | None = None) -> FactSheet:
        history: list[str] = []
        try:
            from kagent.live import stock_memory

            history = stock_memory.history_lines(stock.get("code", ""))
        except Exception:  # noqa: BLE001 - 记忆不可用不影响分析
            history = []
        return build_stock_facts(
            stock, snap, holding,
            as_of=str(snap.get("as_of") or stock.get("as_of") or ""),
            collected_at=str((stock.get("data_quality") or {}).get("collected_at") or ""),
            history=history,
            hermes_history=hermes_history,
        )

    @staticmethod
    def _user_prompt(facts: FactSheet, trigger: str) -> str:
        prompt = build_user_prompt(facts.text)
        hint = hint_for(trigger)
        return f"{prompt}\n\n{hint}" if hint else prompt

    def _output_budget(self) -> int:
        """单次分析的输出 token 预算。

        优先级：``stock_analysis.max_tokens`` 阈值覆盖 > 全局 ``llm_max_output_tokens``。
        之前写死 900 —— 而全局配置是 4000，等于让单票分析拿最紧的预算：
        推理模型把思考写满 900 后 content 为空，表现为"模型返回空内容"，
        用户却以为是模型不行。现在跟随全局，需要单独收紧时再配置阈值键。
        """
        from kagent.config import settings

        override = threshold_config("stock_analysis.max_tokens", None)
        if override is not None:
            return int(override)
        return int(getattr(settings, "llm_max_output_tokens", 4000) or 4000)

    @staticmethod
    def _effective_timeout() -> float:
        """单票分析实际使用的读超时（秒）。

        优先级：``stock_analysis.timeout_s`` 阈值 > **运行时配置**
        ``settings_store.effective().llm_request_timeout_s`` > 代码默认值。

        ⚠️ 之前这里直接读 ``kagent.config.settings``（代码默认值），
        绕过了 ``data/settings/llm.json`` 的运行时覆盖——于是用户在 UI 里改的超时
        **对单票分析完全无效**，而阶段分析/叙述却生效。同一个模型两套超时，
        排查时极易误判（实测：effective() 是 90s，单票分析却按 120s 跑）。
        现在与 provider 构建共用 effective()，口径只有一处。
        """
        from kagent.llm import settings_store

        override = threshold_config("stock_analysis.timeout_s", None)
        if override is not None:
            return float(override)
        try:
            eff = settings_store.effective()
            return float(getattr(eff, "llm_request_timeout_s", 0) or 0) or 120.0
        except Exception:  # noqa: BLE001 - 配置读取失败退回代码默认
            from kagent.config import settings

            return float(getattr(settings, "llm_request_timeout_s", 120.0) or 120.0)

    def _next_id(self, code: str) -> str:
        with self._lock:
            self._seq += 1
            return f"SA-{datetime.now():%Y%m%d-%H%M%S}-{code}-{self._seq:03d}"

    # ---- 降级 ----
    def _fallback(self, code: str, name: str, why: str, *, trigger: str = "manual",
                  stock: dict | None = None, facts: FactSheet | None = None) -> StockAnalysis:
        """规则兜底：不编判断，只如实转述事实与降级原因。

        ``falsify`` 给的都是**当前事实的可观察反转**（跌破 MA20 / 主力转负），
        不是编造出来的策略条件——降级版本同样必须可证伪。
        """
        quote = (stock or {}).get("quote") or {}
        chg = float(quote.get("chg") or 0)
        close = float(quote.get("close") or 0)
        fact_note = f"现价 {close:.2f}（{chg:+.2f}%）" if close else "行情缺失"
        return StockAnalysis(
            id=self._next_id(code),
            code=code, name=name,
            market=str((stock or {}).get("market") or ""),
            as_of=(facts.as_of if facts else ""),
            at=datetime.now().isoformat(timespec="seconds"),
            trigger=trigger,                          # type: ignore[arg-type]
            action="watch", confidence=0.3,
            structure="（规则兜底）未生成结构判断",
            sentiment="（规则兜底）市场结构见事实表",
            money=fact_note,
            reason=f"（规则兜底·{why[:160]}）{fact_note}；本条不是 LLM 结论",
            falsify=["跌破 MA20", "主力净额转负"],
            facts=(facts.refs if facts else []),
            facts_text=(facts.lines if facts else []),
            source="rules", fallback_used=True,
            failed_checks=[why[:300]] if why else [],
            model="", latency_ms=0,
            prompt_id=PROMPT_ID, prompt_version=PROMPT_VERSION,
        )

    def stats(self) -> dict[str, Any]:
        return {
            "ok": self.total_ok,
            "fallback": self.total_fallback,
            "last_error": self.last_error,
            **self.budget.stats(),
        }


# ---------------------------------------------------------------- 进程级单例

_analyst: StockAnalyst | None = None
_analyst_lock = threading.RLock()


def get_analyst() -> StockAnalyst:
    global _analyst
    with _analyst_lock:
        if _analyst is None:
            _analyst = StockAnalyst()
        return _analyst


def set_analyst(value: StockAnalyst | None) -> None:
    """测试注入 / 配置热切换后重建。"""
    global _analyst
    with _analyst_lock:
        _analyst = value


__all__ = [
    "AnalysisBudget",
    "StockAnalyst",
    "get_analyst",
    "set_analyst",
    "validate_payload",
]