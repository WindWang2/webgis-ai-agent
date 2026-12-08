"""HMAC 签名 URL：用于私有静态文件下载等场景。

签名格式（追加到 URL 查询串）：
    ?exp=<unix ts>&sig=<hex hmac sha256>

签名输入：`{path}|{exp}`。密钥优先取独立 ``URL_SIGNING_SECRET``（#2388 M4）；
未配置时回退 JWT_SECRET_KEY 经 HKDF 域分离派生（#1221/D-13）。验签接受
当前签发密钥与 JWT 派生密钥的双钥窗口，便于独立轮换而不立刻废掉已发 URL。
TTL 默认 1 小时；超过 exp 即视为过期。
"""
from __future__ import annotations

import hashlib
import hmac
import time

from app.core.config import settings

_ALG = hashlib.sha256
# HKDF-style 域分离标签（RFC 5869 expand 语义的简化：单块输出足够 SHA-256）。
_INFO = b"webgis:static-url-signing:v1"


def _hkdf_from_base(base: bytes) -> bytes:
    """HKDF-style extract-then-expand（单块）—— JWT 根密钥域分离派生。"""
    prk = hmac.new(_INFO, base, _ALG).digest()
    return hmac.new(prk, _INFO + b"\x01", _ALG).digest()


def _jwt_derived_secret() -> bytes:
    if not settings.JWT_SECRET_KEY:
        raise RuntimeError("JWT_SECRET_KEY is required for URL signing")
    return _hkdf_from_base(settings.JWT_SECRET_KEY.encode("utf-8"))


def _primary_secret() -> bytes:
    """签发密钥：独立 URL_SIGNING_SECRET 优先，否则 JWT 派生。"""
    dedicated = (settings.URL_SIGNING_SECRET or "").strip()
    if dedicated:
        return dedicated.encode("utf-8")
    return _jwt_derived_secret()


def _verify_secrets() -> tuple[bytes, ...]:
    """验签密钥集：当前签发密钥 +（若不同）JWT 派生密钥，去重保序。"""
    keys: list[bytes] = []
    seen: set[bytes] = set()
    for key in (_secret(), _jwt_derived_secret()):
        if key not in seen:
            seen.add(key)
            keys.append(key)
    return tuple(keys)


def _secret() -> bytes:
    """Back-compat alias for callers/tests that monkeypatch ``_secret``."""
    return _primary_secret()


def make_signature(path: str, exp: int) -> str:
    """生成给定路径 + 过期时间的 HMAC-SHA256 签名（hex）。"""
    msg = f"{path}|{exp}".encode("utf-8")
    # 走 ``_secret()`` 以便测试 monkeypatch 签发密钥仍生效。
    return hmac.new(_secret(), msg, _ALG).hexdigest()


def sign_path(
    path: str,
    ttl_seconds: int = 3600,
    *,
    principal: object | None = None,
    bind_export: bool = True,
) -> tuple[int, str]:
    """返回 (exp, sig)。

    对 ``/api/v1/export/download/...`` 由调用方显式注入属主 receipt
    （``principal=``，F-SEC-05 绑定语义不变）。属主回查是 exports 域知识，
    住在 services 侧 ``export_storage.export_owner_for_path`` —— core 层
    不 import services（#1542 层边界），签名层只消费注入值。``bind_export=False`` 用于已经自行构造 capability path 的调用方。
    """
    bare = path.split("?", 1)[0]
    if bind_export:
        bare = export_capability_path(bare, principal=principal)
    exp = int(time.time()) + max(60, int(ttl_seconds))
    return exp, make_signature(bare, exp)


#: 签名 URL 有效期。F-SEC-05：从 24h 缩短到 1h（与默认 sign_path TTL 对齐），
# 地图刷新窗口内仍可用，被转发的能力凭证寿命显著缩短。
RASTER_URL_TTL_S = 3600


def principal_binding(principal: object | None) -> str:
    """Stable HMAC binding for an export / session principal.

    Empty when no principal is available (legacy unbound signatures).
    Reuses ``owner_token_digest`` so a raw credential and its stored
    digest produce the same binding.
    """
    if not principal:
        return ""
    from app.core.owner_tokens import owner_token_digest

    try:
        return owner_token_digest(
            principal if isinstance(principal, str) else str(principal)
        )
    except UnicodeError:
        return ""


def raster_capability_path(
    path: str, *, owner_token: object | None = None,
) -> str:
    """Path-scoped raster capability, bound to the session owner when present."""
    base = path.split("?", 1)[0]
    binding = terrain_owner_binding(owner_token)
    if not binding:
        return base
    return f"{base}:{binding}"


def _lookup_raster_owner_token(path: str) -> object | None:
    """Best-effort session owner for auto-binding raster signatures.

    Lazy imports keep signing usable in isolation; lookup failures (no DB,
    unknown session) return None and the signature stays path-only.
    """
    import re

    match = re.search(r"/sessions/([^/]+)/raster/", path)
    if not match:
        return None
    try:
        from app.core.database import SessionLocal
        from app.models.db_model import Conversation

        with SessionLocal() as db:
            conv = db.get(Conversation, match.group(1))
            return getattr(conv, "owner_token", None) if conv is not None else None
    except Exception:
        return None


def export_capability_path(
    path: str, *, principal: object | None = None,
) -> str:
    """Export download capability bound to the caller-provided owner receipt.

    ``principal`` 缺省即不绑定（裸路径签名）。属主回查在 services 侧
    （``export_storage.export_owner_for_path``），core 只消费注入值。
    """
    base = path.split("?", 1)[0]
    binding = principal_binding(principal)
    if not binding:
        return base
    return f"{base}:{binding}"


def signed_raster_query(
    path: str,
    ttl_seconds: int = RASTER_URL_TTL_S,
    *,
    owner_token: object | None = None,
) -> str:
    """``/api/v1/sessions/<sid>/raster/<id>.png`` → ``exp=..&sig=..``（F-13）。

    #1678：原先定义在 app/api/routes/raster.py，被 app/tools/cartography_tools.py
    反向 import（tools→api 跨层边，ADR-0216 §6.5）。签名查询串装配本就是 core
    签名基础设施职责，下沉至此；raster.py 保留 re-export 兼容。

    F-SEC-05：把当前会话 ``owner_token`` digest 纳入 HMAC（与 terrain 对齐）。
    未显式传入时按路径回查会话属主，便于既有签发方无需改动即可绑定；
    轮换 owner_token 后旧签名失效。
    """
    bare = path.split("?", 1)[0]
    if owner_token is None:
        owner_token = _lookup_raster_owner_token(bare)
    cap = raster_capability_path(bare, owner_token=owner_token)
    exp, sig = sign_path(cap, ttl_seconds, bind_export=False)
    return f"exp={exp}&sig={sig}"


def hmac_equals(left: object, right: object) -> bool:
    """常量时间比较。非 ASCII / 非字符串输入返回 False，不抛 TypeError。

    ``hmac.compare_digest`` 对含非 ASCII 的 ``str`` 直接 TypeError（HTTP
    头按 latin-1 解码后可以带这类字符）——调用方会把它变成 500 而不是
    401/False。双方先变成 bytes 再比。
    """
    try:
        left_b = left if isinstance(left, (bytes, bytearray)) else str(left).encode("utf-8")
        right_b = right if isinstance(right, (bytes, bytearray)) else str(right).encode("utf-8")
        return hmac.compare_digest(left_b, right_b)
    except (TypeError, UnicodeError, AttributeError):
        return False


def verify_signature(
    path: str,
    exp: int | str,
    sig: str,
    *,
    principal: object | None = None,
    bind_export: bool = True,
) -> bool:
    """常量时间比较；过期或签名错均返回 False。

    与 ``sign_path`` 对称：导出路径默认按当前属主 receipt 绑定后再验签。
    """
    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_int < int(time.time()):
        return False
    bare = path.split("?", 1)[0]
    if bind_export:
        bare = export_capability_path(bare, principal=principal)
    msg = f"{bare}|{exp_int}".encode("utf-8")
    presented = sig or ""
    for key in _verify_secrets():
        expected = hmac.new(key, msg, _ALG).hexdigest()
        if hmac_equals(expected, presented):
            return True
    return False


def terrain_owner_binding(owner_token: object | None) -> str:
    """Stable binding for the session's current anonymous credential.

    Empty when the session has no owner token (authenticated sessions).
    ``OwnerTokenDigest`` is already the stored verifier; raw tokens are hashed
    the same way so issue and verify agree. Rotate changes the stored value,
    so previously issued signatures stop verifying.
    """
    if not owner_token:
        return ""
    from app.core.owner_tokens import owner_token_digest

    try:
        # ``str()`` 会把 DB 加载的 OwnerTokenDigest 降级为普通 str，导致
        # owner_token_digest 对其二次哈希 —— 保留子类让 issue/verify 一致。
        return owner_token_digest(
            owner_token if isinstance(owner_token, str) else str(owner_token)
        )
    except UnicodeError:
        return ""


def terrain_capability_path(
    session_id: str, ref_id: str, *, owner_token: object | None = None,
) -> str:
    """Resource-bound capability, independent of any tile coordinate."""
    base = f"terrain:{session_id}:{ref_id}"
    binding = terrain_owner_binding(owner_token)
    if not binding:
        return base
    return f"{base}:{binding}"


def signed_terrain_query(
    session_id: str,
    ref_id: str,
    *,
    owner_token: object | None = None,
    max_exp: int | None = None,
) -> str:
    """Read capability for one ref, valid for nine to ten minutes.

    Minute issuance windows keep TileJSON bytes/ETags stable across adjacent
    requests. ``max_exp`` caps a reissue at the caller's incoming capability
    so a leaked URL cannot mint a later expiry. ``owner_token`` binds the
    signature to the current credential (rotate invalidates it).
    """
    from urllib.parse import urlencode
    exp = (int(time.time()) // 60) * 60 + 600
    if max_exp is not None:
        exp = min(exp, int(max_exp))
    sig = make_signature(
        terrain_capability_path(session_id, ref_id, owner_token=owner_token), exp,
    )
    return "?" + urlencode({"session_id": session_id, "exp": exp, "sig": sig})
