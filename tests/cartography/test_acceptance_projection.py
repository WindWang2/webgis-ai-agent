"""acceptance_projection.v1 —— 成图验收投影的红测（GOAL-20261128-03 WP1）。

红测先行：模块不存在时本文件 collection 失败即红。契约：

- 四态语义 verified/blocking/degraded/unknown；只凭「spec 存在」不能 verified；
- 证据分级（deterministic/structural/heuristic/visual）与 live verified 的
  证据要求（必须 observation 且 revision 匹配）；
- stale 依赖失效（revision drift / envelope invalidation）；
- 纯聊天（同 revision 新观察）不失效；数据面变化（invalidation.data_changed）失效对应层；
- 分层 item（content/layout/format）与有界聚合；
- J2：空 inline GeoJSON 数据层不得 verified（empty_layer_data）；
- J7：frame scope 传入 frame 观察时按 frame 判定，不影响其他 scope。
"""
from __future__ import annotations


from app.lib.cartography.acceptance_projection import (
    ACCEPTANCE_SCHEMA_VERSION,
    EVIDENCE_DETERMINISTIC,
    EVIDENCE_HEURISTIC,
    EVIDENCE_STRUCTURAL,
    LAYER_FORMAT,
    LAYER_LAYOUT,
    REPAIR_AUTO_SAFE,
    REPAIR_NONE,
    REPAIR_PROPOSAL,
    STATUS_BLOCKING,
    STATUS_DEGRADED,
    STATUS_UNKNOWN,
    STATUS_VERIFIED,
    diff_acceptance_reports,
    project_acceptance_report,
)


def _spec(layers=None, components=None, sources=None):
    spec = {"sources": sources or {}, "layers": layers or []}
    if components is not None:
        spec["layout"] = {"components": components}
    return spec


def _obs(layers=None, revision=1, fingerprint="carto-sha256:" + "a" * 64,
         errors=None, components=None, style_loaded=True, map_idle=True):
    return {
        "mapspec_fingerprint": fingerprint,
        "mapspec_revision": revision,
        "layers": layers or [],
        "components": components or [],
        "runtime_errors": errors or [],
        "style_loaded": style_loaded,
        "map_idle": map_idle,
    }


def _obs_layer(layer_id, *, visible=True, converged=True, mounted_count=1):
    return {
        "id": layer_id,
        "runtime_store_id": layer_id,
        "runtime_layer_count": mounted_count,
        "visible": visible,
        "source_converged": converged,
        "style_converged": converged,
        "presentation_converged": converged,
    }


def _ack(status="applied", revision=1, entries=None, components=None):
    ack = {
        "schema_version": "render_apply_ack.v1",
        "revision": revision,
        "status": status,
        "layers": entries or [],
        "components": components or [],
    }
    return ack


class TestSchemaAndVocabulary:
    def test_schema_version(self):
        report = project_acceptance_report(
            _spec(), session_id="s1", revision=1, fingerprint="f" * 64,
        )
        assert report.schema_version == ACCEPTANCE_SCHEMA_VERSION

    def test_empty_evidence_yields_unknown_not_verified(self):
        """只凭已提交 MapSpec（无 ACK/无观察）→ content item 全 unknown。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN
        assert item.stale is False  # 无证据则无可失效之物

    def test_live_verified_requires_observation_matching_revision(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a")], revision=1)
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint=obs["mapspec_fingerprint"],
            observation=obs,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_VERIFIED
        assert item.evidence_class == EVIDENCE_STRUCTURAL

    def test_stale_observation_cannot_verify(self):
        """旧 revision 的观察不能验证新图（J8 并发 revision 拒绝语义）。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a")], revision=0)  # 旧观察
        report = project_acceptance_report(
            spec, session_id="s1", revision=3, fingerprint="f" * 64,
            observation=obs,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN
        assert item.stale is True
        assert item.stale_reason

    def test_fingerprint_mismatch_rejects_observation(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a")], revision=1,
                   fingerprint="carto-sha256:" + "b" * 64)
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
            observation=obs,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN


class TestApplyAckEntrySemantics:
    def _report(self, entry_status, revision=1, ack_revision=1):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        ack = _ack(entries=[{"layer_id": "lyr-a", "status": entry_status}],
                   revision=ack_revision)
        return project_acceptance_report(
            spec, session_id="s1", revision=revision, fingerprint="f" * 64,
            apply_ack=ack,
        )

    def test_ack_failed_is_blocking(self):
        report = self._report("failed")
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_BLOCKING

    def test_ack_skipped_user_pending_is_degraded(self):
        report = self._report("skipped")
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_DEGRADED

    def test_ack_pending_is_unknown(self):
        report = self._report("pending")
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN

    def test_ack_stale_entry_is_unknown_and_stale(self):
        report = self._report("stale")
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN
        assert item.stale is True

    def test_stale_ack_revision_cannot_verify(self):
        """ACK revision 落后于冻结 revision → 旧验收不能批准新图（J8）。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        ack = _ack(entries=[{"layer_id": "lyr-a", "status": "applied"}],
                   revision=1)
        report = project_acceptance_report(
            spec, session_id="s1", revision=2, fingerprint="f" * 64,
            apply_ack=ack,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_UNKNOWN
        assert item.stale is True


class TestContentFacts:
    def test_hidden_layer_is_verified_by_desired_state(self):
        """desired invisible 的层：意图即隐藏 → verified（确定性 spec 证据）。"""
        spec = _spec(layers=[{"id": "lyr-off", "type": "circle", "source": "src",
                              "visible": False}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-off")
        assert item.status == STATUS_VERIFIED
        assert item.evidence_class == EVIDENCE_DETERMINISTIC

    def test_empty_inline_geojson_is_blocking_not_verified(self):
        """J2：空数据层 desired visible → empty_layer_data blocking。"""
        spec = _spec(
            layers=[{"id": "lyr-empty", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson", "data": {"type": "FeatureCollection",
                                                          "features": []}}},
        )
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
            observation=_obs([_obs_layer("lyr-empty")]),
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-empty")
        assert item.status == STATUS_BLOCKING
        assert item.reason_code == "empty_layer_data"

    def test_empty_ref_source_without_metadata_is_unknown(self):
        """ref 源无法本地判空（不解析数据）→ unknown，不虚构。"""
        spec = _spec(
            layers=[{"id": "lyr-ref", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson", "ref_id": "ref:x"}},
        )
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-ref")
        assert item.status == STATUS_UNKNOWN

    def test_runtime_error_targets_layer(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a")],
                   errors=[{"message": "Tiles for source src failed to load",
                            "target": "src"}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1,
            fingerprint=obs["mapspec_fingerprint"], observation=obs,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_DEGRADED
        assert item.evidence_class == EVIDENCE_HEURISTIC


class TestLayoutItems:
    def _component_spec(self, enabled=True):
        return _spec(
            layers=[{"id": "lyr-a", "type": "circle", "source": "src"}],
            components=[{"id": "legend-1", "type": "legend", "enabled": enabled}],
        )

    def test_enabled_component_without_ack_is_unknown(self):
        report = project_acceptance_report(
            self._component_spec(), session_id="s1", revision=1, fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("component_id") == "legend-1")
        assert item.status == STATUS_UNKNOWN
        assert item.layer_class == LAYER_LAYOUT

    def test_component_ack_applied_is_verified(self):
        ack = _ack(components=[{"component_id": "legend-1", "status": "applied"}])
        report = project_acceptance_report(
            self._component_spec(), session_id="s1", revision=1,
            fingerprint="f" * 64, apply_ack=ack,
        )
        item = next(i for i in report.items if i.scope.get("component_id") == "legend-1")
        assert item.status == STATUS_VERIFIED

    def test_disabled_component_is_verified_desired_off(self):
        report = project_acceptance_report(
            self._component_spec(enabled=False), session_id="s1", revision=1,
            fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("component_id") == "legend-1")
        assert item.status == STATUS_VERIFIED


class TestFormatItems:
    def test_live_unknown_without_observation(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        live = next(i for i in report.items
                    if i.layer_class == LAYER_FORMAT and i.scope.get("format") == "live")
        assert live.status == STATUS_UNKNOWN

    def test_live_verified_with_converged_observation(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a")])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1,
            fingerprint=obs["mapspec_fingerprint"], observation=obs,
        )
        live = next(i for i in report.items
                    if i.layer_class == LAYER_FORMAT and i.scope.get("format") == "live")
        assert live.status == STATUS_VERIFIED

    def test_vector_format_unsupported_without_artifact(self):
        """真矢量 SVG 无产物实测 → unknown（浏览器 SVG 不冒充真矢量）。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        vsvg = next(i for i in report.items
                    if i.layer_class == LAYER_FORMAT
                    and i.scope.get("format") == "vector_svg")
        assert vsvg.status == STATUS_UNKNOWN

    def test_canvas_svg_not_misreported_as_vector(self):
        """浏览器导出 receipt（canvas 链）不得把 vector_svg 判 verified。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        receipts = ({
            "format": "svg", "kind": "canvas_container", "revision": 1,
            "ref": "ref:export/svg-1",
        },)
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
            export_receipts=receipts,
        )
        vsvg = next(i for i in report.items
                    if i.layer_class == LAYER_FORMAT
                    and i.scope.get("format") == "vector_svg")
        assert vsvg.status == STATUS_UNKNOWN


class TestStaleAndInvalidation:
    def test_style_only_change_stales_layout_not_content_verification(self):
        """envelope invalidation.components_changed → 该组件旧 verified 失效。"""
        spec = _spec(
            layers=[{"id": "lyr-a", "type": "circle", "source": "src"}],
            components=[{"id": "legend-1", "type": "legend"}],
        )
        ack = _ack(components=[{"component_id": "legend-1", "status": "applied"}])
        envelope = {
            "invalidation": {
                "style_only": False,
                "data_changed": [],
                "layers_added": [],
                "layers_removed": [],
                "components_changed": ["legend-1"],
            },
        }
        report = project_acceptance_report(
            spec, session_id="s1", revision=2, fingerprint="f" * 64,
            apply_ack=ack, work_envelope=envelope,
        )
        comp = next(i for i in report.items
                    if i.scope.get("component_id") == "legend-1")
        assert comp.stale is True

    def test_data_changed_stales_layer(self):
        spec = _spec(
            layers=[{"id": "lyr-a", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson", "data": {"type": "FeatureCollection",
                                                          "features": [1]}}},
        )
        obs = _obs([_obs_layer("lyr-a")])
        envelope = {
            "invalidation": {
                "style_only": False,
                "data_changed": ["src"],
                "layers_added": [],
                "layers_removed": [],
                "components_changed": [],
            },
        }
        report = project_acceptance_report(
            spec, session_id="s1", revision=5,
            fingerprint=obs["mapspec_fingerprint"], observation=obs,
            work_envelope=envelope,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.stale is True


class TestRepairability:
    def test_visibility_restore_is_auto_safe(self):
        """AUTO_SAFE：desired visible + 观察不可见 → auto_safe（既有 policy 词表）。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs = _obs([_obs_layer("lyr-a", visible=False)])
        report = project_acceptance_report(
            spec, session_id="s1", revision=1,
            fingerprint=obs["mapspec_fingerprint"], observation=obs,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-a")
        assert item.status == STATUS_DEGRADED
        assert item.repairability == REPAIR_AUTO_SAFE

    def test_empty_data_repair_is_none(self):
        spec = _spec(
            layers=[{"id": "lyr-empty", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson", "data": {"type": "FeatureCollection",
                                                          "features": []}}},
        )
        report = project_acceptance_report(
            spec, session_id="s1", revision=1, fingerprint="f" * 64,
        )
        item = next(i for i in report.items if i.scope.get("layer_id") == "lyr-empty")
        assert item.repairability == REPAIR_NONE

    def test_layout_overlap_is_proposal_not_auto(self):
        """组件遮挡：非确定性安全修复 → proposal_required（既有 plan/apply 通道）。"""
        spec = _spec(
            layers=[{"id": "lyr-a", "type": "circle", "source": "src"}],
            components=[{"id": "legend-1", "type": "legend"}],
        )
        obs = _obs(components=[
            {"id": "legend-1", "type": "legend", "enabled": True, "mounted": True},
        ], revision=1)
        obs["component_findings"] = [{
            "code": "component_overlap", "severity": "error",
            "component_id": "legend-1", "detail": "overlaps scale bar",
        }]
        report = project_acceptance_report(
            spec, session_id="s1", revision=1,
            fingerprint=obs["mapspec_fingerprint"], observation=obs,
        )
        item = next(i for i in report.items
                    if i.scope.get("component_id") == "legend-1")
        assert item.status == STATUS_BLOCKING
        assert item.repairability == REPAIR_PROPOSAL


class TestRepairDiff:
    def test_resolved_new_open_and_regressions(self):
        """WP4：修复前后同一冻结范围对照 —— 解决/新开/回归。"""
        spec_bad = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        obs_bad = _obs([_obs_layer("lyr-a", visible=False)])
        before = project_acceptance_report(
            spec_bad, session_id="s1", revision=1,
            fingerprint=obs_bad["mapspec_fingerprint"], observation=obs_bad)

        obs_good = _obs([_obs_layer("lyr-a", visible=True)])
        after = project_acceptance_report(
            spec_bad, session_id="s1", revision=1,
            fingerprint=obs_good["mapspec_fingerprint"], observation=obs_good)

        diff = diff_acceptance_reports(before.to_dict(), after.to_dict())
        assert diff["comparable"] is True
        item_id = "content:layer_visible:lyr-a"
        assert any(e["id"] == item_id for e in diff["resolved"])

    def test_identity_mismatch_not_comparable(self):
        """跨 revision 对比无意义（旧验收不能批准新图）。"""
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        r1 = project_acceptance_report(spec, session_id="s1", revision=1,
                                       fingerprint="f" * 64)
        r2 = project_acceptance_report(spec, session_id="s1", revision=2,
                                       fingerprint="f" * 64)
        diff = diff_acceptance_reports(r1.to_dict(), r2.to_dict())
        assert diff["comparable"] is False
        assert "identity_mismatch" in diff.get("reason", "")

    def test_empty_data_repair_is_never_resolved(self):
        """数据级问题（repairability=none）修复必须动数据 —— 投影层面
        verified 只能来自数据补齐（features>0），否则仍 blocking。"""
        spec_empty = _spec(
            layers=[{"id": "lyr-e", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson",
                             "data": {"type": "FeatureCollection",
                                      "features": []}}},
        )
        before = project_acceptance_report(spec_empty, session_id="s1",
                                           revision=1, fingerprint="f" * 64)
        spec_filled = _spec(
            layers=[{"id": "lyr-e", "type": "circle", "source": "src"}],
            sources={"src": {"type": "geojson",
                             "data": {"type": "FeatureCollection",
                                      "features": [{"p": 1}]}}},
        )
        after = project_acceptance_report(spec_filled, session_id="s1",
                                          revision=1, fingerprint="f" * 64)
        diff = diff_acceptance_reports(before.to_dict(), after.to_dict())
        assert any(e["id"] == "content:data_present:lyr-e"
                   for e in diff["resolved"])


class TestBoundsAndDeterminism:
    def test_bounded_items_and_deterministic_summary(self):
        layers = [{"id": f"lyr-{n}", "type": "circle", "source": "src"}
                  for n in range(140)]
        spec = _spec(layers=layers)
        r1 = project_acceptance_report(spec, session_id="s1", revision=1,
                                       fingerprint="f" * 64)
        r2 = project_acceptance_report(spec, session_id="s1", revision=1,
                                       fingerprint="f" * 64)
        assert len(r1.items) <= 128 + 16  # 有界
        assert [i.to_dict() for i in r1.items] == [i.to_dict() for i in r2.items]
        assert r1.to_dict() == r2.to_dict()

    def test_report_dict_has_frozen_identity(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "src"}])
        report = project_acceptance_report(
            spec, session_id="s1", revision=7, fingerprint="f" * 64,
        )
        d = report.to_dict()
        assert d["mapspec_revision"] == 7
        assert d["session_id"] == "s1"
        assert d["schema_version"] == ACCEPTANCE_SCHEMA_VERSION
        assert "summary" in d and "items" in d
