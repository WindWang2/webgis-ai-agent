"""短时下载票据（GOAL-20261130-02 WP3）。

问题：下载端点的授权走 Bearer / X-Session-Token **header** —— 浏览器
原生导航（`<a href>`）无法携带，于是大文件只能经 apiFetchBlob 全量
Blob 进 JS 内存（OOM 面）。票据 = 服务端发放的**短时、单资源、绑定
主体**的 HMAC 能力 URL：铸造走鉴权 fetch，兑换用原生导航（浏览器
接管进度/续传），字节永远不进 JS 堆。

语义（对齐既有先例）：
- 签名：HMAC-SHA256，域分离 ``webgis:download-ticket:v1``（signing.py
  同款 HKDF 域分离；与静态 URL 签名、JWT 互不共享密钥命名空间）。
- 签名输入：``{file_id}|{disposition}|{binding}|{version}|{exp}``（前四段
  长度前缀）—— 资源替换（换 file_id）或**字节身份变化**（换 version）
  即破坏签名。GOAL-20261201-04：version = 不可变字节身份锚（`{sha}@{size}`
  / `size:{n}` / 空 = 权威无锚）；旧票（3 段签名）切换后验签失败 → 重新
  铸票（TTL ≤3600s、现铸现用，切割窗口 ≤1h；D1 决策）。
- 绑定：``u:{user_id}``（登录主体）或 ``s:{owner_digest}:{session_id}``
  （匿名会话；DB 只存 digest，raw token 不可反向 —— 兑换时以票据内
  会话声明为能力，资源归属仍逐一复核，见 detail.authorized_session；
  且 digest 与**当前** Conversation.owner_token 恒时复核 —— owner
  rotate / 会话转登录后旧票立即失效，D2 决策）。
- TTL 默认 600s（min 60 / max 3600）；TTL 内可重放（断点续传需要），
  与既有 export 签名 URL（1h）同一信任级。
- 铸造授权 = 以**真实调用方身份**过 detail 解析器（各权威守卫内聚）；
  兑换 = 验签 + 以票据派生身份再过解析器（纵深：签名只证明"发过"，
  资源归属/字节身份每次兑换都复检）。
- 日志纪律：票据 query 不入日志面（路由层不记录 full query string）。
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import NamedTuple, Optional

TICKET_INFO = b"webgis:download-ticket:v1"

DEFAULT_TTL_S = 600
MIN_TTL_S = 60
MAX_TTL_S = 3600


class TicketClaims(NamedTuple):
    file_id: str
    disposition: str
    binding: str
    #: 不可变字节身份锚（GOAL-20261201-04）：``{sha256}@{size}`` /
    #: ``size:{n}`` / ""（权威无锚）。恒参与签名 —— 字节已变 → 验签即失败，
    #: 不存在"旧票出新字节"。
    version: str = ""
    exp: int = 0


def _secret() -> bytes:
    from app.core.signing import _secret as base_secret

    base = base_secret()
    prk = hmac.new(TICKET_INFO, base, hashlib.sha256).digest()
    return hmac.new(prk, TICKET_INFO + b"\x01", hashlib.sha256).digest()


def _signature(claims: TicketClaims) -> str:
    # R1-B F-10（纵深）：长度前缀拼接消除 `|` 歧义 —— 当前各 id 生产方
    # 不产生 `|`，此加固防未来 id 引入分隔符时的签名歧义。
    # GOAL-20261201-04 D1：version 段恒参与签名（"" 亦然）—— 同一
    # file_id 的不同字节身份持有不同票据，互不兑换。
    parts = (claims.file_id, claims.disposition, claims.binding, claims.version)
    msg = "".join(f"{len(p)}:{p}" for p in parts) + f"|{claims.exp}"
    return hmac.new(_secret(), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def user_binding(user_id: str | None) -> str:
    """登录主体绑定（空 user_id → 空 binding，铸造直接拒绝）。"""
    return f"u:{user_id}" if user_id else ""


def session_binding(owner_token_digest: str, session_id: str) -> str:
    """匿名会话绑定：owner digest + 会话声明（资源归属在兑换时复核）。"""
    return f"s:{owner_token_digest}:{session_id}"


def mint_ticket(
    file_id: str,
    binding: str,
    *,
    disposition: str = "attachment",
    ttl_seconds: int = DEFAULT_TTL_S,
    version: str = "",
) -> tuple[str, int]:
    """→ (sig, exp)。file_id/binding 由调用方保证已过授权。

    ``version``：不可变字节身份锚（见 TicketClaims.version）—— 调用方
    从 detail 证据派生（detail.version_anchor_for），不在本层发明。
    """
    exp = int(time.time()) + max(MIN_TTL_S, min(int(ttl_seconds), MAX_TTL_S))
    claims = TicketClaims(file_id=file_id, disposition=disposition,
                          binding=binding, version=str(version or ""),
                          exp=exp)
    return _signature(claims), exp


def ticket_url(
    file_id: str,
    binding: str,
    *,
    disposition: str = "attachment",
    ttl_seconds: int = DEFAULT_TTL_S,
    version: str = "",
) -> tuple[str, int]:
    """→ (完整 first-party 兑换 URL, exp)。query 不含任何 bearer/token。"""
    from urllib.parse import quote, urlencode

    sig, exp = mint_ticket(file_id, binding, disposition=disposition,
                           ttl_seconds=ttl_seconds, version=version)
    query = urlencode({
        "file_id": file_id, "disposition": disposition,
        "binding": binding, "exp": exp, "sig": sig,
        **({"v": version} if version else {}),
    }, quote_via=quote)
    return f"/api/v1/files/download?{query}", exp


def verify_ticket(
    file_id: str,
    binding: str,
    disposition: str,
    exp: int | str | None,
    sig: str | None,
    version: str = "",
) -> Optional[TicketClaims]:
    """验签 + 过期检查；失败 → None（调用方 404/403，不泄漏原因）。

    ``version`` 来自 query ``v``（缺省 ""）。签名恒含 version 段 ——
    携带错误/缺失 v 的旧格式票据直接验签失败（typed 404）。
    """
    if not sig or exp is None or not file_id or not binding:
        return None
    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        return None
    if exp_int < int(time.time()):
        return None
    claims = TicketClaims(file_id=file_id, disposition=disposition,
                          binding=binding, version=str(version or ""),
                          exp=exp_int)
    expected = _signature(claims)
    if not hmac.compare_digest(expected.encode(), str(sig).encode()):
        return None
    if claims.disposition not in ("attachment", "inline"):
        return None
    return claims


class TicketIdentity(NamedTuple):
    """票据派生身份（兑换路径专用）。"""

    pseudo_user: Optional[dict]
    authorized_session: Optional[str]
    #: s: 绑定内嵌的 owner digest（兑换时与当前会话权威恒时复核 —— D2）。
    owner_digest: Optional[str]


def identity_from_binding(claims: TicketClaims) -> TicketIdentity:
    """票据派生身份 → TicketIdentity。

    - ``u:{uid}`` → 伪 user dict（解析器按登录主体走常规授权链）。
    - ``s:{digest}:{sid}`` → authorized_session=sid + digest（解析器跳过
      raw-token 复核、改为资源-会话归属断言 + **当前 digest 复核**；
      digest 不参与二次哈希）。绑定畸形 → 全 None（调用方 fail-closed）。
    """
    if claims.binding.startswith("u:"):
        uid = claims.binding[2:]
        if uid:
            return TicketIdentity({"user_id": uid}, None, None)
        return TicketIdentity(None, None, None)
    if claims.binding.startswith("s:"):
        parts = claims.binding.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return TicketIdentity(None, parts[2], parts[1])
    return TicketIdentity(None, None, None)


def owner_digest_for_token(owner_token: str | None) -> str:
    from app.core.owner_tokens import owner_token_digest

    if not owner_token:
        return ""
    try:
        return owner_token_digest(owner_token)
    except (TypeError, UnicodeError):
        return ""
