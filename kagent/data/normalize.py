"""数据归一化（plan §3.2 + AUDIT B6/A1）。

纯函数，无副作用，供 ``DataAdapter`` 在 live / fixture 通路上统一调用。

- ``bare(code)``：剥掉 opentdx 不认的行情前缀（``SH``/``SZ``/``BJ``）。
  opentdx 0.2.4 只认裸代码，传 ``"SH600519"`` 会**静默返回空**（B6 根因）。
- ``market_of(code)``：前缀判市场（``SH``→``SH`` 等），供 ``MARKET`` 枚举构造。
- ``to_str(value)``：把 ``datetime``/``time`` 归一化为 ``str``，避免 pydantic
  构造契约对象时 ``ValidationError``（B6 类型 bug）。
- ``norm_*``：逐字段显式映射 + 缺必填字段抛 ``SchemaMismatchError``
  （B6：不再静默 0 兜底）。
"""

from __future__ import annotations

import datetime as _dt

# opentdx 0.2.4 不认的前缀（market 枚举本身已正确传入，此处只管裸代码）
_PREFIXES = ("SH", "SZ", "BJ")


class SchemaMismatchError(ValueError):
    """契约字段缺失/类型不符（B6：不再静默 0 兜底）。"""


def bare(code: str) -> str:
    """剥掉行情市场前缀，返回裸代码（``SH600519`` → ``600519``）。

    大小写不敏感：``sh600519``、``Sh600519`` 均可。非前缀原样返回。
    """
    if not code:
        return ""
    up = code.upper()
    for p in _PREFIXES:
        if up.startswith(p) and len(code) > len(p):
            return code[len(p):]
    return code


def market_of(code: str) -> str:
    """前缀判市场：``SH``→``SH``、``SZ``→``SZ``、``BJ``→``BJ``；无前缀返回 ``''``。

    与 ``bare()`` 配对：``bare(market_of(code))`` 先判市场再取裸码。
    """
    up = code.upper()
    for p in _PREFIXES:
        if up.startswith(p) and len(code) > len(p):
            return p
    return ""


def market_of_code(code: str) -> str:
    """判定代码所属市场（``SH`` / ``SZ`` / ``BJ``），支持裸 6 位与常见前缀写法。

    与 :func:`market_of` 的区别：后者只认显式前缀；本函数按证券代码规则补齐
    裸代码。**ETF/LOF 必须覆盖**：沪市基金 5xxxxx、深市基金 1xxxxx 不是股票
    的 6/0/3 开头规则。北交所 92xxxx 要先于沪市 9 开头判断。
    """
    raw = str(code or "").strip().upper()
    if not raw:
        return ""
    parts = raw.split(".")
    if len(parts) == 3 and parts[0] == "CN" and parts[1] in _PREFIXES and parts[2].isdigit():
        return parts[1]
    if len(parts) == 2 and parts[0].isdigit() and parts[1] in _PREFIXES:
        return parts[1]
    for p in _PREFIXES:
        if raw.startswith(p):
            raw = raw[len(p):].lstrip(".")
            break
    if len(raw) == 6 and raw.isdigit():
        if raw.startswith(("4", "8", "92")):
            return "BJ"
        if raw.startswith(("6", "90", "5")):
            return "SH"
        return "SZ"
    return ""


def to_str(value) -> str:
    """把 ``datetime``/``time``/``str``/``date`` 归一化为 ``str``。

    - ``datetime`` → ``"%Y-%m-%d %H:%M:%S"``
    - ``date`` → ``"%Y-%m-%d"``
    - ``time`` → ``"%H:%M:%S"``
    - ``str`` 原样返回
    其余类型 str() 兜底（不抛），避免契约构造时 ValidationError。
    """
    if isinstance(value, str):
        return value
    if isinstance(value, _dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, _dt.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, _dt.date):
        return value.strftime("%Y-%m-%d")
    return str(value)


def _opt_float(v) -> float | None:
    """可选浮点：None → None，否则 float()（不合法抛 ValueError）。"""
    if v is None:
        return None
    return float(v)


def _require(raw: dict, fields: tuple[str, ...]) -> None:
    """B6：缺任一必填字段抛 SchemaMismatchError（不再静默兜底）。"""
    missing = [f for f in fields if raw.get(f) is None]
    if missing:
        raise SchemaMismatchError(f"缺必填字段 {missing}（原始={ {k: raw.get(k) for k in fields} }")


# ---------- 逐字段归一化（plan A1 步骤 3/5）----------


def norm_kline(raw: dict):
    """opentdx K 线原始 dict → KlinePoint（B6：逐字段显式映射）。"""
    from kagent.contracts.market import KlinePoint

    _require(raw, ("datetime", "open", "high", "low", "close", "vol", "amount"))
    p = dict(raw)
    p["datetime"] = to_str(p["datetime"])
    p["turnover"] = _opt_float(p.get("turnover"))
    return KlinePoint(**p)


def norm_tick(raw: dict):
    """opentdx 分时原始 dict → IntradayPoint。"""
    from kagent.contracts.market import IntradayPoint

    _require(raw, ("time", "price", "avg", "vol"))
    p = dict(raw)
    p["time"] = to_str(p["time"])
    return IntradayPoint(**p)


def norm_auction(raw: dict):
    """opentdx 竞价原始 dict → AuctionPoint。"""
    from kagent.contracts.market import AuctionPoint

    _require(raw, ("time", "price", "matched", "unmatched"))
    p = dict(raw)
    p["time"] = to_str(p["time"])
    return AuctionPoint(**p)


def norm_belong_board(raw: dict):
    """opentdx 所属板块原始 dict → BelongBoard。"""
    from kagent.contracts.market import BelongBoard

    _require(raw, ("board_symbol", "board_name"))
    return BelongBoard(**raw)


def norm_symbol_info(raw: dict) -> dict:
    """个股简要特征归一化（plan A1 步骤 5）：派生 ``change_pct``。

    优先级：显式 ``change_pct`` > 由 ``close``/``pre_close`` 派生 > 0.0。
    ``get_flow_divergence`` 依赖 ``change_pct``。
    """
    out = dict(raw)
    if out.get("change_pct") is None and out.get("close") is not None:
        pre = out.get("pre_close") or 0.0
        out["change_pct"] = round((out["close"] - pre) / pre * 100, 2) if pre else 0.0
    return out


def norm_capital_flow(raw: dict):
    """资金流归一化（plan A1 步骤 4）：English / 中文键均可。

    opentdx live 响应用中文键（今日主力净流入等），fixture 用 ``*_net_amount``。
    键缺失 → 该字段 ``None`` 且 ``quality=degraded``（不抛）。
    """
    from kagent.contracts.market import CapitalFlow

    # English（fixture 契约样本）
    if "main_net_amount" in raw:
        return CapitalFlow(
            main_net=raw.get("main_net_amount"),
            super_large_net=raw.get("super_large_net_amount"),
            large_net=raw.get("large_net_amount"),
            medium_net=raw.get("medium_net_amount"),
            small_net=raw.get("small_net_amount"),
            main_net_ratio=raw.get("main_net_ratio"),
        )
    # Chinese（live，best-effort；无样本时按 key 子串兜底）
    cn_map = {
        "今日主力净流入": "main_net",
        "今日超大单净流入": "super_large_net",
        "今日大单净流入": "large_net",
        "今日中单净流入": "medium_net",
        "今日小单净流入": "small_net",
        "主力净占比": "main_net_ratio",
    }
    out: dict = {}
    for cn, field in cn_map.items():
        if cn in raw:
            out[field] = raw[cn]
    return CapitalFlow(**out)
