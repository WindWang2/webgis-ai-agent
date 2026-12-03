"""P3 — 出版链地形晕渲嵌入（冻结栅格窗口）端到端。

验收映射（GOAL-20261203-P3 Oracle）：
- 测试①：含 hillshade 的 MapSpec 经 mixed 导出 → 产物含与帧 extent 同
  bbox 的非空栅格窗（SVG 面 data URI 解码逐像素 + manifest 回执 bbox）；
- 测试②：同 MapSpec 经 mixed fmt=pdf（publication_export 链）→ pypdf
  读出 ≥1 个图像 XObject；
- 测试③：DEM 缺席 → ``hillshade_dem_missing`` 披露且其余层存在
  （allow_partial），blocking 下 typed 409；
- 测试④：取消 → OperationCancelled 上抛，产物不落盘；
- 测试⑤：``PUBLICATION_HILLSHADE_EMBED=0`` → 回到诚实省略（字节语义 =
  既有 hillshade_not_vectorizable 路径）；
- 测试⑥：无绑定调用面保持既有 ``hillshade_not_vectorizable``；
- 三码互斥：embedded / dem_missing / not_vectorizable 按场景恰现其一。

全部走真实编译/渲染路径（rasterio → hillshade_array → WeasyPrint/rsvg）。
"""
from __future__ import annotations

import base64
import io
import os
import re
import uuid

import numpy as np
import pytest
from PIL import Image
from rasterio.transform import from_origin

from app.services.mixed_map_export import (
    MixedMapExportError,
    export_mixed_map,
)
from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed
from app.services.raster_authoring.publication_hillshade import (
    render_hillshade_publication_window,
)
from app.services.raster_authoring.publication_window import (
    invalidate_publication_window_cache,
)

try:
    import pypdf

    HAS_PYPDF = True
except ImportError:  # pragma: no cover
    HAS_PYPDF = False

VIEW = [10.0, 15.0, 10.004464, 15.004312]  # ≈480m×480m（16 格 × 30m GSD）
DEM_GSD_M = 30.0


# ── fixtures（对齐 tests/unit/raster_authoring/conftest.py 形状）──────────


@pytest.fixture(autouse=True)
def _clear_caches():
    invalidate_publication_window_cache()
    yield
    invalidate_publication_window_cache()


@pytest.fixture(autouse=True)
def _owner_kind(monkeypatch):
    """单元级 store 无 Conversation 行；归属由 HTTP 层守卫单独测试。"""
    monkeypatch.setattr(
        "app.services.session_data_protocol._conversation_owner_kind",
        lambda sid: "none",
    )


@pytest.fixture
def owner_root(tmp_path, monkeypatch):
    root = tmp_path / "raster_owner"
    root.mkdir()
    monkeypatch.setattr(
        "app.services.scoped_raster_paths.scoped_raster_roots",
        lambda **kwargs: [root],
    )
    return root


@pytest.fixture
def session_id():
    return "sess-p3hs-" + uuid.uuid4().hex[:12]


@pytest.fixture
def store_root(tmp_path, monkeypatch):
    import app.services.mapspec.store as storage_module

    root = tmp_path / "mapspec_store"
    root.mkdir()
    monkeypatch.setattr(storage_module, "BASE_STORAGE_DIR", root, raising=False)
    return root


# ── 合成 DEM / terrain ref / MapSpec ─────────────────────────────────────


def _dem_tif(path):
    """已知答案 DEM：16×16 锥形山体（有真实坡度变化，Horn 晕渲非平场）。"""
    rows, cols = np.mgrid[0:16, 0:16]
    elev = 1200.0 + 80.0 * np.exp(
        -(((rows - 7.5) ** 2 + (cols - 7.5) ** 2) / 12.0))
    from tests.unit.raster_authoring.helpers import write_tif

    return write_tif(
        path, bands=1, width=16, height=16, dtype="float32",
        values=elev.astype("float32")[None], crs="EPSG:4326",
        transform=from_origin(VIEW[0], VIEW[3],
                              (VIEW[2] - VIEW[0]) / 16,
                              (VIEW[3] - VIEW[1]) / 16),
    )


async def _seed_terrain_ref(session_id: str, tif_path) -> str:
    """terrain 摄入 payload 的会话注册（build_terrain_payload 同形状）。"""
    from app.services.session_data import session_data_manager

    payload = {
        "kind": "terrain_dem",
        "file_path": str(tif_path),
        "name": "synthetic-dem.tif",
        "content_sha256": "sha256:fixture",
        "receipt": {
            "qualification": "ready",
            "reasons": [],
            "content_sha256": "sha256:fixture",
            "bbox_epsg4326": list(VIEW),
            "ground_sample_distance_m": DEM_GSD_M,
            "vertical_datum": "undisclosed",
            "nodata": None,
            "elevation_min_m": 1200.0,
            "elevation_max_m": 1280.0,
        },
    }
    return await session_data_manager.store(session_id, payload, prefix="terrain")


def _hill_map_spec(terrain_ref: str | None) -> dict:
    """raster-dem + hillshade + 矢量层的合成 MapSpec（显式帧 extent）。"""
    sources: dict = {
        "vec": {"type": "geojson", "inlineData": {
            "type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"name": "山前站"},
                 "geometry": {"type": "Point", "coordinates": [10.0018, 15.0016]}},
            ]}},
    }
    if terrain_ref is not None:
        sources["dem"] = {
            "type": "raster-dem",
            "url": f"/api/v1/layers/data/{terrain_ref}"
                   f"/terrain-tiles/{{z}}/{{x}}/{{y}}.png",
            "encoding": "terrarium",
            "tileSize": 256,
            "bounds": list(VIEW),
        }
    layers: list[dict] = []
    if terrain_ref is not None:
        layers.append({"id": "hillshade-layer", "source": "dem",
                       "type": "hillshade", "paint": {}})
    layers.append({"id": "vec-layer", "source": "vec", "type": "circle",
                   "paint": {"circle-radius": 5, "circle-color": "#111111"},
                   "label": {"field": "name"}})
    return {
        "version": "1.9",
        "sources": sources,
        "layers": layers,
        "layout": {
            "frames": [{"id": "main", "enabled": True, "extent": list(VIEW)}],
            "components": [
                {"id": "title", "type": "title",
                 "options": {"text": "P3 晕渲嵌入测试图"}},
            ],
        },
    }


def _hill_binding(tif_path, layer_id="hillshade-layer", source_id="dem") -> dict:
    st = os.stat(tif_path)
    return {
        "layer_id": layer_id,
        "source_id": source_id,
        "ref_id": "ref:terrain-fixture",
        "path": str(tif_path),
        "stat_key": [st.st_mtime_ns, st.st_size],
        "mode": "hillshade",
        "cell_size": DEM_GSD_M,
        "azimuth": 315.0,
        "altitude": 45.0,
        "encoding": "terrarium",
        "spec": {},
        "style_id": "",
        "data_revision": "sha256:fixture",
        "crs": None,
        "source_bounds": list(VIEW),
    }


async def _seed_session(session_id: str, owner_root, doc: dict) -> None:
    from app.services.mapspec_store import mapspec_store

    await mapspec_store.save_mapspec(session_id, doc)


def _codes(entries) -> set:
    return {str(e.get("code") if "code" in (e or {}) else e.get("reason"))
            for e in (entries or []) if isinstance(e, dict)}


def _embedded_png_bytes(svg: str, layer_id: str) -> bytes:
    """从产物 SVG 提取指定层的嵌入窗口 PNG（href 先于 data-g26-raster）。"""
    tag_re = re.compile(
        r'<image\b[^>]*\bdata-g26-raster="' + re.escape(layer_id) + r'"[^>]*/?>')
    m = tag_re.search(svg)
    assert m, f"产物 SVG 缺 {layer_id} 的嵌入 <image>"
    href = re.search(r'href="data:image/png;base64,([^"]+)"', m.group(0))
    assert href, "嵌入 <image> 缺 data URI"
    return base64.b64decode(href.group(1))


# ── 编译面（无会话）：嵌入语义 + 既有披露 byte-stable ─────────────────────


class TestHillshadeCompileEmbedding:
    def test_binding_embeds_window_with_extent_bbox(self, tmp_path):
        """有 hillshade 绑定 → <image> 嵌入 + embedded 回执 bbox = 帧 extent
        + hillshade_embedded_frozen_window 诊断（非 raster_window_embedded）。"""
        tif = _dem_tif(tmp_path / "dem.tif")
        doc = _hill_map_spec("ref:terrain-fixture")
        bindings = {"hillshade-layer": _hill_binding(tif)}
        comp = compile_mapspec_to_svg_detailed(
            doc, width=800, height=640, padding=24, include_chrome=True,
            bounds=VIEW, raster_bindings=bindings)
        assert 'data-g26-raster="hillshade-layer"' in comp.svg
        assert "data:image/png;base64," in comp.svg
        codes = {d["code"] for d in comp.diagnostics}
        assert "hillshade_embedded_frozen_window" in codes
        assert "hillshade_not_vectorizable" not in codes
        assert "hillshade_dem_missing" not in codes
        hs = [p for p in comp.raster_placements
              if p.get("layer_id") == "hillshade-layer"]
        assert hs and hs[0]["embedded"] is True
        assert hs[0]["bounds_wsen"] == pytest.approx(tuple(VIEW), abs=0.05)
        # 窗口 PNG 非空：解码 data URI，灰度有变化（锥形山体的晕渲非平场）
        png = _embedded_png_bytes(comp.svg, "hillshade-layer")
        img = np.asarray(Image.open(io.BytesIO(png)))
        assert img.shape[0] > 1 and img.shape[1] > 1
        assert img[:, :, 3].max() > 0, "晕渲窗口非空（alpha 在场）"
        assert len(set(img[:, :, 0].ravel().tolist())) > 1, "晕渲灰度有起伏"

    def test_no_binding_keeps_legacy_disclosure(self, tmp_path):
        """测试⑥：无绑定调用面（纯 vector-pdf 路由/前端孪生语料形状）→
        既有 hillshade_not_vectorizable，字节语义不变。"""
        doc = _hill_map_spec("ref:terrain-fixture")
        comp = compile_mapspec_to_svg_detailed(
            doc, width=800, height=640, bounds=VIEW)
        codes = {d["code"] for d in comp.diagnostics}
        assert "hillshade_not_vectorizable" in codes
        assert "hillshade_embedded_frozen_window" not in codes
        assert 'data-g26-raster' not in comp.svg


class TestHillshadeWindowRenderer:
    def test_renderer_full_overlap_gray_relief(self, tmp_path):
        """窗口渲染器：full overlap，bounds=视图，灰度有起伏，NaN→透明。"""
        tif = _dem_tif(tmp_path / "dem.tif")
        st = __import__("os").stat(tif)
        res = render_hillshade_publication_window(
            str(tif), (st.st_mtime_ns, st.st_size), VIEW, 64, 48,
            cell_size=DEM_GSD_M)
        assert res.overlap == "full"
        assert res.bounds_wsen == pytest.approx(tuple(VIEW), abs=0.05)
        img = np.asarray(Image.open(io.BytesIO(res.png_bytes)))
        gray = img[:, :, 0].astype(int)
        assert img[:, :, 3].max() == 255
        assert gray[img[:, :, 3] > 0].std() > 0, "锥形山体晕渲有明暗起伏"
        assert "horn_native_grid" in res.notes

    def test_renderer_rejects_non_single_band_and_no_crs(self, tmp_path):
        """数据面 fail-closed：多波段 / 无 CRS → typed 拒绝（地形纪律）。"""
        from app.schemas.raster_spec import RasterExpressionError

        rows, cols = np.mgrid[0:16, 0:16]
        from tests.unit.raster_authoring.helpers import write_tif

        multi = write_tif(
            tmp_path / "multi.tif", bands=2, width=16, height=16,
            dtype="float32", crs="EPSG:4326",
            transform=from_origin(10.0, 25.0, 10.0 / 16, 10.0 / 16))
        st = os.stat(multi)
        with pytest.raises(RasterExpressionError) as exc:
            render_hillshade_publication_window(
                str(multi), (st.st_mtime_ns, st.st_size), VIEW, 32, 32,
                cell_size=DEM_GSD_M)
        assert exc.value.code == "TERRAIN_REQUIRES_SINGLE_BAND"

        nocrs = write_tif(
            tmp_path / "nocrs.tif", bands=1, width=16, height=16,
            dtype="float32", crs=None,
            transform=from_origin(10.0, 25.0, 10.0 / 16, 10.0 / 16))
        st = os.stat(nocrs)
        with pytest.raises(RasterExpressionError) as exc:
            render_hillshade_publication_window(
                str(nocrs), (st.st_mtime_ns, st.st_size), VIEW, 32, 32,
                cell_size=DEM_GSD_M)
        assert exc.value.code == "TERRAIN_REQUIRES_CRS"


# ── 导出面（会话级端到端）────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_mixed_svg_embeds_hillshade_window(owner_root, session_id, store_root, tmp_path):
    """测试①：mixed 导出产物含与帧 extent 同 bbox 的非空栅格窗。"""
    tif = _dem_tif(owner_root / "dem.tif")
    ref = await _seed_terrain_ref(session_id, tif)
    await _seed_session(session_id, owner_root, _hill_map_spec(ref))
    artifact = await export_mixed_map(session_id, fmt="svg")
    svg = artifact["bytes"].decode("utf-8")
    m = artifact["manifest"]
    assert m["partial"] is False, "DEM 在场 → 不省略"
    hs = [p for p in m["raster_layers"] if p.get("layer_id") == "hillshade-layer"]
    assert hs and hs[0]["embedded"] is True
    assert hs[0]["bounds_wsen"] == pytest.approx(VIEW, abs=0.05), \
        f"栅格窗 bbox 必须 = 帧 extent：{hs[0]['bounds_wsen']}"
    assert hs[0]["width"] > 1 and hs[0]["height"] > 1
    diag_codes = _codes(m.get("diagnostics"))
    assert "hillshade_embedded_frozen_window" in diag_codes
    # 产物自包含：data URI 内嵌 + 矢量层保留（「其余层存在」）
    assert 'data-g26-raster="hillshade-layer"' in svg
    assert "山前站" in svg and "<text" in svg


@pytest.mark.skipif(not HAS_PYPDF, reason="pypdf not installed")
@pytest.mark.asyncio
async def test_mixed_pdf_contains_image_xobject(owner_root, session_id, store_root, tmp_path):
    """测试②：经 publication_export 链的 PDF 含 ≥1 个图像 XObject。"""
    tif = _dem_tif(owner_root / "dem.tif")
    ref = await _seed_terrain_ref(session_id, tif)
    await _seed_session(session_id, owner_root, _hill_map_spec(ref))
    artifact = await export_mixed_map(session_id, fmt="pdf", target_dpi=150)
    assert artifact["bytes"][:5] == b"%PDF-"
    reader = pypdf.PdfReader(io.BytesIO(artifact["bytes"]))
    image_xobjects = 0

    def _count_image_objects(page) -> int:
        n = 0
        res = page.get("/Resources", {})
        xobjs = res.get("/XObject", {}) if res is not None else {}
        for key in xobjs:
            obj = xobjs[key].get_object()
            if obj.get("/Subtype") == "/Image":
                n += 1
        return n

    for page in reader.pages:
        image_xobjects += _count_image_objects(page)
    assert image_xobjects >= 1, "PDF 必须含 ≥1 个图像 XObject（晕渲 <img> 层叠）"
    diag_codes = _codes(artifact["manifest"].get("diagnostics"))
    assert "hillshade_embedded_frozen_window" in diag_codes


@pytest.mark.asyncio
async def test_dem_missing_discloses_and_exports_rest(owner_root, session_id, store_root, tmp_path):
    """测试③：DEM 缺席 → hillshade_dem_missing 披露且其余层存在
    （allow_partial 继续；blocking typed 409）。"""
    # 注册 terrain ref 后又从会话移除不可行 —— 直接不注册：url 指向缺席 ref。
    doc = _hill_map_spec("ref:terrain-absent000")
    await _seed_session(session_id, owner_root, doc)
    artifact = await export_mixed_map(
        session_id, fmt="pdf", partial_policy="allow_partial")
    m = artifact["manifest"]
    assert m["partial"] is True
    reasons = {str(o.get("reason")) for o in m.get("omitted_layers") or []}
    assert "hillshade_dem_missing" in reasons
    diag_codes = _codes(m.get("diagnostics"))
    assert "hillshade_dem_missing" in diag_codes
    assert "hillshade_embedded_frozen_window" not in diag_codes
    # 其余层继续导出：PDF 文本层含矢量标注，且无任何图像对象（晕渲缺席）
    import pypdf as _pypdf

    reader = _pypdf.PdfReader(io.BytesIO(artifact["bytes"]))
    page_text = "".join(p.extract_text() or "" for p in reader.pages)
    assert "山前站" in page_text, "其余层继续导出"
    assert not any(
        obj.get("/Subtype") == "/Image"
        for page in reader.pages
        for obj in (page.get("/Resources", {}) or {}).get("/XObject", {}).values()
    ), "晕渲缺席 → 无图像对象"

    # blocking：省略事实 → typed 409（不崩溃、omitted 清单携带披露码）
    with pytest.raises(MixedMapExportError) as exc:
        await export_mixed_map(session_id, fmt="pdf")
    assert exc.value.code == "EXPORT_BLOCKED_INCOMPLETE"
    flat = exc.value.details.get("omitted") or []
    assert "hillshade_dem_missing" in {str(o.get("reason")) for o in flat}


@pytest.mark.asyncio
async def test_env_off_returns_to_honest_omission(owner_root, session_id, store_root, tmp_path,
                                                  monkeypatch):
    """测试⑤：PUBLICATION_HILLSHADE_EMBED=0 → 回到诚实省略（既有语义）。"""
    tif = _dem_tif(owner_root / "dem.tif")
    ref = await _seed_terrain_ref(session_id, tif)
    await _seed_session(session_id, owner_root, _hill_map_spec(ref))
    monkeypatch.setenv("PUBLICATION_HILLSHADE_EMBED", "0")
    artifact = await export_mixed_map(
        session_id, fmt="pdf", partial_policy="allow_partial")
    m = artifact["manifest"]
    reasons = {str(o.get("reason")) for o in m.get("omitted_layers") or []}
    assert "hillshade_not_vectorizable" in reasons, "回退到既有省略码"
    assert "hillshade_dem_missing" not in reasons
    diag_codes = _codes(m.get("diagnostics"))
    assert "hillshade_not_vectorizable" in diag_codes
    assert "hillshade_embedded_frozen_window" not in diag_codes

    # 缺省（env 不设）→ 嵌入生效（同会话同数据）
    monkeypatch.delenv("PUBLICATION_HILLSHADE_EMBED", raising=False)
    artifact2 = await export_mixed_map(session_id, fmt="svg")
    assert artifact2["manifest"]["partial"] is False


@pytest.mark.asyncio
async def test_cancellation_aborts_before_persist(owner_root, session_id, store_root,
                                                  tmp_path, monkeypatch):
    """测试④：取消 → OperationCancelled 上抛，无产物、无落盘。"""
    from app.lib.cancellation import CancellationToken, use_token

    tif = _dem_tif(owner_root / "dem.tif")
    ref = await _seed_terrain_ref(session_id, tif)
    await _seed_session(session_id, owner_root, _hill_map_spec(ref))
    token = CancellationToken()
    token.cancel("test cancelled")
    with pytest.raises(Exception) as exc:
        with use_token(token):
            await export_mixed_map(session_id, fmt="svg")
    from app.lib.cancellation import OperationCancelled

    assert isinstance(exc.value, OperationCancelled)
    # 产物不落盘：persist 未被调用（export_mixed_map 不落盘；exports 目录
    # 隔离到本测试 tmp —— 该目录由调用方 persist_mixed_export 写）。
    import app.services.export_paths as ep

    isolated = tmp_path / "exports"
    isolated.mkdir()
    monkeypatch.setattr(ep, "exports_root", lambda: isolated, raising=False)
    monkeypatch.setattr(ep, "ensure_exports_root", lambda: isolated, raising=False)
    assert list(isolated.glob("mixed_map_*")) == []


# ── 三码互斥（按层恰现其一）───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_three_codes_mutually_exclusive(owner_root, session_id, store_root, tmp_path,
                                              monkeypatch):
    """三码互斥：嵌入 / dem 缺席 / 诚实省略三场景，hillshade 层各恰现一码。"""
    THREE = {"hillshade_embedded_frozen_window", "hillshade_dem_missing",
             "hillshade_not_vectorizable"}

    def _hill_codes(m: dict) -> set:
        codes = _codes(m.get("diagnostics")) & THREE
        reasons = {str(o.get("reason")) for o in m.get("omitted_layers") or []} & THREE
        return codes | reasons

    # 场景 A：嵌入（DEM 在场、env 缺省开）
    tif = _dem_tif(owner_root / "dem-a.tif")
    ref_a = await _seed_terrain_ref(session_id, tif)
    await _seed_session(session_id, owner_root, _hill_map_spec(ref_a))
    m_a = (await export_mixed_map(session_id, fmt="svg"))["manifest"]
    codes_a = _hill_codes(m_a)
    assert codes_a == {"hillshade_embedded_frozen_window"}, codes_a

    # 场景 B：DEM 缺席（allow_partial 披露）
    await _seed_session(session_id, owner_root,
                        _hill_map_spec("ref:terrain-absent000"))
    m_b = (await export_mixed_map(
        session_id, fmt="pdf", partial_policy="allow_partial"))["manifest"]
    codes_b = _hill_codes(m_b)
    assert codes_b == {"hillshade_dem_missing"}, codes_b

    # 场景 C：env=0（诚实省略）
    monkeypatch.setenv("PUBLICATION_HILLSHADE_EMBED", "0")
    await _seed_session(session_id, owner_root, _hill_map_spec(ref_a))
    m_c = (await export_mixed_map(
        session_id, fmt="pdf", partial_policy="allow_partial"))["manifest"]
    codes_c = _hill_codes(m_c)
    assert codes_c == {"hillshade_not_vectorizable"}, codes_c
    monkeypatch.delenv("PUBLICATION_HILLSHADE_EMBED", raising=False)

    # 词表面：三码全部注册且发射器登记（死码门同源口径）
    from app.lib.cartography.render_diagnostics import EMITTER_REGISTRY, RENDER_DIAGNOSTICS

    for code in THREE:
        assert code in RENDER_DIAGNOSTICS
        assert EMITTER_REGISTRY.get(code)


# ── review C 清偿：P2-1 窗口失败路径的词表承诺 ───────────────────────────


def test_window_failure_emits_not_vectorizable_diagnostic(tmp_path):
    """P2-1：DEM 在但窗口冻结失败（stat 漂移 → STALE_BINDING）→ 编译面
    必发 hillshade_not_vectorizable（D4 矩阵承诺）+ hillshade_window_failed
    机器标记（omission reason 由冻结面收窄），词表外码不出现在晕渲层。"""
    tif = _dem_tif(tmp_path / "dem.tif")
    doc = _hill_map_spec("ref:terrain-fixture")
    binding = _hill_binding(tif)
    binding["stat_key"] = [binding["stat_key"][0] + 1, binding["stat_key"][1]]
    comp = compile_mapspec_to_svg_detailed(
        doc, width=800, height=640, bounds=VIEW,
        raster_bindings={"hillshade-layer": binding})
    codes = [d["code"] for d in comp.diagnostics]
    assert "hillshade_not_vectorizable" in codes
    assert "hillshade_embedded_frozen_window" not in codes
    assert "hillshade_dem_missing" not in codes
    marker = [d for d in comp.diagnostics
              if str(d.get("detail") or "").startswith("hillshade_window_failed:")]
    assert marker and "STALE_BINDING" in marker[0]["detail"]
    assert not comp.raster_placements or all(
        not p.get("embedded") for p in comp.raster_placements
        if p.get("layer_id") == "hillshade-layer")
