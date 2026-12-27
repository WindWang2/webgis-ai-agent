"""认证模块

S41 (token refresh + logout) 引入两类 JWT：
- **access token** (默认 30min): `{"sub","username","role","type":"access","ver":<int>,"exp","iat"}`
- **refresh token** (默认 7d): `{"sub","username","role","type":"refresh","ver":<int>,"jti":<hex>,"exp","iat"}`

`ver` (token_version) 与 `User.token_version` 列对应；bump 后所有携带旧 ver
的 access / refresh token 立即失效 (logout-everywhere 语义)。

**Back-compat window**: 部署后最长 7 天内，部署前签发的旧 access token (无
`type`/`ver` claim) 仍被接受为 `type=access, ver=0`。sunset 开关：
`JWT_REJECT_LEGACY_TOKENS=true` 时旧 token 一律 401（audit ISSUE-005，
#1377）；翻前观察 `auth_jwt_legacy_accepted_total` 归零。
"""
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, cast

#: 已认证用户 principal dict（get_current_user 系列返回、路由参数消费的形态）。
#: #1550 接缝具名化（debt ratchet dict_str_any）：路由参数注解统一写
#: ``CurrentUser``；运行时与 ``dict[str, Any]`` 是同一个对象。
CurrentUser = dict[str, Any]

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from sqlalchemy import select
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_db
from app.models.db_model import Organization, User

security = HTTPBearer(auto_error=False)

# Sentinels returned by get_current_user_optional for unauthenticated callers.
# Never persist these as owner_id / user_id (no matching users row).
_ANONYMOUS_USER_IDS = frozenset({"anonymous", "anon"})


def scopes_from_payload(payload: Optional[dict],
                        role_override: Optional[str] = None) -> frozenset:
    """JWT payload → 有效 scope 集（ADR-0139 P3；词汇表封闭 + 角色回退）。

    延迟 import 规避 scopes ↔ auth 的模块环。
    """
    from app.core.scopes import parse_scopes

    role = role_override or (payload or {}).get("role")
    return parse_scopes((payload or {}).get("scopes"), role)

# ── 测试阶段免登录（AUTH_DISABLED=true）─────────────────────────────────
# 所有受保护依赖退化为固定 admin 身份：不校验 Bearer token，无需登录。
# bypass 身份是一个真实 User 行（test-admin, role=admin），使会话归属、
# ver 校验契约（"user" ORM 键）与正常登录路径一致；密码为随机值——登录
# 通道不因 bypass 开启而多出一个可爆破账号。
AUTH_BYPASS_USER_ID = "test-admin"
AUTH_BYPASS_PROFILE: dict[str, Any] = {
    "user_id": AUTH_BYPASS_USER_ID,
    "role": "admin",
    "org_id": None,
}


def auth_bypass_enabled() -> bool:
    """测试阶段免登录开关（settings.AUTH_DISABLED）。"""
    return bool(getattr(settings, "AUTH_DISABLED", False))


def _desktop_local_token_matches(
    credentials: Optional[HTTPAuthorizationCredentials],
) -> bool:
    """F292：桌面 real 模式一次性本地 Bearer 令牌比对（恒定时间）。"""
    expected = str(getattr(settings, "DESKTOP_LOCAL_TOKEN", "") or "")
    if not expected or credentials is None:
        return False
    supplied = str(credentials.credentials or "")
    return hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8"),
    )


async def _desktop_local_profile(db: Optional[AsyncSession] = None) -> dict:
    """本地桌面令牌的 admin 身份（复用 test-admin 实体行以满足 with_version/ORM 契约）。"""
    profile = dict(AUTH_BYPASS_PROFILE)
    profile["scopes"] = scopes_from_payload(None, role_override="admin")
    if db is not None:
        user = await _get_or_create_bypass_user(db)
        if user is not None:
            profile["user"] = user
    return profile


async def _get_or_create_bypass_user(db: AsyncSession) -> Optional[User]:
    """惰性确保 test-admin 用户行存在（with_version 路径的 ver/ORM 契约）。

    每请求一次 indexed PK lookup（与正常 ver 校验同量级）；创建只发生在
    首次。DB 不可用时返回 None——依赖仍返回 bypass dict，仅缺 ORM 键。
    """
    try:
        result = await db.execute(
            select(User).where(User.id == AUTH_BYPASS_USER_ID)
        )
        user = result.scalar_one_or_none()
        if user is None:
            user = User(
                id=AUTH_BYPASS_USER_ID,
                username=AUTH_BYPASS_USER_ID,
                email="test-admin@local.test",
                # 随机密码：/auth/login 无法登录该账号（bypass 才是入口）。
                password_hash=hash_password(secrets.token_urlsafe(32)),
                role="admin",
                is_active=True,
                email_verified=True,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
        return user
    except Exception as exc:  # noqa: BLE001 - bypass 必须比 DB 更可用（测试阶段）
        import logging

        logging.getLogger(__name__).warning(
            "[auth-bypass] test-admin row unavailable: %s", exc
        )
        return None


def actor_ids(user: Optional[dict]) -> tuple[Optional[str], Optional[object]]:
    """Normalize the auth-dependency dict to (user_id, org_id).

    JWT helpers return ``user_id``, never ``id``. Routes that read ``user.get("id")``
    silently skip every owner check. Accept ``user_id`` / ``id`` / ``sub`` and
    collapse anonymous sentinels to ``None``.
    """
    if not user:
        return None, None
    uid = user.get("user_id") or user.get("id") or user.get("sub")
    if uid is None or str(uid) in _ANONYMOUS_USER_IDS:
        uid = None
    else:
        uid = str(uid)
    return uid, user.get("org_id")


def owner_token_matches(expected: Optional[str], presented: Optional[str]) -> bool:
    """SEC-08 owner_token 常量时间比较（fail-closed；#1711）。

    ``hmac.compare_digest`` 对含非 ASCII 字符的 ``str`` 直接抛 ``TypeError``
    —— 客户端经 X-Session-Token / WS subprotocol 送一个非 ASCII token 就能把
    本应 fail-closed（404/False）的所有权守卫变成未处理异常 500。双方先
    encode 成 bytes（bytes 无 ASCII 限制）再比较；任一为空、或 encode 失败
    （如 lone surrogate）都 fail-closed 返回 False，绝不把异常抛给调用方。
    """
    if not expected or not presented:
        return False
    try:
        from app.core.owner_tokens import OwnerTokenDigest, owner_token_digest

        if isinstance(presented, OwnerTokenDigest):
            return False
        if isinstance(expected, OwnerTokenDigest):
            return hmac.compare_digest(str(expected), owner_token_digest(str(presented)))
        return hmac.compare_digest(
            str(expected).encode("utf-8"), str(presented).encode("utf-8")
        )
    except UnicodeEncodeError:  # lone surrogate 等不可编码输入 —— fail-closed
        return False


def authorize_session_write(
    conv: Optional[object],
    user_id: Optional[str],
    owner_token: Optional[str] = None,
) -> bool:
    """Same ownership rules as ``AsyncHistoryService.get_session``.

    * ``conv is None`` — first-turn write; allowed (caller will create keys).
    * Bound ``user_id`` — only that user.
    * Anonymous + ``owner_token`` set — caller must present the matching token
      (SEC-08). Session-id-only writes are the original IDOR.
    * Anonymous + ``owner_token`` NULL — #1109: legacy rows are DENIED. The
      old "session_id is capability" grandfather was an enumerable IDOR;
      migration g1109 mints random tokens for existing rows, and this
      fail-closed branch covers any un-migrated stragglers.
    """
    if conv is None:
        return True
    conv_uid = getattr(conv, "user_id", None)
    expected = getattr(conv, "owner_token", None)
    if conv_uid is None:
        if expected is None:
            return False  # #1109: legacy NULL/NULL — fail closed.
        if not owner_token:
            return False
        # #1711: 非 ASCII token 经 owner_token_matches fail-closed（compare_digest
        # 对非 ASCII str 直接 TypeError，会把守卫变成 500）。
        return owner_token_matches(expected, owner_token)
    if user_id is None or str(user_id) in _ANONYMOUS_USER_IDS:
        return False
    return str(conv_uid) == str(user_id)

# JWT 配置
SECRET_KEY = settings.JWT_SECRET_KEY
ALGORITHM = "HS256"

# S41: access token 30min (was 7d); refresh token 7d。
# 短 access TTL 让权限变更 (role 改动 / logout) 在 ~30min 内对大多数请求生效；
# refresh token 让用户无需每 30min 重输密码。
ACCESS_TOKEN_EXPIRE_MINUTES = 30
REFRESH_TOKEN_EXPIRE_DAYS = 7
REFRESH_TOKEN_EXPIRE_MINUTES = REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60  # 10080

# JWT claim 常量
TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_REFRESH = "refresh"

# scrypt 参数（OWASP Memory-Hard Hash 推荐）
# N=2**14 在普通服务器约 50ms / hash，足以挡住字典攻击但不阻塞登录
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_KEY_LEN = 32

# 审计 P1：登录时序侧信道防护。模块加载时生成一个随机 dummy hash，
# 使 "用户不存在" 和 "密码错误" 两条路径都走完整 scrypt (N=2^14)，
# 消除固定 dummy（n=1）导致的时序差异。
_DUMMY_SALT = os.urandom(16)
_DUMMY_HASH = hashlib.scrypt(
    b"dummy-password-for-timing",
    salt=_DUMMY_SALT,
    n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
    dklen=_SCRYPT_KEY_LEN,
).hex()
_DUMMY_STORED = f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_DUMMY_SALT.hex()}${_DUMMY_HASH}"


def hash_password(plain: str) -> str:
    """生成密码哈希。格式：scrypt$N$r$p$salt_hex$hash_hex。

    用 stdlib hashlib.scrypt 避免引入新依赖。
    """
    if not isinstance(plain, str) or not plain:
        raise ValueError("password must be non-empty string")
    salt = os.urandom(16)
    key = hashlib.scrypt(
        plain.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
        dklen=_SCRYPT_KEY_LEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${key.hex()}"


def verify_password(plain: str, stored: str) -> bool:
    """常量时间比较；任意解析失败一律返回 False（不泄漏哪步出错）。"""
    if not stored or not isinstance(stored, str):
        return False
    try:
        scheme, n_s, r_s, p_s, salt_hex, key_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(key_hex)
        # 限制参数避免 DoS：超过预期 N 的存量直接拒绝
        if (n < 2 or r < 1 or p < 1 or n > _SCRYPT_N * 4 or r > 32 or p > 4
                or 128 * n * r > 64 * 1024 * 1024 or len(expected) != _SCRYPT_KEY_LEN):
            return False
        derived = hashlib.scrypt(
            plain.encode("utf-8"),
            salt=salt,
            n=n, r=r, p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except (ValueError, TypeError):
        return False


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    token_version: int = 0,
) -> str:
    """创建 access token (默认 30min)。

    `data` 应含 `sub`/`username`/`role`；本函数补 `exp`/`iat`/`type`/`ver`。
    `token_version` 来自 `User.token_version`；bump 它即让旧 token 失效。

    back-compat: 调用方传 `token_version=0` 时仍写 `ver=0` claim
    (与默认值一致)，避免新旧 token 行为分歧。
    """
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({
        "exp": expire,
        "iat": now,
        "type": TOKEN_TYPE_ACCESS,
        "ver": int(token_version),
    })
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_refresh_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    token_version: int = 0,
    jti: Optional[str] = None,
    family_id: Optional[str] = None,
) -> str:
    """创建 refresh token (默认 7d)。

    refresh token 只用于换取新的 access token，不能直接访问受保护资源
    (`get_current_user_with_version` 会拒绝 `type != access` 的 token)。
    `jti` 是 token 的唯一 id。

    ADR-0139 P6：``family_id``（32-hex）写入 ``fam`` claim —— 服务端
    ``refresh_token_families`` 表按家族跟踪 ``current_jti``，refresh
    轮换前移；旧 jti 重放 = 整个家族失效。``jti`` 可由调用方注入（轮换
    时服务端先生成、写家族行、再签 token，保证行与 token 一致）。
    """
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=REFRESH_TOKEN_EXPIRE_MINUTES))
    to_encode.update({
        "exp": expire,
        "iat": now,
        "type": TOKEN_TYPE_REFRESH,
        "ver": int(token_version),
        "jti": jti or secrets.token_hex(16),  # 32-char hex，碰撞概率可忽略
    })
    if family_id:
        to_encode["fam"] = str(family_id)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_token(token: str) -> Optional[dict]:
    """验证 JWT 签名 + exp；返回 payload 或 None。

    注意：本函数只做密码学校验，**不检查 `ver` 是否与 DB 一致**。
    需要 ver 校验的路径用 `get_current_user_with_version` 依赖。

    #473：校验失败（签名/exp/格式错误）会递增
    auth_jwt_validation_errors_total —— Auth_JWT_Errors 告警的真实数据源；
    之前该指标从未被暴露，告警是永久静默的。
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except jwt.PyJWTError:
        from app.core.auth_metrics import inc_jwt_validation_error

        inc_jwt_validation_error()
        return None


# audit ISSUE-005（#1377）：legacy token sunset。
# 无 type/ver claim 的旧 token 走 back-compat（视为 access/ver=0）——
# 代价是 ver 吊销对它们失效。sunset 路径：
#   1. 每次接受都计 auth_jwt_legacy_accepted_total + 每 token 一次性
#      deprecation 日志（dedup by token hash，防日志洪泛）；
#   2. 曲线归零后运维置 JWT_REJECT_LEGACY_TOKENS=true —— 旧 token
#      一律 401，ver 吊销对存量 token 即时生效。
_LEGACY_WARN_CAP = 10_000
_legacy_warned: set[str] = set()


def _legacy_token_fingerprint(token: str) -> str:
    import hashlib

    return hashlib.sha256(token.encode("utf-8", "ignore")).hexdigest()[:16]


def _check_legacy_token(payload: dict, token: str) -> None:
    """无 type/ver claim 的旧 token 的日落策略。

    拒绝模式下抛 401；兼容模式计指标 + 一次性告警后放行。
    应在 tok_type 校验之后调用（仅当 tok_type 为 None 或 ver 缺席时
    该 token 才是 legacy）。
    """
    is_legacy = payload.get("type") is None or "ver" not in payload
    if not is_legacy:
        return
    if settings.JWT_REJECT_LEGACY_TOKENS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Legacy token format no longer accepted; please re-login",
            headers={"WWW-Authenticate": "Bearer"},
        )
    from app.core.auth_metrics import inc_jwt_legacy_accepted

    inc_jwt_legacy_accepted()
    fp = _legacy_token_fingerprint(token)
    if fp not in _legacy_warned:
        if len(_legacy_warned) >= _LEGACY_WARN_CAP:
            _legacy_warned.clear()
        _legacy_warned.add(fp)
        import logging

        logging.getLogger(__name__).warning(
            "legacy JWT (no type/ver claims) accepted via back-compat for "
            "sub=%s; set JWT_REJECT_LEGACY_TOKENS=true once "
            "auth_jwt_legacy_accepted_total flattens to zero",
            payload.get("sub"),
        )


# ── security F-07：decode-only 依赖的实时 token 状态复核 ─────────────────
# ``get_current_user`` / ``_optional`` 覆盖 ~220 条路由（含会话所有权守卫），
# 此前只验签名 + exp：logout（ver bump）/ 停用 / 降级在 access TTL（30min）
# 内对这些路由不生效。现在每请求复核 DB 中的 token_version / is_active /
# role / org_id（PK lookup + 极短 TTL 进程缓存；logout 主动失效缓存）。
#
# 语义（与 authenticate_ws_token 对齐）：
# - 行存在：ver 不符 → 401；停用 → 403；role 以 DB 实时值为准（org_id 仍取
#   claim —— 租户语义不在本修复内变更；org 迁移场景由 ver bump 收敛）。
# - 行不存在：拒绝认证（401）。所有权守卫与 with_version 依赖同为 401。
# - DB 不可用：拒绝认证（503，见 ``_live_identity``）。不再「沿用 claim」——
#   签过名的 token 在无法复核 token_version / 停用时也不能放行。
#   ``get_current_user_with_version`` 是同一 fail-closed 语义的强一致路径。
#: F288：实时状态缓存 TTL 默认 0 = 每请求 DB 复核。进程内缓存无法跨实例
#: 失效（logout/停用/降级只在当前进程 invalidate），2s 窗口在多副本下会
#: 放行已撤销 token；置 >0 可换吞吐，但多实例撤销最长延迟该秒数。
_LIVE_STATE_TTL_S = 0.0
_LIVE_STATE_MAX = 4096
_live_state_cache: dict[str, tuple[float, Optional[tuple]]] = {}


def _evict_live_state_cache(now: float) -> None:
    """满帽淘汰（F-07 惊群修复，#1641）：先清已过期条目，仍满则淘汰最早插入的。

    旧实现整体 ``clear()`` —— 活跃用户基数 >4096/2s 时缓存反复清零，每个
    认证请求都打一次 DB PK 查询（~220 条 ``get_current_user`` 路由的每请求
    开销被放大成全量）。按过期时间淘汰把影响面收敛到单个条目（dict 保序，
    最早插入 ≈ 最早过期；``popitem`` 近似 LRU 的同款取舍）。
    """
    expired = [k for k, (exp, _state) in _live_state_cache.items() if exp <= now]
    for key in expired:
        _live_state_cache.pop(key, None)
    while len(_live_state_cache) >= _LIVE_STATE_MAX:
        _live_state_cache.pop(next(iter(_live_state_cache)), None)


def invalidate_live_user_state(user_id: Optional[str] = None) -> None:
    """失效实时状态缓存（logout / 角色变更后调用；None = 全清）。"""
    if user_id is None:
        _live_state_cache.clear()
    else:
        _live_state_cache.pop(str(user_id), None)


async def _load_live_user_state(user_id: str) -> tuple[str, Optional[tuple]]:
    """→ ("ok", (ver, is_active, role, org_id, org_row_id, org_active)) | missing | error。"""
    import time as _time

    now = _time.monotonic()
    ttl_s = _LIVE_STATE_TTL_S
    if ttl_s > 0:
        hit = _live_state_cache.get(user_id)
        if hit is not None and hit[0] > now:
            return ("ok", hit[1]) if hit[1] is not None else ("missing", None)

    from app.core.database import async_db_session

    try:
        async with async_db_session() as db:
            result: Result = await db.execute(
                select(User.token_version, User.is_active, User.role, User.org_id,
                       Organization.id, Organization.is_active)
                .outerjoin(Organization, Organization.id == User.org_id)
                .where(User.id == user_id)
            )
            row = result.one_or_none()
    except Exception as exc:  # noqa: BLE001 — 降级为签名校验（见上）
        import logging

        logging.getLogger(__name__).warning(
            "[auth] live token-state check unavailable (%s); failing authentication closed",
            type(exc).__name__,
        )
        return ("error", None)

    state = None if row is None else (
        int(row[0] or 0), bool(row[1]) if row[1] is not None else True,
        row[2], row[3],
        row[4], bool(row[5]) if row[5] is not None else None)
    if ttl_s > 0:
        if len(_live_state_cache) >= _LIVE_STATE_MAX:
            _evict_live_state_cache(now)
        _live_state_cache[user_id] = (now + ttl_s, state)
    return ("ok", state) if state is not None else ("missing", None)


async def _live_identity(user_id: str, payload: dict) -> Optional[dict]:
    """复核实时状态；返回 DB role/org，缺席或查询失败时拒绝认证。

    ver 不符 / 停用 / 所属组织停用抛 HTTPException（optional 在
    OPTIONAL_AUTH_REJECT_INVALID_BEARER=false 时仍可降级匿名）。
    """
    kind, state = await _load_live_user_state(str(user_id))
    if kind == "error":
        raise HTTPException(status_code=503, detail="Authentication state unavailable")
    if kind != "ok" or state is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    if len(state) >= 6:
        ver, is_active, role, org_id, org_row_id, org_active = state[:6]
    else:  # 兼容旧形态缓存（测试/升级前条目）：无组织信息时不做组织拒绝
        ver, is_active, role, org_id = state[:4]
        org_row_id, org_active = 0, None
    if int(payload.get("ver", 0)) != ver:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token revoked, please re-login",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已停用",
        )
    if org_id is not None and (org_row_id is None or org_active is False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="所属组织已停用",
        )
    return {"role": role or "viewer", "org_id": org_id}


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """获取当前用户：验证 Bearer token 与短 TTL 缓存的 DB 实时身份。

    返回 dict 含 user_id 及数据库中的 role/org_id。下游如需 admin 校验，
    使用 `require_admin` 依赖；不要直接在本函数返回值上做 role 判断。

    security F-07：签名 + exp 之外复核 DB 实时 token_version / is_active /
    role（短 TTL 缓存；DB 不可用时拒绝认证，见 ``_live_identity``）。
    需要强一致（DB 不可用即拒绝）的路径用 `get_current_user_with_version`。

    back-compat: 无 `type` claim 的旧 token 视为 access token (ver=0)。
    """
    if auth_bypass_enabled():
        return dict(AUTH_BYPASS_PROFILE)

    if _desktop_local_token_matches(credentials):
        return await _desktop_local_profile()

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    payload = verify_token(token)

    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 拒绝 refresh token 被当 access 用 (新增 type claim 的 token 强校验)
    # 旧 token 无 type claim，按 back-compat 视为 access。
    tok_type = payload.get("type")
    if tok_type is not None and tok_type != TOKEN_TYPE_ACCESS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong token type; use an access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _check_legacy_token(payload, token)

    live = await _live_identity(user_id, payload)
    role = (live or {}).get("role") or payload.get("role") or "viewer"
    # _live_identity rejects missing users; database role/org are authoritative.
    return {
        "user_id": user_id,
        "role": role,
        "org_id": live["org_id"] if live is not None else payload.get("org_id"),
        # ADR-0139 P3：有效 scope 集（claim 缺席/旧 token → 角色默认集）
        "scopes": scopes_from_payload(payload, role_override=role),
    }


async def get_current_user_optional(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """获取当前用户 - 可选认证 (用于公开接口)。

    security F-07 / #2388 M3：带 Bearer 时复核 DB 实时状态。
    ``OPTIONAL_AUTH_REJECT_INVALID_BEARER``（默认 True）时，曾出示 Bearer
    但校验失败 → 401/403/503（与 with_version 强一致，不再软降级匿名）。
    无 Bearer → 匿名哨兵。强一致写路径仍优先
    ``get_current_user_optional_with_version``。
    """
    if auth_bypass_enabled():
        # bypass 身份而非匿名哨兵：会话归属/所有权守卫与受保护端点一致，
        # 避免"同一请求在 A 端点是 test-admin、在 B 端点是 anonymous"。
        return dict(AUTH_BYPASS_PROFILE)

    if _desktop_local_token_matches(credentials):
        return await _desktop_local_profile()

    def _anon() -> dict:
        # ADR-0139 P3：匿名携带隐式最小 scope 集（公开读 + 自有会话）
        from app.core.scopes import ANON_SCOPES

        return {"user_id": "anonymous", "role": "anonymous",
                "scopes": ANON_SCOPES}

    reject_invalid = bool(settings.OPTIONAL_AUTH_REJECT_INVALID_BEARER)

    if credentials is None:
        return _anon()

    token = credentials.credentials
    payload = verify_token(token)

    if payload is None:
        if reject_invalid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return _anon()

    user_id = payload.get("sub")
    if not user_id:
        if reject_invalid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return _anon()

    # 拒绝 refresh token 被当 access 用 (新 token)
    tok_type = payload.get("type")
    if tok_type is not None and tok_type != TOKEN_TYPE_ACCESS:
        if reject_invalid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Wrong token type; use an access token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return _anon()

    try:
        _check_legacy_token(payload, token)
        live = await _live_identity(user_id, payload)
    except HTTPException:
        if reject_invalid:
            raise
        return _anon()

    role = (live or {}).get("role") or payload.get("role") or "viewer"
    return {
        "user_id": user_id,
        "role": role,
        "org_id": live["org_id"] if live is not None else payload.get("org_id"),
        # #1221（D-9）：透传 ver claim —— 不查 DB 的轻量调用方（如 static
        # admin 通道）可自行做版本复核；缺省 0 与 with_version 依赖的
        # back-compat 语义一致。
        "ver": payload.get("ver", 0),
        # ADR-0139 P3：有效 scope 集
        "scopes": scopes_from_payload(payload, role_override=role),
    }


async def get_current_user_with_version(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """获取当前用户 - 需要 Bearer access token **且** ver 与 DB 一致。

    返回 dict 含 `user_id`/`role`/`user` (User ORM 对象，供下游避免二次查库)。

    **这是受保护资源的推荐依赖** -- 它在每次请求时做一次 indexed PK lookup
    (User.id)，~1ms 量级，可接受。Bumping `User.token_version` (logout) 会让
    所有携带旧 ver 的 token 立即 401。

    back-compat: 无 `ver` claim 的旧 token 视为 ver=0；只要用户的
    `token_version` 还是 0 (即未 logout 过)，旧 token 仍可通过。
    """
    if auth_bypass_enabled():
        profile = dict(AUTH_BYPASS_PROFILE)
        profile["scopes"] = scopes_from_payload(None, role_override="admin")
        user = await _get_or_create_bypass_user(db)
        if user is not None:
            profile["user"] = user
        return profile

    if _desktop_local_token_matches(credentials):
        return await _desktop_local_profile(db)

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    payload = verify_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 拒绝 refresh token 被当 access 用
    tok_type = payload.get("type")
    if tok_type is not None and tok_type != TOKEN_TYPE_ACCESS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong token type; use an access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _check_legacy_token(payload, token)

    # 查 DB 拿 token_version；User.id 是 PK，走 indexed lookup。
    # F287：同一条 SELECT outerjoin 所属组织（仍为单条 SQL），停用组织
    # 与停用账号同口径拒绝（403）。
    result = await db.execute(
        select(User, Organization.id, Organization.is_active)
        .outerjoin(Organization, Organization.id == User.org_id)
        .where(User.id == user_id)
    )
    row = result.first()
    user = row[0] if row is not None else None
    if user is None:
        # 用户已删除 -- token 应当失效
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )
    org_row_id, org_active = (row[1], row[2]) if row is not None else (None, None)

    # ver 校验：旧 token 无 ver claim 视为 0。
    token_ver = int(payload.get("ver", 0))
    if token_ver != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token revoked, please re-login",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已停用",
        )
    if user.org_id is not None and (org_row_id is None or org_active is False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="所属组织已停用",
        )

    # security F-06：role 以 DB 实时值为准 —— 降级即时生效（此前 JWT claim
    # 优先，降级的 admin 在 access TTL 内仍持 admin role/scopes）。
    live_role = cast(str, user.role or "viewer")
    return {
        "user_id": user_id,
        "role": live_role,
        "org_id": user.org_id,
        "user": user,
        # ADR-0139 P3：有效 scope 集（claim ∩ DB 角色默认集）
        "scopes": scopes_from_payload(payload, role_override=live_role),
    }


async def get_current_user_optional_with_version(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """可选认证 + ver 校验（修复 bfd11544 回归）。

    #1346 把 upload/map 数据面升级到 ``get_current_user_with_version`` 以
    让 JWT 撤销即时生效，但该依赖**无 Bearer 即 401** —— 砍掉了这些路由
    文档明确支持的匿名会话流（X-Session-Token owner_token 判定所有权，
    #1109 矩阵/g1109 迁移整套语义）。本变体两者兼得：

    - 无 Bearer → 匿名哨兵（下游凭 owner_token 做会话所有权判定）；
    - 带 Bearer → 与 ``get_current_user_with_version`` 同强度：DB ver
      校验、撤销/停用即时生效（绝不回退到无 ver 的 optional 语义）。
    """
    if credentials is None:
        if auth_bypass_enabled():
            return dict(AUTH_BYPASS_PROFILE)
        from app.core.scopes import ANON_SCOPES

        return {"user_id": "anonymous", "role": "anonymous",
                "scopes": ANON_SCOPES}
    return await get_current_user_with_version(credentials=credentials, db=db)


async def require_admin(_user: dict = Depends(get_current_user_with_version)) -> dict:
    """要求当前用户具有 admin 角色（且 token_version 与 DB 一致）。

    审计 SEC-05：原先依赖 `get_current_user`（不查 DB），logout 后
    `User.token_version` bump，但旧 admin token 在 30min TTL 内仍能访问
    所有 admin 端点。现改为 `get_current_user_with_version`，使 logout
    对 admin 端点也立即生效。

    role 取值优先读 DB 中的 user 对象（实时），fallback 到 JWT claim。
    这样即使管理员被降级 (admin→viewer) 也能在下一次请求时生效，而非
    等 token 过期。
    """
    user_obj = _user.get("user")
    if user_obj is not None and getattr(user_obj, "role", None):
        role = user_obj.role
    else:
        role = _user.get("role")
    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return _user



class WsAuthError(Exception):
    """WebSocket bearer-auth failure; callers map ``code``/``reason`` to close."""

    def __init__(self, code: int, reason: str):
        self.code = int(code)
        self.reason = str(reason)
        super().__init__(self.reason)


async def authenticate_ws_token(token: str) -> dict:
    """Shared WS JWT auth (#1412 / FINDING-E-03).

    Mirrors the HTTP ``get_current_user_with_version`` kill-switches that the
    hand-rolled WS paths previously skipped:

    1. ``verify_token`` (sig + exp)
    2. access-type guard (refresh tokens rejected)
    3. ``_check_legacy_token`` — so ``JWT_REJECT_LEGACY_TOKENS`` applies to WS
    4. DB ``token_version`` + ``is_active`` + **所属组织状态**（F368）

    Returns ``{"user_id": str, "payload": dict}``. Raises :class:`WsAuthError`
    on failure. Missing or inactive users — and users whose organization is
    deactivated (R5 F287 only covered HTTP) — close with 4001 before any
    subscription or ownership check.
    """
    payload = verify_token(token)
    if payload is None:
        raise WsAuthError(4001, "Invalid token")

    tok_type = payload.get("type")
    if tok_type is not None and tok_type != TOKEN_TYPE_ACCESS:
        raise WsAuthError(4001, "Wrong token type")

    try:
        _check_legacy_token(payload, token)
    except HTTPException:
        raise WsAuthError(4001, "Legacy token rejected") from None

    user_id = payload.get("sub")
    if not user_id:
        raise WsAuthError(4001, "Invalid token payload")

    # F368：与 HTTP ``_live_identity`` 共用同一带组织状态的实时身份查询
    # （同一 async_db_session seam，同一 fail-closed 语义）。此前这里只查
    # ``token_version / is_active``：组织被停用后其活跃用户仍可用原 Bearer
    # 新建并长期保持 WS 连接（周期重认证也走这里）。
    kind, state = await _load_live_user_state(str(user_id))
    if kind == "error":
        raise WsAuthError(1011, "Auth unavailable")
    if kind != "ok" or state is None:
        raise WsAuthError(4001, "User no longer exists")
    if len(state) >= 6:
        token_ver, is_active, _role, org_id, org_row_id, org_active = state[:6]
    else:  # 兼容旧形态缓存条目：无组织信息时不做组织拒绝（同 _live_identity）
        token_ver, is_active, _role, org_id = state[:4]
        org_row_id, org_active = 0, None
    if int(payload.get("ver", 0)) != int(token_ver):
        raise WsAuthError(4001, "Token revoked, please re-login")
    # is_active 列无 NOT NULL / server_default，历史行可能为 NULL（视为启用）。
    if not is_active:
        raise WsAuthError(4001, "Account disabled")
    if org_id is not None and (org_row_id is None or org_active is False):
        raise WsAuthError(4001, "Organization disabled")

    return {"user_id": str(user_id), "payload": payload}


async def get_owner_token(
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
) -> Optional[str]:
    """提取 X-Session-Token 请求头 (SEC-08 匿名会话所有权校验)。"""
    return x_session_token


# verify_session_owner / require_owned_session (SEC-08 session-ownership
# guard) moved to app/services/auth_history_bridge.py (#1542): the guard's
# only external dependency is AsyncHistoryService.get_session_meta, and a
# core → services import is layer inversion (and dirties the mypy-ratchet
# zone). Signatures and FastAPI wiring are unchanged; callers import the
# pair from the bridge module now.

