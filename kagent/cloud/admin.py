"""云端账本运维 CLI（直接操作服务器上的 SQLite 账本，不走 HTTP）。

    python -m kagent.cloud.admin recharge KAG-XXXX-XXXX-XXXX-XXXX 500000 --note "微信收款"
    python -m kagent.cloud.admin codes 100000 --count 5
    python -m kagent.cloud.admin machines
    python -m kagent.cloud.admin codes-list

数据库路径与 ``python -m kagent.cloud`` 一样读 ``KAGENT_CLOUD_DB``
（默认 ``<var_dir>/cloud/cloud.db``）。
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from kagent.machine_code import is_valid_machine_code, normalize_machine_code

from .store import CloudStore


def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Kagent 云端账本管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("recharge", help="按机器码加 Token 余额")
    r.add_argument("machine_code")
    r.add_argument("tokens", type=int)
    r.add_argument("--note", default="")

    c = sub.add_parser("codes", help="生成一次性充值码")
    c.add_argument("tokens", type=int)
    c.add_argument("--count", type=int, default=1)

    sub.add_parser("machines", help="列出机器与余额")
    cl = sub.add_parser("codes-list", help="列出充值码")
    cl.add_argument("--limit", type=int, default=200)

    args = ap.parse_args(argv)
    store = CloudStore()

    if args.cmd == "recharge":
        mc = normalize_machine_code(args.machine_code)
        if not is_valid_machine_code(mc):
            raise SystemExit("机器码格式不正确（应为 KAG-XXXX-XXXX-XXXX-XXXX）")
        store.ensure_machine(mc)
        row = store.add_credits(mc, args.tokens, kind="admin_topup", note=args.note or "CLI 加额")
        _print(row)
    elif args.cmd == "codes":
        _print(store.create_redeem_codes(args.tokens, args.count))
    elif args.cmd == "machines":
        _print(store.list_machines())
    elif args.cmd == "codes-list":
        _print(store.list_redeem_codes(args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
