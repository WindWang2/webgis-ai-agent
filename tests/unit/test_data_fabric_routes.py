"""
Unit tests for Data Fabric REST routes, manager service, and MapSpec integration
"""
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal, Base, Engine
from app.schemas.data_fabric_schema import DataFabricHealth, QueryResult
from app.services.mapspec.lifecycle_engine import mapspec_lifecycle_engine, UpsertLayerIntent
from app.services.mapspec_source import is_data_fabric_entry


@pytest.fixture(scope="module", autouse=True)
def setup_db():
    Base.metadata.drop_all(bind=Engine)
    # Postgres（CI）上 init_db 按 audit #839 跳过 create_all（schema 归
    # Alembic），测试自管 schema 须显式建表 —— 与 test_618 / test_project_domain
    # 的 drop_all + create_all 惯例一致。
    Base.metadata.create_all(bind=Engine)
    # The create route persists owner_id = JWT sub into data_sources.owner_id,
    # which FK-references users(id). Postgres (CI) enforces the FK; sqlite
    # (local) does not — seed the caller's row so both environments agree.
    from app.models.db_model import User
    from datetime import datetime, timezone

    with SessionLocal() as db:
        if db.get(User, "df-user") is None:
            db.add(User(
                id="df-user",
                username="df",
                email="df-user@example.com",
                password_hash="scrypt$16384$8$1$00$00",
                role="editor",
                is_active=True,
                token_version=0,
                created_at=datetime.now(timezone.utc),
            ))
            db.commit()


def test_data_fabric_rest_routes():
    client = TestClient(app)

    # create/probe/sync now require authentication (anonymous callers used to
    # create GLOBAL sources and trigger outbound probe/sync requests).
    from app.core.auth import create_access_token
    auth_token = create_access_token({"sub": "df-user", "username": "df", "role": "editor"})
    auth_headers = {"Authorization": f"Bearer {auth_token}"}

    # 1. List sources (read path stays anonymous-optional)
    res = client.get("/api/v1/data-fabric/sources")
    assert res.status_code == 200
    data = res.json()
    assert "sources" in data

    # 2. Register Data Source (with mocked adapter probe & sync)
    create_payload = {
        "name": "Test OGC API Source",
        "source_type": "ogc_api",
        "endpoint_url": "https://example.com/ogc/collections",
        "options": {},
    }

    with patch("app.services.data_fabric.manager.DataFabricManager.probe_profile") as mock_probe, \
         patch("app.services.data_fabric.manager.DataFabricManager.sync_catalog") as mock_sync:
        mock_probe.return_value = DataFabricHealth(status="healthy", message="OK", latency_ms=12.5)
        mock_sync.return_value = []

        create_res = client.post("/api/v1/data-fabric/sources", json=create_payload, headers=auth_headers)
        assert create_res.status_code == 200
        create_data = create_res.json()
        assert create_data["success"] is True
        source_id = create_data["data_source"]["id"]
        assert source_id.startswith("ds_")

    # 3. Get single data source (owned by df-user -> authenticate)
    get_res = client.get(f"/api/v1/data-fabric/sources/{source_id}", headers=auth_headers)
    assert get_res.status_code == 200
    assert get_res.json()["name"] == "Test OGC API Source"

    # 4. Probe data source health
    with patch("app.services.data_fabric.manager.DataFabricManager.probe_profile") as mock_probe:
        mock_probe.return_value = DataFabricHealth(status="healthy", message="OK", latency_ms=10.0)
        probe_res = client.post(f"/api/v1/data-fabric/sources/{source_id}/probe", headers=auth_headers)
        assert probe_res.status_code == 200
        assert probe_res.json()["status"] == "healthy"

    # 5. Sync catalog
    with patch("app.services.data_fabric.manager.DataFabricManager.sync_catalog") as mock_sync:
        mock_sync.return_value = []
        sync_res = client.post(f"/api/v1/data-fabric/sources/{source_id}/sync", headers=auth_headers)
        assert sync_res.status_code == 200
        assert "synced_count" in sync_res.json()

    # 6. List Spatial Catalog
    cat_res = client.get("/api/v1/data-fabric/catalog")
    assert cat_res.status_code == 200
    cat_data = cat_res.json()
    assert "total" in cat_data

    # 7. Materialize catalog item / query to session ref_id
    with SessionLocal() as db:
        from app.models.data_fabric import CatalogItemModel
        # Insert a fresh catalog row. Use db.add (not merge) — merge on a new
        # object with the data_source relationship set was resetting source_id to
        # None during autoflush, tripping the NOT NULL constraint. source_id is
        # set explicitly, so the relationship assignment is redundant here.
        item = CatalogItemModel(
            id=f"cat_{source_id}_default",
            source_id=source_id,
            name="default_layer",
            title="Default Layer",
            geometry_type="Point",
            feature_type="vector",
            crs="EPSG:4326",
            bbox_json=[-180.0, -90.0, 180.0, 90.0],
            tags_json=["ogc_api"],
            descriptor_json={"id": "default_layer", "title": "Default Layer", "source_type": "ogc_api"},
        )
        db.add(item)
        db.commit()

    # V2（ADR-0094 §8）：REST 物化走 MaterializationService 单管线 —— seam
    # 从 query_catalog_item_async 换成 get_adapter（ref 前缀统一 data-fabric）。
    class _FakeAdapter:
        def query(self, dataset_id, spec):
            return QueryResult(
                dataset_id=f"cat_{source_id}_default",
                features=[{"type": "Feature", "geometry": {"type": "Point", "coordinates": [100.0, 0.0]}, "properties": {"name": "Sample"}}],
                total_count=1,
            )

    # Materialization writes require an actual persisted owner Conversation.
    from app.models.db_model import Conversation
    with SessionLocal() as db:
        db.merge(Conversation(id="test_session_12345", title="materialize", user_id="df-user"))
        db.commit()
    with patch("app.services.data_fabric.manager.DataFabricManager.get_adapter", staticmethod(lambda profile: _FakeAdapter())):
        mat_payload = {
            "session_id": "test_session_12345",
            "catalog_item_id": f"cat_{source_id}_default",
            "query_spec": {"limit": 5},
        }
        mat_res = client.post("/api/v1/data-fabric/materialize", json=mat_payload, headers=auth_headers)
        assert mat_res.status_code == 200, mat_res.text
        mat_data = mat_res.json()
        assert mat_data["success"] is True
        assert mat_data["ref_id"].startswith("ref:data-fabric-"), (
            "V2 统一 ref 前缀（此前 REST df / 工具 data-fabric 双前缀）"
        )
        assert mat_data["feature_count"] == 1

    # 8. Delete source
    del_res = client.delete(f"/api/v1/data-fabric/sources/{source_id}", headers=auth_headers)
    assert del_res.status_code == 200
    assert del_res.json()["success"] is True


@pytest.mark.asyncio
async def test_mapspec_lifecycle_engine_data_fabric_source():
    session_id = "test_mapspec_df_session"

    df_layer = {
        "id": "layer_df_01",
        "name": "DataFabric Water Layer",
        "type": "fill",
        "source": "source_df_01",
        "paint": {"fill-color": "#0080ff", "fill-opacity": 0.7},
    }
    df_source_data = {
        "type": "data_fabric",
        "catalog_item_id": "cat_ds_test_water",
        "source_id": "ds_test",
        "lazy": True,
        "ref_id": "ref:df-water12345",
        "bbox": [-122.5, 37.7, -122.3, 37.9],
    }

    intent = UpsertLayerIntent(layer=df_layer, source_data=df_source_data)
    result = await mapspec_lifecycle_engine.apply_mutation(session_id, intent)

    assert result.is_error is False
    assert result.mapspec is not None
    assert "source_df_01" in result.mapspec["sources"]

    source_entry = result.mapspec["sources"]["source_df_01"]
    assert is_data_fabric_entry(source_entry) is True
    assert source_entry.get("type") == "data_fabric"
    assert source_entry.get("ref_id") == "ref:df-water12345"


# ─── #565 review: post-close ORM serialization (real SessionLocal) ─────────
# The offloaded workers use their own SessionLocal() (expire_on_commit=True);
# managers that COMMIT inside the worker leave returned ORM rows expired, so
# the route must serialize them into plain dicts INSIDE the worker. Reading
# them after the worker session closes raised DetachedInstanceError, which the
# routes' catch-all misreported as HTTP 400 ON SUCCESS. These tests run the
# REAL manager flow (real create/sync code + real commit) against the real
# SQLite DB — only the network adapter seam (get_adapter) is faked.


class _FakeSyncAdapter:
    """Adapter stand-in for the network seam: the manager's real
    probe/capabilities/list_datasets/describe flow runs without HTTP."""

    def health(self):
        return DataFabricHealth(status="healthy", message="OK", latency_ms=1.0)

    def capabilities(self):
        return ["catalog"]

    def list_datasets(self):
        return [{"id": "roads", "title": "Roads"}]

    def describe(self, dataset_id: str):
        from app.schemas.data_fabric_schema import DatasetDescriptor
        return DatasetDescriptor(
            id=dataset_id,
            title="Roads",
            source_type="ogc_api",
            geometry_type="LineString",
        )


def _df_auth_headers():
    from app.core.auth import create_access_token
    token = create_access_token({"sub": "df-user", "username": "df", "role": "editor"})
    return {"Authorization": f"Bearer {token}"}


def test_create_data_source_2xx_with_real_commit():
    """create_data_source commits inside the worker (create + auto catalog
    sync) — the response must still be 200 with the row serialized inside the
    worker, not a 400 from DetachedInstanceError on success."""
    client = TestClient(app)
    headers = _df_auth_headers()
    payload = {
        "name": "Real-Commit Source",
        "source_type": "ogc_api",
        "endpoint_url": "https://example.com/ogc/collections",
        "options": {},
    }
    with patch(
        "app.services.data_fabric.manager.DataFabricManager.get_adapter",
        staticmethod(lambda profile: _FakeSyncAdapter()),
    ):
        res = client.post("/api/v1/data-fabric/sources", json=payload, headers=headers)

    assert res.status_code == 200, f"expected 200, got {res.status_code}: {res.text}"
    body = res.json()
    assert body["success"] is True
    assert body["data_source"]["id"].startswith("ds_")
    assert body["data_source"]["status"] == "healthy"

    # The row AND its auto-synced catalog item were really committed by the
    # worker (real SessionLocal + real manager flow, only the adapter faked).
    from app.models.data_fabric import CatalogItemModel, DataSourceModel

    with SessionLocal() as db:
        row = db.get(DataSourceModel, body["data_source"]["id"])
        assert row is not None, "create worker did not commit the source row"
        assert row.status == "healthy"
        assert (
            db.query(CatalogItemModel)
            .filter(CatalogItemModel.source_id == row.id)
            .count()
        ) >= 1, "auto catalog sync did not commit an item"


@pytest.mark.parametrize("source_type, scheme", [("postgis", "postgresql"), ("ogc_api", "https")])
def test_source_egress_redacts_dsn_without_changing_persisted_credentials(monkeypatch, source_type, scheme):
    """Exercise real REST serialization/storage; only the remote adapter is fake.

    The credential-checking adapter must still accept the stored profile on a
    later probe, after create/list/detail have all sanitized their responses.
    """
    from app.models.data_fabric import DataSourceModel
    from app.services.data_fabric.security import DataFabricSecurity

    raw_url = f"{scheme}://reader:egress-dsn-pass@db.example:5432/gis"
    safe_url = f"{scheme}://db.example:5432/gis"
    mirror_url = "https://reader:egress-mirror-pass@mirror.example/wfs"
    payload = {
        "name": f"Credential egress {source_type}",
        "source_type": source_type,
        "endpoint_url": raw_url,
        "options": {"mirrors": [{"endpoint_url": mirror_url}, [raw_url]]},
    }
    accepted_profiles = []

    def authenticated_adapter(profile):
        assert profile.url == raw_url
        assert profile.endpoint == raw_url
        assert profile.endpoint_url == raw_url
        assert profile.options == payload["options"]
        if source_type == "postgis":
            assert profile.username == "reader"
            assert profile.password == "egress-dsn-pass"
        accepted_profiles.append(profile)
        return _FakeSyncAdapter()

    # Keep SSRF validation enabled and deterministic without external DNS.
    monkeypatch.setattr(DataFabricSecurity, "_resolve_all", staticmethod(lambda host: ["8.8.8.8"]))
    with patch(
        "app.services.data_fabric.manager.DataFabricManager.get_adapter",
        staticmethod(authenticated_adapter),
    ), TestClient(app) as client:
        headers = _df_auth_headers()
        created = client.post("/api/v1/data-fabric/sources", json=payload, headers=headers)
        assert created.status_code == 200, created.text
        source_id = created.json()["data_source"]["id"]
        detail = client.get(f"/api/v1/data-fabric/sources/{source_id}", headers=headers)
        listed = client.get("/api/v1/data-fabric/sources", headers=headers)

        for response in (created, detail, listed):
            assert response.status_code == 200, response.text
            assert "egress-dsn-pass" not in response.text
            assert "egress-mirror-pass" not in response.text
        sources = [
            created.json()["data_source"], detail.json(),
            next(s for s in listed.json()["sources"] if s["id"] == source_id),
        ]
        for source in sources:
            assert source["endpoint_url"] == safe_url
            profile = source["connection_profile"]
            for alias in ("url", "endpoint", "endpoint_url"):
                assert profile[alias] == safe_url
            assert profile["options"]["mirrors"] == [
                {"endpoint_url": "https://mirror.example/wfs"}, [safe_url],
            ]

        with SessionLocal() as db:
            stored = db.get(DataSourceModel, source_id)
            assert stored.endpoint_url == raw_url
            for alias in ("url", "endpoint", "endpoint_url"):
                assert stored.connection_profile[alias] == raw_url
            assert stored.connection_profile["options"] == payload["options"]
            if source_type == "postgis":
                assert stored.connection_profile["password"] == "egress-dsn-pass"

        accepted_before_probe = len(accepted_profiles)
        probed = client.post(f"/api/v1/data-fabric/sources/{source_id}/probe", headers=headers)
        assert probed.status_code == 200, probed.text
        assert probed.json()["status"] == "healthy", probed.text
        assert len(accepted_profiles) > accepted_before_probe


def test_sync_data_source_catalog_2xx_with_existing_dataset():
    """sync_catalog commits before returning — the route must serialize the
    items inside the worker (post-close reads previously → 400 on success)."""
    client = TestClient(app)
    headers = _df_auth_headers()
    payload = {
        "name": "Re-Sync Source",
        "source_type": "ogc_api",
        "endpoint_url": "https://example.com/ogc/collections",
        "options": {},
    }
    with patch(
        "app.services.data_fabric.manager.DataFabricManager.get_adapter",
        staticmethod(lambda profile: _FakeSyncAdapter()),
    ):
        create_res = client.post("/api/v1/data-fabric/sources", json=payload, headers=headers)
        assert create_res.status_code == 200, create_res.text
        source_id = create_res.json()["data_source"]["id"]

        # Re-sync over the auto-synced catalog: ≥1 existing dataset, real commit.
        sync_res = client.post(f"/api/v1/data-fabric/sources/{source_id}/sync", headers=headers)

    assert sync_res.status_code == 200, (
        f"expected 200, got {sync_res.status_code}: {sync_res.text}"
    )
    body = sync_res.json()
    assert body["success"] is True
    assert body["synced_count"] >= 1
    assert body["items"][0]["id"].startswith("cat_")


# ─── #767: unsupported source types rejected loudly; demo sources labeled ───


def test_create_data_source_unsupported_type_is_4xx_767():
    """#767: an unregistered source type (csv) must be rejected with a typed
    4xx BEFORE any probe/persist — previously the probe/capabilities swallow
    persisted an 'unreachable' row and returned success."""
    client = TestClient(app)
    headers = _df_auth_headers()
    res = client.post(
        "/api/v1/data-fabric/sources",
        json={
            "name": "CSV Source",
            "source_type": "csv",
            "endpoint_url": "https://example.com/data.csv",
            "options": {},
        },
        headers=headers,
    )
    assert res.status_code == 400
    body = res.json()
    assert body["success"] is False
    assert body["error_type"] == "UNSUPPORTED_SOURCE"
    assert "supported" in body["details"]

    # Nothing was persisted.
    from app.models.data_fabric import DataSourceModel

    with SessionLocal() as db:
        assert (
            db.query(DataSourceModel)
            .filter(DataSourceModel.name == "CSV Source")
            .count()
        ) == 0


def test_create_data_source_geojson_rejected_767():
    """#767: source_type='geojson' no longer routes to the demo adapter that
    fabricates synthetic Beijing features for a real remote URL."""
    client = TestClient(app)
    headers = _df_auth_headers()
    res = client.post(
        "/api/v1/data-fabric/sources",
        json={
            "name": "Remote GeoJSON",
            "source_type": "geojson",
            "endpoint_url": "https://example.org/parks.geojson",
            "options": {},
        },
        headers=headers,
    )
    assert res.status_code == 400
    assert res.json()["error_type"] == "UNSUPPORTED_SOURCE"


def test_create_data_source_demo_labeled_767():
    """#767: when the demo adapter IS used (explicit 'generic'), the create
    response labels it is_demo so synthetic data is never mistaken for remote
    data."""
    client = TestClient(app)
    headers = _df_auth_headers()
    res = client.post(
        "/api/v1/data-fabric/sources",
        json={
            "name": "Demo Sample Source",
            "source_type": "generic",
            "endpoint_url": "https://example.com/anything",
            "options": {},
        },
        headers=headers,
    )
    assert res.status_code == 200, res.text
    assert res.json()["data_source"]["is_demo"] is True


def test_create_local_file_source_rejected_f214():
    """F214：公共 REST 面不得注册 local_file（options.base_dir 可跨租户读 DATA_DIR）。"""
    client = TestClient(app)
    headers = _df_auth_headers()
    res = client.post(
        "/api/v1/data-fabric/sources",
        json={
            "name": "Local escape",
            "source_type": "local_file",
            "endpoint_url": "",
            "options": {"base_dir": "data/uploads/victim", "theme_root": "original.geojson"},
        },
        headers=headers,
    )
    assert res.status_code == 400, res.text
    body = res.json()
    assert body["success"] is False
    assert body["error_type"] == "SECURITY_BLOCKED"

    from app.models.data_fabric import DataSourceModel

    with SessionLocal() as db:
        assert (
            db.query(DataSourceModel)
            .filter(DataSourceModel.name == "Local escape")
            .count()
        ) == 0


def test_global_source_delete_probe_sync_require_admin():
    """security F-10：viewer/editor 不得删除/探查/同步全局数据源；admin 可以。"""
    import uuid

    from app.core.auth import create_access_token
    from app.models.data_fabric import DataSource

    sid = f"global-{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(DataSource(id=sid, name="g", source_type="demo",
                          endpoint_url="demo://x", org_id=None, owner_id=None))
        db.commit()
    client = TestClient(app)

    def _h(role, sub="df-user"):
        tok = create_access_token({"sub": sub, "username": sub, "role": role})
        return {"Authorization": f"Bearer {tok}"}

    # df-user 在 DB 中是 editor（F-07 起 role 以 DB 为准）
    assert client.delete(f"/api/v1/data-fabric/sources/{sid}", headers=_h("editor")).status_code == 403
    assert client.post(f"/api/v1/data-fabric/sources/{sid}/probe", headers=_h("editor")).status_code == 403
    assert client.post(f"/api/v1/data-fabric/sources/{sid}/sync", headers=_h("editor")).status_code == 403
    # 无 DB 行的 viewer 同样被拒
    assert client.delete(f"/api/v1/data-fabric/sources/{sid}",
                         headers=_h("viewer", sub="df-nobody")).status_code == 401
    # Admin authority requires a live user row, just like every other identity.
    from app.models.db_model import User
    with SessionLocal() as db:
        db.add(User(id="df-admin-live", username="df-admin-live", email="df-admin-live@example.com",
                    password_hash="unused", role="admin", is_active=True, token_version=0))
        db.commit()
    # admin 可删除
    r = client.delete(f"/api/v1/data-fabric/sources/{sid}", headers=_h("admin", sub="df-admin-live"))
    assert r.status_code == 200, r.text


def test_require_source_manage_matrix():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.routes.data_fabric import _require_source_manage as m

    own = SimpleNamespace(org_id=7, owner_id="u1")
    org_other = SimpleNamespace(org_id=7, owner_id="u2")
    m(own, {"user_id": "u1", "role": "viewer"}, destructive=True)
    m(org_other, {"user_id": "u1", "role": "editor"}, destructive=False)
    m(org_other, {"user_id": "u1", "role": "admin"}, destructive=True)
    for user, destructive in (
        ({"user_id": "u1", "role": "editor"}, True),
        ({"user_id": "u1", "role": "viewer"}, False),
    ):
        with pytest.raises(HTTPException) as ei:
            m(org_other, user, destructive=destructive)
        assert ei.value.status_code == 403


def test_list_sources_pagination():
    """#1745 8：GET /data-fabric/sources 补 limit/offset 分页。

    此前不带分页参数直接全量 ``.all()`` —— 同路由文件里唯一没有分页的
    列表端点（/data-fabric/catalog 早有 limit/offset/total）。
    """
    client = TestClient(app)
    from app.core.auth import create_access_token
    token = create_access_token({"sub": "df-user", "username": "df", "role": "editor"})
    headers = {"Authorization": f"Bearer {token}"}

    created: list[str] = []
    with patch("app.services.data_fabric.manager.DataFabricManager.probe_profile") as mock_probe, \
         patch("app.services.data_fabric.manager.DataFabricManager.sync_catalog") as mock_sync:
        mock_probe.return_value = DataFabricHealth(status="healthy", message="OK", latency_ms=1.0)
        mock_sync.return_value = []
        for i in range(3):
            res = client.post(
                "/api/v1/data-fabric/sources",
                json={
                    "name": f"DF Pagination Source {i}",
                    "source_type": "ogc_api",
                    "endpoint_url": f"https://example.com/ogc/pagination/{i}",
                    "options": {},
                },
                headers=headers,
            )
            assert res.status_code == 200, res.text
            created.append(res.json()["data_source"]["id"])

    # 默认（不带分页参数）：既有调用方零行为变化 —— sources 仍在，且带总量
    # （带 auth：匿名调用方按 SEC-03 只看得到全局源，见 _tenant_filter）
    body = client.get("/api/v1/data-fabric/sources", headers=headers).json()
    assert "sources" in body
    assert body["limit"] == 200 and body["offset"] == 0
    assert body["total"] >= len(created)

    # limit=1 逐页：三页两两不重叠，且正好覆盖新建的三个源
    # （created_at 倒序 → 最新在前；本测试是文件里最后一个建源的测试）。
    pages = [
        client.get(f"/api/v1/data-fabric/sources?limit=1&offset={i}", headers=headers).json()
        for i in range(3)
    ]
    for page in pages:
        assert len(page["sources"]) == 1
        assert page["total"] == body["total"]
        assert page["limit"] == 1
    ids = [page["sources"][0]["id"] for page in pages]
    assert len(set(ids)) == 3, "分页页之间不得重叠"
    assert set(ids) == set(created), "三页必须正好覆盖新建的三个源（新→旧）"

    # limit=2 常规分页：两页不重叠
    p1 = client.get("/api/v1/data-fabric/sources?limit=2&offset=0", headers=headers).json()
    p2 = client.get("/api/v1/data-fabric/sources?limit=2&offset=2", headers=headers).json()
    ids1 = {s["id"] for s in p1["sources"]}
    ids2 = {s["id"] for s in p2["sources"]}
    assert len(ids1) == 2
    assert not (ids1 & ids2), "分页页之间不得重叠"
    assert p1["total"] == p2["total"] == body["total"]

    # 上下界由 Query 校验（ge=1 / le=1000 / offset ge=0）
    assert client.get("/api/v1/data-fabric/sources?limit=0").status_code == 422
    assert client.get("/api/v1/data-fabric/sources?limit=1001").status_code == 422
    assert client.get("/api/v1/data-fabric/sources?offset=-1").status_code == 422
