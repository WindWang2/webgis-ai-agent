"""静态文件路由 — 替代 app.mount(StaticFiles)，关闭审计 A4 公开枚举入口。

设计：
- 唯一入口 GET /static/{file_path:path}
- 路径强校验：
    * 不允许任何形式的 `..`
    * resolve 后必须仍在 settings.DATA_DIR 之下
    * 拒绝以 `.` 开头的文件名
- 访问控制三选一（任一通过即放行）：
    * 持有合法 admin Bearer JWT（SEC-F3：普通用户 JWT 不再解锁私有树）
    * 提供合法 `?sig=...&exp=...` 签名 URL
    * 文件位于显式公共子目录 `public/` 下
- 全部访问记日志（含 user_id / anonymous）便于事后审计。

发布签名 URL：见 app/core/signing.py:sign_path()。
"""
from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.core.auth import get_current_user_optional
from app.core.config import settings
from app.core.database import get_async_db
from app.core.signing import verify_signature

logger = logging.getLogger(__name__)
router = APIRouter()

# 公共白名单子目录：允许匿名直接访问（如分享底图、demo 数据）
# 显式列表，避免无意中放开整个 data/ 的子树
_PUBLIC_PREFIXES = ("public/",)


def _resolve_under_data_dir(file_path: str) -> Path:
    """把请求路径解析为 DATA_DIR 下的绝对路径；越界 / 非法均抛 HTTPException。"""
    if not file_path or file_path.startswith("/") or ".." in file_path.split("/"):
        raise HTTPException(status_code=400, detail="非法路径")

    # 末段以 . 开头的隐藏文件直接拒
    last = Path(file_path).name
    if last.startswith("."):
        raise HTTPException(status_code=400, detail="非法文件名")

    base = Path(settings.DATA_DIR).resolve()
    target = (base / file_path).resolve()

    # 二次防御：解析后必须仍在 base 之下（防御 symlink 跨界）
    if base not in target.parents and target != base:
        raise HTTPException(status_code=403, detail="路径越界")
    return target


def _is_platform_admin(user: Optional[dict]) -> bool:
    """Blanket DATA_DIR read: role=admin and no org scope.

    ``org_id`` missing or ``""`` is a platform admin. A set org id is not.
    """
    if not user:
        return False
    if user.get("org_id") not in (None, ""):
        return False
    return (
        user.get("user_id") not in (None, "", "anonymous")
        and user.get("role") == "admin"
    )


@router.get("/static/{file_path:path}", tags=["静态文件"])
async def serve_static(
    file_path: str,
    request: Request,
    sig: Optional[str] = Query(None, description="可选 HMAC 签名"),
    exp: Optional[int] = Query(None, description="签名过期时间（unix ts）"),
    user: dict = Depends(get_current_user_optional),
    db=Depends(get_async_db),
):
    """带访问控制 + 越界防护的静态文件下发。"""
    target = _resolve_under_data_dir(file_path)

    base = Path(settings.DATA_DIR).resolve()
    is_public = any(
        target.is_relative_to(base / prefix.rstrip("/"))
        # 恰好等于公共目录本身（DATA_DIR 根下同名文件）不算公共树内容 ——
        # is_relative_to 对相等路径也返回 True，不拦会让匿名可读该文件。
        and target != base / prefix.rstrip("/")
        for prefix in _PUBLIC_PREFIXES
    )
    # SEC-F3: a Bearer token alone must NOT grant reads of arbitrary private
    # files under DATA_DIR (other tenants' uploads/exports/reports and
    # .webgis-agent session data) — that made every per-resource ownership
    # check on the parallel routes (upload/export/report) bypassable by path.
    # The JWT channel is admin-only now; regular users use the public tree
    # and signed URLs (the only channels any real flow uses).
    # #1221（audit3 D-9）：admin 通道补 ver 复核 —— get_current_user_optional
    # 只验签名+exp，登出（token_version bump）/降级后旧 admin token 在
    # access TTL（30min）窗口内仍可读私有树；复核一次 indexed PK 查询，
    # 仅在实际走 admin 通道时发生（公共/签名路径零额外开销）。
    # 深度评审补充：ver 未 bump 的降级管理员（admin→viewer）光靠 ver 复核
    # 拦不住 —— 同一查询一并取 DB role，非 admin 即收回私有树读权。
    is_admin = (
        bool(user)
        and user.get("user_id") not in (None, "", "anonymous")
        and user.get("role") == "admin"
    )
    if is_admin:
        from app.models.db_model import User

        row = (
            await db.execute(
                select(User.token_version, User.role).where(
                    User.id == user.get("user_id")
                )
            )
        ).first()
        if (
            row is None
            or int(user.get("ver") or 0) != int(row[0])
            or row[1] != "admin"
        ):
            is_admin = False
    # 组织管理员没有 DATA_DIR 全树读。放在 DB role 复核之后，降级仍先被拒绝，
    # 不会因为 org 范围判断跳过 ver/role 复查。
    if is_admin:
        is_admin = _is_platform_admin(user)
    is_signed = bool(sig and exp) and verify_signature(file_path, exp, sig)

    if not (is_public or is_admin or is_signed):
        # 公网枚举的最后一道阻挡：404 不暴露存在性
        raise HTTPException(status_code=404, detail="Not found")

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    mime, _ = mimetypes.guess_type(str(target))
    actor = "anon" if not is_admin else user.get("user_id")
    via = "admin" if is_admin else ("sig" if is_signed else "public")
    logger.info(
        "[static] %s %s via=%s actor=%s ip=%s",
        request.method, file_path, via, actor,
        getattr(request.client, "host", "?"),
    )
    return FileResponse(
        path=str(target),
        media_type=mime or "application/octet-stream",
        filename=target.name,
    )
