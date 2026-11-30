"""判断卡叙述生成（LLM 只改文字，不改数字与结论）。

流程（对齐 plan §16.5 / §16.10）：
1. 从真实快照构造**事实表**（facts，全部是格式化字符串，含数值）；
2. 把模板判断卡作为 skeleton 一起送给模型，要求只改写
   ``title / claim / when_trigger / why / how`` 五个文本字段；
3. 四道校验：结构（4 张卡、id 对齐、字段齐全、长度）→ 禁止词 →
   **数字白名单**（生成文本里的每个数字都必须出现在事实表里，防编造）→ JSON 可解析；
4. 任一失败 → 保留规则模板，``fallback_used=True``，并把原因写进 meta（白盒）；
5. 结果按 ``as_of + model + prompt_hash`` 缓存 1 小时（盘中数据会变，缓存 key 含 as_of）。

硬边界：结构类型、置信度、规则命中、证伪条件**不经过 LLM**；调用方只取五个文本字段。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import date
from typing import Any

from kagent.config import settings
from kagent.llm import settings_store
from kagent.llm.providers import LLMProvider, ProviderError, build_provider, describe
from kagent.llm.validation import check_forbidden_words

PROMPT_ID = "P_JUDGE_02"
PROMPT_VERSION = "v1.0"

SYSTEM_PROMPT = """你是交易复盘系统的「判断卡叙述」模块。你只做文字表达，不做交易决策。
规则引擎已经给出结构类型、置信度、规则命中与证伪条件，这些字段你不得改写、不得新增判断结论。
你只能改写给定判断卡的五个文本字段：title, claim, when_trigger, why, how。
硬性要求：
1. 只能使用「事实表」里出现过的数值；不得引入事实表之外的任何数字（含百分比、家数、金额）。
2. 不得出现买入/卖出/加仓/减仓/满仓/清仓/建议仓位/追高/抄底等指令性词语。
3. 不得把「挂起」说成「已确认」；结论必须保持假设语气（可能/若/待验证）。
4. 中文，简洁；每个字段一句话，不换行。
5. 只输出 JSON，严格符合 Schema，不要输出任何解释。"""

USER_TEMPLATE = """[事实表]
{facts}

[待改写的判断卡（skeleton，仅供理解逻辑，数值以事实表为准）]
{skeleton}

[输出 Schema]
{{"judgements":[{{"id":"J-YYYYMMDD-01","title":"string","claim":"string","when_trigger":"string","why":"string","how":"string"}}]}}

[改写要求]
- title ≤ 30 字，claim ≤ 160 字，when_trigger ≤ 80 字，why ≤ 160 字，how ≤ 140 字。
- claim 必须包含至少两个事实表里的数值。
- why 用「① ② ③」分点，每点引用一个事实表数值。
- how 写「下一交易日看什么、什么情况算证伪」，不得写仓位数字。
- 四个 id 必须与 skeleton 完全一致。"""

FIELD_LIMITS = {"title": 40, "claim": 220, "when_trigger": 110, "why": 220, "how": 190}
ALLOWED_IDS = re.compile(r"^J-\d{8}-\d{2}$")

# 结构性的小整数（序号/条数/阈值段落）允许出现；金额、家数、百分比必须来自事实表
SMALL_INTS = {str(i) for i in range(0, 11)} | {"20", "25", "30", "40", "50", "60", "70", "80", "90", "100"}

_NUM = re.compile(r"\d+(?:\.\d+)?")
# 日期/时间不算「数据断言」，先剔除再抽数字（否则 09:45 会被当成 9 和 45）
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _tokens(text: str) -> set[str]:
    cleaned = _TIME.sub(" ", _DATE.sub(" ", text or ""))
    return set(_NUM.findall(cleaned.replace(",", "")))


def _variants(tok: str) -> set[str]:
    out = {tok}
    try:
        v = float(tok)
    except ValueError:
        return out
    out.add(f"{v:g}")
    out.add(str(int(v)))
    out.add(f"{v:.1f}")
    out.add(f"{v:.2f}")
    return out


def build_facts(snap: dict) -> list[str]:
    """把快照压成「人话事实表」——LLM 只能引用这里的数。"""
    b = snap["breadth"]
    liq = snap["liquidity"]
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    kc = idx.get("000688", {})
    cyb = idx.get("399006", {})
    zz = idx.get("000852", {})
    s50 = idx.get("000016", {})
    hot = snap.get("hot_concepts") or []
    leaders = snap.get("leaders") or []
    daily = snap.get("daily") or []

    facts = [
        f"交易日 {snap.get('as_of')}",
        f"全A {b['n']} 只：上涨 {b['up']} 只，下跌 {b['down']} 只",
        f"涨停 {b['limit_up']} 家，跌停 {b['limit_down']} 家",
        f"上涨占比 {b['up_ratio']:.1%}",
        f"涨停占比 {b['limit_up_ratio']:.1%}",
        f"个股涨跌幅中位数 {b['median']:+.2f}%",
        f"两市成交额 {liq['amount_yi']:,.0f} 亿元",
        f"两市成交额是五日均值的 {liq['ratio']:.2f} 倍",
        f"全A 主力净流入合计 {liq['main_net_yi']:+.1f} 亿元（派生，仅交叉验证）",
        f"上证指数 {idx.get('000001', {}).get('close', 0):.2f} 点，{idx.get('000001', {}).get('chg', 0):+.2f}%",
        f"创业板指 {cyb.get('close', 0):.2f} 点，{cyb.get('chg', 0):+.2f}%，偏离 MA20 {cyb.get('dev_ma20', 0):+.2f}%",
        f"科创50 {kc.get('close', 0):.2f} 点，{kc.get('chg', 0):+.2f}%，偏离 MA20 {kc.get('dev_ma20', 0):+.2f}%",
        f"中证1000 {zz.get('chg', 0):+.2f}%，上证50 {s50.get('chg', 0):+.2f}%，价差 {snap['size_bias']['spread']:+.2f} 个百分点",
        f"结构判定（规则引擎）：{snap['structure']['type']}",
    ]
    for h in hot[:4]:
        facts.append(f"概念「{h['name']}」涨停 {h['limit_ups']} 家，龙头股共现 {h['count']} 只")
    for s in leaders[:4]:
        facts.append(
            f"龙头 {s['name']}（{s['code']}）{s['chg']:+.2f}%，成交 {s['amount_yi']:.2f} 亿元，"
            f"换手 {s['turnover']:.2f}%，主力净流入 {s['main_net_yi']:+.2f} 亿元"
        )
    if len(daily) >= 2:
        prev, cur = daily[-2], daily[-1]
        facts.append(
            f"上一交易日 {prev['d']}：两市成交 {prev['amt_total_yi']:,.0f} 亿元，"
            f"科创50 {prev['kc_chg']:+.2f}%，创业板 {prev['cyb_chg']:+.2f}%"
        )
        facts.append(
            f"当日 {cur['d']}：两市成交 {cur['amt_total_yi']:,.0f} 亿元，"
            f"科创50 {cur['kc_chg']:+.2f}%，创业板 {cur['cyb_chg']:+.2f}%"
        )
    return facts


def build_allowed_numbers(facts: list[str]) -> set[str]:
    allowed: set[str] = set(SMALL_INTS)
    for f in facts:
        for tok in _tokens(f):
            allowed |= _variants(tok)
    return allowed


def check_numbers(texts: list[str], allowed: set[str]) -> tuple[bool, list[str]]:
    bad: list[str] = []
    for t in texts:
        for tok in _tokens(t):
            if tok not in allowed and not _variants(tok).intersection(allowed):
                bad.append(tok)
    return (not bad), sorted(set(bad))


class JudgementNarrator:
    """判断卡叙述器：给模板卡补充 LLM 文本；失败即回退。

    频率控制（D7-15，三层防线的第一层——调用侧限流）：
    - **最小间隔**：任意两次真实调用之间 ≥ ``llm_narrator_min_interval_s``（默认 60s）；
    - **日预算**：每个自然日最多 ``llm_narrator_daily_budget`` 次（默认 40）；
    - 被限流的请求不触网，直接返回 ``ok=False, reason=rate_limited:…``，
      上层（api._schedule_enrich）按失败退避处理。
    第二层是 api 的「每交易日一次 + 指数退避」，第三层是 prompt 哈希缓存。
    """

    def __init__(self, provider: LLMProvider | None = None, cfg=None) -> None:
        # cfg：LLM 相关配置（环境变量 + UI 运行时覆盖），用于 build_provider / 采样参数
        self.cfg = cfg or settings_store.effective()
        self.provider = provider or build_provider(self.cfg)
        self._cache: dict[str, tuple[float, dict]] = {}
        # ---- 调用限流状态 ----
        self._lim_lock = threading.Lock()
        self._last_call_ts: float = 0.0
        self._call_day: str = ""
        self._calls_today: int = 0

    # ---- 限流 ----
    def _reserve_call(self) -> tuple[bool, str]:
        """尝试占用一次调用额度；返回 (是否放行, 拒绝原因)。"""
        min_interval = float(getattr(settings, "llm_narrator_min_interval_s", 60))
        budget = int(getattr(settings, "llm_narrator_daily_budget", 40))
        today = date.today().isoformat()
        now = time.time()
        with self._lim_lock:
            if self._call_day != today:
                self._call_day = today
                self._calls_today = 0
            if self._calls_today >= budget:
                return False, f"daily_budget_exhausted({self._calls_today}/{budget})"
            wait = self._last_call_ts + min_interval - now
            if wait > 0:
                return False, f"min_interval(wait {wait:.0f}s)"
            self._last_call_ts = now
            self._calls_today += 1
            return True, ""

    def llm_state(self) -> dict:
        """限流器状态（/api/v2/narrative 暴露，白盒）。"""
        min_interval = float(getattr(settings, "llm_narrator_min_interval_s", 60))
        budget = int(getattr(settings, "llm_narrator_daily_budget", 40))
        today = date.today().isoformat()
        with self._lim_lock:
            calls = self._calls_today if self._call_day == today else 0
            next_in = max(0.0, self._last_call_ts + min_interval - time.time())
            return {
                "calls_today": calls,
                "daily_budget": budget,
                "min_interval_s": min_interval,
                "next_allowed_in_s": round(next_in, 1),
                "cache_entries": len(self._cache),
            }

    # ---- 对外 ----
    def enabled(self) -> bool:
        return self.provider.name != "offline"

    def describe(self) -> dict:
        return describe(self.provider)

    def enrich(self, snap: dict, cards: list[dict]) -> dict:
        """返回 ``{"ok": bool, "cards": {id: fields}, "meta": {...}}``。永不抛异常。"""
        meta: dict[str, Any] = {
            "provider": self.provider.name,
            "model": getattr(self.provider, "model", ""),
            "prompt_id": PROMPT_ID,
            "prompt_version": PROMPT_VERSION,
            "cached": False,
        }
        if not self.enabled():
            meta["reason"] = "offline"
            return {"ok": False, "cards": {}, "meta": meta}

        facts = build_facts(snap)
        skeleton = [
            {"id": c["id"], "title": c["title"], "claim": c["claim"],
             "when_trigger": c["when"]["trigger"], "why": c["why"]["text"],
             "how": c["how"]["verify"], "stance": c["stance"]}
            for c in cards
        ]
        prompt = USER_TEMPLATE.format(
            facts="\n".join(f"- {f}" for f in facts),
            skeleton=json.dumps(skeleton, ensure_ascii=False, indent=1),
        )
        key = hashlib.sha256(
            f"{PROMPT_ID}@{PROMPT_VERSION}:{snap.get('as_of')}:{getattr(self.provider, 'model', '')}:{prompt}".encode()
        ).hexdigest()
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < settings.llm_cache_ttl_seconds:
            meta["cached"] = True
            return {**hit[1], "meta": {**hit[1]["meta"], **meta, "cached": True}}

        # 限流：不满足最小间隔/日预算时不触网（D7-15）
        allowed, deny = self._reserve_call()
        if not allowed:
            meta["reason"] = f"rate_limited: {deny}"
            return {"ok": False, "cards": {}, "meta": meta}

        try:
            res = self.provider.complete(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": prompt}],
                temperature=getattr(self.cfg, "llm_temperature", settings.llm_temperature),
                max_tokens=int(getattr(self.cfg, "llm_max_output_tokens", settings.llm_max_output_tokens)),
                json_mode=True,
            )
        except ProviderError as exc:
            meta["reason"] = f"provider_error: {exc}"
            return {"ok": False, "cards": {}, "meta": meta}

        meta.update({"model": res.model, "latency_ms": res.latency_ms})
        ok, payload, reason = self._validate(res.text, cards, facts)
        if not ok:
            meta["reason"] = reason
            return {"ok": False, "cards": {}, "meta": meta}

        out = {"ok": True, "cards": payload, "meta": meta}
        self._cache[key] = (time.time(), out)
        return out

    # ---- 校验 ----
    def _validate(self, raw: str, cards: list[dict], facts: list[str]) -> tuple[bool, dict, str]:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return False, {}, "schema: 输出不是 JSON"
        items = data.get("judgements") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return False, {}, "schema: 缺少 judgements 数组"

        by_id = {c["id"]: c for c in cards}
        out: dict[str, dict] = {}
        for item in items:
            if not isinstance(item, dict):
                return False, {}, "schema: 数组元素不是对象"
            jid = str(item.get("id", ""))
            if not ALLOWED_IDS.match(jid) or jid not in by_id:
                return False, {}, f"schema: 未知 id {jid}"
            fields: dict[str, str] = {}
            for f, limit in FIELD_LIMITS.items():
                v = item.get(f)
                if not isinstance(v, str) or not v.strip():
                    return False, {}, f"schema: {jid} 缺字段 {f}"
                v = v.strip().replace("\n", " ")
                if len(v) > limit:
                    return False, {}, f"length: {jid}.{f} {len(v)} > {limit}"
                fields[f] = v
            out[jid] = fields

        missing = set(by_id) - set(out)
        if missing:
            return False, {}, f"schema: 缺判断卡 {sorted(missing)}"

        joined = "\n".join(v for f in out.values() for v in f.values())
        ok, bad = check_forbidden_words(joined)
        if not ok:
            return False, {}, bad
        ok, bad_nums = check_numbers(list(joined.split("\n")), build_allowed_numbers(facts))
        if not ok:
            return False, {}, f"numbers: 事实表里没有这些数字 {bad_nums[:6]}"
        return True, out, ""


_narrator: JudgementNarrator | None = None


def get_narrator() -> JudgementNarrator:
    """进程级单例（懒加载，读取环境变量）。"""
    global _narrator
    if _narrator is None:
        _narrator = JudgementNarrator()
    return _narrator


def reset_narrator() -> None:
    """测试用：重建（切换 env 后生效）。"""
    global _narrator
    _narrator = None
