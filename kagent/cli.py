"""CLI 入口（plan §0 工程基建）。

``kagent-record`` 控制台命令指向 :func:`record_fixtures`，封装
``data/fixtures/_record.py``（路径依赖 ``import synth``，故以子进程方式运行）。

用法::

    kagent-record                 # 录制全部默认标的/板块
    kagent-record SH600519        # 只录单只个股
    kagent-record --recorded-on 2026-11-25
"""

from __future__ import annotations

import os
import subprocess
import sys

# _record.py 通过 `import synth` 引入同目录合成生成器，必须以其自身目录为 cwd 运行。
_RECORD_SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "fixtures", "_record.py",
)


def record_fixtures(args: list[str] | None = None) -> int:
    """录制离线 fixture。封装 ``data/fixtures/_record.py``。

    返回进程退出码：0 成功，非 0 失败（如服务器限流整体降级）。
    """
    cmd = [sys.executable, _RECORD_SCRIPT, * (args or [])]
    return subprocess.call(cmd)


def main() -> None:
    raise SystemExit(record_fixtures(sys.argv[1:]))


if __name__ == "__main__":
    main()
