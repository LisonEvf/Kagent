"""云端网关进程入口：``python -m kagent.cloud``。

网关只提供公共行情 API、LLM 转发 API 与机器计费控制面（含 ``/admin``）。
主前端 + agent 由桌面客户端本地托管，不再从云端下发。
生产建议放在 HTTPS 反向代理后面，并显式设 ``KAGENT_CLOUD_SECRET`` /
``KAGENT_CLOUD_ADMIN_KEY``。
"""

from __future__ import annotations

import argparse
import os
import secrets


def ensure_admin_key() -> tuple[str, bool]:
    """没有显式设置管理员密钥时，生成本次进程随机密钥并写回环境变量。

    返回 ``(key, generated)``。生成值只存在当前进程环境中（不落盘），
    所以每次以「未设置」状态启动都会得到一个新密钥 —— 启动日志会打印它。
    显式设置了 ``KAGENT_CLOUD_ADMIN_KEY`` 时原样使用，绝不回显用户给的值。
    """
    key = os.environ.get("KAGENT_CLOUD_ADMIN_KEY", "")
    if key:
        return key, False
    key = secrets.token_urlsafe(32)
    os.environ["KAGENT_CLOUD_ADMIN_KEY"] = key
    return key, True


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
    admin_key, generated = ensure_admin_key()
    if generated:
        print(
            "[cloud] 未设置 KAGENT_CLOUD_ADMIN_KEY，已自动生成随机管理员密钥"
            "（仅本次运行有效；重启未设置会重新生成）：",
            flush=True,
        )
        print(f"[cloud] 管理员密钥: {admin_key}", flush=True)
        print(
            "[cloud] 把上面的密钥填进 /admin 登录框即可；"
            "如需固定，请在启动前设置 KAGENT_CLOUD_ADMIN_KEY 环境变量。",
            flush=True,
        )

    import uvicorn

    from .gateway import create_cloud_app

    app = create_cloud_app(serve_frontend=True)
    print(
        f"[cloud] 管理台: http://127.0.0.1:{args.port}/admin  "
        + ("（登录密钥见上方自动生成的那行）" if generated
           else "（登录用 KAGENT_CLOUD_ADMIN_KEY）"),
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
