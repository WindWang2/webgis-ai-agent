"""L5 runtime goal-satisfaction adjudication projection tests (ADR-0350)."""

from app.lib.harness.goal_verification.l5 import project_goal_satisfaction_l5


def _report(verdict="satisfied", *, signal="complete", requirements=None, missing=None):
    return {
        "schema": "goal_satisfaction.v1",
        "verdict": verdict,
        "signal": signal,
        "requirements": requirements if requirements is not None else [
            {
                "requirement_id": "map",
                "kind": "map",
                "verdict": "fulfilled",
                "evidence_ids": ["product_verdict", "render_observation"],
                "missing": [],
                "failed_rule": "",
                "next_action": "",
            }
        ],
        "missing_summary": list(missing or []),
    }


def test_l5_satisfied_report_with_evidence_passes_and_projects_facets():
    projection = project_goal_satisfaction_l5(
        _report(), current_revision=7, source_revision=7,
    )
    assert projection["status"] == "pass"
    assert projection["reason"] == "goal_satisfied"
    assert projection["verdict"] == "satisfied"
    assert projection["signal"] == "complete"
    assert projection["evidence_source"] == "goal_satisfaction_report"
    assert projection["facets"] == [
        {
            "requirement_id": "map",
            "kind": "map",
            "verdict": "fulfilled",
            "missing": [],
            "evidence_count": 2,
        }
    ]


def test_l5_partial_report_fails_honestly_with_missing_items():
    report = _report(
        "partial",
        signal="continue",
        requirements=[
            {"requirement_id": "map", "kind": "map", "verdict": "fulfilled",
             "evidence_ids": ["product_verdict"], "missing": []},
            {"requirement_id": "export:pdf", "kind": "export", "verdict": "not_evaluated",
             "evidence_ids": [], "missing": ["export_receipt_missing"]},
        ],
        missing=["export:pdf:export_receipt_missing"],
    )
    projection = project_goal_satisfaction_l5(
        report, current_revision=7, source_revision=7,
    )
    assert projection["status"] == "fail"
    assert projection["reason"] == "goal_partial"
    assert projection["missing"] == ["export:pdf:export_receipt_missing"]
    assert projection["facets"][1]["verdict"] == "not_evaluated"
    assert projection["facets"][1]["missing"] == ["export_receipt_missing"]


def test_l5_blocked_report_fails():
    projection = project_goal_satisfaction_l5(
        _report("blocked"), current_revision=7, source_revision=7,
    )
    assert projection["status"] == "fail"
    assert projection["reason"] == "goal_blocked"


def test_l5_failed_report_fails():
    projection = project_goal_satisfaction_l5(
        _report("failed"), current_revision=7, source_revision=7,
    )
    assert projection["status"] == "fail"
    assert projection["reason"] == "goal_failed"


def test_l5_not_evaluated_report_stays_not_evaluated_and_lists_missing():
    projection = project_goal_satisfaction_l5(
        _report("not_evaluated", missing=["analysis:poi.query:row_absent"]),
        current_revision=7,
        source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "insufficient_goal_evidence"
    assert projection["missing"] == ["analysis:poi.query:row_absent"]


def test_l5_not_evaluated_without_itemized_missing_gets_honest_generic_missing():
    projection = project_goal_satisfaction_l5(
        _report("not_evaluated"), current_revision=7, source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert "goal_evidence" in projection["missing"]


def test_l5_malformed_report_is_not_evaluated():
    projection = project_goal_satisfaction_l5(
        {"requirements": []}, current_revision=7, source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "missing_goal_satisfaction_report"
    assert projection["missing"] == ["goal_satisfaction_report"]


def test_l5_stale_report_never_certifies_current_generation():
    projection = project_goal_satisfaction_l5(
        _report(), current_revision=8, source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "stale_goal_satisfaction_report"
    assert "current_goal_satisfaction" in projection["missing"]


def test_l5_unproven_revision_is_not_evaluated():
    projection = project_goal_satisfaction_l5(
        _report(), current_revision=None, source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "unproven_goal_report_revision"


def test_l5_revision_proof_is_mandatory_when_both_sides_absent():
    projection = project_goal_satisfaction_l5(_report())
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "unproven_goal_report_revision"
    assert projection["missing"] == ["goal_report_revision"]


def test_l5_satisfied_honors_oracle_threshold_without_recomputing_rows():
    # ADR-0183 may legitimately satisfy a contract with success_threshold < 1.0.
    # The projection trusts that verdict and only rejects evidence-less fulfilled rows.
    report = _report(requirements=[
        {"requirement_id": "map", "kind": "map", "verdict": "fulfilled",
         "evidence_ids": ["product_verdict"], "missing": []},
        {"requirement_id": "export:pdf", "kind": "export", "verdict": "not_evaluated",
         "evidence_ids": [], "missing": ["receipt_absent"]},
    ])
    projection = project_goal_satisfaction_l5(
        report, current_revision=7, source_revision=7,
    )
    assert projection["status"] == "pass"
    assert projection["reason"] == "goal_satisfied"


def test_l5_satisfied_without_evidence_ids_never_passes():
    report = _report(requirements=[
        {"requirement_id": "map", "kind": "map", "verdict": "fulfilled",
         "evidence_ids": [], "missing": []},
    ])
    projection = project_goal_satisfaction_l5(
        report, current_revision=7, source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "goal_evidence_missing"
    assert "requirement_evidence" in projection["missing"]


def test_derive_goal_satisfaction_uses_runtime_report_when_present():
    from app.lib.harness.evidence import CartographicReviewEvidence
    from app.lib.harness.visual_evaluator import derive_goal_satisfaction

    evidence = CartographicReviewEvidence(session_id="s-l5", status="passed")
    projection = derive_goal_satisfaction(
        evidence,
        goal_report=_report(),
        current_revision=7,
        source_revision=7,
    )
    assert projection["status"] == "pass"
    assert projection["reason"] == "goal_satisfied"
    assert projection["facets"]


def test_derive_goal_satisfaction_report_insufficient_stays_not_evaluated():
    from app.lib.harness.evidence import CartographicReviewEvidence
    from app.lib.harness.visual_evaluator import derive_goal_satisfaction

    evidence = CartographicReviewEvidence(session_id="s-l5-ne", status="passed")
    projection = derive_goal_satisfaction(
        evidence,
        goal_report=_report("not_evaluated", missing=["export:pdf:receipt_absent"]),
        current_revision=7,
        source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["missing"] == ["export:pdf:receipt_absent"]


def test_derive_goal_satisfaction_report_does_not_skip_l4_anchor():
    from app.lib.harness.evidence import CartographicReviewEvidence
    from app.lib.harness.visual_evaluator import derive_goal_satisfaction

    evidence = CartographicReviewEvidence(session_id="s-l5-noanchor", status="failed_repairable")
    projection = derive_goal_satisfaction(
        evidence,
        goal_report=_report(),
        current_revision=7,
        source_revision=7,
    )
    assert projection["status"] == "not_evaluated"
    assert projection["reason"] == "l4_anchor_not_passed"


def test_success_levels_l1_to_l4_unchanged_when_l5_report_present():
    from app.lib.harness.evidence import CartographicReviewEvidence, EvaluationRun
    from app.lib.harness.pi_agent_harness import PiAgentHarness

    evidence = CartographicReviewEvidence(session_id="s-levels", status="passed")
    evidence.runtime_status = "pass"
    evidence.desired_status = "pass"
    evidence.desired_review = {"passed": True}
    run = EvaluationRun(run_id="r", session_id="s-levels")
    levels = PiAgentHarness._success_levels(
        run,
        evidence,
        goal_report=_report(),
        current_revision=7,
        source_revision=7,
    )
    assert levels["execution_validity"]["status"] == "not_evaluated"
    assert levels["map_state_validity"]["status"] == "pass"
    assert levels["cartographic_structural_validity"]["status"] == "pass"
    assert levels["cartographic_quality"]["status"] == "pass"
    assert levels["goal_satisfaction"]["status"] == "pass"
    assert levels["goal_satisfaction"]["facets"][0]["requirement_id"] == "map"


def _l5_runtime_mapspec():
    return {
        "version": "1.0",
        "sources": {
            "cities": {
                "type": "geojson",
                "inlineData": {"type": "FeatureCollection", "features": []},
                "profile": {
                    "featureCount": 1,
                    "geometryTypes": ["Point"],
                    "bbox": [100.0, 20.0, 101.0, 21.0],
                    "crs": "EPSG:4326",
                    "crs_status": "explicit",
                    "fields": {},
                },
            }
        },
        "layers": [{
            "id": "cities_layer", "type": "circle", "source": "cities",
            "paint": {"circle-color": "#ff0000"},
        }],
        "view": {"center": [120.0, 30.0], "zoom": 10.0},
    }


async def _l5_harness_with_report(*, source_revision=7, current_revision=7):
    import pytest  # local import keeps helper adjacent to async tests
    del pytest
    from app.lib.cartography.quality_loop import cartographic_fingerprint
    from app.lib.harness.pi_agent_harness import PiAgentHarness

    mapspec = _l5_runtime_mapspec()
    fingerprint = cartographic_fingerprint(mapspec)

    async def state_reader(sid):
        return {
            "session_id": sid,
            "mapspec": mapspec,
            "map_state": {
                "_cartographic_mutation_revision": current_revision,
                "_cartographic_observation": {
                    "source": "frontend_runtime",
                    "session_id": sid,
                    "sequence": 2,
                    "mapspec_fingerprint": fingerprint,
                    "style_loaded": True,
                    "reconcile_error": None,
                    "layers": [{"id": "cities_layer", "visible": True, "style_converged": True}],
                },
            },
        }

    async def goal_reader(sid):
        return {"report": _report(), "source_revision": source_revision}

    harness = PiAgentHarness(
        session_id="s-l5-runtime",
        cartography_state_reader=state_reader,
        goal_satisfaction_reader=goal_reader,
    )
    harness.record_tool_call("mut", "webgis_layer_upsert", {"layer": {"id": "cities_layer"}})
    harness.record_tool_result("mut", "webgis_layer_upsert", {
        "status": "ok",
        "mapspec_fingerprint": fingerprint,
        "runtime_observation_seq": 1,
        "is_compiled": True,
    })
    return harness


import pytest


@pytest.mark.asyncio
async def test_evaluate_with_evidence_consumes_goal_report_reader_for_l5():
    harness = await _l5_harness_with_report()
    result = await harness.evaluate_with_evidence()
    l5 = result["success_levels"]["goal_satisfaction"]
    assert l5["status"] == "pass"
    assert l5["reason"] == "goal_satisfied"
    assert l5["facets"][0]["requirement_id"] == "map"


@pytest.mark.asyncio
async def test_evaluate_with_evidence_stale_goal_report_stays_not_evaluated():
    harness = await _l5_harness_with_report(source_revision=6, current_revision=7)
    result = await harness.evaluate_with_evidence()
    l5 = result["success_levels"]["goal_satisfaction"]
    assert l5["status"] == "not_evaluated"
    assert l5["reason"] == "stale_goal_satisfaction_report"
    assert "current_goal_satisfaction" in l5["missing"]


@pytest.mark.asyncio
async def test_production_goal_reader_reads_persisted_report_with_revision(monkeypatch):
    import app.services.session_plan as session_plan
    from app.services.cartography_runtime import _build_session_harness

    report = _report()
    plan = type("Plan", (), {"gis_chapter": {
        "map_product": {
            "checked_revision": 7,
            "goal_satisfaction": report,
        },
    }})()

    async def fake_load(session_id):
        assert session_id == "s-prod-goal"
        return plan

    monkeypatch.setattr(session_plan, "load_session_plan", fake_load)
    harness = _build_session_harness("s-prod-goal")
    context = await harness.goal_satisfaction_reader("s-prod-goal")
    assert context == {"report": report, "source_revision": 7}


@pytest.mark.asyncio
async def test_production_goal_reader_absence_is_honest_none(monkeypatch):
    import app.services.session_plan as session_plan
    from app.services.cartography_runtime import _build_session_harness

    async def fake_load(session_id):
        return None

    monkeypatch.setattr(session_plan, "load_session_plan", fake_load)
    harness = _build_session_harness("s-prod-goal-none")
    assert await harness.goal_satisfaction_reader("s-prod-goal-none") is None
