"""Kagent 桌面发行版选择（local / cloud）。

现在只保留两个版本：

- ``local``：无后端桌面版。本地 agent 与 tdxview ``DataService`` 都在同一个进程里，
  不连接远端网关，LLM 接口由用户在「模型接入」里自行配置。
- ``cloud``：云端网关版。桌面只连接现有的 Sub2API / 云网关，LLM 配置由后端管控，
  本地不提供 LLM 设置入口。

解析优先级：``--edition`` 命令行参数 > ``KAGENT_EDITION`` 环境变量 > 打包目录/可执行
文件名推断（``Kagent-local`` / ``Kagent-cloud``）> 源码态默认 ``local``。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

LOCAL = "local"
CLOUD = "cloud"
# main 分支默认 local；cloud 分支的同名常量改为 cloud（构建脚本/spec 同步）。
DEFAULT_EDITION = LOCAL
EDITIONS = (LOCAL, CLOUD)
EDITION_ENV = "KAGENT_EDITION"

_ALIASES = {
    "local": LOCAL,
    "standalone": LOCAL,
    "offline": LOCAL,
    "desktop": LOCAL,
    "cloud": CLOUD,
    "gateway": CLOUD,
}


def normalize_edition(raw: str | None, *, default: str | None = None) -> str:
    """把用户输入规整成 ``local`` / ``cloud``；空值返回默认值。"""
    key = str(raw or "").strip().lower()
    if not key:
        if default is None:
            raise ValueError("edition 不能为空")
        return normalize_edition(default)
    try:
        return _ALIASES[key]
    except KeyError as exc:
        raise ValueError("edition 必须是 local 或 cloud") from exc


def _from_argv(argv: Sequence[str]) -> str | None:
    for i, item in enumerate(argv):
        if item == "--edition":
            if i + 1 >= len(argv):
                raise ValueError("--edition 需要一个值：local 或 cloud")
            return argv[i + 1]
        if item.startswith("--edition="):
            return item.split("=", 1)[1]
    return None


def _from_installed() -> str | None:
    """冻结态从输出目录名 / ``edition.txt`` 推断版本。"""
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable)
    for name in (exe.stem, exe.parent.name):
        low = name.lower()
        if "local" in low:
            return LOCAL
        if "cloud" in low:
            return CLOUD
    for marker in (
        exe.parent / "edition.txt",
        exe.parent / "_internal" / "edition.txt",
    ):
        try:
            if marker.is_file():
                return normalize_edition(marker.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
    return None


def resolve_edition(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    default: str | None = None,
) -> str:
    """解析当前进程应运行的版本。"""
    args = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if environ is None else environ
    raw = _from_argv(args)
    if raw is None:
        raw = env.get(EDITION_ENV)
    if raw is None:
        raw = _from_installed()
    if raw is None:
        return normalize_edition(default or DEFAULT_EDITION)
    return normalize_edition(raw)


__all__ = [
    "CLOUD",
    "DEFAULT_EDITION",
    "EDITIONS",
    "EDITION_ENV",
    "LOCAL",
    "normalize_edition",
    "resolve_edition",
]
