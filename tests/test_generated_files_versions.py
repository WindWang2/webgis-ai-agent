"""GOAL-20261201-04 WP3/WP4：不可变字节身份锚 + owner 权威兑换复核。

真实纪律（与 journeys 同款）：FastAPI 全路由栈 + 真实 SQLite + 真实
exports/owner sidecar + 真实 delivery durable 行；mock 仅 HTTP 身份哨兵。

W3：铸票即锚定 {sha}@{size}（sha 权威）/ size:{n}（stat 权威）——
    字节替换后旧票 typed 409（不悄悄出新字节）；篡改 v → 404（验签）。
W4：s: 绑定兑换复核**当前** Conversation 权威 —— owner rotate /
    匿名转登录 / 会话删除 → 旧票立即 404（#2311 披露残留闭环）。
"""
import hashlib
from typing import Optional
from urllib.parse import parse_qsl, quote, urlparse

import pytest
from fastapi import FastAPI, Header
from fastapi import Request as FastapiRequest  # noqa: N811 — 测试身份注解用
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import generated_files as generated_files_routes
from app.core import auth
from app.core.auth import get_current_user_optional, get_owner_token
from app.core.database import get_async_db

CATALOG_V2 = "/api/v1/files/sessions/{sid}"
MINT = "/api/v1/files/download-ticket"


@pytest.fixture()
async def versions_env(tmp_path, monkeypatch):
    db_file = tmp_path / "versions.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("USE_REDIS", "false")
    monkeypatch.setenv("CELERY_BROKER_URL", "memory://")
    monkeypatch.setenv("CELERY_RESULT_BACKEND", "cache+memory://")

    sync_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    from app.models.db_model import Base as FullBase

    FullBase.metadata.create_all(sync_engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    async_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    sync_factory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(__import__("app.core.database", fromlist=["SessionLocal"]),
                        "SessionLocal", sync_factory)

    from app.models.db_model import Conversation

    with sync_factory() as db:
        db.add(Conversation(id="sess-1", user_id="user-1", title="V"))
        db.add(Conversation(id="sess-anon", owner_token="anon-token-1", title="VA"))
        db.commit()

    app = FastAPI()

    async def get_db():
        async with async_factory() as s:
            yield s

    def identity(request: FastapiRequest):
        return {"user_id": request.headers.get("X-Test-User", "anonymous")}

    async def fake_owner_token(
        x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    ) -> Optional[str]:
        return x_session_token

    app.include_router(generated_files_routes.router, prefix="/api/v1")
    app.dependency_overrides.update({
        get_async_db: get_db,
        get_current_user_optional: identity,
        get_owner_token: fake_owner_token,
        auth.get_current_user_with_version: identity,
    })

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"client": client, "sync_factory": sync_factory}

    try:
        await async_engine.dispose()
    except Exception:  # noqa: BLE001
        pass


def _seed_export(name: str, payload: bytes, owner_session: str):
    from app.services import export_paths, export_storage

    (export_paths.ensure_exports_root() / name).write_bytes(payload)
    export_storage.set_export_owner(name, f"session:{owner_session}")


async def _mint(client, file_id: str, *, token: Optional[str] = None,
                user: Optional[str] = None):
    headers = {"X-Session-Token": token} if token else (
        {"X-Test-User": user} if user else {})
    return await client.post(MINT, json={"file_id": file_id}, headers=headers)


# ── WP3：版本锚 ──────────────────────────────────────────────────────


async def test_mint_anchors_sha_version(versions_env):
    """有 sha 权威（预算内计算）→ version = {sha256}@{size}。"""
    client = versions_env["client"]
    payload = b"PNG-payload-v1"
    _seed_export("v_map.png", payload, "sess-1")
    mint = await _mint(client, "ref:export/v_map.png", user="user-1")
    assert mint.status_code == 200, mint.text
    body = mint.json()
    assert body["version"] == f"{hashlib.sha256(payload).hexdigest()}@{len(payload)}"


    assert quote(body["version"], safe="") in body["ticket_url"]


async def test_stale_bytes_rejected_typed(versions_env):
    """铸票后字节替换 → 兑换 409（不悄悄回退最新版；重新铸票可取新版）。"""
    client = versions_env["client"]
    _seed_export("v_stale.png", b"original-bytes", "sess-1")
    mint = await _mint(client, "ref:export/v_stale.png", user="user-1")
    assert mint.status_code == 200
    # 同名同路径替换字节（生产者再生场景）。
    _seed_export("v_stale.png", b"regenerated-bytes!!", "sess-1")
    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 409, "旧版本票据必须拒绝，不允许静默出新字节"
    # 重新铸票 = 取当前版（正常 200，字节为新版）。
    mint2 = await _mint(client, "ref:export/v_stale.png", user="user-1")
    assert mint2.status_code == 200
    fresh = await client.get(mint2.json()["ticket_url"])
    assert fresh.status_code == 200
    assert fresh.content == b"regenerated-bytes!!"


def test_size_only_authority_anchor_semantics():
    """stat 权威（无 digest）→ size: 锚；size 变化 → False；budget 外
    sha 锚退化为 size 比对（诚实 stat 级）。"""
    from app.schemas.generated_files_schema import FileEvidence
    from app.services.generated_files.detail import (
        version_anchor_for,
        version_matches_evidence,
    )

    # 无 digest、有 size → size 锚。
    anchor = version_anchor_for(FileEvidence(attestation="stat_only", size_bytes=100))
    assert anchor == "size:100"
    assert version_matches_evidence(
        anchor, FileEvidence(attestation="stat_only", size_bytes=100)) is True
    assert version_matches_evidence(
        anchor, FileEvidence(attestation="stat_only", size_bytes=101)) is False

    # sha@size 锚 + 兑换端 digest 可算 → digest 恒时比对（size 顺带核对）。
    sha = hashlib.sha256(b"abc").hexdigest()
    anchored = f"{sha}@3"
    assert version_matches_evidence(
        anchored, FileEvidence(attestation="producer_receipt", size_bytes=3,
                               sha256=sha)) is True
    assert version_matches_evidence(
        anchored, FileEvidence(attestation="producer_receipt", size_bytes=3,
                               sha256=hashlib.sha256(b"xyz").hexdigest())) is False

    # sha 锚但预算外（无 digest）→ 退化为 size 相等（stat 级）。
    assert version_matches_evidence(
        anchored, FileEvidence(attestation="stat_only", size_bytes=3)) is True
    assert version_matches_evidence(
        anchored, FileEvidence(attestation="stat_only", size_bytes=99)) is False

    # 双侧均不可核对 → fail-closed。
    assert version_matches_evidence(
        anchored, FileEvidence(attestation="none")) is False
    # 无锚 → None（既有语义）。
    assert version_matches_evidence("", FileEvidence(attestation="none")) is None


async def test_tampered_v_query_rejected(versions_env):
    """携带错误 v 的兑换 → 验签失败 404（不存在绕过锚的通道）。"""
    client = versions_env["client"]
    _seed_export("v_tamper.png", b"tamper-check", "sess-1")
    mint = await _mint(client, "ref:export/v_tamper.png", user="user-1")
    assert mint.status_code == 200
    url = mint.json()["ticket_url"]
    wrong_v = url.replace(
        quote(mint.json()["version"], safe=""), quote("0" * 64, safe=""))
    resp = await client.get(wrong_v)
    assert resp.status_code == 404
    # 缺 v 的兑换必须验签失败（version 恒参与签名）。


    stripped = urlparse(url)._replace(query="&".join(
        f"{k}={val}" for k, val in parse_qsl(urlparse(url).query)
        if k != "v")).geturl()
    resp2 = await client.get(stripped)
    assert resp2.status_code == 404


async def test_range_still_works_within_valid_ticket(versions_env):
    """有效票据内 Range 续传不受版本锚影响（206 + 精确字节）。"""
    client = versions_env["client"]
    payload = b"0123456789abcdef" * 4
    _seed_export("v_range.png", payload, "sess-1")
    mint = await _mint(client, "ref:export/v_range.png", user="user-1")
    url = mint.json()["ticket_url"]
    part1 = await client.get(url, headers={"Range": "bytes=0-7"})
    assert part1.status_code == 206
    assert part1.content == payload[:8]
    part2 = await client.get(url, headers={"Range": "bytes=8-15"})
    assert part2.status_code == 206
    assert part2.content == payload[8:16]


# ── WP4：owner 权威兑换复核 ──────────────────────────────────────────


async def test_owner_rotate_revokes_outstanding_ticket(versions_env):
    """#2311 披露残留闭环：owner rotate 后未过期票据兑换 → 404。"""
    client = versions_env["client"]
    sync_factory = versions_env["sync_factory"]
    _seed_export("v_rotate.png", b"rotate-check", "sess-anon")
    mint = await _mint(client, "ref:export/v_rotate.png", token="anon-token-1")
    assert mint.status_code == 200
    ok = await client.get(mint.json()["ticket_url"])
    assert ok.status_code == 200

    # rotate：会话凭据更新为新 raw token（列自动 digest）。
    from app.models.db_model import Conversation

    with sync_factory() as db:
        conv = db.get(Conversation, "sess-anon")
        conv.owner_token = "anon-token-2"
        db.commit()

    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 404, "rotate 后旧票据必须失效（D2）"
    # 新凭据可继续铸票/兑换（未误伤合法链）。
    mint2 = await _mint(client, "ref:export/v_rotate.png", token="anon-token-2")
    assert mint2.status_code == 200
    assert (await client.get(mint2.json()["ticket_url"])).status_code == 200


async def test_claimed_session_kills_anonymous_ticket(versions_env):
    """匿名→登录认领后：旧匿名票据 → 404（user 优先语义对齐 _authorize）。"""
    client = versions_env["client"]
    sync_factory = versions_env["sync_factory"]
    _seed_export("v_claim.png", b"claim-check", "sess-anon")
    mint = await _mint(client, "ref:export/v_claim.png", token="anon-token-1")
    assert mint.status_code == 200

    from app.models.db_model import Conversation

    with sync_factory() as db:
        conv = db.get(Conversation, "sess-anon")
        conv.user_id = "user-9"
        db.commit()

    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 404, "已认领会话对匿名票据必须关闭"


async def test_deleted_session_kills_ticket(versions_env):
    """会话删除 → 未过期票据 404（权威行不存在即整体失效）。"""
    client = versions_env["client"]
    sync_factory = versions_env["sync_factory"]
    _seed_export("v_del.png", b"delete-check", "sess-anon")
    mint = await _mint(client, "ref:export/v_del.png", token="anon-token-1")
    assert mint.status_code == 200

    from app.models.db_model import Conversation

    with sync_factory() as db:
        conv = db.get(Conversation, "sess-anon")
        db.delete(conv)
        db.commit()

    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 404


async def test_logged_in_ticket_positive_control(versions_env):
    """u: 绑定链回归：登录铸票 → 无 header 兑换 200（未误伤）。"""
    client = versions_env["client"]
    _seed_export("v_user.png", b"user-check", "sess-1")
    mint = await _mint(client, "ref:export/v_user.png", user="user-1")
    assert mint.status_code == 200
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.content == b"user-check"


async def test_forge_binding_digest_rejected(versions_env):
    """s: 绑定 digest 篡改（他人会话 digest）→ 兑换权威复核 404。"""
    client = versions_env["client"]
    _seed_export("v_forge.png", b"forge-check", "sess-anon")
    mint = await _mint(client, "ref:export/v_forge.png", token="anon-token-1")
    assert mint.status_code == 200
    # 用错误 token 的 digest 重签：票据验签能过（自签），但兑换权威
    # 复核当前会话 digest ≠ 票据内嵌 digest → 404。
    from app.core.owner_tokens import owner_token_digest
    from app.services.generated_files import tickets as tk

    wrong_digest = owner_token_digest("attacker-token")
    forged_binding = f"s:{wrong_digest}:sess-anon"
    sig, exp = tk.mint_ticket("ref:export/v_forge.png", forged_binding, version="")
    from urllib.parse import urlencode
    query = urlencode({
        "file_id": "ref:export/v_forge.png", "disposition": "attachment",
        "binding": forged_binding, "exp": exp, "sig": sig,
    }, quote_via=quote)
    resp = await client.get(f"/api/v1/files/download?{query}")
    assert resp.status_code == 404, "内嵌他人 digest 的票据必须被权威复核拒绝"


async def test_physical_replacement_detected_without_authority_update(versions_env):
    """R1 P1：物理字节替换而权威回执未变 → 兑换仍须 409（独立磁盘 digest）。"""
    client = versions_env["client"]
    _seed_export("v_phys.png", b"physical-original", "sess-1")
    mint = await _mint(client, "ref:export/v_phys.png", user="user-1")
    assert mint.status_code == 200
    # 直接覆盖物理字节（不更新任何权威记录；同长度不同内容）。
    _seed_export("v_phys.png", b"physical-replaced", "sess-1")
    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 409, "独立磁盘 digest 必须识别物理替换"


def test_old_three_part_ticket_signature_rejected():
    """旧格式（3 段签名、无 version）票据验签失败（部署窗口内重新铸票）。"""
    import hashlib
    import hmac as hmac_mod
    import time as time_mod

    from app.services.generated_files import tickets as tk

    secret = tk._secret()
    binding = tk.user_binding("user-1")
    exp = int(time_mod.time()) + 300
    old_msg = "".join(f"{len(p)}:{p}" for p in (
        "ref:export/x.png", "attachment", binding,
    )) + f"|{exp}"
    old_sig = hmac_mod.new(secret, old_msg.encode(), hashlib.sha256).hexdigest()
    assert tk.verify_ticket(
        "ref:export/x.png", binding, "attachment", exp, old_sig,
        version="") is None
