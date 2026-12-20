"""Export/import must own body.session_id before submit; omit the check when absent."""
from __future__ import annotations

from app.api.routes import project_exchange as routes
from app.schemas.project_exchange_schema import ExportSubmitRequest, ImportSubmitRequest
from app.services import auth_history_bridge
from app.services.project_exchange import exporter, importer

_USER = {"user_id": "user-1"}
_TOKEN = "owner-tok"
_SESSION = "sess-owned"
_RECEIPT = {
    "job_id": "job-1",
    "status": "queued",
    "idempotent_reuse": False,
    "message": "",
}


def _install(monkeypatch):
    order: list[tuple] = []

    async def fake_verify(db, session_id, user_id=None, owner_token=None):
        order.append(("verify", session_id, user_id, owner_token, db))
        return object()

    async def fake_submit_export(*args, **kwargs):
        order.append(("submit_export", kwargs.get("session_id")))
        return dict(_RECEIPT)

    async def fake_submit_import(*args, **kwargs):
        order.append(("submit_import", kwargs.get("session_id")))
        return dict(_RECEIPT)

    monkeypatch.setattr(auth_history_bridge, "verify_session_owner", fake_verify)
    monkeypatch.setattr(exporter, "submit_export", fake_submit_export)
    monkeypatch.setattr(importer, "submit_import", fake_submit_import)
    return order


async def test_export_verifies_body_session_before_submit(monkeypatch):
    order = _install(monkeypatch)
    db = object()
    body = ExportSubmitRequest(session_id=_SESSION)

    await routes.export_project_package(
        "proj-1", body, user=_USER, owner_token=_TOKEN, db=db)

    assert [step[0] for step in order] == ["verify", "submit_export"]
    assert order[0][1:] == (_SESSION, _USER["user_id"], _TOKEN, db)
    assert order[1][1] == _SESSION


async def test_import_verifies_body_session_before_submit(monkeypatch):
    order = _install(monkeypatch)
    db = object()
    body = ImportSubmitRequest(package_upload_id="pkgnz1", session_id=_SESSION)

    await routes.submit_import_route(
        body, user=_USER, owner_token=_TOKEN, db=db)

    assert [step[0] for step in order] == ["verify", "submit_import"]
    assert order[0][1:] == (_SESSION, _USER["user_id"], _TOKEN, db)
    assert order[1][1] == _SESSION


async def test_missing_session_id_skips_owner_check(monkeypatch):
    order = _install(monkeypatch)

    await routes.export_project_package(
        "proj-1",
        ExportSubmitRequest(session_id=None),
        user=_USER,
        owner_token=_TOKEN,
        db=object(),
    )
    assert [step[0] for step in order] == ["submit_export"]

    order.clear()
    await routes.submit_import_route(
        ImportSubmitRequest(package_upload_id="pkgnz1", session_id=None),
        user=_USER,
        owner_token=_TOKEN,
        db=object(),
    )
    assert [step[0] for step in order] == ["submit_import"]
