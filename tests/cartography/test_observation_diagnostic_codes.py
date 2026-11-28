"""WP2 浏览器观测族诊断码（GOAL-20261128-03）。

- 新码入权威词表（render_diagnostics）且过死码门（发射器 =
  acceptance_projection 的 runtime error 分类器 —— 真实发射点）；
- 分类器把自由 message 归入 typed 码（启发式证据，绝不虚构具体原因）；
- 服务端消费观察 runtime_errors → acceptance item 的 reason_code 来自
  该封闭词表（不自由造码）。
"""
from __future__ import annotations

import pytest

from app.lib.cartography.acceptance_projection import (
    _runtime_error_classified,
    project_acceptance_report,
)
from app.lib.cartography.render_diagnostics import (
    EMITTER_REGISTRY,
    RENDER_DIAGNOSTICS,
    diagnostic,
)

OBSERVATION_CODES = (
    "tile_load_failed",
    "glyph_or_sprite_missing",
    "font_load_failed",
    "network_resource_failed",
    "webgl_context_problem",
    "runtime_error_unclassified",
    "empty_layer_data",
)


class TestObservationDiagnosticCodes:
    @pytest.mark.parametrize("code", OBSERVATION_CODES)
    def test_code_registered_with_chinese_message(self, code):
        spec = RENDER_DIAGNOSTICS[code]
        assert spec.severity in ("info", "warning", "error")
        assert spec.message  # 中文用户可读模板

    @pytest.mark.parametrize("code", OBSERVATION_CODES)
    def test_code_has_real_emitter(self, code):
        refs = EMITTER_REGISTRY[code]
        assert refs, f"{code} 缺发射器注册（死码）"
        assert "acceptance_projection" in " ".join(refs)

    @pytest.mark.parametrize("code", OBSERVATION_CODES)
    def test_code_constructible(self, code):
        entry = diagnostic(code, detail="探针")
        assert entry is not None
        assert entry.code == code


class TestClassifier:
    def test_tile_error_message(self):
        code, severity = _runtime_error_classified(
            "Tiles for source src failed to load")
        assert code == "tile_load_failed"
        assert severity == "warning"

    def test_webgl_message(self):
        code, severity = _runtime_error_classified(
            "WebGL context lost while rendering")
        assert code == "webgl_context_problem"
        assert severity == "error"

    def test_glyph_message(self):
        code, _ = _runtime_error_classified("Missing glyph for character 采光")
        assert code == "glyph_or_sprite_missing"

    def test_unclassifiable_stays_typed(self):
        code, _ = _runtime_error_classified("some future unknown failure")
        assert code == "runtime_error_unclassified"


class TestObservationWiring:
    def _report_with_error(self, message: str, target: str):
        spec = {"sources": {}, "layers": [
            {"id": "lyr-a", "type": "circle", "source": "src"}]}
        obs = {
            "mapspec_fingerprint": "carto-sha256:" + "a" * 64,
            "mapspec_revision": 1,
            "layers": [{"id": "lyr-a", "visible": True,
                        "source_converged": True, "style_converged": True,
                        "presentation_converged": True,
                        "runtime_layer_count": 1}],
            "runtime_errors": [{"message": message, "target": target}],
            "style_loaded": True, "map_idle": True,
        }
        return project_acceptance_report(
            spec, session_id="s1", revision=1,
            fingerprint=obs["mapspec_fingerprint"], observation=obs)

    def test_tile_failure_blocks_verified_status(self):
        report = self._report_with_error("Tiles failed to load", "src")
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "lyr-a")
        assert item.status == "degraded"
        assert item.reason_code == "tile_load_failed"

    def test_reason_codes_are_closed_vocabulary(self):
        """reason_code 只能来自词表或既有 ACK RC（不自由造码）。"""
        report = self._report_with_error("totally novel failure", "src")
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "lyr-a")
        assert item.reason_code in RENDER_DIAGNOSTICS or item.reason_code in (
            "", "visibility_diverged", "runtime_not_converged",
            "apply_failed", "apply_skipped", "apply_pending",
            "empty_layer_data")
