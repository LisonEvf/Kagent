"""云网关管理台的静态页面路由（``/admin``）。

页面本身不含敏感数据（只是登录壳 + JS/CSS），真正数据都走
``/cloud/v1/admin/*``，由管理员密钥校验（请求头 ``X-Kagent-Admin-Key``）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

_ADMIN_UI_DIR = Path(__file__).resolve().parent / "static"
_ALLOWED_ASSETS = {"admin.css", "admin.js"}

router = APIRouter(tags=["cloud-admin-ui"], include_in_schema=False)


@router.get("/admin")
@router.get("/admin/")
def admin_page() -> FileResponse:
    path = _ADMIN_UI_DIR / "index.html"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="admin UI 未安装")
    return FileResponse(
        path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"}
    )


@router.get("/admin/assets/{name}")
def admin_asset(name: str) -> FileResponse:
    if name not in _ALLOWED_ASSETS:
        raise HTTPException(status_code=404, detail="Not Found")
    path = _ADMIN_UI_DIR / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    media = "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "no-cache"})


__all__ = ["router"]
