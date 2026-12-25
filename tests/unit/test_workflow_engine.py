"""
Unit tests for Workflow Engine, DAG validation, and Run Comparison
"""
import pytest
from app.services.workflow_engine import WorkflowEngine
from app.schemas.project_schema import WorkflowStepSpec
from app.models.project import WorkflowRun


def test_dag_validation_valid():
    steps = [
        WorkflowStepSpec(step_id="step_1", tool_name="tool_a", dependencies=[]),
        WorkflowStepSpec(step_id="step_2", tool_name="tool_b", dependencies=["step_1"]),
        WorkflowStepSpec(step_id="step_3", tool_name="tool_c", dependencies=["step_2"]),
    ]
    order = WorkflowEngine.validate_dag(steps)
    assert order == ["step_1", "step_2", "step_3"]


def test_dag_validation_cycle_detection():
    steps = [
        WorkflowStepSpec(step_id="step_1", tool_name="tool_a", dependencies=["step_2"]),
        WorkflowStepSpec(step_id="step_2", tool_name="tool_b", dependencies=["step_1"]),
    ]
    with pytest.raises(ValueError, match="Cycle detected"):
        WorkflowEngine.validate_dag(steps)


def test_compare_runs():
    run_a = WorkflowRun(
        id="run_a",
        workflow_id="wf_1",
        workflow_version=1,
        input_bindings={"aoi": "Haidian"},
        status="completed",
        cost_perf_summary={"total_duration_seconds": 1.2},
    )
    run_b = WorkflowRun(
        id="run_b",
        workflow_id="wf_1",
        workflow_version=1,
        input_bindings={"aoi": "Chaoyang"},
        status="completed",
        cost_perf_summary={"total_duration_seconds": 1.5},
    )

    diff = WorkflowEngine.compare_runs(None, run_a, run_b)
    assert diff["run_a_id"] == "run_a"
    assert diff["run_b_id"] == "run_b"
    assert "aoi" in diff["inputs_changed"]["diff_keys"]


def test_resolve_step_args_maps_compiled_output_binding_to_tool_result():
    """F212：会话编译的 ``step_N.output`` 绑定解析为上游工具结果本体。"""
    step = WorkflowStepSpec(
        step_id="step_2",
        tool_name="clip",
        args_template={"distance": 500},
        input_bindings={"target_layer": "step_1.output"},
        dependencies=["step_1"],
        output_names=["output"],
    )
    tool_result = {"success": True, "ref_id": "ref:clip-1"}
    resolved = WorkflowEngine._resolve_step_args(
        step, {"step_1": {"result": tool_result, "output": tool_result}}, {}
    )
    assert resolved == {"distance": 500, "target_layer": tool_result}


def test_resolve_step_args_accepts_legacy_result_only_outputs():
    """F212：历史/恢复 seed 的 ``{"result": ...}`` 也能被 ``.output`` 解析。"""
    step = WorkflowStepSpec(
        step_id="step_2",
        tool_name="clip",
        args_template={},
        input_bindings={
            "target_layer": "step_1.output",
            "legacy_default": "step_1",
            "explicit_result": "step_1.result",
        },
        dependencies=["step_1"],
    )
    tool_result = {"success": True, "ref_id": "ref:clip-1"}
    resolved = WorkflowEngine._resolve_step_args(
        step, {"step_1": {"result": tool_result}}, {}
    )
    assert resolved == {
        "target_layer": tool_result,
        "legacy_default": tool_result,
        "explicit_result": tool_result,
    }


def test_resolve_step_args_keeps_explicit_named_outputs_and_bound_inputs():
    step = WorkflowStepSpec(
        step_id="step_2",
        tool_name="clip",
        args_template={},
        input_bindings={
            "named": "step_1.custom",
            "multi": "step_1",
            "user_input": "not_a_step_ref",
        },
        dependencies=["step_1"],
    )
    outputs = {"step_1": {"custom": 7, "other": 8}}
    resolved = WorkflowEngine._resolve_step_args(
        step, outputs, {"user_input": "override"}
    )
    assert resolved == {"named": 7, "multi": outputs["step_1"], "user_input": "override"}
