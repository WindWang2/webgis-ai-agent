"""ADR-0358 WP2/WP3/WP4/WP5 —— 环境锁 / 运行对比 / 回放 / 依赖图预览。

编排测试域（runner 一律 mock；行直接落 sqlite 会话库）。纪律与既有
python_exec 测试一致：归属守卫真实（require_owned_session 不 mock），
跨会话访问断言 404 不泄漏存在性。
"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select

from app.models.python_exec_run import PythonExecRun

RUNS = "/api/v1/sessions/{}/python/runs"


def _conv(sid, user_id=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


async def _add_run(sessions, **overrides) -> str:
    """直接落一行运行记录（编排测试无需真实沙箱）。"""
    defaults = dict(
        session_id="owned",
        status="succeeded",
        mode="sync",
        script_label="job.py",
        code_sha256=uuid.uuid4().hex + uuid.uuid4().hex[:28],
        code_bytes=128,
        input_refs=["ref:input/a.csv"],
        duration_ms=100,
        outputs=[{
            "workspace_path": "out/a.csv",
            "filename": "a.csv",
            "ref_id": "ref:export/a.csv",
            "download_url": "/api/v1/export/download/a.csv",
            "media_type": "text/csv",
            "bytes": 64,
            "geojson_ref": None,
        }],
        state={
            "introspected": True,
            "packages": [],
            "variables": [{"name": "df", "type": "DataFrame"}],
        },
        env_requirements=["pandas>=2.0"],
    )
    defaults.update(overrides)
    async with sessions.begin() as db:
        row = PythonExecRun(**defaults)
        db.add(row)
        await db.flush()
        return str(row.id)


async def _run_ids(sessions) -> set[str]:
    async with sessions() as db:
        rows = (await db.execute(select(PythonExecRun.id))).all()
        return {str(r[0]) for r in rows}


# ---------------------------------------------------------------------------
# WP2 环境锁：生成 / 查看 / 按锁校验（不安装任何包）
# ---------------------------------------------------------------------------


async def test_env_lock_generated_from_introspected_run_and_viewable(
    pyexec_env, owned_headers, new_session_id
):
    """内省可用的运行 → 生成锁（实际导入包 + 版本），detail 可查看。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    import importlib.metadata

    pydantic_version = importlib.metadata.version("pydantic")
    run_id = await _add_run(
        sessions, session_id=sid,
        state={"introspected": True,
               "packages": [{"name": "pydantic", "version": pydantic_version},
                            {"name": "pydantic", "version": "dup-ignored"}],
               "variables": []},
    )
    resp = await client.post(
        RUNS.format(sid) + f"/{run_id}/env-lock", headers=owned_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"] == run_id
    assert body["package_count"] == 1  # 同名去重
    pkg = body["env_lock"]["packages"][0]
    assert pkg == {"name": "pydantic", "version": pydantic_version}
    assert body["env_lock"]["generated_at"]
    # 查看面：detail 携带同一把锁（可复制）。
    detail = await client.get(RUNS.format(sid) + f"/{run_id}", headers=owned_headers)
    assert detail.status_code == 200
    assert detail.json()["env_lock"] == body["env_lock"]


async def test_env_lock_generation_rejects_non_introspected_run(
    pyexec_env, owned_headers, new_session_id
):
    """内省缺席（cancelled 等）→ typed 422，不伪造锁。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    run_id = await _add_run(sessions, session_id=sid, state={"introspected": False})
    resp = await client.post(
        RUNS.format(sid) + f"/{run_id}/env-lock", headers=owned_headers
    )
    assert resp.status_code == 422
    assert "PYTHON_ENV_LOCK_UNAVAILABLE" in resp.text


async def test_env_lock_generation_session_guard(
    pyexec_env, owned_headers, new_session_id
):
    """跨会话生成 → 404（不泄漏存在性）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other_sid = new_session_id()
    await _make_session(sessions, sid)
    await _make_session(sessions, other_sid)
    run_id = await _add_run(sessions, session_id=other_sid)
    resp = await client.post(
        RUNS.format(sid) + f"/{run_id}/env-lock", headers=owned_headers
    )
    assert resp.status_code == 404


async def test_env_lock_verify_consistent_package_passes(
    pyexec_env, owned_headers, new_session_id
):
    """锁内包与当前环境一致 → verify ok（真包：pydantic 当前版本）。"""
    from app.services.python_exec import env_lock as env_lock_service
    import importlib.metadata

    version = importlib.metadata.version("pydantic")
    lock = {"generated_at": "t", "packages": [{"name": "pydantic", "version": version}]}
    result = env_lock_service.verify_env_lock_against_runtime(lock)
    assert result.ok and result.checked == 1 and result.diffs == []


async def test_env_lock_verify_reports_version_mismatch_and_missing(
    pyexec_env, owned_headers, new_session_id
):
    """版本不符逐项列出（locked/installed 对）；缺失包报 missing。"""
    from app.services.python_exec import env_lock as env_lock_service
    import importlib.metadata

    real_version = importlib.metadata.version("pydantic")
    lock = {
        "generated_at": "t",
        "packages": [
            {"name": "pydantic", "version": "0.0.1-not-real"},
            {"name": "totally-absent-pkg-xyz", "version": "1.0"},
            {"name": "unpinned-namespace", "version": None},
        ],
    }
    result = env_lock_service.verify_env_lock_against_runtime(lock)
    assert not result.ok
    reasons = {item.name: (item.reason, item.locked, item.installed) for item in result.diffs}
    assert reasons["pydantic"] == ("version_mismatch", "0.0.1-not-real", real_version)
    assert reasons["totally-absent-pkg-xyz"][0] == "missing"
    # 生成时无法固化版本（version=None）的条目：只查存在性，不比版本 ——
    # 包现在缺失仍如实报 missing（环境确实变了），不因无版本而放行。
    assert reasons["unpinned-namespace"] == ("missing", None, None)
    assert result.checked == 3


async def test_run_with_lock_mismatch_rejected_itemized_sync(
    pyexec_env, owned_headers, mock_runner, new_session_id
):
    """同步提交按锁校验：不一致 → failed 行 + 逐项差异；不进沙箱。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    import importlib.metadata

    run_id = await _add_run(
        sessions, session_id=sid,
        env_lock={"generated_at": "t",
                  "packages": [{"name": "pydantic", "version": "0.0.1-not-real"}]},
    )
    before = await _run_ids(sessions)
    resp = await client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": "print(1)", "verify_env_lock_run_id": run_id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "PYTHON_ENV_LOCK_MISMATCH"
    diffs = body["result_data"]["env_lock_verify"]["diffs"]
    assert diffs and diffs[0]["reason"] == "version_mismatch"
    assert diffs[0]["locked"] == "0.0.1-not-real"
    assert diffs[0]["installed"] == importlib.metadata.version("pydantic")
    assert "不一致" in body["correction_hint"]
    # 拒绝路径不进沙箱：runner 未被调用；新行恰一个（拒绝行本身）。
    assert mock_runner_calls(mock_runner) == []
    after = await _run_ids(sessions)
    assert len(after - before) == 1


def mock_runner_calls(mock_runner):
    runner, calls = mock_runner
    return calls


async def test_run_with_lock_mismatch_rejected_async(
    pyexec_env, owned_headers, mock_runner, new_session_id
):
    """异步提交同口径：不一致 → failed 行（不排队、不执行）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    source = await _add_run(
        sessions, session_id=sid,
        env_lock={"generated_at": "t",
                  "packages": [{"name": "totally-absent-pkg-xyz", "version": "1.0"}]},
    )
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "print(1)", "verify_env_lock_run_id": source},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "PYTHON_ENV_LOCK_MISMATCH"
    assert body["result_data"]["env_lock_verify"]["diffs"][0]["reason"] == "missing"


async def test_run_with_consistent_lock_proceeds(
    async_exec_env, owned_headers, mock_runner, new_session_id
):
    """锁与当前环境一致 → 正常受理并执行（异步路径终态 succeeded）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    import importlib.metadata

    source = await _add_run(
        sessions, session_id=sid,
        env_lock={"generated_at": "t",
                  "packages": [{"name": "pydantic",
                                "version": importlib.metadata.version("pydantic")}]},
    )
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "print(1)", "verify_env_lock_run_id": source},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "queued"
    # conftest mock_runner 默认 next_outcome=None；设为真实形状的 outcome。
    from tests.unit.python_exec.conftest import make_standalone_outcome

    mock_runner[0].next_outcome = make_standalone_outcome(stdout="done")
    run_id = resp.json()["run_id"]
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        detail = await client.get(RUNS.format(sid) + f"/{run_id}", headers=owned_headers)
        status = detail.json()["status"]
        if status not in ("queued", "running"):
            assert status == "succeeded"
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("run did not finish")


async def test_lock_reference_without_lock_is_typed_422(
    pyexec_env, owned_headers, new_session_id
):
    """引用运行无锁 → 422 typed（不是 404/500）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    source = await _add_run(sessions, session_id=sid, env_lock=None)
    resp = await client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": "print(1)", "verify_env_lock_run_id": source},
    )
    assert resp.status_code == 422
    assert "PYTHON_ENV_LOCK_UNAVAILABLE" in resp.text


async def test_lock_reference_cross_session_is_404(
    pyexec_env, owned_headers, new_session_id
):
    """引用其他会话的运行 → 404（不泄漏存在性）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other = new_session_id()
    await _make_session(sessions, sid)
    await _make_session(sessions, other)
    source = await _add_run(sessions, session_id=other, env_lock={"generated_at": "t", "packages": []})
    resp = await client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": "print(1)", "verify_env_lock_run_id": source},
    )
    assert resp.status_code == 404
    assert "PYTHON_ENV_LOCK_SOURCE_NOT_FOUND" in resp.text


# ---------------------------------------------------------------------------
# WP3 运行对比
# ---------------------------------------------------------------------------


async def test_compare_reports_script_and_artifact_diff(
    pyexec_env, owned_headers, new_session_id
):
    """指纹不同 → same=False；产物清单增删如实。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(sessions, session_id=sid)
    b = await _add_run(
        sessions, session_id=sid,
        outputs=[{
            "workspace_path": "out/b.geojson", "filename": "b.geojson",
            "ref_id": "ref:export/b.geojson", "download_url": "/x",
            "media_type": "application/geo+json", "bytes": 8, "geojson_ref": None,
        }],
    )
    resp = await client.get(
        RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_run_id"] == a and body["target_run_id"] == b
    assert body["script"]["same"] is False
    assert body["script"]["source_sha256"] != body["script"]["target_sha256"]
    assert body["artifacts"]["added"] == ["b.geojson"]
    assert body["artifacts"]["removed"] == ["a.csv"]
    assert body["status"] == {"source": "succeeded", "target": "succeeded"}


async def test_compare_same_fingerprint_is_true(
    pyexec_env, owned_headers, new_session_id
):
    """同一指纹 → same=True。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    sha = "ab" * 32
    a = await _add_run(sessions, session_id=sid, code_sha256=sha)
    b = await _add_run(sessions, session_id=sid, code_sha256=sha)
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers)
    assert resp.json()["script"]["same"] is True


async def test_compare_absent_fingerprints_do_not_claim_same(
    pyexec_env, owned_headers, new_session_id
):
    """双侧指纹缺席（读失败历史行）→ same=False（不冒充相同）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(sessions, session_id=sid, code_sha256="")
    b = await _add_run(sessions, session_id=sid, code_sha256="")
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers)
    assert resp.json()["script"]["same"] is False


async def test_compare_input_refs_and_variables_and_packages(
    pyexec_env, owned_headers, new_session_id
):
    """输入引用增删、变量增删与类型变更、包增删与版本变更。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(
        sessions, session_id=sid,
        input_refs=["ref:input/a.csv", "ref:input/only_a.txt"],
        state={"introspected": True,
               "variables": [{"name": "df", "type": "DataFrame"},
                             {"name": "gone", "type": "int"}],
               "packages": [{"name": "pandas", "version": "2.0.0"},
                            {"name": "old-pkg", "version": "1.0"}]},
    )
    b = await _add_run(
        sessions, session_id=sid,
        input_refs=["ref:input/a.csv", "ref:input/new.parquet"],
        state={"introspected": True,
               "variables": [{"name": "df", "type": "GeoDataFrame"},
                             {"name": "fresh", "type": "list"}],
               "packages": [{"name": "pandas", "version": "2.2.0"},
                            {"name": "new-pkg", "version": "9.9"}]},
    )
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers)
    body = resp.json()
    assert body["input_refs"]["added"] == ["ref:input/new.parquet"]
    assert body["input_refs"]["removed"] == ["ref:input/only_a.txt"]
    assert body["variables"]["added"] == ["fresh"]
    assert body["variables"]["removed"] == ["gone"]
    assert body["variables"]["type_changed"] == [
        {"name": "df", "source_type": "DataFrame", "target_type": "GeoDataFrame"}
    ]
    assert {"name": "new-pkg", "version": "9.9"} in body["packages"]["added"]
    assert {"name": "old-pkg", "version": "1.0"} in body["packages"]["removed"]
    assert body["packages"]["version_changed"] == [
        {"name": "pandas", "source_version": "2.0.0", "target_version": "2.2.0"}
    ]


async def test_compare_duration_delta(pyexec_env, owned_headers, new_session_id):
    """耗时差值 = target - source；缺席置 None。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(sessions, session_id=sid, duration_ms=100)
    b = await _add_run(sessions, session_id=sid, duration_ms=340)
    c = await _add_run(sessions, session_id=sid, duration_ms=None)
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers)
    assert resp.json()["duration_ms"] == {"source": 100, "target": 340, "delta": 240}
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{c}", headers=owned_headers)
    assert resp.json()["duration_ms"]["delta"] is None


async def test_compare_self_is_all_empty_diffs(pyexec_env, owned_headers, new_session_id):
    """自己比自己：全部维度空差异、same=True、delta=0。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(sessions, session_id=sid, duration_ms=100)
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{a}", headers=owned_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["script"]["same"] is True
    assert body["input_refs"] == {"added": [], "removed": []}
    assert body["artifacts"] == {"added": [], "removed": []}
    assert body["variables"] == {"added": [], "removed": [], "type_changed": []}
    assert body["packages"] == {"added": [], "removed": [], "version_changed": []}
    assert body["duration_ms"]["delta"] == 0


async def test_compare_tolerates_malformed_state_and_outputs(
    pyexec_env, owned_headers, new_session_id
):
    """畸形 state / outputs 条目逐条跳过（不冒充、不 500）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    a = await _add_run(
        sessions, session_id=sid,
        state="not-a-dict",
        outputs=[{"filename": None}, "garbage", {"no_filename_key": 1}],
    )
    b = await _add_run(
        sessions, session_id=sid,
        state={"introspected": True, "variables": ["garbage", {"no_name": 1}],
               "packages": [42, {"name": "pandas", "version": "2.0.0"}]},
        outputs=[{"filename": "b.csv"}],
    )
    resp = await client.get(RUNS.format(sid) + f"/{a}/compare/{b}", headers=owned_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["script"]["same"] is False
    assert body["variables"]["added"] == []
    assert {"name": "pandas", "version": "2.0.0"} in body["packages"]["added"]


async def test_compare_session_guard(pyexec_env, owned_headers, new_session_id):
    """跨会话 / 缺失 → 404。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other = new_session_id()
    await _make_session(sessions, sid)
    await _make_session(sessions, other)
    mine = await _add_run(sessions, session_id=sid)
    theirs = await _add_run(sessions, session_id=other)
    resp = await client.get(RUNS.format(sid) + f"/{mine}/compare/{theirs}", headers=owned_headers)
    assert resp.status_code == 404
    resp = await client.get(RUNS.format(sid) + f"/{mine}/compare/missing", headers=owned_headers)
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# WP4 回放：只读草稿（不建行、不执行）+ 来源标注
# ---------------------------------------------------------------------------


async def test_replay_script_path_run_carries_code(
    pyexec_env, owned_headers, new_session_id
):
    """script_path 运行 → 草稿带工作区脚本原文 + input_refs + 环境声明。"""
    import hashlib

    from app.services.python_exec.workspace import ensure_workspace

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    ws = ensure_workspace(sid)
    content = "print('replay me')\n"
    (ws / "job.py").write_text(content, encoding="utf-8")
    # 行上指纹 = 文件原始字节的 sha256（与执行面复核同口径）→ 未漂移。
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    run_id = await _add_run(
        sessions, session_id=sid,
        script_label="job.py",
        code_sha256=sha,
        input_refs=["ref:input/a.csv"],
        env_requirements=["pandas>=2.0"],
    )
    before = await _run_ids(sessions)
    resp = await client.post(RUNS.format(sid) + f"/{run_id}/replay", headers=owned_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == content
    assert body["code_available"] is True
    assert body["code_source"] == "workspace_script"
    assert body["script_path"] == "job.py"
    assert body["input_refs"] == ["ref:input/a.csv"]
    assert body["env_requirements"] == ["pandas>=2.0"]
    assert body["replay_of"] == run_id
    # 只读：回放不建行、不执行。
    assert await _run_ids(sessions) == before


async def test_replay_discloses_workspace_script_drift(
    pyexec_env, owned_headers, new_session_id
):
    """工作区脚本已漂移（指纹不符）→ code_source=drifted 如实披露。"""
    from app.services.python_exec.workspace import ensure_workspace

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    ws = ensure_workspace(sid)
    (ws / "drifted.py").write_text("print('changed after the run')\n", encoding="utf-8")
    run_id = await _add_run(
        sessions, session_id=sid,
        script_label="drifted.py",
        code_sha256="ab" * 32,  # 与当前文件不符（运行后被改过）
    )
    resp = await client.post(RUNS.format(sid) + f"/{run_id}/replay", headers=owned_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code_available"] is True
    assert body["code_source"] == "workspace_script_drifted"


async def test_replay_inline_run_honest_absence(
    pyexec_env, owned_headers, new_session_id
):
    """inline 运行 → code_available=false（代码不落库口径）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    run_id = await _add_run(sessions, session_id=sid, script_label="<inline>")
    resp = await client.post(RUNS.format(sid) + f"/{run_id}/replay", headers=owned_headers)
    body = resp.json()
    assert body["code"] is None
    assert body["code_available"] is False
    assert body["code_source"] == "inline_unretained"


async def test_replay_missing_workspace_script_disclosed(
    pyexec_env, owned_headers, new_session_id
):
    """script_path 但工作区文件已删 → typed 缺席（不伪造代码）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    run_id = await _add_run(sessions, session_id=sid, script_label="gone.py")
    resp = await client.post(RUNS.format(sid) + f"/{run_id}/replay", headers=owned_headers)
    body = resp.json()
    assert body["code_available"] is False
    assert body["code_source"] == "workspace_script_missing"


async def test_replay_session_guard(pyexec_env, owned_headers, new_session_id):
    """跨会话回放 → 404。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other = new_session_id()
    await _make_session(sessions, sid)
    await _make_session(sessions, other)
    theirs = await _add_run(sessions, session_id=other)
    resp = await client.post(RUNS.format(sid) + f"/{theirs}/replay", headers=owned_headers)
    assert resp.status_code == 404


async def test_replay_of_marks_source_run(
    pyexec_env, owned_headers, mock_runner, new_session_id
):
    """replay_of 提交 → 新行 replay_of_run_id 回指来源；detail 可见。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    source = await _add_run(sessions, session_id=sid)
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "print(1)", "replay_of": source},
    )
    assert resp.status_code == 200, resp.text
    new_id = resp.json()["run_id"]
    detail = await client.get(RUNS.format(sid) + f"/{new_id}", headers=owned_headers)
    assert detail.json()["replay_of_run_id"] == source


async def test_replay_of_reference_validated(
    pyexec_env, owned_headers, new_session_id
):
    """replay_of 指向不存在的运行 → 404 typed。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": "print(1)", "replay_of": "no-such-run"},
    )
    assert resp.status_code == 404
    assert "PYTHON_REPLAY_SOURCE_NOT_FOUND" in resp.text


# ---------------------------------------------------------------------------
# WP5 依赖图 preview（只读，不落库）
# ---------------------------------------------------------------------------


async def test_workflow_preview_nodes_edges_and_variable_labels(
    pyexec_env, owned_headers, new_session_id
):
    """步骤节点（note 跳过）+ 依赖边（带变量名）；与另存工作流同推导。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(
        RUNS.format(sid).replace("/runs", "/workflow") + "/preview",
        headers=owned_headers,
        json={"cells": [
            {"kind": "note", "code": "说明块"},
            {"kind": "code", "code": "df = load()"},
            {"kind": "code", "code": "out = df.dropna()"},
            {"kind": "code", "code": "print('standalone')"},
        ]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [n["step_id"] for n in body["nodes"]] == ["step_1", "step_2", "step_3"]
    edge = next(e for e in body["edges"] if e["to_step"] == "step_2")
    assert edge == {"from_step": "step_1", "to_step": "step_2", "variables": ["df"]}


async def test_workflow_preview_empty_flow_typed_400(
    pyexec_env, owned_headers, new_session_id
):
    """纯说明块 → 400（与另存工作流同语义）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(
        RUNS.format(sid).replace("/runs", "/workflow") + "/preview",
        headers=owned_headers,
        json={"cells": [{"kind": "note", "code": "x"}]},
    )
    assert resp.status_code == 400


async def test_workflow_preview_does_not_persist(
    pyexec_env, owned_headers, new_session_id, monkeypatch
):
    """preview 是只读投影：不触达 save_workflow（不建工作流）。"""
    from app.services.project_service import ProjectService

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)

    def _boom(*args, **kwargs):
        raise AssertionError("preview must not persist workflows")

    monkeypatch.setattr(ProjectService, "save_workflow", _boom)
    resp = await client.post(
        RUNS.format(sid).replace("/runs", "/workflow") + "/preview",
        headers=owned_headers,
        json={"cells": [{"kind": "code", "code": "x = 1"}]},
    )
    assert resp.status_code == 200
