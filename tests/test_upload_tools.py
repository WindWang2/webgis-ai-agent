"""Upload tools tests — via registry pattern"""
import pytest
from unittest.mock import MagicMock, patch
from app.tools.upload_tools import register_upload_tools
from app.models.upload import UploadRecord
from app.tools.registry import ToolRegistry


@pytest.fixture
def registry():
    return ToolRegistry()


class TestUploadTools:
    def test_list_uploaded_data_empty(self, registry):
        mock_db = MagicMock()
        mock_db.query.return_value.order_by.return_value.limit.return_value.all.return_value = []
        with patch("app.tools.upload_tools.db_session") as mock_ctx:
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            result = registry._tools["list_uploaded_data"]()
        assert result["success"] is True
        assert result["count"] == 0

    def test_list_uploaded_data_with_records(self, registry):
        mock_record = MagicMock()
        mock_record.id = 1
        mock_record.original_name = "test.geojson"
        mock_record.file_type = "vector"
        mock_record.format = "geojson"
        mock_record.crs = "EPSG:4326"
        mock_record.geometry_type = "Point"
        mock_record.feature_count = 10
        mock_record.bbox = [0, 0, 1, 1]
        mock_record.file_size = 1024

        mock_db = MagicMock()
        mock_db.query.return_value.order_by.return_value.filter.return_value = mock_db.query.return_value.order_by.return_value
        mock_db.query.return_value.order_by.return_value.limit.return_value.all.return_value = [mock_record]
        # #2156 P3：_resolve_session_id 无 runtime context 时 fail closed ——
        # 测试以已验证上下文扮演正常用户（绑定值与调用一致）。
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.tools.upload_tools.db_session") as mock_ctx, \
                bind_runtime_context(session_id="sess-1"):
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            result = registry._tools["list_uploaded_data"](session_id="sess-1")
        assert result["success"] is True
        assert result["count"] == 1
        assert result["uploads"][0]["original_name"] == "test.geojson"

    def _run_list(self, registry, records, session_id="sess-1"):
        """Drive list_uploaded_data against a mocked db_session returning
        `records`; caller supplies the runtime-verified session via context."""
        mock_db = MagicMock()
        mock_db.query.return_value.order_by.return_value.filter.return_value = \
            mock_db.query.return_value.order_by.return_value
        mock_db.query.return_value.order_by.return_value.limit.return_value.all.return_value = records
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.tools.upload_tools.db_session") as mock_ctx, \
                bind_runtime_context(session_id=session_id):
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            return registry._tools["list_uploaded_data"](session_id=session_id)

    @staticmethod
    def _mock_record(i):
        r = MagicMock()
        r.id = i
        r.original_name = f"file-{i}.geojson"
        r.file_type = "vector"
        r.format = "geojson"
        r.crs = "EPSG:4326"
        r.geometry_type = "Point"
        r.feature_count = 1
        r.bbox = [0, 0, 1, 1]
        r.file_size = 1024
        return r

    def test_list_uploaded_data_flags_truncation_beyond_limit(self, registry):
        """P3 api-contract：会话有 51+ 条上传时必须回 truncated=True 且只列 50 条，
        使 LLM 能区分「正好 50」与「还有更多」（修复前静默截断无标志）。"""
        result = self._run_list(registry, [self._mock_record(i) for i in range(51)])
        assert result["success"] is True
        assert result["count"] == 50
        assert len(result["uploads"]) == 50
        assert result["truncated"] is True

    def test_list_uploaded_data_not_truncated_at_exactly_limit(self, registry):
        """P3 api-contract：正好 50 条时 truncated 必须为 False，不能误报截断。"""
        result = self._run_list(registry, [self._mock_record(i) for i in range(50)])
        assert result["success"] is True
        assert result["count"] == 50
        assert result["truncated"] is False

    @pytest.mark.asyncio
    async def test_get_upload_info_not_found(self, registry):
        """通过 dispatch 调用以走完标准错误包装契约（V3.x "Exception As Thought"）。"""
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None
        with patch("app.tools.upload_tools.db_session") as mock_ctx:
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            result = await registry.dispatch("get_upload_info", {"upload_id": 99999})
        assert result.get("success") is False
        assert result.get("code") == "NOT_FOUND"

    def test_get_upload_info_found(self, registry):
        mock_record = MagicMock()
        mock_record.id = 1
        mock_record.original_name = "test.geojson"
        mock_record.file_type = "vector"
        mock_record.format = "geojson"
        mock_record.crs = "EPSG:4326"
        mock_record.geometry_type = "Point"
        mock_record.feature_count = 10
        mock_record.bbox = [0, 0, 1, 1]
        mock_record.file_size = 1024
        mock_record.upload_time = MagicMock()
        mock_record.upload_time.isoformat.return_value = "2026-01-01T00:00:00"
        mock_record.filename = "uploads/1/test.geojson"
        mock_record.session_id = "sess-1"

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_record
        # #2156 P3：无 runtime context 时 fail closed —— 测试扮演正常用户：
        # 绑定已验证会话（与记录 session_id 一致）。
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.tools.upload_tools.db_session") as mock_ctx, \
             patch("pathlib.Path.exists", return_value=False), \
             bind_runtime_context(session_id="sess-1"):
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            result = registry._tools["get_upload_info"](upload_id=1, session_id="sess-1")
        assert result["success"] is True
        assert result["original_name"] == "test.geojson"

    def test_get_upload_info_cross_session_denied(self, registry):
        mock_record = MagicMock()
        mock_record.id = 1
        mock_record.session_id = "victim-session"
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_record
        with patch("app.tools.upload_tools.db_session") as mock_ctx:
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            register_upload_tools(registry)
            with pytest.raises(KeyError):
                registry._tools["get_upload_info"](upload_id=1, session_id="attacker-session")


class TestUploadToolsDetachedInstances:
    """真 SQLAlchemy 会话关闭后，工具不得再读 ORM 属性（QA Case 9 r2）。"""

    @pytest.fixture
    def sqlite_session(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool
        from app.core.database import Base

        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine, tables=[UploadRecord.__table__])
        Session = sessionmaker(bind=engine)  # 与生产一致：expire_on_commit=True
        db = Session()
        db.add(UploadRecord(
            id=1, filename="uploads/1/original.geojson", original_name="flow.geojson",
            file_type="vector", format="geojson", crs="EPSG:4326",
            geometry_type="Point", feature_count=72,
            bbox=[104.0, 30.0, 104.2, 30.2], file_size=4096, session_id="sess-detached",
        ))
        db.commit()
        db.close()
        return Session

    def test_list_projects_orm_rows_before_session_closes(self, registry, sqlite_session):
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.core.database.SessionLocal", sqlite_session), \
                bind_runtime_context(session_id="sess-detached"):
            register_upload_tools(registry)
            result = registry._tools["list_uploaded_data"](session_id="sess-detached")
        assert result["success"] is True
        assert result["count"] == 1
        assert result["uploads"][0]["id"] == 1
        assert result["uploads"][0]["feature_count"] == 72

    def test_info_projects_orm_row_before_session_closes(self, registry, sqlite_session):
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.core.database.SessionLocal", sqlite_session), \
                patch("pathlib.Path.exists", return_value=False), \
                bind_runtime_context(session_id="sess-detached"):
            register_upload_tools(registry)
            result = registry._tools["get_upload_info"](
                upload_id=1, session_id="sess-detached")
        assert result["success"] is True
        assert result["original_name"] == "flow.geojson"
        assert result["feature_count"] == 72

    def test_info_returns_registered_session_ref(self, registry, sqlite_session, tmp_path):
        """get_upload_info 必须返回后续制图/OD 工具需要的 session_ref。"""
        import json
        from app.lib.runtime.context import bind_runtime_context

        upload_dir = tmp_path / "uploads" / "1"
        upload_dir.mkdir(parents=True)
        (upload_dir / "original.geojson").write_text(
            '{"type":"FeatureCollection","features":[]}', encoding="utf-8")
        (upload_dir / "meta.json").write_text(json.dumps({
            "attributes": ["origin_lng", "destination_lng"],
            "od_table": {"geometry_role": "origin"},
            "registered_session_ref": {
                "session_id": "sess-detached", "ref_id": "ref:upload-flow",
            },
        }), encoding="utf-8")
        with patch("app.core.database.SessionLocal", sqlite_session), \
                patch("app.tools.upload_tools.settings.DATA_DIR", str(tmp_path)), \
                bind_runtime_context(session_id="sess-detached"):
            register_upload_tools(registry)
            result = registry._tools["get_upload_info"](
                upload_id=1, session_id="sess-detached")
        assert result["success"] is True
        assert result["session_ref"] == "ref:upload-flow"
        assert result["next_action"]["tool"] == "od_flow_edges"
        assert result["next_action"]["arguments"]["operation"] == "preview"
        assert result["next_action"]["arguments"]["od_table_ref"] == "ref:upload-flow"

    @pytest.mark.asyncio
    async def test_info_accepts_bare_id_from_list_payload(self, registry, sqlite_session):
        """list_uploaded_data 回 uploads[].id；详情若以裸 id 调用，不得白耗一次纠偏
        回合（QA Case 9 r6：模型先传 id 被拒再改 upload_id）。折叠由 args model
        推导（唯一的必填 <实体>_id），不是对工具点名。"""
        from app.lib.runtime.context import bind_runtime_context
        with patch("app.core.database.SessionLocal", sqlite_session), \
                patch("pathlib.Path.exists", return_value=False), \
                bind_runtime_context(session_id="sess-detached"):
            register_upload_tools(registry)
            result = await registry.dispatch(
                "get_upload_info", {"id": 1}, session_id="sess-detached")
        assert result["success"] is True
        assert result["id"] == 1
        assert result["original_name"] == "flow.geojson"
