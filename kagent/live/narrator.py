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
from kagent.llm.providers import (
    LLMProvider,
    ProviderError,
    _is_reasoning_model,
    build_provider,
    classify_failure,
    describe,
)
from kagent.llm.validation import check_forbidden_words

PROMPT_ID = "P_JUDGE_02"
PROMPT_VERSION = "v1.0"

# 叙述一次的**最低**输出预算。
# 5 张卡 × 5 个文本字段 ≈ 1.8~2.2k token，实测 900 必然截断
# （返回半截 JSON → "输出不是 JSON" → 降级模板）。
# 用户可能在 UI 里把 max_tokens 配小了，这里设下限兜住，避免静默失效。
MIN_OUTPUT_TOKENS = 3000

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

[历史镜]（过去的判断与结果，供你判断"这次与上次的异同"；其中数字不属于事实表，
          不得原样引用，只用于语气与上下文）
{history}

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
# 旧集合把 0–100 的一大批整数都当“通用词”放行，实测涨停 29 家、成交 71 亿
# 这类未出现在事实表的断言可直接穿过。只保留真正的结构性小数字（0–5、
# 10 档），“20 家/60 家/85%”必须来自事实表或能被严格推导。
SMALL_INTS = {str(i) for i in range(0, 6)} | {"10"}

_NUM = re.compile(r"\d+(?:\.\d+)?")
# 语境上限：某些关键词后面的数字天然有量级上限，
# 超出即判编造（「涨停 9999 家」不可能真实）。单位 → 上限。
_CONTEXT_LIMIT = [
    (re.compile(r"(涨停|跌停|家数?|高开家数|炸板)"), 1500, "涨停/跌停家数"),
    (re.compile(r"(只|只票|家)"), 6000, "个股计数"),
    (re.compile(r"(偏离\s*MA|MA20|均线)"), 100, "均线偏离"),
    (re.compile(r"(倍|量能倍数)"), 20, "倍数"),
    (re.compile(r"(高开|涨幅|跌幅|涨跌)"), 100, "涨跌幅"),
]
# 日期/时间不算「数据断言」，先剔除再抽数字（否则 09:45 会被当成 9 和 45）
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
# 日期：`\b` 依赖 ASCII 词边界，而中文语境下「2026-06-17：」的 `：` 是**非 ASCII**，
# `\b` 不生效 → 整段日期没被剔除，年份 2026 被当成一个"数据断言"→ 被判编造。
# 这是实测踩到的：喂入【历史判定】段（每条以 `2026-06-17：…` 开头）后，
# 校验直接报「数字不在事实表内（疑似编造）：2026」，整条分析被降级。
# 修法：不依赖 `\b`，改为非数字边界断言。
_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
# 连写日期：同样不能用 \b（中文紧邻时会失效）
_DATE_COMPACT = re.compile(r"(?<!\d)(?:19|20)\d{6}(?!\d)")
_CARD_ID = re.compile(r"J-\d{8}-\d{2}")

# 单独的年份（如「2026」）在中文语境里常来自日期残留，不该当数据断言。
# 四个数字且在 19xx/20xx 区间 → 视为年份标识符。
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


def _tokens(text: str) -> set[str]:
    """抽出「数据断言」里的数字。

    剔除标识符：时间、日期、8 位连写日期、卡片编号。
    （股票代码保留在 ``allowed`` 里——模型引用真实代码是合法的，
     但它**不进派生池**，见 ``_derive_tokens``。）
    """
    cleaned = _CARD_ID.sub(" ", text or "")
    cleaned = _TIME.sub(" ", cleaned)
    cleaned = _DATE.sub(" ", cleaned)
    cleaned = _DATE_COMPACT.sub(" ", cleaned)
    cleaned = _YEAR.sub(" ", cleaned)
    # 股票代码是**标识符**，不是数据断言。
    # 引用【历史判定】时必然出现代码（"2026-06-17：600487 …"），
    # 不剔除会把 600487 判成"编造的数字"→ 整条分析降级。
    cleaned = _CODE.sub(" ", cleaned)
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
    amount_leaders = snap.get("active_amount_leaders") or snap.get("leaders") or []
    from kagent.live import roles as role_rules

    market_leaders = role_rules.resolve_market_leaders(snap)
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
        f"结构参考（RuleEngine，仅参考，不是动作）：{snap['structure']['type']}",
    ]
    for h in hot[:4]:
        facts.append(f"概念「{h['name']}」涨停 {h['limit_ups']} 家，强势股共现 {h['count']} 只")
    for s in market_leaders[:4]:
        facts.append(
            f"市场情绪龙头 {s['name']}（{s['code']}）{s['chg']:+.2f}%，"
            f"{s.get('boards', 0)} 连板，成交 {float(s.get('amount_yi') or 0):.2f} 亿元"
        )
    for s in amount_leaders[:4]:
        facts.append(
            f"成交额活跃股 {s['name']}（{s['code']}）{s['chg']:+.2f}%，成交 {s['amount_yi']:.2f} 亿元，"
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


_DIRECTION_WORDS: dict[tuple[int, str], tuple[str, ...]] = {
    (1, "bull"): ("抱团", "强", "主升", "进攻", "延续"),
    (1, "bear"): ("转弱", "走弱", "弱", "防守", "退潮"),
    (1, "neutral"): ("不明", "中性", "震荡", "分歧", "均衡", "待确认", "无方向"),
    (2, "overheat"): ("过热", "高潮", "拥挤", "亢奋", "沸"),
    (2, "ebb"): ("退潮", "退", "弱", "冰", "风险"),
    (2, "neutral"): ("中性", "平衡", "震荡", "正常", "不极端", "平稳"),
    (3, "expand"): ("放量", "扩张", "增量", "量能升"),
    (3, "contract"): ("缩量", "收缩", "减量", "量能降"),
    (3, "flat"): ("持平", "平稳", "平量", "稳定"),
    (4, "small"): ("小盘", "科技", "弹性", "成长"),
    (4, "large"): ("权重", "大盘", "抗跌", "价值"),
    (4, "balance"): ("均衡", "平衡", "风格", "中性", "无明显", "未定", "未偏向", "震荡"),
    (5, "rotation"): ("轮动", "切换"),
    (5, "differentiation"): ("分化", "结构"),
}


def _direction_conflict(card: dict, fields: dict[str, str]) -> str:
    """LLM 只能改写语气/证据，不能把模板的结论方向改反。

    数字校验只保证“数字是真的”，不保证“结论是真的”：把“主线转弱”
    改写成“主线抱团”同样能通过 schema、字数、禁词、数字白名单。这里按
    card 的确定性分支检查标题是否仍含同方向词；不是语义 NLI，但能拦住
    “方向相反却被采信”的典型改写。
    """
    from kagent.live.verify import _hypothesis_key

    key = _hypothesis_key(card)
    try:
        seq_s, branch = key.split(":", 1)
        words = _DIRECTION_WORDS.get((int(seq_s), branch))
    except (TypeError, ValueError):
        words = None
    if not words:
        return ""
    title = str(fields.get("title") or "")
    if not any(w in title for w in words):
        return (f"标题「{title}」未保留模板方向「{card.get('title')}」"
                f"（应为 {branch}）")
    return ""


def _salvage_json(raw: str) -> str | None:
    """从模型输出里抢救 JSON：去 ``` 围栏、截取最外层 {...}。

    只处理**格式问题**，不修改任何内容；抢救失败返回 None（仍按失败处理）。
    注意：**截断**（输出被 max_tokens 砍断）救不回来——那种情况需要提高
    ``llm_max_output_tokens``，见 config.py 的说明。
    """
    if not raw:
        return None
    text = raw.strip()
    # 1) markdown 围栏
    if "```" in text:
        for chunk in text.split("```"):
            chunk = chunk.strip()
            if chunk.startswith("json"):
                chunk = chunk[4:].strip()
            if chunk.startswith("{"):
                text = chunk
                break
    # 2) 截取最外层大括号
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return text[start:end + 1]
    return None


def looks_truncated(raw: str) -> bool:
    """判断输出是否被 max_tokens 截断（JSON 不完整且末尾没有闭合括号）。

    ## 为什么不能只看"是否以 { 开头"

    旧实现要求 ``raw.strip().startswith("{")``，于是模型用 markdown 围栏输出时：

        ```json
        {"action": "watch", "confide      ← 被截断

    开头是 ``` 而不是 {，判定失败 → 这个"被截断"的样本被归类成「输出不是 JSON」。
    而这两类失败的处置**完全相反**（截断要加预算，格式问题才改提示词），
    误分类直接把排查方向带偏。所以这里先剥掉围栏/前后说明，再看有没有 JSON 结构。

    判定很保守：只认"看起来像 JSON 但括号没闭合"。宁可漏报（当成格式问题），
    也不要把一段正常文字误报成截断。
    """
    if not raw:
        return False
    t = raw.strip()
    # 去掉 markdown 围栏（保留围栏里的内容）
    if "```" in t:
        chunks = [c.strip() for c in t.split("```") if c.strip()]
        if chunks:
            chunk = chunks[0]
            if chunk.lower().startswith("json"):
                chunk = chunk[4:].strip()
            if chunk[:1] in "{[":
                t = chunk
    # 从第一个 { / [ 开始找 JSON 结构（允许前面有"分析如下："这类废话）
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
    if start < 0:
        return False
    body = t[start:].rstrip()
    if not body:
        return False
    head = body[0]
    tail = {"{": "}", "[": "]"}[head]
    return not body.endswith(tail)


def _history_text() -> str:
    """问题3：历史记忆文本（失败一律降级为空，绝不影响叙述）。"""
    try:
        from kagent.live.memory_mirror import mirror_prompt_text
        return mirror_prompt_text()
    except Exception:  # noqa: BLE001
        return "（暂无历史记录）"


# 个股观点注入上限：只取最近的几条，防止把叙述 prompt 撑爆
MAX_STOCK_VIEWS = 3


def _stock_views_text(max_items: int = MAX_STOCK_VIEWS) -> str:
    """当日个股分析摘要（回灌点③）。

    选择依据：**结论最"需要被全局叙述注意到"的那几条**——
    优先 buy/sell（有方向），其次 confidence 高的。
    失败一律返回空串：叙述绝不能因为个股记忆坏掉而整体降级。
    """
    try:
        from kagent.live import stock_memory

        rows = [r for r in stock_memory.tail(60)
                if str(r.get("action") or "") in ("buy", "sell", "avoid")]
        if not rows:
            return ""
        rank = {"sell": 3, "buy": 3, "avoid": 2}
        rows.sort(key=lambda r: (rank.get(str(r.get("action")), 1),
                                 float(r.get("confidence") or 0)), reverse=True)
        lines = []
        for r in rows[:max_items]:
            lines.append(
                f"- {r.get('name') or r.get('code')}（{r.get('code')}）"
                f"结论 {r.get('action')}，置信 {float(r.get('confidence') or 0):.2f}："
                f"{str(r.get('reason') or '')[:80]}")
        return "\n".join(lines)
    except Exception:  # noqa: BLE001
        return ""


def check_numbers(texts: list[str], allowed: set[str],
                  facts: list[str] | None = None,
                  derive_tol: float = 0.05) -> tuple[bool, list[str]]:
    """数字白名单校验：只拦**编造**，放过**派生**。

    实测教训（2026-12-02）：模型写出「价差 17.07pct」，而事实表里是 +17.13
    （同一指标在不同时刻的读数）。模型只是**自己算了个派生值**，
    却被判成编造，整批叙述作废 → 用户看到的就是「配了 LLM 却总走模板」。

    现在两级放行：
    1. 直接命中事实表数字（原有逻辑）；
    2. **由事实表数字派生得出**：两个数之差 / 之和 / 整数倍（见 ``_is_derived``）。
    仍不在上述范围内 → 判定编造，拦截。

    :param facts: 事实表原文；给出时才能做派生放行（否则退回严格模式）
    """
    allowed = set(allowed)
    derive_pool: list[float] = []
    if facts:
        for f in facts:
            for tok in _derive_tokens(f):    # 注意：剔除代码/日期等标识符
                try:
                    derive_pool.append(float(tok))
                except ValueError:
                    pass
        derive_pool = derive_pool[:120]      # 控制组合规模

    bad: list[str] = []
    for t in texts:
        for tok in _tokens(t):
            if tok in allowed or _variants(tok).intersection(allowed):
                continue
            # 语境量级护栏：即便能"凑"出来，超过该语境的合理上限也算编造
            if _over_context_limit(t, tok):
                bad.append(tok)
                continue
            if derive_pool and _is_derived(tok, derive_pool, derive_tol):
                continue
            bad.append(tok)
    return (not bad), sorted(set(bad))


def _over_context_limit(text: str, tok: str) -> bool:
    """数字是否超出其**语境关键词**的合理上限（「涨停 9999 家」→ 拦截）。"""
    try:
        v = abs(float(tok))
    except ValueError:
        return False
    # 只看该数字前后 8 个字符的语境
    idx = text.find(tok)
    if idx < 0:
        return False
    window = text[max(0, idx - 8): idx + len(tok) + 4]
    for pattern, limit, _name in _CONTEXT_LIMIT:
        if pattern.search(window):
            return v > limit
    return False


# 股票代码（600519 / 300502 / 002281 / 920685 …）与板块代码属于标识符，非数据
_CODE = re.compile(r"(?<!\d)(?:60|00|30|68|8[0-9]|4[0-9]|92)\d{4}(?!\d)")


def _derive_tokens(text: str) -> set[str]:
    """派生池专用取数：先剔除代码/日期/时间，再做数字抽取。"""
    cleaned = _CODE.sub(" ", text or "")
    cleaned = _CARD_ID.sub(" ", cleaned)
    cleaned = _TIME.sub(" ", cleaned)
    cleaned = _DATE.sub(" ", cleaned)
    cleaned = _DATE_COMPACT.sub(" ", cleaned)
    return set(_NUM.findall(cleaned.replace(",", "")))


def _is_derived(tok: str, pool: list[float], tol: float) -> bool:
    """判断数值能否由事实表里的数**算出来**（差/和/倍数）。

    严格约束（防「凑数」）：
    1. 只允许 **1~2 项** 的差/和/整数倍，不做三项以上组合；
    2. 派生结果的绝对值必须 **≤ 事实表数值的量级上限**（max(|pool|) × 1.5）。
       这条是关键：`9999` 能靠 `9948 + 51` 之类的偶然组合命中，
       但它远超事实表任何数值的量级，真实盘面数据不会出现，直接拒绝。
    3. 只认整数倍与常见折扣，不做任意商的匹配。
    """
    try:
        v = float(tok)
    except ValueError:
        return False
    if not pool:
        return False
    # 约束 2：量级护栏（编造的大数在这里被挡住）
    magnitude = max(abs(x) for x in pool) * 1.5 + 1.0
    if abs(v) > magnitude:
        return False

    # 容差：只该覆盖**两位小数舍入**，不该随数值线性放大。
    # 原式 ``max(|v|,1)*tol + 0.011`` 在 v=88.88、tol=0.05 时给出 ±4.455，
    # 相当于允许 5% 偏差——事实表里只要有几十个数，任意数字都能"凑"上一个组合
    # （实测 88.88 被 (516.15-428.0) 等十余组命中）。这正是"白名单形同虚设"的来源。
    # 现在：绝对误差 0.011 覆盖舍入；相对误差按 tol 但**封顶 1%**，
    # 让大数也不至于有 ±4 的空间。
    span = min(max(abs(v), 1.0) * tol, abs(v) * 0.01) + 0.011
    for i, a in enumerate(pool):
        if abs(a - v) <= span or abs(a + v) <= span:   # 与某个事实值相同/相反
            return True
        for b in pool[i + 1:i + 60]:
            if abs((a - b) - v) <= span:       # 价差 / 增减
                return True
            if abs((b - a) - v) <= span:
                return True
            if abs((a + b) - v) <= span:       # 求和 / 合计
                return True
    # 整数倍 / 常见折扣（极严，只认干净的比例）
    for a in pool:
        if not a:
            continue
        for b in pool:
            if not b:
                continue
            q = a / b
            if abs(q - round(q)) < 1e-9 and abs(round(q) - v) < 0.011:
                return True
            for nice in (0.5, 0.25, 0.1, 0.2, 0.75):
                if abs(q - nice) < 1e-9 and abs(nice - v) < 0.011:
                    return True

    # ---- 百分比 / 比率类推算（v2 新增，单票分析必需）----
    # 盘面分析里最高频的推论是「A 比 B 高/低 X%」「现价距某位 X%」。
    # 原实现只认差/和/整数倍，(a-b)/b*100 这种**最普通的百分比**反被当成编造
    # （实测：模型说"距筹码峰 14.4%"直接被拦）。
    #
    # 护栏（宁可漏放，不可放过编造）：
    # - 只认 (a-b)/b*100 与 (b-a)/b*100，**不认 a/b*100**——
    #   后者让任意两数之比都能凑出一个 0~100 的百分数，实测把一个编造的
    #   88.88 通过 1330.13/1462.48*100=90.95 放行了（容差内误判）。
    # - 容差收紧到 span（原来用 span*2，等于给凑数留了双倍空间）。
    if abs(v) <= 300:
        small = [x for x in pool if 0 < abs(x) < 1e6][:60]
        for i, a in enumerate(small):
            for b in small[i + 1:]:
                for num, den in ((a - b, b), (b - a, b)):
                    if abs(num / den * 100 - v) <= span:
                        return True
    return False


class JudgementNarrator:
    """判断卡叙述器：给模板卡补充 LLM 文本；失败即回退。

    频率控制（D7-16，**等待式**限流）：
    - **最小间隔**：任意两次真实调用之间 ≥ ``llm_narrator_min_interval_s``（默认 60s）；
      不足时**阻塞等待**到点再调用，而不是直接拒绝；
    - **日预算**：每个自然日最多 ``llm_narrator_daily_budget`` 次（默认 40）；
      只有预算耗尽才真正拒绝（返回 ``ok=False, reason=daily_budget_exhausted``）。

    为什么改成等待式（实测教训）：盘中行情每 1~3 分钟就换一个缓存 key，
    若限流直接拒绝，新 key 每次都撞上「还有 N 秒」，表现为**永远 pending、
    永远走模板**。等待式让每次调用都真正发生，代价是该后台线程多等几十秒
    （它在独立线程里，不阻塞首屏）。
    """

    MAX_WAIT_S = 90.0      # 单次最长等待，防止线程被无限拖住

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
        """占用一次调用额度；不足最小间隔时**等待**（不退避、不记失败）。"""
        min_interval = float(getattr(settings, "llm_narrator_min_interval_s", 60))
        budget = int(getattr(settings, "llm_narrator_daily_budget", 40))
        today = date.today().isoformat()

        with self._lim_lock:
            if self._call_day != today:
                self._call_day = today
                self._calls_today = 0
            if self._calls_today >= budget:
                return False, f"daily_budget_exhausted({self._calls_today}/{budget})"
            wait = self._last_call_ts + min_interval - time.time()

        if wait > 0:
            if wait > self.MAX_WAIT_S:
                return False, f"min_interval_too_long(wait {wait:.0f}s)"
            time.sleep(min(wait, self.MAX_WAIT_S))

        with self._lim_lock:
            self._last_call_ts = time.time()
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
            history=_history_text(),
            skeleton=json.dumps(skeleton, ensure_ascii=False, indent=1),
        )
        # 回灌点③：把当天的个股分析结论带进来，避免「全局说抱团、个股说卖出」
        # 这类自相矛盾的叙述。它和[历史镜]同样**不属于事实表**，只影响语气。
        stock_view = _stock_views_text()
        if stock_view:
            prompt += f"\n\n[个股观点]（本系统今天对个别标的给出的结论，仅供你语气对齐，\n" \
                      f"          其中的数字不属于事实表，不得原样引用）\n{stock_view}"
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
                max_tokens=self._output_budget(),
                json_mode=True,
            )
            # 空返回重试：实测 deepseek-flash 会偶发返回空内容（latency 正常但 text 为空），
            # 与 max_tokens 无关、也不是格式问题，纯粹是服务端抖动。
            # 但**推理模型的空 content 不是抖动**——它每次都会把预算花在
            # reasoning_content 上（D11-28），重试只是白白再等一轮。
            for _retry in range(2):
                if (res.text or "").strip():
                    break
                if classify_failure(res) == "REASONING_ONLY":
                    break          # 重试也不会好，直接给出明确原因
                time.sleep(2.0)
                res = self.provider.complete(
                    [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": prompt}],
                    temperature=getattr(self.cfg, "llm_temperature", settings.llm_temperature),
                    max_tokens=self._output_budget(),
                    json_mode=True,
                )
                meta["retried"] = int(meta.get("retried") or 0) + 1
        except ProviderError as exc:
            meta["reason"] = f"provider_error: {exc}"
            meta["fatal"] = bool(getattr(self.cfg, "llm_strict", settings.llm_strict))
            return self._degrade(meta)

        meta.update({
            "model": res.model,
            "latency_ms": res.latency_ms,
            "finish_reason": res.finish_reason,
            "completion_tokens": res.completion_tokens,
            "reasoning_chars": len(res.reasoning_text or ""),
        })
        failure = classify_failure(res)
        if failure:
            # D11-28：把「模型到底怎么了」说清楚，而不是笼统一句「返回空内容」。
            # 实测案例：本地推理模型 max_tokens=16 也要 60s，content 为空、
            # reasoning_content 占满预算 —— 旧代码只会报 provider_empty，
            # 用户完全看不出「换模型 / 提预算 / 关思考」这三个修法中的哪一个有效。
            hint = {
                "REASONING_ONLY": (
                    "模型是推理型：把全部输出预算花在 reasoning_content 上，content 为空。"
                    "修法：①换非推理模型；②调大 llm_max_output_tokens（建议 ≥8000）；"
                    "③服务端支持时设 enable_thinking=false"),
                "TRUNCATED": (
                    "输出被 max_tokens 截断：推理模型需要远高于普通模型的预算。"
                    "修法：调大 llm_max_output_tokens"),
                "EMPTY_CONTENT": "服务端返回 200 但内容为空（已重试 2 次）。",
            }.get(failure, "")
            meta["reason"] = f"{failure.lower()}: {hint}"
            meta["failure_code"] = failure
            meta["fatal"] = bool(getattr(self.cfg, "llm_strict", settings.llm_strict))
            return self._degrade(meta)
        ok, payload, reason = self._validate(res.text, cards, facts)
        if not ok and reason.startswith("schema: 输出不是 JSON"):
            # 区分两种"不是 JSON"：
            #   ① 被 max_tokens 截断 → 给出明确原因，便于排查（提高 token 上限）
            #   ② 格式问题（``` 围栏 / 前后解释） → 抢救一次再试
            if res.truncated or looks_truncated(res.text):
                meta["reason"] = ("provider_truncated: 输出被 max_tokens 截断"
                                  "（请提高 llm_max_output_tokens）")
                meta["failure_code"] = "TRUNCATED"
                meta["fatal"] = bool(getattr(self.cfg, "llm_strict", settings.llm_strict))
                return self._degrade(meta)
            salvaged = _salvage_json(res.text)
            if salvaged is not None:
                ok, payload, reason = self._validate(salvaged, cards, facts)
                if ok:
                    meta["salvaged"] = True
        if not ok:
            meta["reason"] = reason
            meta["fatal"] = bool(getattr(self.cfg, "llm_strict", settings.llm_strict))
            return self._degrade(meta)

        out = {"ok": True, "cards": payload, "meta": meta}
        self._cache[key] = (time.time(), out)
        return out

    def _output_budget(self) -> int:
        """本次调用的输出预算。

        D11-28：推理模型的思考过程会吃掉大部分预算，3000 往往连 thinking 都不够。
        推理型自动 ×2.5（下限 8000），普通模型保持原有下限 3000。
        """
        base = max(MIN_OUTPUT_TOKENS,
                   int(getattr(self.cfg, "llm_max_output_tokens",
                               settings.llm_max_output_tokens)))
        mode = str(getattr(self.cfg, "llm_reasoning_mode", "auto") or "auto").lower()
        model = str(getattr(self.provider, "model", "") or "")
        reasoning = (mode == "on") or (mode == "auto" and _is_reasoning_model(model))
        return max(base, 8000) if reasoning else base

    @staticmethod
    def _degrade(meta: dict) -> dict:
        """降级为规则模板，并把「是否致命」写进 meta（strict 模式下为致命）。"""
        return {"ok": False, "cards": {}, "meta": meta}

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
            conflict = _direction_conflict(by_id[jid], fields)
            if conflict:
                return False, {}, f"direction: {jid} {conflict}"

        missing = set(by_id) - set(out)
        if missing:
            return False, {}, f"schema: 缺判断卡 {sorted(missing)}"

        joined = "\n".join(v for f in out.values() for v in f.values())
        ok, bad = check_forbidden_words(joined)
        if not ok:
            return False, {}, bad
        ok, bad_nums = check_numbers(list(joined.split("\n")), build_allowed_numbers(facts),
                                     facts=facts)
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
