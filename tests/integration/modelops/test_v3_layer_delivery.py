"""V3 §I 集成：推理产物 → 地图图层交付（样式建议 + provenance 链）。"""
from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin


@pytest.fixture()
def seg_raster(tmp_path):
    path = tmp_path / "seg_in.tif"
    data = np.full((3, 64, 64), 0.2, dtype=np.float32)
    data[:, 10:30, 20:45] = 0.9
    with rasterio.open(
        path, "w", driver="GTiff", width=64, height=64, count=3,
        dtype="float32", crs="EPSG:4326",
        transform=from_origin(116.0, 40.0, 1.0, 1.0), nodata=-9999.0,
    ) as dst:
        dst.write(data)
    return path


def _run_segmentation(service, seg_raster):
    from app.services.modelops.engine import InferenceRequest

    return service.run_inference(
        InferenceRequest(
            model_id="tiny-landcover-seg",
            source_uri=str(seg_raster),
            owner_scope={"session_id": "s-layer"},
        )
    )


def test_style_recommendation_deterministic_and_role_aware():
    from app.services.modelops.layer_delivery import style_recommendation

    classes = style_recommendation("classes", class_names=("background", "bright", "mid"))
    assert classes["kind"] == "raster_categorical"
    assert classes["palette"][0] == "#4C78A8"
    change = style_recommendation("classes", class_names=("no_change", "change"))
    assert change["palette"] == ["#D9D9D9", "#C44E52"]
    confidence = style_recommendation("confidence")
    assert confidence["kind"] == "raster_continuous"
    det = style_recommendation("detections")
    assert det["kind"] == "vector"
    # 确定性（同输入同输出）。
    assert style_recommendation("classes", class_names=("background", "bright", "mid")) == classes


def test_inference_outputs_become_session_layers(service, seg_raster, monkeypatch):
    """端到端：run → publish_layers → 会话 ref 可解析（含 provenance）。"""
    import asyncio

    from app.services.session_data import session_data_manager as sdm

    result = _run_segmentation(service, seg_raster)
    from app.tools.modelops_tools import register_modelops_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    register_modelops_tools(registry)
    result_payload = {
        "outputs": {
            role: {"path": out.get("path"), "data_object_id": out.get("data_object_id")}
            for role, out in result.outputs.items()
        },
        "manifest": result.manifest,
    }
    published = asyncio.run(
        registry.dispatch(
            "modelops_publish_layers",
            {"outputs": result_payload["outputs"], "manifest": result.manifest,
             "session_id": "s-layer"},
            session_id="s-layer",
        )
    )
    assert published["registered_count"] >= 1, published
    layers = published["layers"]
    classes_layer = next(layer for layer in layers if layer["role"] == "classes")
    assert classes_layer["layer_kind"] == "raster"
    assert classes_layer["registered"] is True
    assert classes_layer["ref_id"]
    # provenance 链完整（模型 → run 可追溯）。
    prov = classes_layer["provenance"]
    assert prov["model_id"] == "tiny-landcover-seg"
    assert prov["model_version"] == "1.0.0"
    assert prov["checksum"]
    assert prov["run_id"] == result.run_id
    # 会话 ref 真实可解析（图层路由的数据源）。
    stored = asyncio.run(sdm.get("s-layer", classes_layer["ref_id"]))
    assert stored is not None and stored.get("path")
    # ref payload 带 provenance 字段（前端可见的模型溯源）。
    assert stored["_modelops"]["model_id"] == "tiny-landcover-seg"
    # style recommendation 附带（Cartography/Workbench 消费面）。
    assert classes_layer["style"]["kind"] == "raster_categorical"
    # finalize 建议（show_refs 可直接喂 display_layer/finalize_display）。
    assert classes_layer["ref_id"] in published["suggested_show_refs"]


def test_vector_layer_package_requires_feature_collection(service, tmp_path):
    """矢量产物无 FeatureCollection 时 honest 不注册（不虚报）。"""
    from app.services.modelops.layer_delivery import build_layer_packages

    packages = build_layer_packages(
        {"detections": {"path": "/tmp/x.geojson"}},
        {"task_type": "object_detection", "model": {"model_id": "m", "model_version": "1"}},
    )
    assert packages[0]["layer_kind"] == "vector"
    assert packages[0]["data"] is None  # 由 tool 层注入 FeatureCollection


def test_publish_layers_rejects_paths_outside_output_root_review_f7(service, tmp_path, monkeypatch):
    """Review F7/F215: LLM-supplied ``outputs[*].path`` must be contained in
    *this owner's* inference output root with a matching owner manifest;
    arbitrary host geojson or another tenant's run is never read."""
    import asyncio
    import json

    import app.services.modelops.layer_delivery as ld
    import app.services.modelops.service as svc_mod
    from app.tools.modelops_tools import register_modelops_tools
    from app.tools.registry import ToolRegistry

    monkeypatch.setattr(svc_mod, "get_modelops_service", lambda *a, **k: service)
    fc = {"type": "FeatureCollection", "features": []}
    outputs_root = service._settings.registry_dir / "outputs"
    inside_dir = outputs_root / "session_id-s-f7" / "run-1"
    inside_dir.mkdir(parents=True)
    (inside_dir / "inference_manifest.json").write_text(
        json.dumps({"owner_scope": {"session_id": "s-f7"}}), encoding="utf-8")
    inside = inside_dir / "detections.geojson"
    inside.write_text(json.dumps(fc), encoding="utf-8")
    # Same path shape but a different tenant's scope + matching manifest.
    foreign_dir = outputs_root / "session_id-victim" / "run-2"
    foreign_dir.mkdir(parents=True)
    (foreign_dir / "inference_manifest.json").write_text(
        json.dumps({"owner_scope": {"session_id": "victim"}}), encoding="utf-8")
    foreign = foreign_dir / "detections.geojson"
    foreign.write_text(json.dumps(fc), encoding="utf-8")
    # No owner manifest → cannot prove ownership (fail closed).
    no_manifest_dir = outputs_root / "session_id-s-f7" / "run-3"
    no_manifest_dir.mkdir(parents=True)
    no_manifest = no_manifest_dir / "detections.geojson"
    no_manifest.write_text(json.dumps(fc), encoding="utf-8")
    outside = tmp_path / "other_tenant_upload.geojson"
    outside.write_text(json.dumps(fc), encoding="utf-8")
    traversal = str(inside_dir / ".." / ".." / ".." / "other_tenant_upload.geojson")

    captured = {}

    async def _fake_publish(outputs, manifest, *, session_id, project_id, feature_collections):
        captured.update(feature_collections)
        return {"layers": [], "registered_count": 0}

    monkeypatch.setattr(ld, "publish_layers", _fake_publish)
    registry = ToolRegistry()
    register_modelops_tools(registry)
    fn = registry._tools["modelops_publish_layers"]
    asyncio.run(fn(
        outputs={
            "detections": {"path": str(inside)},
            "foreign": {"path": str(foreign)},
            "no_manifest": {"path": str(no_manifest)},
            "evil": {"path": str(outside)},
            "evil2": {"path": traversal},
        },
        session_id="s-f7",
    ))
    assert set(captured) == {"detections"}, captured


def test_publish_layers_alias_failure_keeps_registered_true():
    """store 成功但 set_alias 失败：ref 已入存储，registered 不得倒退为 False。"""
    import asyncio

    from app.services.modelops.layer_delivery import publish_layers

    class _AliasConflictManager:
        async def store(self, owner_id, payload, prefix=""):
            return "ref-1"

        async def set_alias(self, owner_id, ref_id, alias):
            raise RuntimeError("alias conflict")

    result = asyncio.run(
        publish_layers(
            {"classes": {"path": "/tmp/x.tif", "data_object_id": "do-1"}},
            {"task_type": "semantic_segmentation"},
            session_id="s-alias",
            session_data_manager=_AliasConflictManager(),
        )
    )
    layer = result["layers"][0]
    assert layer["ref_id"] == "ref-1"
    assert layer["registered"] is True
    assert result["registered_count"] == 1
    assert "alias conflict" in layer["alias_error"]
