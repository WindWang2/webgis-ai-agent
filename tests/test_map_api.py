"""Map export API tests"""
import io
import os
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, ASGITransport

from app.api.routes import map as _mod
from app.core.auth import get_current_user_with_version, get_current_user_optional_with_version
from pathlib import Path
from app.services import export_paths as _export_paths

_mock_user = {"user_id": "test-user"}

# Isolated exports root used by patch.object below (F14: the map module reads
# is created on import, but these tests patch in a temp location that must exist
# for NamedTemporaryFile / fig.savefig to succeed.
_TEST_EXPORT_DIR = "/tmp/test_exports"
os.makedirs(_TEST_EXPORT_DIR, exist_ok=True)


@pytest.fixture
def app():
    app = FastAPI()
    app.dependency_overrides[get_current_user_with_version] = lambda: _mock_user
    app.dependency_overrides[get_current_user_optional_with_version] = lambda: _mock_user
    app.include_router(_mod.router, prefix="/api/v1")
    return app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c



@pytest.fixture(autouse=True)
def isolated_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(__import__(__name__, fromlist=["_TEST_EXPORT_DIR"]), "_TEST_EXPORT_DIR", str(tmp_path))
    _mod._EXPORT_OWNERS.clear()
    yield
    _mod._EXPORT_OWNERS.clear()

# ─── PNG upload tests ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_upload_map_export_no_filename(client):
    resp = await client.post("/api/v1/export", files={"file": ("", b"data")})
    assert resp.status_code in (400, 422)


@pytest.mark.asyncio
async def test_upload_map_export_success(client):
    fake_content = _make_tiny_png()
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        resp = await client.post(
            "/api/v1/export",
            files={"file": ("map.png", fake_content, "image/png")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["filename"].endswith(".png")
        assert "url" in data


@pytest.mark.asyncio
async def test_download_map_export_not_found(client):
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        uploaded = await client.post("/api/v1/export", files={"file": ("map.png", _make_tiny_png(), "image/png")})
        assert uploaded.status_code == 200
        filename = uploaded.json()["filename"]
        (Path(_TEST_EXPORT_DIR) / filename).unlink()
        response = await client.get(f"/api/v1/export/download/{filename}")
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_upload_map_export_accepts_client_generated_pdf(client):
    """浏览器 PDF exporter 已把 jsPDF 成品回传 /export；上传面不得把它
    当作“非图片”拒绝（PNG/SVG 之外的 PDF 是系统一等导出格式）。"""
    pypdf = pytest.importorskip("pypdf")
    buffer = io.BytesIO()
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(buffer)
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        resp = await client.post(
            "/api/v1/export",
            files={"file": ("map.pdf", buffer.getvalue(), "application/pdf")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["filename"].endswith(".pdf")


@pytest.mark.asyncio
async def test_upload_map_export_unsupported_format_rejected(client):
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        resp = await client.post(
            "/api/v1/export",
            files={"file": ("map.bmp", _make_tiny_png(), "image/bmp")},
        )
        assert resp.status_code == 415


# ─── PDF export tests ─────────────────────────────────────────────────────────

def _make_tiny_png() -> bytes:
    """Return a minimal valid 1×1 white PNG for testing."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_export_pdf_success(client):
    png_bytes = _make_tiny_png()
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        resp = await client.post(
            "/api/v1/export/pdf",
            files={"file": ("map.png", png_bytes, "image/png")},
            data={"title": "测试专题图", "subtitle": "单元测试"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["filename"].endswith(".pdf")
    assert data["format"] == "pdf"
    assert "/api/v1/export/download/" in data["url"]


@pytest.mark.asyncio
async def test_export_pdf_invalid_image(client):
    """Non-image bytes should return a 4xx client error (not 500).

    The route now raises HTTP 400 on ValueError from the PDF renderer (a bad
    image is a client error, not a server error). Previously this returned 500.
    """
    with patch.object(_export_paths, "exports_root", lambda: Path(_TEST_EXPORT_DIR)):
        resp = await client.post(
            "/api/v1/export/pdf",
            files={"file": ("bad.png", b"not-an-image", "image/png")},
        )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_download_pdf_media_type(tmp_path):
    """Download endpoint returns application/pdf for .pdf files.

    #616: 下载前必须登记所有权（LRU 或侧车）—— 无法证明归属的下载 fail-closed
    404。这里登记用户归属后验证 media_type 行为。
    """
    pdf_file = tmp_path / "test.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 test")

    with patch.object(_export_paths, "exports_root", lambda: Path(str(tmp_path))):
        app = FastAPI()
        app.dependency_overrides[get_current_user_with_version] = lambda: _mock_user
        app.dependency_overrides[get_current_user_optional_with_version] = lambda: _mock_user
        app.include_router(_mod.router, prefix="/api/v1")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            # 登记所有权（内存 LRU；file_owner == _mock_user.user_id）
            _mod._EXPORT_OWNERS["test.pdf"] = _mock_user["user_id"]
            try:
                resp = await c.get("/api/v1/export/download/test.pdf")
            finally:
                _mod._EXPORT_OWNERS.clear()
    assert resp.status_code == 200
    assert "pdf" in resp.headers["content-type"]
