"""#2388 Medium 安全/API 汇总：M1–M7 回归锁。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException


def test_m1_query_token_accepted_and_counted_when_flag_off(monkeypatch):
    from app.core.config import settings
    from app.core.owner_token_query import coalesce_owner_token
    from app.core import auth_metrics as metrics

    monkeypatch.setattr(settings, "OWNER_TOKEN_QUERY_REJECT", False)
    before = metrics.AUTH_OWNER_TOKEN_QUERY_ACCEPTED._value.get()
    assert coalesce_owner_token(header_token=None, query_token="tok-q") == "tok-q"
    assert metrics.AUTH_OWNER_TOKEN_QUERY_ACCEPTED._value.get() == before + 1
    # Header wins — no extra metric.
    assert coalesce_owner_token(header_token="tok-h", query_token="tok-q") == "tok-h"
    assert metrics.AUTH_OWNER_TOKEN_QUERY_ACCEPTED._value.get() == before + 1


def test_m1_query_token_rejected_when_flag_on(monkeypatch):
    from app.core.config import settings
    from app.core.owner_token_query import coalesce_owner_token

    monkeypatch.setattr(settings, "OWNER_TOKEN_QUERY_REJECT", True)
    with pytest.raises(HTTPException) as ei:
        coalesce_owner_token(header_token=None, query_token="tok-q")
    assert ei.value.status_code == 401
    # Header still works under reject mode.
    assert coalesce_owner_token(header_token="tok-h", query_token="tok-q") == "tok-h"


def test_m2_export_download_url_binds_caller_principal(monkeypatch):
    from collections import OrderedDict
    from urllib.parse import parse_qs, urlsplit

    from app.core.signing import verify_signature
    from app.services import export_storage

    fresh: OrderedDict[str, str] = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", fresh)
    # Sidecar 故意缺失 / 指向别人 —— 签发仍必须绑定调用方 principal。
    url = export_storage.export_download_url("frame.png", "session:caller")
    parsed = urlsplit(url)
    qs = parse_qs(parsed.query)
    exp, sig = qs["exp"][0], qs["sig"][0]
    assert verify_signature(parsed.path, exp, sig, principal="session:caller")
    assert not verify_signature(parsed.path, exp, sig, principal="session:other")
    # 即便 sidecar 稍后写成别人，调用方签名仍只认 caller。
    export_storage.remember_export_owner("frame.png", "session:sidecar")
    assert verify_signature(parsed.path, exp, sig, principal="session:caller")


def test_m4_url_signing_secret_dual_key_verify(monkeypatch):
    from app.core import signing
    from app.core.config import settings

    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "jwt-root-secret-key-32chars-min!!")
    monkeypatch.setattr(settings, "URL_SIGNING_SECRET", "")
    path = "/api/v1/export/download/x.png"
    exp, sig_jwt = signing.sign_path(path, ttl_seconds=300, principal="session:s")
    assert signing.verify_signature(path, exp, sig_jwt, principal="session:s")

    # Flip to dedicated secret: new signatures use it; old JWT-derived still verify.
    monkeypatch.setattr(settings, "URL_SIGNING_SECRET", "dedicated-url-signing-secret-32b")
    exp2, sig_new = signing.sign_path(path, ttl_seconds=300, principal="session:s")
    assert signing.verify_signature(path, exp2, sig_new, principal="session:s")
    assert signing.verify_signature(path, exp, sig_jwt, principal="session:s")


def test_m5_cpu_surface_path_detection():
    from app.core.cpu_surface_limits import (
        CPU_SURFACE_MAX_BODY_BYTES,
        CPU_SURFACE_MAX_REQUESTS,
        is_cpu_surface_path,
    )

    assert is_cpu_surface_path("/api/v1/atlas/jobs/preview-grid")
    assert is_cpu_surface_path("/api/v2/geocompute/plans/validate")
    assert is_cpu_surface_path("/api/v1/data-quality/autofix/dry-run")
    assert is_cpu_surface_path("/api/v1/data-quality/profile")
    assert not is_cpu_surface_path("/api/v1/geocompute/plans/execute")
    assert CPU_SURFACE_MAX_REQUESTS < 240
    assert CPU_SURFACE_MAX_BODY_BYTES < 100 * 1024 * 1024


def test_m5_body_limit_uses_cpu_cap():
    from app.core.body_limit import BodySizeLimitMiddleware, MAX_BODY_BYTES
    from app.core.cpu_surface_limits import CPU_SURFACE_MAX_BODY_BYTES

    mw = BodySizeLimitMiddleware(app=lambda *a, **k: None)
    assert mw._limit_for({"path": "/api/v1/atlas/jobs/preview-grid"}) == CPU_SURFACE_MAX_BODY_BYTES
    assert mw._limit_for({"path": "/api/v1/chat"}) == MAX_BODY_BYTES


def test_m7_history_docstring_no_grandfather():
    import inspect
    from app.services import history_service_async as mod

    doc = inspect.getdoc(mod) or ""
    assert "grandfather" not in doc.lower()
    assert "fail-closed" in doc.lower()
    assert "#1109" in doc
