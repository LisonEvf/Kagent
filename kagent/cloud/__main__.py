"""云端网关进程入口：``python -m kagent.cloud``。

网关只提供公共行情 API、LLM 转发 API 与机器计费控制面（含 ``/admin``）。
主前端 + agent 由桌面客户端本地托管，不再从云端下发。
生产建议放在 HTTPS 反向代理后面，并显式设 ``KAGENT_CLOUD_SECRET`` /
``KAGENT_CLOUD_ADMIN_KEY``。
"""

from __future__ import annotations

import argparse
import os


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Kagent 云端网关（机器码鉴权 + LLM Token 计费）")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址（对外部署用 0.0.0.0）")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--db", default=None, help="SQLite 账本路径（默认 KAGENT_CLOUD_DB 或 var/cloud/cloud.db）")
    ap.add_argument("--web-dist", default=None, help="（已弃用，兼容保留）：主前端现在由客户端托管")
    ap.add_argument("--log-level", default="info")
    args = ap.parse_args(argv)

    if args.db:
        os.environ["KAGENT_CLOUD_DB"] = args.db
    if not os.environ.get("KAGENT_CLOUD_ADMIN_KEY"):
        print(
            "[cloud] 警告：未设置 KAGENT_CLOUD_ADMIN_KEY，管理员接口（加额/生成充值码）处于禁用状态",
            flush=True,
        )

    import uvicorn

    from .gateway import create_cloud_app

    app = create_cloud_app(serve_frontend=True)
    print(
        f"[cloud] 管理台: http://127.0.0.1:{args.port}/admin  "
        "（登录用 KAGENT_CLOUD_ADMIN_KEY）",
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
