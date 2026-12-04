"""Run Compare 单元测试（ADR-0324）—— diff_runs 纯函数：确定性、步骤级
差异（新增/删除/重排/状态/耗时/指纹/参数/绑定）、字段缺失诚实降级。"""
from types import SimpleNamespace as NS

from app.services.workflow_runtime.compare import diff_runs


def mk_run(**over):
    """带完整步骤级数据的 run 投影（trace/manifest/graph 三面齐全）。"""
    base = dict(
        id="run-a",
        workflow_id="wf-1",
        status="completed",
        run_fingerprint="rf-a",
        input_bindings={"aoi": "aoi-1"},
        graph_snapshot={"steps": [
            {"step_id": "s1", "tool_name": "t_load",
             "args_template": {"path": "/a.gpkg"}, "input_bindings": {}},
            {"step_id": "s2", "tool_name": "t_buffer",
             "args_template": {"distance": 500},
             "input_bindings": {"geojson": "s1.output"}},
        ]},
        execution_trace=[
            {"step_id": "s1", "status": "success", "duration_seconds": 1.5},
            {"step_id": "s2", "status": "success", "duration_seconds": 2.0},
        ],
        run_manifest={
            "graph_fingerprint": "gf-1",
            "steps": [
                {"step_id": "s1", "tool_name": "t_load", "status": "success",
                 "args": {"path": "/a.gpkg"}},
                {"step_id": "s2", "tool_name": "t_buffer", "status": "success",
                 "args": {"distance": 500}},
            ],
            "artifacts": [
                {"producing_step": "s1", "content_fingerprint": "af-1"},
                {"producing_step": "s2", "content_fingerprint": "af-2"},
            ],
        },
    )
    base.update(over)
    return NS(**base)


def test_diff_runs_is_deterministic():
    a = mk_run()
    b = mk_run(id="run-b", run_fingerprint="rf-b",
               execution_trace=[
                   {"step_id": "s1", "status": "success", "duration_seconds": 1.6},
                   {"step_id": "s2", "status": "success", "duration_seconds": 2.1}])
    first = diff_runs(a, b).model_dump()
    second = diff_runs(a, b).model_dump()
    assert first == second


def test_diff_runs_added_removed_and_reorder():
    a = mk_run()
    b = mk_run(
        id="run-b",
        graph_snapshot={"steps": [
            {"step_id": "s2", "tool_name": "t_buffer", "args_template": {},
             "input_bindings": {"geojson": "s1.output"}},
            {"step_id": "s1", "tool_name": "t_load", "args_template": {},
             "input_bindings": {}},
            {"step_id": "s3", "tool_name": "t_clip", "args_template": {},
             "input_bindings": {}},
        ]},
        run_manifest={
            "graph_fingerprint": "gf-1",
            "steps": [
                {"step_id": "s1", "tool_name": "t_load", "status": "success", "args": {}},
                {"step_id": "s2", "tool_name": "t_buffer", "status": "success", "args": {}},
                {"step_id": "s3", "tool_name": "t_clip", "status": "success", "args": {}},
            ],
            "artifacts": [],
        },
        execution_trace=[],
    )
    diff = diff_runs(a, b)
    assert diff.steps_added == ["s3"]
    # s2 只存在于 b 的声明序中 → 不可能重排；s1/s2 都在两 run 声明序中。
    b_removed = diff.steps_removed
    assert b_removed == []
    reordered = {r.step_id: (r.index_a, r.index_b) for r in diff.steps_reordered}
    assert reordered == {"s1": (0, 1), "s2": (1, 0)}


def test_diff_runs_removed_step():
    a = mk_run()
    b = mk_run(
        id="run-b",
        graph_snapshot={"steps": [a.graph_snapshot["steps"][0]]},
        execution_trace=[a.execution_trace[0]],
        run_manifest={"graph_fingerprint": "gf-1",
                      "steps": [a.run_manifest["steps"][0]], "artifacts": []},
    )
    diff = diff_runs(a, b)
    assert diff.steps_removed == ["s2"]
    assert diff.steps_added == []
    assert diff.summary.counts_removed == 1


def test_diff_runs_status_duration_and_fingerprint_changes():
    a = mk_run()
    b = mk_run(
        id="run-b",
        run_fingerprint="rf-b",
        execution_trace=[
            {"step_id": "s1", "status": "success", "duration_seconds": 2.0},
            {"step_id": "s2", "status": "failed", "duration_seconds": 0.25,
             "error_code": "TOOL_FAILED"},
        ],
        run_manifest={
            "graph_fingerprint": "gf-1",
            "steps": [
                {"step_id": "s1", "tool_name": "t_load", "status": "success", "args": {}},
                {"step_id": "s2", "tool_name": "t_buffer", "status": "failed", "args": {}},
            ],
            "artifacts": [{"producing_step": "s1", "content_fingerprint": "af-1b"}],
        },
    )
    diff = diff_runs(a, b)
    changes = {c.step_id: c for c in diff.step_changes}
    # 整数毫秒：1500→2000（+500），2000→250（-1750）。
    assert changes["s1"].duration_ms_a == 1500 and changes["s1"].duration_ms_b == 2000
    assert changes["s1"].duration_delta_ms == 500
    assert changes["s2"].status_a == "success" and changes["s2"].status_b == "failed"
    assert changes["s2"].duration_delta_ms == -1750
    # 产物指纹按 producing_step 聚合：s2 的产物在 b 中消失。
    assert changes["s1"].fingerprint_a == "af-1" and changes["s1"].fingerprint_b == "af-1b"
    assert changes["s2"].fingerprint_a == "af-2" and changes["s2"].fingerprint_b is None
    assert diff.summary.counts_changed == 2
    assert diff.summary.run_fingerprint_same is False


def test_diff_runs_param_and_binding_changes():
    a = mk_run()
    b = mk_run(
        id="run-b",
        graph_snapshot={"steps": [
            {"step_id": "s1", "tool_name": "t_load",
             "args_template": {"path": "/b.gpkg"}, "input_bindings": {}},
            {"step_id": "s2", "tool_name": "t_buffer",
             "args_template": {"distance": 500},
             "input_bindings": {"geojson": "s1.output", "mode": "s1.output"}},
        ]},
        execution_trace=[],
        run_manifest={
            "graph_fingerprint": "gf-1",
            "steps": [
                {"step_id": "s1", "tool_name": "t_load", "status": "success",
                 "args": {"path": "/b.gpkg"}},
                {"step_id": "s2", "tool_name": "t_buffer", "status": "success",
                 "args": {"distance": 800}},
            ],
            "artifacts": [],
        },
        input_bindings={"aoi": "aoi-2"},
    )
    diff = diff_runs(a, b)
    changes = {c.step_id: c for c in diff.step_changes}
    assert changes["s1"].params_changed == ["path"]
    assert changes["s2"].params_changed == ["distance"]
    assert changes["s2"].bindings_changed == ["mode"]
    assert changes["s1"].bindings_changed == []
    assert diff.inputs_changed == ["aoi"]


def test_diff_runs_marks_unavailable_without_fabrication():
    a = mk_run(execution_trace=[], run_manifest={})
    b = mk_run(id="run-b", execution_trace=[], run_manifest=None)
    diff = diff_runs(a, b)
    assert diff.step_changes == []  # 无执行证据 → 无状态/耗时/指纹差异可断言
    assert diff.summary.graph_fingerprint_same is None
    assert diff.summary.identical is True  # 除输入外没有可比较的证据面
    # 部分缺失：a 有 trace、b 无 → duration 维度不可得（聚合披露），而非编造 0。
    c = mk_run(id="run-c", execution_trace=[], run_manifest=a.run_manifest)
    diff2 = diff_runs(a, c)
    assert diff2.step_changes == []  # 其余维度一致，无差异行
    assert "duration" in diff2.summary.unavailable_fields
    # 有差异且部分不可得：变化行自身也标注该维度不可得。
    d = mk_run(id="run-d", execution_trace=[], run_manifest={
        "graph_fingerprint": "gf-1",
        "steps": [
            {"step_id": "s1", "tool_name": "t_load", "status": "success",
             "args": {"path": "/changed.gpkg"}},
            {"step_id": "s2", "tool_name": "t_buffer", "status": "success", "args": {}},
        ],
        "artifacts": [],
    })
    diff3 = diff_runs(mk_run(), d)
    s1 = {ch.step_id: ch for ch in diff3.step_changes}["s1"]
    assert s1.params_changed == ["path"]
    assert s1.duration_ms_a == 1500 and s1.duration_ms_b is None
    assert s1.duration_delta_ms is None
    assert "duration" in s1.unavailable


def test_diff_runs_identical_runs_yield_empty_diff():
    a = mk_run()
    diff = diff_runs(a, mk_run(id="run-a"))
    assert diff.steps_added == []
    assert diff.steps_removed == []
    assert diff.steps_reordered == []
    assert diff.step_changes == []
    assert diff.inputs_changed == []
    assert diff.summary.identical is True
    assert diff.summary.counts_unchanged == 2


def test_diff_runs_accepts_dict_projection():
    a = mk_run()
    payload = {
        "id": "run-b", "workflow_id": "wf-1", "status": "completed",
        "run_fingerprint": "rf-b", "input_bindings": {},
        "graph_snapshot": a.graph_snapshot,
        "execution_trace": a.execution_trace,
        "run_manifest": a.run_manifest,
    }
    diff = diff_runs(a, payload)
    assert diff.run_b_id == "run-b"
    assert diff.inputs_changed == ["aoi"]
    assert diff.summary.counts_unchanged == 2
    assert diff.summary.identical is False
