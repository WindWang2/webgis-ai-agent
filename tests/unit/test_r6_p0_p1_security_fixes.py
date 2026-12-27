"""R6 review F292–F299 (issues #2511–#2518) P0/P1 security regression tests."""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import rasterio
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

REPO = Path(__file__).resolve().parents[2]


def _write_geotiff(path: Path, value: float = 42.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.full((4, 4), value, dtype="float32")
    with rasterio.open(
        path, "w", driver="GTiff", width=4, height=4, count=1,
        dtype="float32", crs="EPSG:3857",
        transform=rasterio.Affine(10, 0, 0, 0, -10, 40),
    ) as dst:
        dst.write(arr, 1)
    return path


_ZONES = {
    "type": "FeatureCollection",
    "features": [{
        "type": "Feature",
        "properties": {"id": "z1"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[1, 0], [30, 0], [30, 35], [1, 35], [1, 0]]],
        },
    }],
}


# ── F292 (#2511) ──────────────────────────────────────────────────────

def test_f292_settings_desktop_local_token_strength():
    from app.core.config import Settings
    with pytest.raises(Exception):
        Settings(DESKTOP_LOCAL_TOKEN="short")
    s = Settings(DESKTOP_LOCAL_TOKEN="a" * 64)
    assert s.DESKTOP_LOCAL_TOKEN == "a" * 64


@pytest.mark.asyncio
async def test_f292_desktop_local_token_bearer_auth(monkeypatch):
    from app.core import auth

    monkeypatch.setattr(auth.settings, "DESKTOP_LOCAL_TOKEN", "tok_" + "x" * 60, raising=False)
    monkeypatch.setattr(auth.settings, "AUTH_DISABLED", False, raising=False)

    good = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok_" + "x" * 60)
    profile = await auth.get_current_user(credentials=good)
    assert profile["role"] == "admin"
    assert profile["scopes"]

    with pytest.raises(HTTPException) as exc:
        await auth.get_current_user(credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong"))
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc2:
        await auth.get_current_user(credentials=None)
    assert exc2.value.status_code == 401


@pytest.mark.asyncio
async def test_f292_desktop_local_guard_middleware_blocks_rebinding_and_cross_origin():
    from app.core.desktop_local_guard import DesktopLocalGuardMiddleware

    reached = []

    async def inner_app(scope, receive, send):
        reached.append(scope["type"])
        if scope["type"] == "websocket":
            await send({"type": "websocket.accept"})
        else:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

    mw = DesktopLocalGuardMiddleware(inner_app)

    async def run(scope, headers):
        sent = []
        async def receive():
            return {"type": "http.request", "body": b""}
        async def send(msg):
            sent.append(msg)
        await mw({**scope, "headers": headers}, receive, send)
        return sent

    sent = await run({"type": "http"}, [(b"host", b"evil.example.com")])
    assert sent[0]["status"] == 403 and not reached

    sent = await run({"type": "http"}, [(b"host", b"127.0.0.1:54321"), (b"origin", b"http://evil.example.com")])
    assert sent[0]["status"] == 403 and not reached

    sent = await run({"type": "http"}, [(b"host", b"127.0.0.1:54321"), (b"origin", b"http://127.0.0.1:4000")])
    assert sent[0]["status"] == 200 and reached == ["http"]

    ws_sent = await run({"type": "websocket"}, [(b"host", b"evil.example.com")])
    assert ws_sent[0]["type"] == "websocket.close" and ws_sent[0]["code"] == 4403


def test_f292_desktop_files_node_syntax_and_no_auth_disabled():
    desktop = REPO / "prototype" / "agent_harness" / "desktop"
    for name in ("main.cjs", "preload.cjs", "real-stack.cjs"):
        subprocess.run(["node", "--check", str(desktop / name)], check=True)
    src = (desktop / "real-stack.cjs").read_text(encoding="utf-8")
    assert "AUTH_DISABLED: 'true'" not in src
    assert "AUTH_DISABLED: 'false'" in src
    assert "DESKTOP_LOCAL_TOKEN: localToken" in src
    assert "NEXT_PUBLIC_AUTH_DISABLED: 'true'" not in src
    assert "getLocalToken" in (desktop / "preload.cjs").read_text(encoding="utf-8")


# ── F293 + F299 (#2512 / #2518) ────────────────────────────────────────

def test_f293_quantile_scope_isolation_and_f299_driver_whitelist(monkeypatch, tmp_path):
    from app.tools.capability_ecosystem_tools import _conditional_quantile_zonal_stats_impl
    from app.core.runtime_context import bind_runtime_context
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path), raising=False)
    attacker_root = tmp_path / "attacker_sid"
    victim_root = tmp_path / "victim_sid"
    attacker_tif = _write_geotiff(attacker_root / "ok.tif", 5.0)
    victim_tif = _write_geotiff(victim_root / "private.tif", 99.0)

    monkeypatch.setattr(
        "app.services.scoped_raster_paths.scoped_raster_roots",
        lambda session_id=None, project_id=None: [attacker_root if session_id == "attacker_sid" else victim_root],
    )

    with bind_runtime_context(session_id="attacker_sid"):
        r_cross = _conditional_quantile_zonal_stats_impl(_ZONES, str(victim_tif), [0.5], "", None)
        assert r_cross["success"] is False
        assert r_cross["code"] == "RASTER_PATH_FORBIDDEN"

        vrt_path = attacker_root / "evil.vrt"
        vrt_path.parent.mkdir(parents=True, exist_ok=True)
        vrt_path.write_text(
            '<VRTDataset rasterXSize="4" rasterYSize="4"><VRTRasterBand dataType="Float32" band="1">'
            '<SimpleSource><SourceFilename>/vsicurl/http://127.0.0.1:9/internal.tif</SourceFilename>'
            '</SimpleSource></VRTRasterBand></VRTDataset>',
            encoding="utf-8",
        )
        r_vrt = _conditional_quantile_zonal_stats_impl(_ZONES, str(vrt_path), [0.5], "", None)
        assert r_vrt["success"] is False
        blob = json.dumps(r_vrt, ensure_ascii=False)
        assert "127.0.0.1" not in blob and "internal.tif" not in blob

        fake_tif = attacker_root / "fake.tif"
        fake_tif.write_text("<VRTDataset></VRTDataset>", encoding="utf-8")
        r_fake = _conditional_quantile_zonal_stats_impl(_ZONES, str(fake_tif), [0.5], "", None)
        assert r_fake["success"] is False

        r_ok = _conditional_quantile_zonal_stats_impl(_ZONES, str(attacker_tif), [0.5], "", None)
        assert r_ok.get("success") is not False, r_ok


# ── F294 (#2513) ──────────────────────────────────────────────────────

def test_f294_repair_lineage_uses_write_auth_and_service_predicate():
    src = (REPO / "app/tools/project_tools.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_lineage_in_worker"
    )
    calls = [
        n.func.attr for n in ast.walk(fn)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    assert "get_project_for_write" in calls
    assert "get_project_with_auth" not in calls

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.database import Base
    from app.models.db_model import Organization, User
    from app.models.project import Project
    from app.services.project_service import ProjectService

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Organization.__table__, User.__table__, Project.__table__])
    with Session(engine) as db:
        org_cols = {c.name for c in Organization.__table__.columns}
        org_kwargs = {"id": 1}
        if "name" in org_cols:
            org_kwargs["name"] = "org1"
        if "slug" in org_cols:
            org_kwargs["slug"] = "org1"
        db.add(Organization(**org_kwargs))
        db.add_all([
            User(id="u_owner", org_id=1, username="o", email="o@x", password_hash="h", role="editor", is_active=True),
            User(id="u_editor", org_id=1, username="e", email="e@x", password_hash="h", role="editor", is_active=True),
            User(id="u_viewer", org_id=1, username="v", email="v@x", password_hash="h", role="viewer", is_active=True),
            Project(id="p1", org_id=1, owner_id="u_owner", name="P1", status="active"),
        ])
        db.commit()
        assert ProjectService.get_project_for_write(db, "p1", "u_owner", 1) is not None
        assert ProjectService.get_project_for_write(db, "p1", "u_editor", 1) is not None
        assert ProjectService.get_project_for_write(db, "p1", "u_viewer", 1) is None


# ── F295 (#2514) ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_f295_fusion_commit_enforces_project_write(monkeypatch):
    from app.services.data_fusion_authoring import service
    from app.services.data_fusion_authoring.errors import DataFusionError
    from app.services.project_service import ProjectService

    fake_plan = SimpleNamespace(
        source_a=SimpleNamespace(project_id="victim-project"),
        normalized_digest=lambda: "digest1",
    )
    monkeypatch.setattr(service, "_run_view", lambda sid, rid: {
        "status": "completed", "output_ref": None, "plan_digest": "digest1",
        "receipt": {"fingerprint_a": "a" * 16, "fingerprint_b": "b" * 16},
    })
    monkeypatch.setattr(service.outputs, "read_match_bundle", lambda rid: {"ok": True})
    monkeypatch.setattr(service, "view_snapshot_plan", lambda view: {})
    monkeypatch.setattr(service, "parse_plan", lambda raw: fake_plan)

    class _DummySession:
        def __enter__(self): return object()
        def __exit__(self, *a): return False

    monkeypatch.setattr("app.core.database.SessionLocal", lambda: _DummySession())

    published = []
    monkeypatch.setattr(service.outputs, "publish_data_object_for_run", lambda *a, **k: published.append((a, k)))

    monkeypatch.setattr(ProjectService, "get_project_for_write", staticmethod(lambda *a, **k: None))
    with pytest.raises(DataFusionError) as ei:
        await service.commit_run("s1", "r1", actor={"user_id": "u_viewer", "org_id": 1}, project_id="victim-project")
    assert ei.value.code == "not_owned"
    assert not published

    sentinel = RuntimeError("passed-auth-gate")
    monkeypatch.setattr(ProjectService, "get_project_for_write", staticmethod(lambda *a, **k: object()))
    async def _stop_at_resolve(*a, **k):
        raise sentinel
    monkeypatch.setattr(service.executor, "resolve_view", _stop_at_resolve)
    with pytest.raises(RuntimeError, match="passed-auth-gate"):
        await service.commit_run("s1", "r1", actor={"user_id": "u_owner", "org_id": 1}, project_id="victim-project")


# ── F296 (#2515) ──────────────────────────────────────────────────────

def test_f296_update_workflow_rejects_templates(monkeypatch):
    from app.services.project_service import ProjectService
    from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL

    monkeypatch.setattr(ProjectService, "get_project_for_write", staticmethod(lambda *a, **k: SimpleNamespace(id="p1")))
    pub_calls = []
    monkeypatch.setattr(ProjectService, "_publish_revision", staticmethod(lambda *a, **k: pub_calls.append(1)))

    wf = MagicMock()
    wf.id = "wf1"
    wf.project_id = "p1"
    wf.created_from_session = WORKFLOW_TEMPLATE_SENTINEL
    wf.graph_spec = {"steps": []}
    wf.version = 1
    db = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = wf

    out = ProjectService.update_workflow(db, "p1", "wf1", graph_spec={"steps": [1]}, user_id="editor1")
    assert out is None
    assert not pub_calls

    wf.created_from_session = "session-123"
    out2 = ProjectService.update_workflow(db, "p1", "wf1", graph_spec={"steps": []}, user_id="editor1")
    assert out2 is wf


# ── F297 / F298 (#2516 / #2517) ───────────────────────────────────────

def test_f297_flatgeobuf_health_and_probe_central_redaction(monkeypatch):
    from app.schemas.data_fabric_schema import ConnectionProfile, DataFabricHealth
    from app.services.data_fabric.adapters.flatgeobuf_adapter import FlatGeobufAdapter
    from app.services.data_fabric.manager import DataFabricManager

    url = "https://alice:s3cretpw@example.com/data.fgb?token=sk_live_123&style=topo"
    profile = ConnectionProfile(source_type="flatgeobuf", endpoint=url)
    adapter = FlatGeobufAdapter(profile)

    for is_ok in (True, False):
        monkeypatch.setattr(adapter, "probe", lambda: is_ok)
        h = adapter.health()
        blob = json.dumps(h.model_dump(), ensure_ascii=False)
        assert "s3cretpw" not in blob and "sk_live_123" not in blob

    # 中央 probe_profile 兜底（即使适配器自己漏脱敏）
    class _LeakyAdapter:
        def health(self):
            return DataFabricHealth(
                status="unreachable",
                adapter="fake",
                message=f"fail at {url}",
                details={"endpoint": url, "token": "leaked_token"},
            )

    monkeypatch.setattr(DataFabricManager, "get_adapter", classmethod(lambda cls, p: _LeakyAdapter()))
    h2 = DataFabricManager.probe_profile(profile)
    blob2 = json.dumps(h2.model_dump(), ensure_ascii=False)
    assert "s3cretpw" not in blob2 and "sk_live_123" not in blob2 and "leaked_token" not in blob2


def test_f298_query_data_tile_source_redacted(monkeypatch):
    from app.schemas.data_fabric_schema import QueryResult, QuerySpec
    from app.services.data_fabric.manager import DataFabricManager

    url = "https://bob:passw0rd@tiles.example.com/a.pmtiles?token=pmt_token_999"
    leaky_result = QueryResult(
        dataset_id="ds1",
        data={"tile_source": url, "note": "plain"},
        metadata={},
        features=[],
    )
    monkeypatch.setattr("app.services.data_fabric.manager._execute_remote_query", lambda *a, **k: leaky_result)
    monkeypatch.setattr(DataFabricManager, "_governed_adapter", classmethod(lambda cls, ds: object()))

    item = SimpleNamespace(id="it1", source_id="ds1", name="it1", data_source=SimpleNamespace(id="ds1"))
    q = MagicMock()
    q.filter.return_value = q
    q.first.return_value = item
    db = MagicMock()
    db.query.return_value = q

    out = DataFabricManager.query_catalog_item(db, "it1", QuerySpec())
    blob = json.dumps(out.data, ensure_ascii=False)
    assert "passw0rd" not in blob and "pmt_token_999" not in blob
    assert out.data["note"] == "plain"

    # PMTiles 适配器自身分支也已脱敏
    src = (REPO / "app/services/data_fabric/adapters/pmtiles_adapter.py").read_text(encoding="utf-8")
    assert '"tile_source": (DataFabricSecurity.redact_url(self.endpoint)' in src
