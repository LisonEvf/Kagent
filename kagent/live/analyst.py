"""分阶段 LLM/规则分析（PhaseAnalyst）：每个阶段都有自己的判断与频率。

职责与节奏（可用环境变量覆盖 ``ANALYST_*``，默认值见 ``PROFILES``）：

| 阶段 | 主责 Agent | 最小间隔 | 说明 |
|---|---|---|---|
| 竞价 AUCTION | AuctionAgent | 45s | 竞价三看：高开家数、情绪龙头溢价、量比 |
| 开盘 OPEN_VERIFY | Open30Agent | 90s | 量能/情绪龙头/梯队三验证 |
| 盘中 INTRADAY_MONITOR | IntradaySentinel | 180s | 宽度、量能、主线、大小盘价差 |
| 尾盘 T_WINDOW | TTradingAgent | 180s | 持仓浮盈/偏离、留不留 |
| 收盘 CLOSE_JOURNAL | JournalAgent | 600s | 结构、涨停/跌停、量能 |
| 盘后 IDLE | ReviewAgent | 3600s | 复盘结论 |

每次输出：``headline / view / confidence / evidence / falsify``，并转成一条讨论流消息。
LLM 可用则调用（JSON + 数字白名单校验，失败回退模板），不可用则**模板**——两者都带
``source`` 字段，UI 明示。日预算 ``ANALYST_DAILY_BUDGET``（默认 120 次）超限后只走模板。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

from kagent.config import settings
from kagent.live.narrator import (
    PROMPT_VERSION,
    build_allowed_numbers,
    build_facts,
    check_numbers,
)
from kagent.llm.providers import ProviderError, build_provider
from kagent.llm.validation import check_forbidden_words

PROFILES: dict[str, dict] = {
    "AUCTION": {"agent": "AuctionAgent", "role": "竞价", "role_key": "auction",
        "min_interval": 45, "focus": "竞价三看：板块高开家数、情绪龙头竞价溢价、竞价量比"},
    "OPEN_VERIFY": {"agent": "Open30Agent", "role": "开盘", "role_key": "open30",
        "min_interval": 90, "focus": "开盘 30 分钟：量能、情绪龙头封板、板块涨停梯队"},
    "INTRADAY_MONITOR": {"agent": "IntradaySentinel", "role": "监控", "role_key": "sentinel",
                         "min_interval": 180, "focus": "盘中：上涨宽度、量能变化、主线集中度、大小盘价差"},
    "T_WINDOW": {"agent": "TTradingAgent", "role": "做T", "role_key": "ttrade",
                 "min_interval": 180, "focus": "尾盘：持仓浮盈、分时偏离、是否留仓"},
    "CLOSE_JOURNAL": {"agent": "JournalAgent", "role": "日志", "role_key": "journal",
                      "min_interval": 600, "focus": "收盘：结构判定、涨停跌停、量能、明日预案"},
    "IDLE": {"agent": "ReviewAgent", "role": "复盘", "role_key": "review",
             "min_interval": 3600, "focus": "盘后复盘：结构、主线、明日验证点"},
}

PROMPT_ID = "P_PHASE_01"
_FALLBACK_CONF = 0.55


def _daily_budget() -> int:
    try:
        return int(os.getenv("ANALYST_DAILY_BUDGET") or settings.analyst_daily_budget or 120)
    except (TypeError, ValueError):
        return 120


def stock_views_facts(max_items: int = 3) -> list[str]:
    """回灌点②：当日个股分析里**最值得全局注意**的几条，压成事实表行。

    为什么放进**事实表**而不是像叙述层那样单独分段：
    阶段分析的约束是「只能使用事实表里的数字」，个股观点里的价格/置信度
    本来就是真实数字（来自单票分析的事实表），理应可引用。

    为什么只取 3 条：阶段分析讲的是"市场在发生什么"，个股只是佐证；
    塞太多会让模型把注意力从宽度/量能挪到个别票上。
    """
    try:
        from kagent.live import stock_memory

        rows = [r for r in stock_memory.tail(60)
                if str(r.get("action") or "") in ("buy", "sell", "avoid")]
        if not rows:
            return []
        rank = {"sell": 3, "buy": 3, "avoid": 2}
        rows.sort(key=lambda r: (rank.get(str(r.get("action")), 1),
                                 float(r.get("confidence") or 0)), reverse=True)
        out = []
        for r in rows[:max_items]:
            out.append(
                f"个股分析 {r.get('name') or r.get('code')}（{r.get('code')}）"
                f"结论 {r.get('action')}，置信 {float(r.get('confidence') or 0):.2f}")
        return out
    except Exception:  # noqa: BLE001 - 个股记忆坏了绝不影响阶段分析
        return []


class PhaseAnalyst:
    """阶段分析器：按 phase 限频，输出结构化判断 + 讨论流消息素材。"""

    def __init__(self, provider=None) -> None:
        self.provider = provider or build_provider()
        self._state: dict[str, dict] = {}
        self._calls = 0
        self._day = datetime.now().strftime("%Y-%m-%d")

    # ---- 热更新（Fix #4：UI 保存 LLM 配置后重建 provider）----
    def reload_provider(self) -> None:
        """从运行时覆盖文件重新构建 provider（不丢失已有状态/计数）。"""
        from kagent.llm.settings_store import effective
        self.provider = build_provider(effective())

    # ---- 频率 ----
    def enabled(self) -> bool:
        return self.provider.name != "offline"

    def profile_map(self) -> dict:
        return PROFILES

    def profile(self, phase: str) -> dict:
        return PROFILES.get(phase, PROFILES["IDLE"])

    def due(self, phase: str, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        last = self._state.get(phase, {}).get("at_ts", 0.0)
        return (time.time() - last) >= self.profile(phase)["min_interval"]

    def _budget_left(self) -> bool:
        today = datetime.now().strftime("%Y-%m-%d")
        if today != self._day:
            self._day, self._calls = today, 0
        return self._calls < _daily_budget()

    # ---- 主入口 ----
    def analyze(self, phase: str, snap: dict, tick: dict | None = None,
                extra: dict | None = None) -> dict:
        now = datetime.now()
        prof = self.profile(phase)
        extra = extra or {}
        result = self.build_template(phase, snap, tick, extra)
        result.update({
            "phase": phase, "at": now.strftime("%H:%M:%S"),
            "agent": prof["agent"], "role": prof["role"], "role_key": prof["role_key"],
            "source": "template", "model": "",
        })

        if self.enabled() and self._budget_left():
            llm = self._try_llm(phase, snap, tick, extra, prof)
            if llm:
                result.update(llm)
                result["source"] = "llm"
                self._calls += 1

        self._state[phase] = {"at_ts": time.time(), "analysis": result}
        return result

    def latest(self, phase: str | None = None) -> dict | None:
        if phase:
            return self._state.get(phase, {}).get("analysis")
        best = None
        for st in self._state.values():
            a = st.get("analysis")
            if a and (best is None or a["at"] > best["at"]):
                best = a
        return best

    def history(self) -> dict:
        return {k: v.get("analysis") for k, v in self._state.items()}

    # ---- 模板（离线也每阶段出文）----
    def build_template(self, phase: str, snap: dict, tick: dict | None,
                       extra: dict) -> dict:
        b = snap["breadth"]
        liq = snap["liquidity"]
        idx = {x["code"]: x for x in snap.get("indexes", [])}
        cyb = idx.get("399006", {})
        kc = idx.get("000688", {})
        hot = (snap.get("hot_concepts") or [{}])[0]
        from kagent.live import roles as role_rules

        _ml = role_rules.resolve_market_leaders(snap)
        lead = _ml[0] if _ml else {}
        structure = snap["structure"]["type"]
        tick = tick or {}
        t_idx = {x["code"]: x for x in tick.get("indexes", [])}
        cyb_t = t_idx.get("399006", {})

        common = [
            f"上证 {idx.get('000001', {}).get('chg', 0):+.2f}%，创业板 {cyb.get('chg', 0):+.2f}%",
            f"涨停 {b['limit_up']} 家 / 跌停 {b['limit_down']} 家，上涨占比 {b['up_ratio']:.0%}",
            f"两市成交 {liq['amount_yi']:,.0f} 亿元（五日均 {liq['ratio']:.2f}x）",
        ]
        if tick:
            common.insert(0, f"逐笔：创业板 {cyb_t.get('chg', 0):+.2f}%（{tick.get('t')}）")

        if phase == "AUCTION":
            ratio = extra.get("board_ratio")
            open_pct = extra.get("leader_open")
            evidence = []
            if ratio is not None:
                evidence.append(f"{extra.get('board_name', '主线')}高开家数占比 {ratio * 100:.1f}%")
            if open_pct is not None:
                evidence.append(f"{lead.get('name', '情绪龙头（未确认）')}竞价 {open_pct:+.2f}%")
            evidence.extend(common[:2])
            headline = (
                f"竞价：主线高开 {ratio * 100:.0f}%，情绪龙头 {open_pct:+.2f}%"
                if ratio is not None and open_pct is not None else f"竞价：{structure}结构待确认"
            )
            view = (
                "板块高开达标但情绪龙头溢价不足 → 只做半仓确认，9:45 看板块涨停再加"
                if (ratio or 0) >= 0.5 and (open_pct or 0) < 2 else
                "竞价达标 → 可按计划开首笔，不追高开 >5%"
                if (ratio or 0) >= 0.5 else
                "高开不足 → 只做观察池核心，不开新标的"
            )
        elif phase == "OPEN_VERIFY":
            headline = f"开盘验证：{structure}，涨停 {b['limit_up']} 家，量能 {liq['ratio']:.2f}x"
            view = (
                f"涨停家数较昨日池仍有扩张，量能 {liq['ratio']:.2f}x → 抱团暂未瓦解，可加第二笔"
                if liq["ratio"] >= 1.0 else
                "量能不足且涨停未扩张 → 停止加仓，持仓减半观察"
            )
            evidence = common
        elif phase == "INTRADAY_MONITOR":
            headline = f"盘中：{structure}，上涨 {b['up']} 家，主线 {hot.get('name', '—')} 涨停 {hot.get('limit_ups', 0)} 家"
            view = (
                f"主线仍在（{hot.get('name', '—')} {hot.get('limit_ups', 0)} 家涨停），但量能 {liq['ratio']:.2f}x，"
                "不加仓、只做持仓管理"
                if liq["ratio"] < 1.0 else
                f"量能 {liq['ratio']:.2f}x 配合主线，持有为主，回踩买点再考虑加"
            )
            evidence = common + [f"主线 {hot.get('name', '—')} 涨停 {hot.get('limit_ups', 0)} 家"]
        elif phase == "T_WINDOW":
            headline = f"尾盘：涨停 {b['limit_up']} 家，量能 {liq['ratio']:.2f}x，处理持仓"
            view = (
                "尾盘不炸但量能收缩 → 不留满仓过夜，浮盈持仓止损上移成本"
                if liq["ratio"] < 1.0 else
                "量能维持 → 持仓可留，做 T 仓位当日了结"
            )
            evidence = common
        elif phase == "CLOSE_JOURNAL":
            headline = f"收盘：{structure}，涨停 {b['limit_up']} / 跌停 {b['limit_down']}"
            view = (
                f"结构 {structure} 与盘中判断一致；明日验证 {hot.get('name', '主线')} 高开家数与量能"
            )
            evidence = common
        else:
            headline = f"复盘：{structure}，涨停 {b['limit_up']} 家"
            view = f"结构 {structure}；明天先看竞价，不追高开 >5%"
            evidence = common

        conf = {"情绪高潮": 0.7, "普涨": 0.65, "抱团": 0.6, "撤退": 0.7,
                # A2 新增两档：高潮次日退潮 / 高位杀跌，属于高确定性形态
                "高潮退潮": 0.72, "高位杀跌": 0.74,
                "混沌": 0.45}.get(structure, _FALLBACK_CONF)
        return {
            "headline": headline,
            "view": view,
            "confidence": conf,
            "evidence": evidence[:4],
            "falsify": f"若 {hot.get('name', '主线')} 涨停跌回 {max(3, int((hot.get('limit_ups') or 0) * 0.4))} 家以下，则本判断证伪",
        }

    # ---- LLM（可选）----
    def _try_llm(self, phase: str, snap: dict, tick: dict | None,
                 extra: dict, prof: dict) -> dict | None:
        facts = build_facts(snap)
        # 回灌点②：当日个股分析结论（置信度最高 / 有方向的那几条）
        facts.extend(stock_views_facts())
        if tick:
            facts.append("逐笔：" + "；".join(
                f"{x['name']} {x['chg']:+.2f}%" for x in tick.get("indexes", [])[:3]))
        if extra.get("board_ratio") is not None:
            facts.append(f"{extra.get('board_name', '主线')}高开家数占比 {extra['board_ratio'] * 100:.1f}%")
        if extra.get("leader_open") is not None:
            facts.append(f"情绪龙头竞价 {extra['leader_open']:+.2f}%")

        prompt = (
            f"[阶段]{phase}（{prof['focus']}）\n"
            f"[事实表]\n" + "\n".join(f"- {f}" for f in facts) + "\n\n"
            "[任务] 用 2 句话给出本阶段判断：一句 headline（≤40 字），一句 view（≤120 字，含动作）。\n"
            "只能使用事实表里的数字；不得出现买入/卖出/加仓/减仓/满仓/清仓/建议仓位等词；"
            "结论保持假设语气。\n"
            '[输出 JSON] {"headline":"string","view":"string","confidence":0.0,'
            '"evidence":["string"],"falsify":"string"}'
        )
        try:
            res = self.provider.complete(
                [{"role": "system", "content": "你是交易复盘系统的阶段分析模块。只输出 JSON。"},
                 {"role": "user", "content": prompt}],
                temperature=0.2, max_tokens=400, json_mode=True,
            )
        except ProviderError:
            return None
        try:
            data = json.loads(res.text)
        except json.JSONDecodeError:
            return None
        headline = str(data.get("headline") or "").strip()
        view = str(data.get("view") or "").strip()
        evidence = [str(e) for e in (data.get("evidence") or []) if str(e).strip()][:4]
        falsify = str(data.get("falsify") or "").strip()
        if not headline or not view or len(headline) > 60 or len(view) > 200:
            return None
        joined = " ".join([headline, view, *evidence, falsify])
        ok, bad = check_forbidden_words(joined)
        if not ok:
            return None
        nums_ok, bad_nums = check_numbers([joined], build_allowed_numbers(facts))
        if not nums_ok:
            return None
        try:
            conf = float(data.get("confidence") or _FALLBACK_CONF)
        except (TypeError, ValueError):
            conf = _FALLBACK_CONF
        return {
            "headline": headline,
            "view": view,
            "confidence": max(0.3, min(0.9, round(conf, 2))),
            "evidence": evidence,
            "falsify": falsify,
            "model": getattr(res, "model", ""),
            "latency_ms": getattr(res, "latency_ms", 0),
            "prompt_id": PROMPT_ID,
            "prompt_version": PROMPT_VERSION,
        }


def analysis_to_message(a: dict) -> dict:
    """阶段分析 → 讨论流消息。"""
    return {
        "id": f"PA-{a['phase']}-{a['at'].replace(':', '')}",
        "event_id": f"EVT-{a['phase']}",
        "date": datetime.now().strftime("%Y-%m-%d"),
        "agent": a["agent"],
        "agent_role": a["role"],
        "role_key": a["role_key"],
        "time": a["at"][:5],
        "text": f"{a['headline']}。{a['view']}",
        "refs": [{"label": e, "value": "", "field": f"analysis.{a['phase']}"} for e in a["evidence"][:2]],
        "at": [],
        "rule_version": "PHASE:1.0",
        "tone": "normal",
        "card_id": None,
        "tag": "阶段分析" if a["source"] == "llm" else "阶段分析 · 模板",
    }
