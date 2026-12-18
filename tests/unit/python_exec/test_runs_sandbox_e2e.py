"""WP2 产物入库与上图 —— 真实沙箱冒烟（≤5 条串行；ADR-0345）。

验证完整链：run → collect_and_register_outputs 登记（export_storage +
artifact_registry 血缘 + GeoJSON 会话 ref）→ outputs 端点投影 →
公开错误脱敏。
"""
from __future__ import annotations


import pytest

from app.services.session_data import session_data_manager

RUNS = "/api/v1/sessions/{}/python/runs"

_FC = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": "p0"},
         "geometry": {"type": "Point", "coordinates": [115.0, 38.0]}},
        {"type": "Feature", "properties": {"name": "p1"},
         "geometry": {"type": "Point", "coordinates": [115.1, 38.0]}},
        {"type": "Feature", "properties": {"name": "q0"},
         "geometry": {"type": "Point", "coordinates": [116.0, 38.5]}},
        {"type": "Feature", "properties": {"name": "q1"},
         "geometry": {"type": "Point", "coordinates": [116.1, 38.5]}},
    ],
}


def _conv(sid, user_id=None, owner_token=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id, owner_token=owner_token)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


@pytest.fixture
def _clean_session_store():
    yield
    session_data_manager._store.clear()


async def test_csv_geojson_artifacts_registered_end_to_end(
    pyexec_env, owned_headers, new_session_id, _clean_session_store
):
    """真实沙箱：CSV + 合法 GeoJSON 输出 → artifacts 入库 + GeoJSON 会话 ref 回读。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    ref = await session_data_manager.store(sid, _FC, prefix="geojson")
    code = (
        "import csv, json, glob\n"
        "with open('result.csv', 'w', newline='', encoding='utf-8') as f:\n"
        "    w = csv.writer(f)\n"
        "    w.writerow(['name', 'score'])\n"
        "    w.writerow(['a', 90])\n"
        "src = glob.glob('_inputs/*.geojson')[0]\n"
        "fc = json.load(open(src, encoding='utf-8'))\n"
        "fc['features'] = [ft for ft in fc['features'] if ft['properties']['name'].startswith('p')]\n"
        "with open('stations.geojson', 'w', encoding='utf-8') as f:\n"
        "    json.dump(fc, f)\n"
        "print('done')\n"
    )
    try:
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": code, "input_refs": [ref]})
        body = resp.json()
        assert body["status"] == "succeeded", body
        # 产物入库：两个产物各有 download_url + ref_id（generated_files 血缘 ref:export/*）
        by_name = {a["workspace_path"]: a for a in body["artifacts"]}
        assert "result.csv" in by_name and "stations.geojson" in by_name
        for art in body["artifacts"]:
            assert art["ref_id"].startswith("ref:export/")
            assert art["download_url"].startswith("/api/v1/export/download/")
            assert art["bytes"] > 0
        # GeoJSON 产物 → 会话空间 ref（上图接线）
        assert body["geojson_refs"], "geojson output should register a session ref"
        geo_ref = body["geojson_refs"][0]
        payload = await session_data_manager.get(sid, geo_ref)
        assert payload["type"] == "FeatureCollection"
        assert len(payload["features"]) == 2
        # outputs 端点投影一致
        outs = await client.get(RUNS.format(sid) + "/" + body["run_id"] + "/outputs",
                                headers=owned_headers)
        assert outs.status_code == 200
        assert {a["filename"] for a in outs.json()["artifacts"]} == {
            a["filename"] for a in body["artifacts"]}
        # 血缘：artifact_registry 已按 producer_tool=execute_python 登记
        from app.services import artifact_registry
        records = await artifact_registry.list_artifacts(sid)
        ref_ids = {r.artifact_id for r in records}
        assert {a["ref_id"] for a in body["artifacts"]} <= ref_ids
    finally:
        session_data_manager._store.pop(sid, None)


async def test_public_error_sanitized_and_persisted(
    pyexec_env, owned_headers, new_session_id
):
    """真实沙箱：运行报错 → 脱敏错误入库（无 DATA_DIR 绝对路径泄漏）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    code = "raise ValueError('boom-secret-marker')\n"
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": code})
    body = resp.json()
    assert body["status"] == "failed"
    assert "boom-secret-marker" in (body["error_message"] or "")
    detail = await client.get(RUNS.format(sid) + "/" + body["run_id"], headers=owned_headers)
    stored_err = detail.json()["error_message"] or ""
    assert "boom-secret-marker" in stored_err
    assert str(pyexec_env[2].url) not in stored_err
    # sqlite tmp 目录绝不进错误文本（_sanitize_public_error 同源脱敏）
    import tempfile as _tf

    assert _tf.gettempdir() not in stored_err


async def test_stdout_persisted_bounded(
    pyexec_env, owned_headers, new_session_id
):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "print('stdout-marker-12345')"})
    body = resp.json()
    assert body["status"] == "succeeded"
    assert "stdout-marker-12345" in body["stdout"]
    detail = await client.get(RUNS.format(sid) + "/" + body["run_id"], headers=owned_headers)
    assert "stdout-marker-12345" in (detail.json()["stdout_summary"] or "")


async def test_timeout_run_marks_timeout_status(
    pyexec_env, owned_headers, new_session_id
):
    """真实沙箱：timeout_s=1 + 死循环 → status=timeout（沙箱墙钟上限生效）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "while True: pass\n", "timeout_s": 1})
    body = resp.json()
    assert body["status"] == "timeout"
    assert body["timed_out"] is True
    assert body["error_code"] == "PYTHON_TIMEOUT"


async def test_cancel_interrupts_real_process_and_keeps_partial_output(
    pyexec_env, owned_headers, new_session_id
):
    """真实沙箱（ADR-0348 WP2）：cancel 中断已开跑进程树 → cancelled +
    部分输出摘要保留；耗时贴纸（上限 CANCEL_REAP_WAIT_S 内）。"""
    import asyncio
    import time

    from sqlalchemy import select

    from app.models.python_exec_run import PythonExecRun
    from app.services.python_exec import executor

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    code = (
        "import subprocess, sys, pathlib, time, threading\n"
        "stop = threading.Event()\n"
        "def spawn():\n"
        "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)\n"
        "    pathlib.Path('child.pid').write_text(str(child.pid))\n"
        "    stop.wait(30)\n"
        "thread = threading.Thread(target=spawn)\n"
        "thread.start()\n"
        "for i in range(200):\n"
        "    print(f'tick-{i}', flush=True)\n"
        "    time.sleep(0.05)\n"
    )
    run_task = asyncio.create_task(client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": code, "timeout_s": 60}))
    # 等行落 running（进程已开跑）并产出若干 tick。
    run_id = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        async with sessions() as db:
            row = (await db.execute(
                select(PythonExecRun).where(
                    PythonExecRun.session_id == sid, PythonExecRun.status == "running")
            )).scalars().first()
        if row is not None:
            run_id = str(row.id)
            break
        await asyncio.sleep(0.05)
    assert run_id is not None, "run row never reached running"
    await asyncio.sleep(0.6)  # 让子进程先打印若干 tick（部分输出有内容）

    t0 = time.monotonic()
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel",
                               headers=owned_headers)
    elapsed = time.monotonic() - t0
    print(f"CANCEL_ELAPSED_MS={elapsed * 1000:.1f}")
    # 贴耗时：中断上限（kill 2s + drain 2s + 端点轮询窗口）内落 cancelled。
    assert elapsed < executor.CANCEL_REAP_WAIT_S, f"cancel took {elapsed:.2f}s"
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"

    run_resp = await asyncio.wait_for(run_task, timeout=15)
    assert run_resp.json()["status"] == "cancelled"
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    row_json = detail.json()
    assert row_json["status"] == "cancelled"
    # 部分输出摘要保留（子进程被 SIGKILL 前已打印的 tick）。
    assert "tick-" in (row_json["stdout_summary"] or "")
    assert row_json["error_code"] == "PYTHON_RUN_CANCELLED"
    # P1-6：用户 setsid 逃逸的后代也必须被补杀/复核，不能只回收直接子进程。
    from app.services.python_exec.runner import _pid_exists
    from app.services.python_exec.workspace import get_workspace_root

    child_pid = int((get_workspace_root(sid) / "child.pid").read_text(encoding="utf-8"))
    await asyncio.sleep(0.1)
    assert not _pid_exists(child_pid), f"escaped descendant {child_pid} survived cancel"


async def test_state_introspection_never_calls_user_len(
    pyexec_env, owned_headers, new_session_id
):
    """真实沙箱：状态内省不调用用户子类 __len__（避免执行任意代码）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    code = (
        "class Evil:\n"
        "    def __len__(self):\n"
        "        raise RuntimeError('USER_LEN_CALLED')\n"
        "    def __sizeof__(self):\n"
        "        raise RuntimeError('USER_SIZEOF_CALLED')\n"
        "class EvilMeta(type):\n"
        "    def __getattribute__(cls, name):\n"
        "        if name == '__name__':\n"
        "            raise RuntimeError('META_NAME_CALLED')\n"
        "        return super().__getattribute__(name)\n"
        "class EvilNamed(metaclass=EvilMeta):\n"
        "    pass\n"
        "x = Evil()\n"
        "y = EvilNamed()\n"
        "class EvilClass:\n"
        "    def __getattribute__(self, name):\n"
        "        if name == '__class__':\n"
        "            raise RuntimeError('CLASS_HOOK_CALLED')\n"
        "        return super().__getattribute__(name)\n"
        "z = EvilClass()\n"
        "class EvilEq:\n"
        "    def __eq__(self, other):\n"
        "        pathlib.Path('stdlib_eq_called.txt').write_text('called')\n"
        "        return False\n"
        "import sys\n"
        "sys.stdlib_module_names = [EvilEq()]\n"
        "globals()[1] = 'non-string-key'\n"
    )
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": code})
    assert resp.json()["status"] == "succeeded", resp.text
    run_id = resp.json()["run_id"]
    state = await client.get(RUNS.format(sid) + "/" + run_id + "/state", headers=owned_headers)
    body = state.json()
    assert body["available"] is True
    evil = next(v for v in body["variables"] if v["name"] == "x")
    assert evil["type"] == "Evil"
    # __len__ 未被调用（否则沙箱会失败或 state 内省被污染）。
    assert "USER_LEN_CALLED" not in (state.text or "")
    assert "USER_SIZEOF_CALLED" not in (state.text or "")
    assert "META_NAME_CALLED" not in (state.text or "")
    assert "CLASS_HOOK_CALLED" not in (state.text or "")
    from app.services.python_exec.workspace import get_workspace_root

    assert not (get_workspace_root(sid) / "stdlib_eq_called.txt").exists()
