"""F-SEC-05：栅格 / 导出签名 URL 绑定属主，栅格 TTL 缩短。"""
from __future__ import annotations

from app.core.owner_tokens import OwnerTokenDigest, owner_token_digest
from app.core.signing import (
    RASTER_URL_TTL_S,
    auth_user_principal,
    export_capability_path,
    make_signature,
    principal_binding,
    raster_capability_path,
    session_capability_principal,
    sign_path,
    signed_raster_query,
    signed_terrain_query,
    terrain_capability_path,
    verify_signature,
)


def test_raster_ttl_aligns_with_access_token_window():
    # #2384: 30min access JWT window (was 3600 after F-SEC-05).
    assert RASTER_URL_TTL_S == 1800


def test_raster_signature_bound_to_owner_and_rotates():
    path = "/api/v1/sessions/s1/raster/ndvi.png"
    q = signed_raster_query(path, owner_token="tok-123")
    exp = dict(part.split("=", 1) for part in q.split("&"))["exp"]
    sig = dict(part.split("=", 1) for part in q.split("&"))["sig"]
    bound = raster_capability_path(path, owner_token="tok-123")
    assert verify_signature(bound, exp, sig, bind_export=False)
    # 未绑定或其它属主不得过验
    assert not verify_signature(path, exp, sig, bind_export=False)
    rotated = raster_capability_path(path, owner_token="tok-rotated")
    assert not verify_signature(rotated, exp, sig, bind_export=False)


def test_raster_binding_stable_for_stored_digest():
    raw = "transport-secret"
    verifier = OwnerTokenDigest(owner_token_digest(raw))
    path = "/api/v1/sessions/s1/raster/x.png"
    assert raster_capability_path(path, owner_token=raw) == raster_capability_path(
        path, owner_token=verifier
    )


def test_export_sign_path_binds_principal_receipt(monkeypatch):
    # 属主回查已下沉 services 侧（#1542 层边界：core 不 import services），
    # 签名调用方经 export_owner_for_path 注入 principal；这里走真实回查。
    from collections import OrderedDict

    from app.services import export_storage
    from app.services.export_storage import export_owner_for_path

    fresh: OrderedDict[str, str] = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", fresh)
    path = "/api/v1/export/download/frame.png"
    export_storage.remember_export_owner("frame.png", "session:s")
    exp, sig = sign_path(path, ttl_seconds=300,
                         principal=export_owner_for_path(path))
    assert verify_signature(path, exp, sig, principal="session:s")
    # 属主轮换后旧签名失效
    assert not verify_signature(path, exp, sig, principal="session:other")
    # 未绑定的裸路径签名不能再当下载能力
    unbound = make_signature(path, int(exp) if not isinstance(exp, int) else exp)
    assert not verify_signature(path, exp, unbound, principal="session:s")


def test_non_export_paths_remain_unbound():
    exp, sig = sign_path("foo/bar.png", ttl_seconds=300)
    assert verify_signature("foo/bar.png", exp, sig)
    assert export_capability_path("foo/bar.png") == "foo/bar.png"


def test_principal_binding_matches_digest():
    assert principal_binding("session:s") == owner_token_digest("session:s")
    assert principal_binding(None) == ""

def test_auth_user_principal_format():
    assert auth_user_principal("u1", 3) == "user:u1:ver3"
    assert auth_user_principal("u1", None) == "user:u1:ver0"


def test_session_capability_prefers_owner_token_over_user():
    assert session_capability_principal(owner_token="tok", user_id="u1", token_version=1) == "tok"
    assert session_capability_principal(user_id="u1", token_version=2) == "user:u1:ver2"
    assert session_capability_principal() is None


def test_authenticated_raster_signature_bound_to_user_ver():
    """#2384: 认证会话无 owner_token 时能力串绑定 user:ver；ver bump 后旧签失效。"""
    path = "/api/v1/sessions/s-auth/raster/dem.png"
    principal = auth_user_principal("alice", 5)
    q = signed_raster_query(path, owner_token=principal)
    parts = dict(part.split("=", 1) for part in q.split("&"))
    bound = raster_capability_path(path, owner_token=principal)
    assert verify_signature(bound, parts["exp"], parts["sig"], bind_export=False)
    # 裸路径或登出后 ver bump 不得过验
    assert not verify_signature(path, parts["exp"], parts["sig"], bind_export=False)
    bumped = raster_capability_path(path, owner_token=auth_user_principal("alice", 6))
    assert not verify_signature(bumped, parts["exp"], parts["sig"], bind_export=False)


def test_authenticated_terrain_signature_bound_to_user_ver():
    principal = auth_user_principal("bob", 1)
    q = signed_terrain_query("sid-1", "ref:dem", owner_token=principal)
    parts = dict(part.split("=", 1) for part in q.lstrip("?").split("&"))
    bound = terrain_capability_path("sid-1", "ref:dem", owner_token=principal)
    assert verify_signature(bound, parts["exp"], parts["sig"], bind_export=False)
    assert not verify_signature(
        terrain_capability_path("sid-1", "ref:dem"),
        parts["exp"], parts["sig"], bind_export=False,
    )
    assert not verify_signature(
        terrain_capability_path(
            "sid-1", "ref:dem", owner_token=auth_user_principal("bob", 2),
        ),
        parts["exp"], parts["sig"], bind_export=False,
    )


def test_raster_max_exp_caps_reissue():
    path = "/api/v1/sessions/s1/raster/x.png"
    q = signed_raster_query(path, owner_token="tok", max_exp=int(__import__("time").time()) + 120)
    exp = int(dict(part.split("=", 1) for part in q.split("&"))["exp"])
    assert exp <= int(__import__("time").time()) + 120

