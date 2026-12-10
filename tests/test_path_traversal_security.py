"""Security tests: path traversal in upload_tools and nature_resources."""
import pytest
from unittest.mock import MagicMock, patch
from app.utils.path import validate_data_path


class TestValidateDataPath:
    """Core path validation utility."""

    def test_normal_path_passes(self):
        result = validate_data_path("uploads/123/file.geojson", "/data")
        assert result.startswith("/data/")

    def test_traversal_rejected(self):
        with pytest.raises(ValueError, match="非法路径"):
            validate_data_path("../../etc/passwd", "/data")

    def test_absolute_escape_rejected(self):
        with pytest.raises(ValueError, match="非法路径"):
            validate_data_path("/etc/passwd", "/data")

    def test_tmp_exemption_rejects_unrelated_cwd_tmp(self, tmp_path, monkeypatch):
        data_dir = tmp_path / "deployment" / "data"
        worker_cwd = tmp_path / "worker"
        unrelated_tmp = worker_cwd / "tmp"
        unrelated_tmp.mkdir(parents=True)
        monkeypatch.chdir(worker_cwd)

        with pytest.raises(ValueError, match="非法路径"):
            validate_data_path(
                str(unrelated_tmp / "raster.tif"),
                data_dir=str(data_dir),
            )

    def test_tmp_exemption_allows_data_dir_sibling_tmp(self, tmp_path, monkeypatch):
        data_dir = tmp_path / "deployment" / "data"
        data_dir.mkdir(parents=True)
        workspace = data_dir.parent / "tmp"
        workspace.mkdir()
        worker_cwd = tmp_path / "worker"
        worker_cwd.mkdir()
        monkeypatch.chdir(worker_cwd)
        raster = workspace / "raster.tif"
        raster.write_bytes(b"fixture")

        assert validate_data_path(str(raster), data_dir=str(data_dir)) == str(raster)


    def test_default_root_uses_settings_data_dir_not_cwd_data(self, tmp_path, monkeypatch):
        """F-GEO-01: production layout WORKDIR=/app/backend, DATA_DIR=/app/data.

        The sandbox must honor the configured absolute DATA_DIR and reject a
        decoy ./data tree under the process cwd.
        """
        from pathlib import Path as _Path
        from app.core.config import settings

        app_root = tmp_path / "app"
        workdir = app_root / "backend"
        data_dir = app_root / "data"
        cwd_data = workdir / "data"
        workdir.mkdir(parents=True)
        data_dir.mkdir()
        cwd_data.mkdir()

        good = data_dir / "dem.tif"
        good.write_bytes(b"ok")
        decoy = cwd_data / "dem.tif"
        decoy.write_bytes(b"decoy")
        only_cwd = cwd_data / "secret.tif"
        only_cwd.write_bytes(b"nope")

        monkeypatch.chdir(workdir)
        monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))

        assert _Path(validate_data_path(str(good))) == good.resolve()
        assert _Path(validate_data_path("dem.tif")) == good.resolve()
        with pytest.raises(ValueError, match="非法路径"):
            validate_data_path(str(only_cwd))
        # Prefix sibling of DATA_DIR must not pass is_relative_to.
        evil = app_root / "data-evil"
        evil.mkdir()
        planted = evil / "dem.tif"
        planted.write_bytes(b"evil")
        with pytest.raises(ValueError, match="非法路径"):
            validate_data_path(str(planted))


class TestUploadToolsPathTraversal:
    """upload_tools must validate record.filename before file access."""

    def _make_record(self, filename):
        r = MagicMock()
        r.id = 1
        r.original_name = "test.geojson"
        r.file_type = "vector"
        r.format = "geojson"
        r.crs = "EPSG:4326"
        r.geometry_type = "Point"
        r.feature_count = 5
        r.bbox = [0, 0, 1, 1]
        r.file_size = 1024
        r.upload_time = None
        r.filename = filename
        return r

    @patch("app.tools.upload_tools.db_session")
    def test_traversal_filename_raises_key_error(self, mock_db_session):
        """record.filename with ../ must raise KeyError, not read file."""
        from app.tools.upload_tools import register_upload_tools
        from app.tools.registry import ToolRegistry

        mock_db = MagicMock()
        record = self._make_record("../../etc/passwd")
        record.session_id = "sess-1"
        mock_db.query.return_value.filter.return_value.first.return_value = record
        mock_db_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_db_session.return_value.__exit__ = MagicMock(return_value=False)

        registry = ToolRegistry()
        register_upload_tools(registry)
        fn = registry._tools["get_upload_info"]

        # #2156 P3：_resolve_session_id 无 runtime context 时 fail closed ——
        # 以已验证上下文扮演正常用户（绑定值与调用一致，先例
        # tests/test_upload_tools.py），让测试命中目标的路径校验分支而非
        # 所有权前置拒绝；拒绝语义断言（KeyError 文件路径校验失败）不变。
        from app.lib.runtime.context import bind_runtime_context
        with bind_runtime_context(session_id="sess-1"):
            with pytest.raises(KeyError, match="文件路径校验失败"):
                fn(upload_id=1, session_id="sess-1")


class TestNatureResourcesPathTraversal:
    """nature_resources delete must validate path before os.remove."""

    @patch("app.tools.nature_resources.db_session")
    def test_traversal_delete_returns_error(self, mock_db_session):
        """Deleting with ../../etc/crontab must return error dict."""
        from app.tools.nature_resources import register_nature_resource_tools
        from app.tools.registry import ToolRegistry

        mock_record = MagicMock()
        mock_record.id = 1
        mock_record.original_name = "evil"
        mock_record.filename = "../../etc/crontab"
        mock_record.geometry_type = "raster_analysis"
        mock_record.session_id = "sess-1"

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_record
        mock_db_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_db_session.return_value.__exit__ = MagicMock(return_value=False)

        registry = ToolRegistry()
        register_nature_resource_tools(registry)
        fn = registry._tools["manage_analysis_asset"]

        # #543：会话校验无条件化（先于文件操作）—— 传合法 owner session 以
        # 让测试命中路径校验；无 session 的调用会先在所有权检查被拒。
        # #2156 P3 后「合法 owner session」必须来自已验证 runtime context
        #（fail closed），故绑上下文后再调用（绑定值与调用一致）。
        from app.lib.runtime.context import bind_runtime_context
        with bind_runtime_context(session_id="sess-1"):
            result = fn(asset_id=1, action="delete", session_id="sess-1")
        assert result.get("error"), "Path traversal delete was not blocked"
        assert "校验失败" in result["error"]
