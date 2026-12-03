"""D11-08 收尾：让 ``live/api.py`` 保留 ``_analyst`` 这个可写属性，并与 api_state 同步。

## 为什么需要单独一步

``_analyst`` 会被两处改写：生产里 LLM 配置热切换时重建，测试里
``monkeypatch.setattr(live_api, "_analyst", Fake)`` 注入。而拆出去的子模块读的是
``api_state.get_analyst()``，二者必须一致。

## 关键坑（值得记住）

**不要**用 ``new_mod.__dict__ = old_mod.__dict__`` 或 ``new_mod.__dict__.update(...)``
来「包装」模块——函数对象的 ``__globals__`` 在 ``def`` 那一刻就绑定了**当时的模块 dict**。
换成一个新的模块对象后，函数运行时解析的仍是旧 dict，
``monkeypatch.setattr(module, name, value)`` 会「看起来成功、函数却读不到」。
这类失效不会报错，只会让测试默默测到旧实现。

正确做法：**就地改变模块对象的类型**（``sys.modules[__name__].__class__ = Xxx``），
``__dict__`` 原封不动，于是函数全局、monkeypatch、子模块三方看到的都是同一份。
"""

from __future__ import annotations

import pathlib

API = pathlib.Path(__file__).resolve().parents[1] / "kagent" / "live" / "api.py"

PROXY = '''

# ---------------------------------------------------------------- 模块级代理（D11-08）
# 拆分后 ``_analyst`` 的实体在 ``api_state``。为了不破坏
# ``monkeypatch.setattr(live_api, "_analyst", Fake)`` 这类既有注入，把**模块对象的
# 类型**就地换成一个转发子类（注意：不是新建模块对象，否则函数 __globals__ 会失联）。
class _LiveApiModule(types.ModuleType):
    _FORWARD = ("_analyst",)

    def __getattr__(self, name):
        if name in self._FORWARD:
            return getattr(api_state, name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in self._FORWARD:
            setattr(api_state, name, value)
            return
        super().__setattr__(name, value)


if not isinstance(sys.modules[__name__], _LiveApiModule):
    sys.modules[__name__].__class__ = _LiveApiModule
'''


def main() -> None:
    src = API.read_text(encoding="utf-8")
    if "class _LiveApiModule" not in src:
        if "\nimport types\n" not in src:
            src = src.replace("import threading\n", "import sys\nimport threading\nimport types\n", 1)
        src = src.rstrip("\n") + "\n" + PROXY
    if "from kagent.live import api_state" not in src:
        src = src.replace("from kagent.live.api_state import (",
                          "from kagent.live import api_state\nfrom kagent.live.api_state import (", 1)
    API.write_text(src, encoding="utf-8")
    print("ok")


if __name__ == "__main__":
    main()