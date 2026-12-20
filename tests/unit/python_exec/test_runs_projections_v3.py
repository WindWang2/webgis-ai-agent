"""ADR-0354 WP1 —— 输入与产物投影在异步与同步两种模式下口径一致。

同步响应的 staged_inputs / created_files / modified_files 来自 outcome；
v3 起三项落库（python_exec_runs 新列），异步 detail / outputs / 历史
列表读同一列 —— 两模式同一投影口径。
"""
from __future__ import annotations

from app.services.python_exec import runs as run_store
from app.services.python_exec.executor import QueuedPayload

RUNS = "/api/v1/sessions/{}/python/runs"


def _staged(ref_id: str, rel_path: str, *, kind: str = "session_ref", fmt: str = "geojson", nbytes: int = 128):
    from app.services.python_exec.models import StagedInput

    return StagedInput(
        ref_id=ref_id, relative_path=rel_path, source_kind=kind,
        format=fmt, bytes=nbytes, summary=f"staged {ref_id}",
    )


def _conv(sid, user_id=None, owner_token=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id, owner_token=owner_token)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


async def _detail(client, sessions, sid, run_id):
    resp = await client.get(f"{RUNS.format(sid)}/{run_id}", headers={"X-Test-User": "alice"})
    assert resp.status_code == 200
    return resp.json()


async def _detail_after_terminal(client, sid, run_id, *, timeout_s: float = 8.0) -> dict:
    """有界轮询 detail 到终态。dispatcher 驱动的运行在 POST 返回时仍在途 ——
    直接 GET 会与认领/收口竞态（实得 running 非本用例语义）；超时返回最后
    一次观测，由断言给出明确失败。"""
    import asyncio

    deadline = asyncio.get_running_loop().time() + timeout_s
    payload: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"{RUNS.format(sid)}/{run_id}", headers={"X-Test-User": "alice"})
        assert resp.status_code == 200
        payload = resp.json()
        if payload.get("status") not in ("queued", "running"):
            return payload
        await asyncio.sleep(0.05)
    return payload


async def test_sync_run_projects_three_fields_in_response_and_detail(
    pyexec_env, mock_runner, new_session_id, make_outcome
):
    """同步成功运行：响应与 detail 的三项投影同形状（同一 outcome 口径）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(
        staged_inputs=[_staged("ref:geojson-abc", "_inputs/abc.geojson")],
        created_files=["out/result.csv"], modified_files=["in_place.geojson"],
    )
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"code": "print('hi')"})
    body = resp.json()
    assert body["status"] == "succeeded"
    assert [i["ref_id"] for i in body["staged_inputs"]] == ["ref:geojson-abc"]
    assert body["created_files"] == ["out/result.csv"]
    assert body["modified_files"] == ["in_place.geojson"]
    detail = await _detail(client, sessions, sid, body["run_id"])
    # 异步轮询面（GET /runs/{id}）与同步响应同一口径。
    assert [i["ref_id"] for i in detail["staged_inputs"]] == ["ref:geojson-abc"]
    assert detail["created_files"] == ["out/result.csv"]
    assert detail["modified_files"] == ["in_place.geojson"]


async def test_async_run_detail_carries_same_projections(
    async_exec_env, mock_runner, new_session_id, make_outcome
):
    """异步运行：终态后 detail 的三项投影与同步模式同口径。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(
        staged_inputs=[_staged("ref:export/x.csv", "_inputs/x.csv", kind="upload", fmt="csv", nbytes=64)],
        created_files=["plot.png"], modified_files=[],
    )
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"code": "print(1)"})
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    detail = await _detail_after_terminal(client, sid, run_id)
    assert detail["status"] == "succeeded"
    assert [i["ref_id"] for i in detail["staged_inputs"]] == ["ref:export/x.csv"]
    assert detail["created_files"] == ["plot.png"]
    assert detail["modified_files"] == []


async def test_outputs_endpoint_reads_row_columns_not_hardcoded(
    pyexec_env, mock_runner, new_session_id, make_outcome
):
    """outputs 端点：created/modified 从运行行列读取（v2 的硬编码空表回归面）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(created_files=["out/a.csv"], modified_files=["b.geojson"])
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"code": "print('x')"})
    run_id = resp.json()["run_id"]
    outs = await client.get(f"{RUNS.format(sid)}/{run_id}/outputs",
                            headers={"X-Test-User": "alice"})
    assert outs.status_code == 200
    body = outs.json()
    assert body["created_files"] == ["out/a.csv"]
    assert body["modified_files"] == ["b.geojson"]


async def test_failed_run_projections_stay_empty(pyexec_env, mock_runner, new_session_id, make_outcome):
    """失败 / 取消 / 超时 outcome 三项天然空表（诚实缺席，不冒充）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(
        ok=False, exit_code=1, created_files=[], modified_files=[],
        stdout="", stderr="boom", error_code="PYTHON_EXECUTION_ERROR", error_message="boom",
    )
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"code": "raise SystemExit(1)"})
    body = resp.json()
    assert body["status"] == "failed"
    assert body["staged_inputs"] == []
    assert body["created_files"] == []
    assert body["modified_files"] == []
    detail = await _detail(client, sessions, sid, body["run_id"])
    assert detail["created_files"] == []


async def test_history_list_items_carry_projections(pyexec_env, mock_runner, new_session_id, make_outcome):
    """运行历史（GET /runs 列表）条目同样携带三项投影。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(created_files=["hist.csv"])
    await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"}, json={"code": "1"})
    hist = await client.get(RUNS.format(sid), headers={"X-Test-User": "alice"})
    items = hist.json()["items"]
    assert len(items) == 1
    assert items[0]["created_files"] == ["hist.csv"]
    assert items[0]["modified_files"] == []


async def test_detail_tolerates_malformed_staged_entries(pyexec_env, mock_runner, new_session_id, make_outcome):
    """畸形 staged_inputs 条目（旧形状/坏数据）逐条容错，不 500。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, _calls = mock_runner
    runner.next_outcome = make_outcome(staged_inputs=[_staged("ref:partial", "_inputs/p.json", fmt="json")])
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"}, json={"code": "1"})
    run_id = resp.json()["run_id"]
    # 直接破坏行数据：模拟旧形状（缺关键键）
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        row.staged_inputs = ["not-a-dict", {"ref_id": "incomplete"}]
        await db.commit()
    detail = await _detail(client, sessions, sid, run_id)
    assert isinstance(detail["staged_inputs"], list)


async def test_queued_payload_inline_recheck_is_noop(async_exec_env, mock_runner, new_session_id, make_outcome):
    """WP2 联动：inline payload 重算指纹与行上一致（不拒绝）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner, calls = mock_runner
    runner.next_outcome = make_outcome()
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code="print('inline')", script_path=None, save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
    payload = QueuedPayload(run_id=str(row.id), session_id=sid, code="print('inline')")
    await run_store.execute_queued_run(payload)
    assert len(calls) == 1
    async with sessions.begin() as db:
        final = await db.get(run_store.PythonExecRun, str(row.id))
        assert final.status == "succeeded"
