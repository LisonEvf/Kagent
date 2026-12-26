"""RotationAnalyst：跨板块因果串联的「矛盾发现」Agent（B，D7-26）。

定位（与 judgments / narrator 的分工）：

- ``judgements``：规则引擎给出**结构类型与置信度**，LLM 不参与；
- ``narrator``：只把判断卡的五段文本润色，**禁止改变结论**；
- ``RotationAnalyst``（本模块）：**只产出「观察条目」**，不产出结论。

为什么需要它：规则引擎只能覆盖预先想到的情况，而市场的每一次新形态都发生在
规则之外。今天（2026-12-01）的真实盘面是「AI 硬件杀跌 + 地产链抢筹 + 缩量回踩」，
旧规则里没有任何一条能表达它。本模块让 LLM 有资格**指出规则引擎未覆盖的矛盾**
（例如「J1 说抱团，但龙头主力净流出 24 亿」），但必须：

1. ``pattern`` 只能取**枚举值**（``ROTATION`` / ``STYLE_SHIFT`` / ``DIVERGENCE`` /
   ``CONTRADICTION`` / ``NONE``），不允许自由文本结论 —— 这样它仍可在代码里穷举、
   统计、回测，不破坏「结构类型由规则决定」的硬边界；
2. 每条观察必须带 ``evidence_refs``（指向快照里的真实字段路径），**可追溯**；
3. 必须带 ``falsify``（怎样算证伪），**可证伪**；
4. 数字白名单校验：文本里的每个数字必须出现在事实表里（防编造）。

任何一步失败 → 返回空结果 + 原因（白盒），绝不影响判断卡本身。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from kagent.config import settings
from kagent.llm import settings_store
from kagent.llm.budget import resolve_output_budget
from kagent.llm.providers import LLMProvider, ProviderError, build_provider
from kagent.llm.validation import check_forbidden_words

PROMPT_ID = "P_ROTATION_01"
PROMPT_VERSION = "v1.0"

# 允许的观察类型（枚举，不接受自由文本结论）
PATTERNS = ("ROTATION", "STYLE_SHIFT", "DIVERGENCE", "CONTRADICTION", "NONE")

SYSTEM_PROMPT = """你是交易复盘系统的「板块轮动观察」模块。你的职责是**发现矛盾与结构切换**，不是下交易结论。

硬性约束：
1. 你不能改变、评价或推翻规则引擎给出的结构类型与置信度；你只能**指出规则未覆盖的现象**。
2. 每条观察的 pattern 必须从以下枚举里选一个，不得自创：
   ROTATION（资金在板块间切换）/ STYLE_SHIFT（大小盘或风格切换）/
   DIVERGENCE（价格与资金背离）/ CONTRADICTION（数据与判断互相矛盾）/ NONE（无异常）。
3. 每条观察必须给出 evidence_refs：只能引用[事实表]中列出的字段路径，不得编造。
4. 文本里的任何数字都必须原样出现在[事实表]中，不得自行计算或估算新数字。
5. 不得出现买入/卖出/加仓/减仓/满仓/清仓/建议仓位/追高/抄底等指令性词语。
6. 语气必须是观察（「资金在…」「两者背离」），不是结论（「因此应该…」）。
7. 只输出 JSON，严格符合 Schema。若确实无异常，输出一条 pattern=NONE 的观察。"""

USER_TEMPLATE = """[事实表]（只能引用这里的字段路径与数字）
{facts}

[历史镜]（过去几天的判断与结果；用于识别"这次和上次像不像"，不是本次事实，
         其中的数字**不属于**事实表，不得原样引用）
{history}

[规则引擎已有结论]（你不得改写，仅用于发现矛盾）
{verdicts}

[输出 Schema]
{{"observations":[{{"pattern":"ROTATION|STYLE_SHIFT|DIVERGENCE|CONTRADICTION|NONE","text":"string","evidence_refs":["string"],"falsify":"string","confidence":0.0}}]}}

[要求]
- observations 1~3 条，按重要性排序。
- text ≤ 120 字，falsify ≤ 80 字。
- confidence 取 0~1 的小数，表示你对这条观察的确定程度。
- evidence_refs 至少 1 个，必须来自事实表的路径列表。"""

TEXT_LIMIT = 160
FALSIFY_LIMIT = 110
MAX_OBS = 3

_NUM = re.compile(r"\d+(?:\.\d+)?")
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
# 8 位连写日期（如卡片 id J-20261127-01 里的 20261127），以及 J-YYYYMMDD-NN 整体
_DATE_COMPACT = re.compile(r"\b(?:19|20)\d{6}\b")
_CARD_ID = re.compile(r"J-\d{8}-\d{2}")
# 结构性小整数（序号/条数）允许出现
_SMALL_INTS = {str(i) for i in range(0, 11)} | {"20", "25", "30", "40", "50", "60", "70",
                                                "80", "90", "100"}


def _tokens(text: str) -> set[str]:
    # 先剔除卡片编号/日期这类「标识符」，它们不是数据断言，否则会被误判为编造数字
    cleaned = _CARD_ID.sub(" ", text or "")
    cleaned = _TIME.sub(" ", cleaned)
    cleaned = _DATE.sub(" ", cleaned)
    cleaned = _DATE_COMPACT.sub(" ", cleaned)
    return set(_NUM.findall(cleaned.replace(",", "")))


def _variants(tok: str) -> set[str]:
    out = {tok}
    try:
        v = float(tok)
    except ValueError:
        return out
    out.update({f"{v:g}", str(int(v)), f"{v:.1f}", f"{v:.2f}"})
    return out


def build_rotation_facts(snap: dict) -> tuple[list[str], set[str]]:
    """把快照压成事实表，并返回**允许引用的字段路径集合**。

    字段路径就是 ``evidence_refs`` 的合法取值——这是「可追溯」的硬保证。
    """
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    rot = snap.get("rotation") or {}
    idx = {x.get("code"): x for x in (snap.get("indexes") or [])}
    kc = idx.get("000688", {})
    cyb = idx.get("399006", {})
    facts: list[str] = []
    paths: set[str] = set()

    def add(path: str, text: str) -> None:
        paths.add(path)
        facts.append(f"{path} = {text}")

    add("as_of", str(snap.get("as_of") or "—"))
    add("breadth.limit_up", f"{b.get('limit_up', 0)} 家")
    add("breadth.limit_down", f"{b.get('limit_down', 0)} 家")
    add("breadth.up_ratio", f"{(b.get('up_ratio') or 0):.1%}")
    add("breadth.median", f"{(b.get('median') or 0):+.2f}%")
    add("liquidity.ratio", f"{(liq.get('ratio') or 1.0):.2f}x 五日均值")
    add("liquidity.amount_yi", f"{(liq.get('amount_yi') or 0):,.0f} 亿元")
    add("indexes.科创50.chg", f"{(kc.get('chg') or 0):+.2f}%")
    add("indexes.创业板指.chg", f"{(cyb.get('chg') or 0):+.2f}%")
    sb = snap.get("size_bias") or {}
    add("size_bias.spread", f"{(sb.get('spread') or 0):+.2f}pct（中证1000 − 上证50）")
    st = snap.get("structure") or {}
    add("structure.type", str(st.get("type") or "—"))

    if rot.get("available"):
        for i, s in enumerate((rot.get("strong") or [])[:2]):
            add(f"rotation.strong[{i}].chg", f"{s.get('chg', 0):+.2f}%（{s.get('name', '')}）")
            add(f"rotation.strong[{i}].limit_up", f"{s.get('limit_up', 0)} 家")
            add(f"rotation.strong[{i}].main_net_yi", f"{s.get('main_net_yi', 0):+.2f} 亿元")
        for i, s in enumerate((rot.get("weak") or [])[:2]):
            add(f"rotation.weak[{i}].chg", f"{s.get('chg', 0):+.2f}%（{s.get('name', '')}）")
            add(f"rotation.weak[{i}].limit_down", f"{s.get('limit_down', 0)} 家")
            add(f"rotation.weak[{i}].main_net_yi", f"{s.get('main_net_yi', 0):+.2f} 亿元")
        add("rotation.spread", f"{rot.get('spread', 0):+.2f}pct")
        add("rotation.switching", "是" if rot.get("switching") else "否")

    for s in (snap.get("market_emotion_leaders") or [])[:3]:
        code = s.get("code", "")
        add(f"market_emotion_leaders[{code}].chg", f"{s.get('chg', 0):+.2f}%")
        add(f"market_emotion_leaders[{code}].boards", f"{s.get('boards', 0)} 连板")
    for s in (snap.get("active_amount_leaders")
              or snap.get("leaders") or [])[:3]:
        code = s.get("code", "")
        add(f"active_amount_leaders[{code}].chg", f"{s.get('chg', 0):+.2f}%")
        add(f"active_amount_leaders[{code}].main_net_yi",
            f"{s.get('main_net_yi', 0):+.2f} 亿元")

    return facts, paths


def build_allowed_numbers(facts: list[str]) -> set[str]:
    allowed: set[str] = set(_SMALL_INTS)
    for f in facts:
        for tok in _tokens(f):
            allowed |= _variants(tok)
    return allowed


def check_evidence_refs(refs: list[str], allowed_paths: set[str]) -> tuple[bool, list[str]]:
    """evidence_refs 必须落在事实表的路径集合里（前缀匹配允许 ``a[0]`` 变体）。"""
    bad: list[str] = []
    for r in refs:
        r = str(r or "").strip()
        if not r:
            bad.append("(empty)")
            continue
        if r in allowed_paths:
            continue
        # 允许路径末段是索引变体，如 rotation.strong[0] → rotation.strong[0].chg
        if any(p.startswith(r) for p in allowed_paths):
            continue
        bad.append(r)
    return (not bad), bad


def check_numbers(text: str, allowed: set[str]) -> tuple[bool, list[str]]:
    bad = [t for t in _tokens(text)
           if t not in allowed and not _variants(t).intersection(allowed)]
    return (not bad), sorted(set(bad))


class RotationAnalyst:
    """跨板块因果串联（LLM 只产出观察，不产出结论）。"""

    def __init__(self, provider: LLMProvider | None = None, cfg=None) -> None:
        self.cfg = cfg or settings_store.effective()
        self.provider = provider or build_provider(self.cfg)
        self._cache: dict[str, tuple[float, dict]] = {}

    def enabled(self) -> bool:
        return self.provider.name != "offline"

    def analyze(self, snap: dict, cards: list[dict] | None = None) -> dict:
        """返回 ``{"ok": bool, "observations": [...], "meta": {...}}``。永不抛异常。"""
        meta: dict[str, Any] = {
            "provider": self.provider.name,
            "model": getattr(self.provider, "model", ""),
            "prompt_id": PROMPT_ID,
            "prompt_version": PROMPT_VERSION,
            "cached": False,
        }
        if not self.enabled():
            meta["reason"] = "offline"
            return {"ok": False, "observations": [], "meta": meta}

        facts, allowed_paths = build_rotation_facts(snap)
        verdicts = [{"id": c.get("id"), "title": c.get("title"),
                     "stance": c.get("stance"), "confidence": c.get("confidence")}
                    for c in (cards or [])[:5]]
        # 问题3（D7-29）：把历史记忆作为参考注入——让模型知道
        # 「上次类似形态后来怎么走的」「这个主题我们的判定准不准」。
        try:
            from kagent.live.memory_mirror import mirror_prompt_text
            history = mirror_prompt_text()
        except Exception:  # noqa: BLE001 - 记忆缺失不影响分析
            history = "（历史不可用）"
        budget = resolve_output_budget(
            self.cfg, model=str(getattr(self.provider, "model", "") or ""), minimum=800)
        prompt = USER_TEMPLATE.format(
            facts="\n".join(f"- {f}" for f in facts),
            verdicts=json.dumps(verdicts, ensure_ascii=False, indent=1),
            history=history,
        )
        key = hashlib.sha256(
            f"{PROMPT_ID}@{PROMPT_VERSION}:{snap.get('as_of')}:"
            f"{getattr(self.provider, 'model', '')}:{prompt}".encode()
        ).hexdigest()
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < getattr(settings, "llm_cache_ttl_seconds", 3600):
            return {**hit[1], "meta": {**hit[1]["meta"], **meta, "cached": True}}

        try:
            res = self.provider.complete(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": prompt}],
                temperature=getattr(self.cfg, "llm_temperature", 0.2),
                max_tokens=budget,
                json_mode=True,
            )
        except ProviderError as exc:
            meta["reason"] = f"provider_error: {exc}"
            return {"ok": False, "observations": [], "meta": meta}

        # 空返回重试（deepseek-flash 偶发，与 max_tokens 无关）
        for _retry in range(2):
            if (res.text or "").strip():
                break
            time.sleep(2.0)
            try:
                res = self.provider.complete(
                    [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": prompt}],
                    temperature=getattr(self.cfg, "llm_temperature", 0.2),
                    max_tokens=budget,
                    json_mode=True,
                )
            except ProviderError as exc:
                meta["reason"] = f"provider_error: {exc}"
                return {"ok": False, "observations": [], "meta": meta}
            meta["retried"] = int(meta.get("retried") or 0) + 1

        meta.update({"model": res.model, "latency_ms": res.latency_ms})
        if not (res.text or "").strip():
            meta["reason"] = "provider_empty: 模型返回空内容（已重试）"
            return {"ok": False, "observations": [], "meta": meta}
        ok, obs, reason = self._validate(res.text, allowed_paths, facts)
        if not ok and reason.startswith("schema: 输出不是 JSON"):
            # 偶发格式问题（``` 围栏 / 前后解释文字）：抢救一次再判
            from kagent.live.narrator import _salvage_json
            salvaged = _salvage_json(res.text)
            if salvaged is not None:
                ok, obs, reason = self._validate(salvaged, allowed_paths, facts)
        if not ok:
            meta["reason"] = reason
            return {"ok": False, "observations": [], "meta": meta}

        out = {"ok": True, "observations": obs, "meta": meta}
        self._cache[key] = (time.time(), out)
        return out

    def _validate(self, raw: str, allowed_paths: set[str],
                  facts: list[str]) -> tuple[bool, list[dict], str]:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return False, [], "schema: 输出不是 JSON"
        items = data.get("observations") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return False, [], "schema: 缺少 observations 数组"
        if len(items) > MAX_OBS:
            return False, [], f"schema: observations 超过 {MAX_OBS} 条"

        allowed_nums = build_allowed_numbers(facts)
        out: list[dict] = []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return False, [], "schema: 数组元素不是对象"
            pattern = str(item.get("pattern") or "").strip().upper()
            if pattern not in PATTERNS:
                return False, [], f"schema: pattern {pattern!r} 不在枚举 {PATTERNS}"
            text = str(item.get("text") or "").strip().replace("\n", " ")
            falsify = str(item.get("falsify") or "").strip().replace("\n", " ")
            if not text or not falsify:
                return False, [], f"schema: 第 {i + 1} 条缺 text/falsify"
            if len(text) > TEXT_LIMIT:
                return False, [], f"length: text {len(text)} > {TEXT_LIMIT}"
            if len(falsify) > FALSIFY_LIMIT:
                return False, [], f"length: falsify {len(falsify)} > {FALSIFY_LIMIT}"
            refs = item.get("evidence_refs")
            if not isinstance(refs, list) or not refs:
                return False, [], f"schema: 第 {i + 1} 条缺 evidence_refs"
            ok_refs, bad_refs = check_evidence_refs(refs, allowed_paths)
            if not ok_refs:
                return False, [], f"evidence: 引用不存在的字段 {bad_refs[:4]}"
            ok_w, bad_w = check_forbidden_words(f"{text} {falsify}")
            if not ok_w:
                return False, [], bad_w
            ok_n, bad_n = check_numbers(f"{text} {falsify}", allowed_nums)
            if not ok_n:
                return False, [], f"numbers: 事实表里没有这些数字 {bad_n[:6]}"
            try:
                conf = float(item.get("confidence", 0.5))
            except (TypeError, ValueError):
                return False, [], f"schema: 第 {i + 1} 条 confidence 不是数字"
            out.append({
                "pattern": pattern,
                "text": text,
                "evidence_refs": [str(r).strip() for r in refs],
                "falsify": falsify,
                "confidence": round(max(0.0, min(1.0, conf)), 3),
            })
        return True, out, ""


_analyst: RotationAnalyst | None = None


def get_rotation_analyst() -> RotationAnalyst:
    global _analyst
    if _analyst is None:
        _analyst = RotationAnalyst()
    return _analyst


def reset_rotation_analyst() -> None:
    """LLM 配置热切换后丢弃旧单例（含旧 provider 与预算快照）。"""
    global _analyst
    _analyst = None
