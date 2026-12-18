"""verdict_summary: bounded LLM rendering + injection policy of the harness verdict.

注入策略的两条硬守卫：
- 指纹守卫：verdict 只在与其 MapSpec 代（指纹一致）时才可注入，跨代/缺指纹
  一律不注入（无法验证就不当证据用）；
- 噪音守卫（#657）：pass/fail/not_evaluated 当前代都注入微型三态 token——
  沉默不再是 pass；superseded 与无制图活动的会话不注入。

渲染必须有界：failed checks ≤3、message ≤200 字、整体硬截断。
"""
from app.lib.cartography.verdict_summary import (
    _MAX_MESSAGE_CHARS,
    render_verdict_for_llm,
    should_inject_verdict,
)

import json

FP = "carto-sha256:abc123"


def _review(status="failed_repairable", reason="desired_quality_failed", fp=FP):
    return {
        "session_id": "s1",
        "cartography": {
            "status": status,
            "termination_reason": reason,
            "mapspec_fingerprint": fp,
            "checks": [],
            "repair_attempts": [],
        },
        "gate": {},
        "overall_passed": False,
    }


class TestShouldInjectVerdict:
    def test_none_or_malformed_review_never_injects(self):
        assert should_inject_verdict(None, FP) is False
        assert should_inject_verdict({}, FP) is False
        assert should_inject_verdict({"cartography": "oops"}, FP) is False

    def test_unresolved_failure_with_matching_fingerprint_injects(self):
        assert should_inject_verdict(_review(), FP) is True

    def test_passed_states_inject(self):
        # #657: 通过的当前代也要注入（微型 pass token），沉默不再是 pass。
        assert should_inject_verdict(_review(status="passed"), FP) is True
        assert should_inject_verdict(
            _review(status="passed_with_warnings"), FP
        ) is True

    def test_superseded_generation_skips(self):
        # 旧代 verdict：用户意图已前进，注入只会误导本 turn。
        assert should_inject_verdict(_review(status="superseded"), FP) is False

    def test_no_cartography_activity_skips(self):
        assert should_inject_verdict(
            _review(reason="no_session_harness"), FP
        ) is False
        assert should_inject_verdict(
            _review(reason="no_mapspec_mutation"), FP
        ) is False

    def test_fingerprint_mismatch_or_missing_never_injects(self):
        assert should_inject_verdict(_review(fp="carto-sha256:other"), FP) is False
        assert should_inject_verdict(_review(fp=None), FP) is False
        assert should_inject_verdict(_review(fp=""), FP) is False

    def test_unknown_current_fingerprint_never_injects(self):
        # 当前指纹不可得 → 无法验证一致性 → 不注入。
        assert should_inject_verdict(_review(), None) is False
        assert should_inject_verdict(_review(), "") is False


class TestRenderVerdictForLlm:
    def test_renders_marker_status_and_tool_hint(self):
        block = render_verdict_for_llm(_review())
        assert block.startswith("[CARTOGRAPHY_VERDICT]")
        assert '"verdict": "fail"' in block
        assert '"failed_repairable"' in block
        assert '"desired_quality_failed"' in block
        assert "webgis_cartography_status" in block

    def test_verdict_token_mapping(self):
        # #657: 注入一律是 pass | fail | not_evaluated 三态 token。
        assert '"verdict": "fail"' in render_verdict_for_llm(
            _review(status="failed_repairable")
        )
        assert '"verdict": "fail"' in render_verdict_for_llm(
            _review(status="failed_unrepairable")
        )
        assert '"verdict": "fail"' in render_verdict_for_llm(
            _review(status="repair_exhausted")
        )
        assert '"verdict": "not_evaluated"' in render_verdict_for_llm(
            _review(status="not_evaluated", reason="runtime_repair_ack_pending")
        )

    def test_partial_maps_to_not_evaluated_not_fail(self):
        """#778: partial = 证据不完整（如 GeoJSON 无 crs 成员导致 CRS_EVIDENCE
        not_evaluated），不是失败 —— 三态 token 必须是 not_evaluated，禁止对
        正确的地图注入假 fail 的修正压力。"""
        block = render_verdict_for_llm(
            _review(status="partial", reason="desired_quality_evidence_incomplete")
        )
        assert '"verdict": "not_evaluated"' in block
        assert '"verdict": "fail"' not in block
        # partial 仍携带 status 细节，供 webgis_cartography_status 溯源
        assert '"partial"' in block
        assert '"desired_quality_evidence_incomplete"' in block

    def test_passed_with_warnings_renders_tiny_pass_token(self):
        review = _review(status="passed_with_warnings")
        review["overall_passed"] = True
        block = render_verdict_for_llm(review)
        assert '"verdict": "pass"' in block
        # 微型：不带原始 status、termination_reason 与 failed_checks 细节。
        assert "passed_with_warnings" not in block
        assert "failed_checks" not in block

    def test_overall_passed_never_projects(self):
        # #657: 注入与 status 工具摘要一律省略 overall_passed。
        for status, overall in (
            ("passed", True),
            ("failed_repairable", False),
            ("not_evaluated", False),
        ):
            review = _review(status=status)
            review["overall_passed"] = overall
            assert "overall_passed" not in render_verdict_for_llm(review)

    def test_failed_checks_only_project_on_non_pass(self):
        # #657: fail / not_evaluated 检查项只出现在非 pass 注入上。
        review = _review(status="passed")
        review["cartography"]["checks"] = [
            {"rule": "STRAY", "status": "fail", "message": "should not surface"}
        ]
        block = render_verdict_for_llm(review)
        assert '"verdict": "pass"' in block
        assert "STRAY" not in block

        review = _review()
        review["cartography"]["checks"] = [
            {"rule": "REAL_FAILURE", "status": "fail", "message": "surfaces"}
        ]
        block = render_verdict_for_llm(review)
        assert "REAL_FAILURE" in block

    def test_user_chrome_and_camera_never_project(self):
        # #657: 注入不含 user-chrome mutations 与 observed camera。
        review = _review()
        review["cartography"]["observed_camera"] = {"center": [1, 2], "zoom": 9}
        review["cartography"]["user_chrome_mutations"] = [{"op": "toggle_panel"}]
        review["camera"] = {"center": [1, 2], "zoom": 9}
        block = render_verdict_for_llm(review)
        assert "observed_camera" not in block
        assert "user_chrome" not in block
        assert "toggle_panel" not in block
        assert '"zoom"' not in block

    def test_failed_checks_capped_at_three_with_clipped_messages(self):
        review = _review()
        review["cartography"]["checks"] = [
            {
                "rule": f"RULE_{i}",
                "status": "fail",
                "message": "x" * (_MAX_MESSAGE_CHARS + 50),
            }
            for i in range(6)
        ] + [{"rule": "PASS_RULE", "status": "pass", "message": "ok"}]
        block = render_verdict_for_llm(review)
        assert block.count('"RULE_') == 3, "only the first 3 failing checks project"
        assert "PASS_RULE" not in block, "passing checks never project"
        assert "…" in block, "over-long message is clipped with an ellipsis"

    def test_not_evaluated_checks_are_included(self):
        review = _review()
        review["cartography"]["checks"] = [
            {"rule": "RUNTIME_OBSERVATION_FRESHNESS", "status": "not_evaluated",
             "message": "No newer session-owned frontend observation exists."}
        ]
        block = render_verdict_for_llm(review)
        assert "RUNTIME_OBSERVATION_FRESHNESS" in block

    def test_suggested_fix_projected_when_present(self):
        review = _review()
        review["cartography"]["checks"] = [
            {
                "rule": "RUNTIME_RESULT_VISIBILITY",
                "status": "fail",
                "message": "visibility differs",
                "suggested_fix": {"operation": "set_runtime_visibility", "layer_id": "eq"},
            }
        ]
        block = render_verdict_for_llm(review)
        assert "set_runtime_visibility" in block

    def test_repair_attempts_projected_to_last_two(self):
        review = _review()
        review["cartography"]["repair_attempts"] = [
            {"iteration": i, "status": "issued", "repairability": "auto_safe"}
            for i in range(1, 5)
        ]
        block = render_verdict_for_llm(review)
        assert '"iteration": 4' in block.replace(", ", ", ")
        assert '"iteration": 3' in block
        assert '"iteration": 1' not in block

    def test_output_hard_bounded(self):
        review = _review()
        review["cartography"]["checks"] = [
            {"rule": f"R{i}", "status": "fail", "message": "y" * 400} for i in range(3)
        ]
        review["cartography"]["repair_attempts"] = [
            {"iteration": 1, "status": "issued", "repairability": "auto_safe"}
        ]
        block = render_verdict_for_llm(review)
        assert len(block) < 2000

    def test_empty_cartography_degrades_to_not_evaluated(self):
        block = render_verdict_for_llm({"session_id": "s1", "overall_passed": False})
        assert '"not_evaluated"' in block

    def test_superseded_review_hints_refresh_not_correction(self):
        """过期代审查（后续变更未重新审查）不是制图缺陷：引导刷新审查，而不是
        「规划纠正动作」——后者会让模型反复改版式 / 找模板直至循环被中止。"""
        block = render_verdict_for_llm(_review(status="superseded", reason="stale_mapspec_fingerprint"))
        assert "superseded by a newer MapSpec generation" in block
        assert "ONE webgis_map_product" in block
        assert "Plan a corrective" not in block
        # 当前代的真实失败仍要求纠正
        assert "Plan a corrective webgis_* action." in render_verdict_for_llm(_review())


class TestBoundedJson:
    def test_oversized_dict_suggested_fix_keeps_valid_json(self):
        """大 dict suggested_fix 不得把 body 硬截断成非法 JSON。"""
        review = _review()
        review["cartography"]["checks"] = [{
            "rule": "BIG_FIX",
            "status": "fail",
            "message": "oversized",
            "suggested_fix": {"operation": "op", "payload": "z" * 5000},
        }]
        block = render_verdict_for_llm(review)
        body = block.split("\n")[1]
        parsed = json.loads(body)
        assert parsed["verdict"] == "fail"
