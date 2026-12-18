"""Trust-boundary authz: anonymous publication ownership, series job IDOR, static admin."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes.publications import _creator_id
from app.api.routes.series_production import (
    _owned_series_job_stmt,
    _series_job_for_owner,
    get_series_production_job,
)
from app.api.routes.static import _is_platform_admin
from app.core.owner_tokens import OwnerTokenDigest
from app.services.publication.service import _owns


def test_anonymous_creators_do_not_own_each_others_rows():
    row_a = SimpleNamespace(creator_id="anonymous", owner_token=None)
    row_b = SimpleNamespace(creator_id="anonymous", owner_token=None)
    assert _owns(row_a, "anonymous", None) is False
    assert _owns(row_b, "anonymous", None) is False
    assert _owns(SimpleNamespace(creator_id="anon", owner_token=None), "anon", None) is False
    assert _owns(row_a, "anon", None) is False
    assert _owns(SimpleNamespace(creator_id="anon", owner_token=None), "anonymous", None) is False


def test_real_creator_id_still_matches():
    row = SimpleNamespace(creator_id="user-1", owner_token=None)
    assert _owns(row, "user-1", None) is True
    assert _owns(row, "user-2", None) is False
    assert _owns(row, "anonymous", None) is False
    assert _owns(SimpleNamespace(creator_id="anonymous", owner_token=None), "user-1", None) is False


def test_owner_token_digest_still_matches_first():
    token = "capability-token"
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    row = SimpleNamespace(creator_id="anonymous", owner_token=digest)
    assert _owns(row, "anonymous", token) is True
    wrapped = SimpleNamespace(
        creator_id="user-a", owner_token=OwnerTokenDigest(digest)
    )
    assert _owns(wrapped, "user-b", token) is True
    # Mismatch does not fall through to creator_id, including the anonymous sentinel.
    assert _owns(row, "anonymous", "other-token") is False
    assert _owns(wrapped, "user-a", "other-token") is False


def test_publication_route_creator_id_collapses_anonymous_sentinel():
    assert _creator_id({"user_id": "anonymous", "org_id": None}) is None
    assert _creator_id({"user_id": "anon"}) is None
    assert _creator_id({"user_id": "user-1", "org_id": "org-1"}) == "user-1"


def test_series_job_lookup_other_creator_is_none():
    other = SimpleNamespace(creator_id="user-b")
    assert _series_job_for_owner(other, "user-a") is None
    assert _series_job_for_owner(None, "user-a") is None
    assert _series_job_for_owner(SimpleNamespace(creator_id="anonymous"), "anonymous") is None
    mine = SimpleNamespace(creator_id="user-a")
    assert _series_job_for_owner(mine, "user-a") is mine

    params = set(_owned_series_job_stmt(4, "user-a").compile().params.values())
    assert 4 in params
    assert "user-a" in params
    assert "user-b" not in params


@pytest.mark.asyncio
async def test_series_job_route_other_owner_is_404(monkeypatch):
    class _DB:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, stmt):
            values = list(stmt.compile().params.values())
            assert "user-a" in values

            class _Result:
                def scalar_one_or_none(self):
                    return SimpleNamespace(creator_id="user-b", id=4)

            return _Result()

    monkeypatch.setattr("app.core.database.SessionLocal", lambda: _DB())
    with pytest.raises(HTTPException) as exc:
        await get_series_production_job(4, {"user_id": "user-a", "role": "viewer"})
    assert exc.value.status_code == 404
    assert exc.value.detail == "job not found"


def test_org_scoped_admin_is_not_blanket_static_admin():
    org_admin = {"user_id": "u-1", "role": "admin", "org_id": "org-1"}
    assert _is_platform_admin(org_admin) is False
    assert _is_platform_admin({"user_id": "u-1", "role": "admin"}) is True
    assert _is_platform_admin({"user_id": "u-1", "role": "admin", "org_id": ""}) is True
    assert _is_platform_admin({"user_id": "u-1", "role": "admin", "org_id": None}) is True


def test_platform_admin_role_check_inputs():
    assert _is_platform_admin({"user_id": "u-1", "role": "viewer"}) is False
    assert _is_platform_admin({"user_id": "u-1", "role": "anonymous"}) is False
    assert _is_platform_admin({"user_id": "anonymous", "role": "admin"}) is False
    assert _is_platform_admin({"user_id": "", "role": "admin"}) is False
    assert _is_platform_admin({"role": "admin"}) is False
    assert _is_platform_admin(None) is False
    assert _is_platform_admin({}) is False
