"""数据归一化（plan §3.2 + AUDIT B6/A1/A2/A3）。

纯函数，无副作用，供 ``DataAdapter`` 在 live 通路上统一调用：

- ``bare(code)``：剥掉 opentdx 不认的行情前缀（``SH``/``SZ``/``BJ``）。
  opentdx 0.2.4 只认裸代码，传 ``"SH600519"`` 会**静默返回空**（B6 根因）。
- ``to_str(value)``：把 ``datetime``/``time`` 归一化为 ``str``，避免 pydantic
  构造契约对象时 ``ValidationError``（B6 类型 bug）。
"""

from __future__ import annotations

import datetime as _dt

# opentdx 0.2.4 不认的前缀（market 枚举本身已正确传入，此处只管裸代码）
_PREFIXES = ("SH", "SZ", "BJ")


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
