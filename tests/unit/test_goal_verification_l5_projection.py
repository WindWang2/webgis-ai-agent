"""Runtime GoalVerification surfacing of the L5 goal-satisfaction projection."""

from app.lib.harness.goal_verification import reconcile_goal_verification


def _goal(verdict="satisfied", *, missing=None, requirements=None):
    return {
        "schema": "goal_satisfaction.v1",
        "verdict": verdict,
        "signal": "complete" if verdict == "satisfied" else "continue",
        "requirements": requirements if requirements is not None else [
            {"requirement_id": "map", "kind": "map", "verdict": "fulfilled",
             "evidence_ids": ["product_verdict"], "missing": []},
        ],
        "missing_summary": list(missing or []),
    }


def _reconcile(goal_report):
    return reconcile_goal_verification(
        goal_report=goal_report,
        observation_health={
            "layers": {"l1": "data_present"},
            "aggregate": "data_present", "health": "ok", "observed_revision": 7,
        },
        chapter={"workflow_contract": {"roles": [
            {"role": "schools", "required": True, "status": "bound"},
        ]}},
        task_complete=False,
        quality_review_present=True,
        l4_anchor_passed=True,
        current_revision=7,
        source_revision=7,
    )


def test_goal_verification_surfaces_l5_pass_with_facets():
    report = _reconcile(_goal())
    assert report is not None
    payload = report.to_bounded_dict()
    l5 = payload["l5_goal_satisfaction"]
    assert l5["status"] == "pass"
    assert l5["reason"] == "goal_satisfied"
    assert l5["facets"][0]["requirement_id"] == "map"


def test_goal_verification_l5_pass_requires_l4_anchor():
    report = reconcile_goal_verification(
        goal_report=_goal(),
        observation_health={
            "layers": {"l1": "data_present"},
            "aggregate": "data_present", "health": "ok", "observed_revision": 7,
        },
        chapter={"workflow_contract": {"roles": [
            {"role": "schools", "required": True, "status": "bound"},
        ]}},
        task_complete=False,
        quality_review_present=True,
        current_revision=7,
        source_revision=7,
        l4_anchor_passed=False,
    )
    payload = report.to_bounded_dict()
    assert payload["l5_goal_satisfaction"]["status"] == "not_evaluated"
    assert payload["l5_goal_satisfaction"]["reason"] == "l4_anchor_not_passed"


def test_goal_verification_surfaces_l5_partial_as_failure():
    report = _reconcile(_goal(
        "partial",
        missing=["export:pdf:export_receipt_missing"],
        requirements=[
            {"requirement_id": "export:pdf", "kind": "export",
             "verdict": "not_evaluated", "evidence_ids": [],
             "missing": ["export_receipt_missing"]},
        ],
    ))
    payload = report.to_bounded_dict()
    assert payload["l5_goal_satisfaction"]["status"] == "fail"
    assert payload["l5_goal_satisfaction"]["reason"] == "goal_partial"
    assert payload["l5_goal_satisfaction"]["missing"] == [
        "export:pdf:export_receipt_missing"
    ]


def test_goal_verification_surfaces_l5_not_evaluated_missing_items():
    report = _reconcile(_goal(
        "not_evaluated",
        missing=["analysis:poi.query:row_absent"],
        requirements=[
            {"requirement_id": "analysis:poi.query", "kind": "analysis",
             "verdict": "not_evaluated", "evidence_ids": [],
             "missing": ["row_absent"]},
        ],
    ))
    payload = report.to_bounded_dict()
    assert payload["l5_goal_satisfaction"]["status"] == "not_evaluated"
    assert payload["l5_goal_satisfaction"]["missing"] == [
        "analysis:poi.query:row_absent"
    ]


def test_goal_verification_l5_payload_is_bounded_and_deterministic():
    rows = [
        {"requirement_id": f"r{i}", "kind": "analysis", "verdict": "not_evaluated",
         "evidence_ids": [], "missing": [f"m{i}"]}
        for i in range(20)
    ]
    goal = _goal("not_evaluated", requirements=rows, missing=[f"m{i}" for i in range(20)])
    first = _reconcile(goal).to_bounded_dict()
    second = _reconcile(goal).to_bounded_dict()
    assert first == second
    assert len(first["l5_goal_satisfaction"]["facets"]) <= 8
    assert len(first["l5_goal_satisfaction"]["missing"]) <= 6
