"""Export improvements tests — covers GeoJSON export endpoint.

Frontend changes (addExport, SVG dropdown) are tested via Vitest.
"""

import pytest

from app.main import app
# #1346：map.py 写路径升级到 get_current_user_with_version（DB 校验
# token_version）——测试覆写必须对准路由实际消费的依赖。
from app.core.auth import get_current_user_with_version as _auth_dep

# #2388 M6：POST /export/geojson 在 scope 矩阵（docs/dev/endpoint-scope-
# matrix.csv）声明 gis:write，由声明式中间件强制 —— mock 用户须持 editor
# 角色（ROLE_SCOPES 回退含 gis:write）；裸 user_id 回退 viewer 最小集
# → 403 INSUFFICIENT_SCOPE。
_mock_user = {"user_id": "test-user", "role": "editor"}


class TestGeoJSONExportEndpoint:
    """Backend should accept GeoJSON layer data and return a download URL."""

    @pytest.fixture(autouse=True)
    def clean_overrides(self):
        yield
        app.dependency_overrides.clear()

    def test_geojson_export_returns_download_url(self):
        from fastapi.testclient import TestClient
        app.dependency_overrides[_auth_dep] = lambda: _mock_user
        client = TestClient(app)

        geojson = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                "properties": {"name": "Beijing"},
            }],
        }
        resp = client.post(
            "/api/v1/export/geojson",
            json={"geojson": geojson, "filename": "test_export"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "url" in data
        assert data["filename"].endswith(".geojson")

    def test_geojson_export_rejects_invalid_data(self):
        from fastapi.testclient import TestClient
        app.dependency_overrides[_auth_dep] = lambda: _mock_user
        client = TestClient(app)

        resp = client.post(
            "/api/v1/export/geojson",
            json={"geojson": "not valid", "filename": "bad"},
        )
        assert resp.status_code == 400

    def test_geojson_export_validates_feature_collection(self):
        from fastapi.testclient import TestClient
        app.dependency_overrides[_auth_dep] = lambda: _mock_user
        client = TestClient(app)

        resp = client.post(
            "/api/v1/export/geojson",
            json={"geojson": {"type": "Point", "coordinates": [0, 0]}, "filename": "point"},
        )
        # Should accept any valid GeoJSON, not just FeatureCollections
        assert resp.status_code == 200

    def test_geojson_export_rejects_oversized_payload(self):
        """Serialized GeoJSON above MAX_EXPORT_SIZE (50MB) must 413, not write to disk."""
        import uuid
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import app.api.routes.map as map_mod
        app.dependency_overrides[_auth_dep] = lambda: _mock_user
        client = TestClient(app)

        geojson = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                "properties": {"blob": "x" * 4096},
            }],
        }
        # Shrink the cap so the test doesn't build a 50MB payload in memory.
        with patch.object(map_mod, "MAX_EXPORT_SIZE", 1024):
            resp = client.post(
                "/api/v1/export/geojson",
                json={"geojson": geojson, "filename": f"big_{uuid.uuid4().hex[:6]}"},
            )
        assert resp.status_code == 413
