"""Eval-evidence API contract tests (read-only, owner-guarded projections)."""

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.auth_history_bridge import require_owned_session
from app.services.harness_kernel.models import PlanStep, StepEvidence


def _goal_report(verdict="satisfied", missing=None):
    return {
        "schema": "goal_satisfaction.v1",
        "verdict": verdict,
        "signal": "complete" if verdict == "satisfied" else "continue",
        "requirements": [
            {
                "requirement_id": "map",
                "kind": "map",
                "verdict": "fulfilled" if verdict == "satisfied" else "not_evaluated",
                "evidence_ids": ["product_verdict"] if verdict == "satisfied" else [],
                "missing": [] if verdict == "satisfied" else ["product_absent"],
            }
        ],
        "missing_summary": list(missing or []),
    }


def _review(*, visual=True, cartography_status="passed"):
    visual_rows = []
    if visual:
        visual_rows.append({
            "source": "rule_visual_judge",
            "status": "evaluated",
            "reason": "visual_rules_determinate",
            "score_20_max": 20.0,
            "missing": [],
            "rule_checks": [
                {
                    "check_id": "legend_presence",
                    "status": "pass",
                    "metric": {"legend_count": 1},
                    "threshold": {"min_legend_count": 1},
                    "detail": "Enabled legend accompanies the data product.",
                    "missing": [],
                },
                {
                    "check_id": "scale_north_presence",
                    "status": "pass",
                    "metric": {"scale_bar_present": True, "north_arrow_present": True},
                    "threshold": {"required_components": ["scale_bar", "north_arrow"]},
                    "detail": "Scale bar and north arrow are present.",
                    "missing": [],
                },
            ],
        })
    return {
        "session_id": "s-eval",
        "cartography": {
            "status": cartography_status,
            "trusted": True,
            "evaluated": cartography_status != "not_evaluated",
            "passed": cartography_status == "passed",
            "runtime_status": "pass",
            "desired_status": "pass",
            "desired_review": {"passed": True},
            "termination_reason": "review_complete",
            "mapspec_fingerprint": "fp-current",
            "visual_evidence": visual_rows,
            "runtime_eval_scores": {
                "total_score": 92.0,
                "total_score_max": 100.0,
                "visual_slice_evaluated": visual,
                "normalization_cap_lifted": visual,
            },
        },
        "gate": {},
        "overall_passed": True,
    }


def _plan(*, goal_verdict="satisfied", goal_missing=None, steps=None):
    goal = _goal_report(goal_verdict, goal_missing)
    return SimpleNamespace(
        gis_chapter={
            "map_product": {
                "checked_revision": 7,
                "goal_satisfaction": goal,
                "goal_verification": {
                    "schema_version": "goal_verification.v1",
                    "l5_goal_satisfaction": {
                        "status": "pass" if goal_verdict == "satisfied" else "not_evaluated",
                        "reason": "goal_satisfied" if goal_verdict == "satisfied" else "goal_not_evaluated",
                        "missing": list(goal_missing or []),
                        "facets": goal["requirements"],
                    },
                },
            }
        },
        steps=list(steps or []),
    )


def _client(monkeypatch, *, plan, review, revision=7, current_fingerprint="fp-current"):
    import app.api.routes.eval_evidence as eval_routes

    async def fake_load_plan(session_id):
        assert session_id == "s-eval"
        return plan

    async def fake_map_state(session_id):
        assert session_id == "s-eval"
        state = {"_cartographic_mutation_revision": revision}
        if review is not None:
            state["_cartographic_review"] = review
        return state

    async def fake_current_fingerprint(session_id):
        assert session_id == "s-eval"
        return current_fingerprint

    monkeypatch.setattr(eval_routes, "load_session_plan", fake_load_plan)
    monkeypatch.setattr(
        eval_routes.session_data_manager, "get_map_state", fake_map_state,
    )
    monkeypatch.setattr(
        eval_routes, "_current_mapspec_fingerprint", fake_current_fingerprint,
    )
    app = FastAPI()
    app.include_router(eval_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_owned_session] = lambda: object()
    return TestClient(app)


def test_eval_evidence_lists_ladder_and_product_cap_status(monkeypatch):
    step = PlanStep(
        id="st1", status="succeeded", turn_id="turn-1",
        evidence=[StepEvidence(tool="webgis_layer_upsert", ref="ref:artifact")],
    )
    client = _client(monkeypatch, plan=_plan(steps=[step]), review=_review())
    response = client.get("/api/v1/sessions/s-eval/eval-evidence")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "eval_evidence.v1"
    assert body["granularity"] == "product"
    assert [row["key"] for row in body["levels"]] == [
        "execution_validity", "map_state_validity", "cartographic_structural_validity",
        "cartographic_quality", "goal_satisfaction",
    ]
    assert [row["status"] for row in body["levels"]] == ["pass"] * 5
    assert body["products"][0]["product_ref"] == "fp-current"
    assert body["products"][0]["normalization_cap_lifted"] is True
    assert body["products"][0]["total_score_max"] == 100.0
    assert body["turns"][0]["turn_id"] == "turn-1"
    assert body["turns"][0]["status"] == "pass"


def test_eval_evidence_absent_inputs_fail_closed_with_missing_reasons(monkeypatch):
    client = _client(monkeypatch, plan=None, review=None)
    response = client.get("/api/v1/sessions/s-eval/eval-evidence")
    assert response.status_code == 200
    body = response.json()
    assert all(row["status"] == "not_evaluated" for row in body["levels"])
    assert "session_plan_steps" in body["levels"][0]["missing"]
    assert "cartographic_review" in body["levels"][1]["missing"]
    assert "goal_satisfaction" in body["levels"][4]["missing"]


def test_eval_evidence_turn_filter_uses_step_evidence_and_reports_unknown_turn(monkeypatch):
    step = PlanStep(
        id="st1", status="succeeded", turn_id="turn-1",
        evidence=[StepEvidence(tool="webgis_layer_upsert", ref="ref:artifact")],
    )
    client = _client(monkeypatch, plan=_plan(steps=[step]), review=_review())
    response = client.get("/api/v1/sessions/s-eval/eval-evidence?turn_id=turn-1")
    assert response.status_code == 200
    body = response.json()
    assert body["granularity"] == "turn"
    assert body["turn_id"] == "turn-1"
    assert body["levels"][0]["status"] == "pass"
    # Product-level facts are not relabelled as turn-scoped evidence: without
    # a persisted per-turn cartographic/goal snapshot those rungs fail closed.
    assert body["levels"][1]["status"] == "not_evaluated"
    assert body["levels"][1]["missing"] == ["turn_scoped_cartographic_evidence"]
    assert body["levels"][4]["status"] == "not_evaluated"
    assert body["levels"][4]["missing"] == ["turn_scoped_goal_evidence"]

    missing = client.get("/api/v1/sessions/s-eval/eval-evidence?turn_id=turn-absent")
    assert missing.status_code == 200
    missing_body = missing.json()
    assert missing_body["levels"][0]["status"] == "not_evaluated"
    assert "turn_steps" in missing_body["levels"][0]["missing"]


def test_eval_evidence_l5_missing_items_are_disclosed(monkeypatch):
    plan = _plan(
        goal_verdict="not_evaluated",
        goal_missing=["analysis:poi.query:row_absent"],
    )
    client = _client(monkeypatch, plan=plan, review=_review())
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    l5 = body["levels"][4]
    assert l5["status"] == "not_evaluated"
    assert l5["missing"] == ["analysis:poi.query:row_absent"]
    assert l5["details"]["facets"][0]["missing"] == ["product_absent"]


def test_visual_rule_endpoint_returns_per_check_metrics(monkeypatch):
    client = _client(monkeypatch, plan=_plan(), review=_review())
    response = client.get("/api/v1/sessions/s-eval/eval-evidence/visual/current")
    assert response.status_code == 200
    body = response.json()
    assert body["product_ref"] == "fp-current"
    assert body["source"] == "rule_visual_judge"
    assert body["status"] == "evaluated"
    assert body["normalization_cap_lifted"] is True
    first = body["checks"][0]
    assert first["check_id"] == "legend_presence"
    assert first["metric"]["legend_count"] == 1
    assert first["threshold"]["min_legend_count"] == 1




def test_rule_visual_evaluation_status_does_not_depend_on_score_persistence(monkeypatch):
    review = _review()
    review["cartography"]["runtime_eval_scores"] = {}
    client = _client(monkeypatch, plan=_plan(), review=review)
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    assert body["products"][0]["visual_slice_evaluated"] is True
    assert body["products"][0]["normalization_cap_lifted"] is False

    visual = client.get("/api/v1/sessions/s-eval/eval-evidence/visual/current").json()
    assert visual["visual_slice_evaluated"] is True
    assert visual["normalization_cap_lifted"] is False


def test_visual_rule_endpoint_rejects_unknown_product_ref(monkeypatch):
    client = _client(monkeypatch, plan=_plan(), review=_review())
    response = client.get("/api/v1/sessions/s-eval/eval-evidence/visual/not-current")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "EVAL_PRODUCT_NOT_FOUND"


def test_visual_rule_endpoint_missing_evidence_is_not_evaluated(monkeypatch):
    client = _client(monkeypatch, plan=_plan(), review=_review(visual=False))
    response = client.get("/api/v1/sessions/s-eval/eval-evidence/visual/fp-current")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_evaluated"
    assert body["missing"] == ["rule_visual_evidence"]
    assert body["normalization_cap_lifted"] is False


def test_eval_evidence_ignores_stored_l5_projection_without_raw_report(monkeypatch):
    plan = _plan()
    del plan.gis_chapter["map_product"]["goal_satisfaction"]
    client = _client(monkeypatch, plan=plan, review=_review())
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    l5 = body["levels"][4]
    assert l5["status"] == "not_evaluated"
    assert l5["reason"] == "goal_satisfaction_absent"
    assert l5["missing"] == ["goal_satisfaction"]


def test_eval_evidence_stale_goal_revision_never_shows_current_pass(monkeypatch):
    client = _client(monkeypatch, plan=_plan(), review=_review(), revision=8)
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    l5 = body["levels"][4]
    assert l5["status"] == "not_evaluated"
    assert l5["reason"] == "stale_goal_satisfaction_report"
    assert l5["missing"] == ["current_goal_satisfaction"]


def test_eval_evidence_unproven_goal_revision_never_shows_current_pass(monkeypatch):
    client = _client(monkeypatch, plan=_plan(), review=_review(), revision=None)
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    l5 = body["levels"][4]
    assert l5["status"] == "not_evaluated"
    assert l5["reason"] == "unproven_goal_report_revision"
    assert l5["missing"] == ["goal_report_revision"]


def test_eval_evidence_l5_never_passes_without_l4_anchor(monkeypatch):
    client = _client(
        monkeypatch,
        plan=_plan(),
        review=_review(cartography_status="failed_repairable"),
    )
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    l5 = body["levels"][4]
    assert l5["status"] == "not_evaluated"
    assert l5["reason"] == "l4_anchor_not_passed"


def test_eval_evidence_stale_cartographic_review_fails_closed(monkeypatch):
    client = _client(
        monkeypatch,
        plan=_plan(),
        review=_review(),
        current_fingerprint="fp-next-generation",
    )
    body = client.get("/api/v1/sessions/s-eval/eval-evidence").json()
    for row in body["levels"][1:4]:
        assert row["status"] == "not_evaluated"
        assert row["reason"] == "stale_cartographic_review"
        assert row["missing"] == ["current_generation_evidence"]
    product = body["products"][0]
    assert product["product_ref"] == "fp-next-generation"
    assert product["status"] == "not_evaluated"
    assert product["total_score"] is None
    assert product["normalization_cap_lifted"] is False
    assert product["missing"] == ["current_generation_evidence"]


def test_visual_rule_endpoint_stale_product_never_returns_old_pass(monkeypatch):
    client = _client(
        monkeypatch,
        plan=_plan(),
        review=_review(),
        current_fingerprint="fp-next-generation",
    )
    response = client.get("/api/v1/sessions/s-eval/eval-evidence/visual/current")
    assert response.status_code == 200
    body = response.json()
    assert body["product_ref"] == "fp-next-generation"
    assert body["status"] == "not_evaluated"
    assert body["reason"] == "stale_visual_rule_evidence"
    assert body["missing"] == ["current_generation_evidence"]
    assert body["score_20_max"] is None
    assert body["checks"] == []
    assert body["normalization_cap_lifted"] is False


def test_eval_evidence_routes_declare_owner_guard_and_response_models():
    import app.api.routes.eval_evidence as eval_routes
    from tests.test_api_auth_required import _has_auth

    source = Path("app/api/routes/eval_evidence.py").read_text(encoding="utf-8")
    assert _has_auth(source, "get_eval_evidence")
    assert _has_auth(source, "get_visual_rule_evidence")
    by_path = {route.path: route for route in eval_routes.router.routes}
    assert by_path["/sessions/{session_id}/eval-evidence"].response_model is not None
    assert by_path[
        "/sessions/{session_id}/eval-evidence/visual/{product_ref}"
    ].response_model is not None


def test_eval_evidence_routes_declare_session_read_scope():
    scope = Path("app/api/routes/eval_evidence.py").read_text(encoding="utf-8")
    assert 'require_scope("session:read"' in scope
    assert "allow_anonymous_owner=True" in scope


def test_eval_evidence_routes_registered_in_main_app():
    from app.core.scopes import iter_api_routes
    from app.main import app

    paths = {
        path
        for _route, path in iter_api_routes(app.routes)
        if path.startswith("/api/v1/sessions/")
    }
    assert "/api/v1/sessions/{session_id}/eval-evidence" in paths
    assert "/api/v1/sessions/{session_id}/eval-evidence/visual/{product_ref}" in paths
