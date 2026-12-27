"""R6 P2 #2528 假成功/假验收 7 项回归测试（F326/F344/F354/F355/F352/F350/F348）。"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import uuid
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from app.lib.cancellation import OperationCancelled


def _point_fc(n: int = 15):
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": f"f{i}",
                "geometry": {"type": "Point", "coordinates": [104.06 + i * 0.001, 30.67 + i * 0.001]},
                "properties": {"name": f"pt_{i}", "val": i},
            }
            for i in range(n)
        ],
    }


# ── F326 layer_ids 回溯 source ref 送入产品门 ─────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("gate_enabled", [True, False])
async def test_f326_layer_ids_cannot_bypass_workflow_product_gate(monkeypatch, gate_enabled):
    from app.core.config import settings
    from app.services.gis_harness.analysis_workflows.contracts import AnalysisArtifactEnvelope
    from app.services.gis_harness.analysis_workflows.state import WorkflowRunState, state_alias
    from app.services.mapspec.store import BASE_STORAGE_DIR
    from app.services.mapspec_store import mapspec_store
    from app.services.session_data import session_data_manager
    from app.tools.registry import ToolRegistry
    from app.services.gis_harness.tools import register_gis_harness_tools

    sid = f"f326-sess-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)
    try:
        ref = await session_data_manager.store(sid, _point_fc(), prefix="geojson")
        state = WorkflowRunState(
            workflow_id=f"wf-partial-{sid[-6:]}", family="network_proximity", status="partial",
            envelopes={"nearest_facility": AnalysisArtifactEnvelope(
                step_id="nearest_facility", workflow_id=f"wf-partial-{sid[-6:]}",
                tool_name="network_closest_facility", ref=ref)},
        )
        state_ref = await session_data_manager.store(sid, state.model_dump(), prefix="awf-state")
        await session_data_manager.set_alias(sid, state_ref, state_alias(state.workflow_id))

        # 把 partial ref 挂为现有 MapSpec 图层 partial-lyr
        up = await mapspec_store.layer_upsert(
            sid,
            {"id": "partial-lyr", "type": "circle", "source": "src-partial"},
            source_data={"type": "geojson", "ref_id": ref},
        )
        assert up.get("success") is True, up
        spec = await mapspec_store.get_mapspec(sid)
        src0 = spec["sources"][spec["layers"][0]["source"]]
        # 确保图层 source 带 ref_id 供门回溯（与生产 converter 一致）
        assert any(src0.get(k) == ref for k in ("ref_id", "ref", "source_ref")), src0

        monkeypatch.setattr(settings, "GIS_AWF_PRODUCT_GATE", gate_enabled)
        reg = ToolRegistry()
        register_gis_harness_tools(reg)
        res = await reg.dispatch(
            "webgis_map_product",
            {"query": "设施分布图", "session_id": sid, "layer_ids": ["partial-lyr"]},
            session_id=sid,
        )
        if gate_enabled:
            assert res["success"] is False, res
            assert res["workflow_ref_gate"][0]["eligible"] is False
            assert res["workflow_ref_gate"][0]["ref"] == ref
        else:
            assert res["success"] is True, res
    finally:
        await session_data_manager.clear_session(sid)
        shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


# ── F344 单层渲染异常降级标记与预览/导出拒绝判完整 ────────────────────────────


def _bad_offset_mapspec() -> dict:
    return {
        "version": "1.1",
        "sources": {"s1": {"type": "geojson", "inlineData": _point_fc(4)}},
        "layers": [
            {
                "id": "lyr1", "type": "circle", "source": "s1",
                "paint": {"circle-radius": 5, "circle-color": "#ff0000"},
                "label": {
                    "field": "name", "enabled": True,
                    "authoring": {
                        "overrides": [
                            {"featureId": "f0", "pinned": True, "offset": {"dx": "oops", "dy": 0}}
                        ]
                    },
                },
            }
        ],
        "view": {"center": [104.06, 30.67], "zoom": 12},
    }


def test_f344_layer_exception_marks_svg_degraded_and_fails_acceptance(monkeypatch):
    from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed
    from app.lib.cartography.export_acceptance import verify_export_artifact

    def boom(feat):
        raise RuntimeError("corrupt feature geometry at render time")

    monkeypatch.setattr(
        "app.services.mapspec_to_svg._resolve_feature_identity", boom
    )
    compilation = compile_mapspec_to_svg_detailed(
        _bad_offset_mapspec(), 96, 480, 320, 24,
        None, None, True, None, None, None, None, None, "", None, None,
    )
    root_tag = compilation.svg.split(">", 1)[0]
    assert 'data-export-degraded="true"' in root_tag, root_tag
    assert any(d.get("code") == "layer_render_failed" for d in compilation.diagnostics), compilation.diagnostics
    v = verify_export_artifact("svg", compilation.svg.encode("utf-8"))
    assert v.ok is False
    assert next(r for r in v.rows if r.check == "svg_not_degraded").ok is False


@pytest.mark.asyncio
async def test_f344_ramp_preview_refuses_compiled_true_for_degraded_svg(monkeypatch):
    from app.api.routes.ramp_editor import preview_ramp_endpoint
    from app.schemas.ramp_editor_schema import PreviewRequest

    # 1) 畸形 pinned offset 字符串被 parse_mapspec 拒绝 → 不编译
    req_bad = PreviewRequest(
        layer_id="lyr1", field="name", breaks=[0.0, 2.0, 4.0],
        palette="YlOrRd", mapspec=_bad_offset_mapspec(),
    )
    resp_bad = await preview_ramp_endpoint(req_bad, user={"sub": "u344"}, owner_token=None)
    assert resp_bad.preview["compiled"] is False
    assert "mapspec_invalid" in resp_bad.preview["disclosures"]

    # 2) 合法 MapSpec 但单层运行时渲染异常 → SVG 带降级标记，预览拒绝 compiled=True
    clean_ms = _bad_offset_mapspec()
    clean_ms["layers"][0]["label"]["authoring"]["overrides"][0]["offset"]["dx"] = 4.0

    def boom(feat):
        raise RuntimeError("corrupt feature geometry at render time")

    monkeypatch.setattr(
        "app.services.mapspec_to_svg._resolve_feature_identity", boom
    )
    req = PreviewRequest(
        layer_id="lyr1", field="name", breaks=[0.0, 2.0, 4.0],
        palette="YlOrRd", mapspec=clean_ms,
    )
    resp = await preview_ramp_endpoint(req, user={"sub": "u344"}, owner_token=None)
    assert resp.preview["compiled"] is False, resp.preview
    assert "layer_render_degraded" in resp.preview["disclosures"], resp.preview


# ── F354 观察 `__` 别名不得借证给缺失图层 ─────────────────────────────────────


def test_f354_observation_family_alias_cannot_verify_missing_layer():
    from app.lib.cartography.acceptance_projection import (
        STATUS_VERIFIED,
        project_acceptance_report,
    )

    ms = {
        "version": "1.1",
        "sources": {
            "sa": {"type": "geojson", "inlineData": _point_fc(2)},
            "sb": {"type": "geojson", "inlineData": _point_fc(2)},
        },
        "layers": [
            {"id": "foo", "type": "circle", "source": "sa", "visible": True},
            {"id": "foo__bar", "type": "circle", "source": "sb", "visible": True},
        ],
        "view": {"center": [104.06, 30.67], "zoom": 12},
    }
    obs = {
        "mapspec_revision": 5,
        "mapspec_fingerprint": "fp-354",
        "layers": [
            {
                "id": "foo__bar", "visible": True,
                "presentation_converged": True, "source_converged": True,
                "style_converged": True,
            }
        ],
    }
    report = project_acceptance_report(
        ms, session_id="s354", revision=5, fingerprint="fp-354", observation=obs,
    )
    foo_items = [it for it in report.items if it.scope.get("layer_id") == "foo" and it.check.startswith("content_layer")]
    bar_items = [it for it in report.items if it.scope.get("layer_id") == "foo__bar" and it.check.startswith("content_layer")]
    assert foo_items and bar_items, [(it.check, it.scope) for it in report.items]
    assert all(it.status != STATUS_VERIFIED for it in foo_items), [(it.check, it.status) for it in foo_items]
    assert any(it.status == STATUS_VERIFIED for it in bar_items), [(it.check, it.status) for it in bar_items]


# ── F355 损坏 PNG 在服务端复验必为 error 失败 ─────────────────────────────────


def _truncated_png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), (200, 30, 30))
    img.putpixel((0, 0), (10, 10, 10))
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    return raw[: int(len(raw) * 0.55)]


def test_f355_corrupt_png_fails_even_without_nonblank_requirement():
    from app.lib.cartography.export_acceptance import verify_export_artifact
    from app.services.cartography_acceptance import verify_artifact_bytes

    corrupt = _truncated_png()
    v = verify_export_artifact("png", corrupt)
    assert v.ok is False
    assert next(r for r in v.rows if r.check == "png_content").severity == "error"

    v2 = verify_export_artifact("png", corrupt, require_nonblank=False)
    assert v2.ok is False

    srv = verify_artifact_bytes(
        "s355", revision=1, fingerprint="fp355", format_="png", data=corrupt,
    )
    assert srv["ok"] is False


# ── F352 栅格挂载 seam 不吞取消、失败不上报成功 ───────────────────────────────


def _raster_reg():
    from app.tools.registry import ToolRegistry

    arr = np.linspace(0.0, 1.0, 64, dtype=float).reshape(8, 8)
    payload = {
        "status": "ok",
        "raster_source": {
            "array": arr, "bounds": [138.6, 35.2, 138.9, 35.5],
            "suggested_palette": "Viridis",
        },
    }

    async def _stub():
        out = dict(payload)
        rs = dict(payload["raster_source"])
        rs["array"] = arr.copy()
        out["raster_source"] = rs
        return out

    reg = ToolRegistry()
    reg.register(
        name="stub_raster_f352", description="stub", func=_stub,
        parameters={"type": "object", "properties": {}},
    )
    return reg


@pytest.mark.asyncio
async def test_f352_operation_cancelled_not_swallowed_by_mount_seam(monkeypatch):
    from app.services import mapspec_store as ms_mod
    from app.services.tool_dispatch_service import ToolDispatchService

    async def _cancel(*a, **kw):
        raise OperationCancelled("cancelled before commit")

    monkeypatch.setattr(ms_mod.mapspec_store, "layer_upsert", _cancel)
    svc = ToolDispatchService(registry=_raster_reg())
    tc = {"id": "tc-f352-cancel", "function": {"name": "stub_raster_f352", "arguments": {}}}
    with pytest.raises(OperationCancelled):
        await svc.dispatch(tc, f"f352-cancel-{uuid.uuid4().hex[:6]}", set())


@pytest.mark.asyncio
async def test_f352_failed_layer_upsert_returns_error_not_completed(monkeypatch):
    from app.services import mapspec_store as ms_mod
    from app.services.tool_dispatch_service import ToolDispatchService

    async def _failed_upsert(*a, **kw):
        return {"success": False, "is_error": True, "message": "MapSpec CAS conflict"}

    monkeypatch.setattr(ms_mod.mapspec_store, "layer_upsert", _failed_upsert)
    svc = ToolDispatchService(registry=_raster_reg())
    with patch.object(svc, "_mark_completed") as mock_completed:
        res = await svc.dispatch(
            {"id": "tc-f352-fail", "function": {"name": "stub_raster_f352", "arguments": {}}},
            f"f352-fail-{uuid.uuid4().hex[:6]}", set(),
        )
        assert res.status == "error", res
        assert res.error_msg and "CAS" in res.error_msg
        assert mock_completed.call_count == 0
    json.dumps(res.raw_result)


# ── F350 先发布并核验文件、后写 completed；伪 completed 不复用也不出结果 ──────


def test_f350_publish_failure_marks_failed_not_completed(tmp_path, monkeypatch):
    from app.services import export_paths
    from app.services.temporal_media import runner, store
    from app.services.temporal_media.contracts import ResultArgs, TemporalMediaError

    exports_root = tmp_path / "exports"
    exports_root.mkdir()
    monkeypatch.setattr(export_paths, "ensure_exports_root", lambda: exports_root)

    principal, job_id = "session:s350", "job-f350-1"
    plan = {
        "plan_hash": "h350", "session_id": "s350", "plan_id": "p350",
        "observations": [{"id": "obs1", "start": "2020-01-01T00:00:00Z", "end": "2021-01-01T00:00:00Z"}],
        "display": {"segments": [{"id": "seg0", "index": 0, "observation_id": "obs1"}]},
        "resource_estimate": {"unique_digital_frames": 1},
        "frozen": {},
    }
    store.save_plan(principal, job_id, plan)
    st = store.initial_state(principal, job_id, plan)
    store.save_state(principal, job_id, st)

    monkeypatch.setattr(runner, "build_compile_doc", lambda p: ({}, []))
    monkeypatch.setattr(runner, "frame_key", lambda p, seg: f"k{seg['index']}")
    monkeypatch.setattr(runner, "cached_frame", lambda *a: None)
    monkeypatch.setattr(runner, "put_cached_frame", lambda *a: None)

    def fake_render(p, segment, *, frames_dir, svgs_dir, **kw):
        key = f"k{segment['index']}"
        (Path(frames_dir) / f"{key}.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (Path(svgs_dir) / f"{key}.svg").write_text("<svg/>", encoding="utf-8")
        return {"key": key, "feature_count": 1}

    monkeypatch.setattr(runner, "render_digital_frame", fake_render)
    monkeypatch.setattr(runner, "build_encoded_frames", lambda p, d: [{"i": 0}])

    def fake_encode(p, encoded, frames_dir, media_dir, *, cancel):
        data = b"GIF89a-fake-payload"
        mp = Path(media_dir) / "anim.gif"
        mp.write_bytes(data)
        return {
            "bytes": len(data), "extension": ".gif", "media_type": "image/gif",
            "checksum": "sha256:" + hashlib.sha256(data).hexdigest(),
            "path": str(mp),
        }

    monkeypatch.setattr(runner, "encode_media", fake_encode)
    monkeypatch.setattr(runner, "verify_delivery", lambda *a, **kw: {
        "passed": True, "decoded_frames": 1, "checks": [{"ok": True}], "total_duration_ms": 100,
    })
    monkeypatch.setattr(runner, "build_manifest", lambda *a: {"schema": "m1"})
    monkeypatch.setattr(runner, "package_evidence", lambda *a: b"PK\x05\x06" + b"\x00" * 18)

    def boom_commit(staged):
        raise OSError("simulated ENOSPC during rename")

    monkeypatch.setattr(runner, "commit_staged_exports", boom_commit)

    with pytest.raises(OSError):
        runner.execute_media_job(principal, job_id, recheck=lambda: None)
    after = store.load_state(principal, job_id)
    assert after["status"] == "failed", after

    # 植入一条「伪 completed」（文件不存在）→ result() 拒绝交付
    fake_job = "job-f350-fake"
    store.save_plan(principal, fake_job, plan)
    fake_state = store.initial_state(principal, fake_job, plan)
    fake_state["status"] = "completed"
    fake_state["phase"] = "completed"
    fake_state["artifacts"] = {
        "animation": {"filename": "nonexistent_anim.gif", "bytes": 100}
    }
    fake_state["verification"] = {"passed": True}
    store.save_state(principal, fake_job, fake_state)

    import asyncio
    with pytest.raises(TemporalMediaError) as exc_info:
        asyncio.run(_result_async(ResultArgs(session_id="s350", job_id=fake_job), principal))
    assert exc_info.value.code == "RESULT_ARTIFACT_MISSING"


async def _result_async(args, principal):
    from app.services.temporal_media.service import result

    return await result(args, principal)


# ── F348 checkpoint 输出指纹覆盖全量行与嵌套 metadata ─────────────────────────


def test_f348_output_fingerprint_detects_middle_row_and_nested_metadata_change():
    from app.services.geocompute.executor import _output_fingerprint

    base_rows = [{"id": i, "v": i * 2, "nested": {"q": [1, 2, 3]}} for i in range(60)]
    p1 = {"rows": base_rows, "metadata": {"query_plan": {"where": "a=1"}}, "ref_id": "r1"}

    # 改第 30 行（不在首 16 尾 4 样本内，且改尾部 256 字符之后的位置）
    rows_mid = [dict(r) for r in base_rows]
    rows_mid[30] = {"id": 30, "v": 999999, "nested": {"q": [1, 2, 999]}}
    p2 = {"rows": rows_mid, "metadata": {"query_plan": {"where": "a=1"}}, "ref_id": "r1"}
    assert _output_fingerprint(p1) != _output_fingerprint(p2)

    # 嵌套 query_plan 变化
    p3 = {"rows": base_rows, "metadata": {"query_plan": {"where": "a=2"}}, "ref_id": "r1"}
    assert _output_fingerprint(p1) != _output_fingerprint(p3)

    # 相同内容指纹稳定
    p1_copy = json.loads(json.dumps(p1))
    assert _output_fingerprint(p1) == _output_fingerprint(p1_copy)
