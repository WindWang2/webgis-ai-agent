"""WP3 输入引用 —— ref 透传 stage_inputs、拒绝未知 / 不可用 ref、
_staged_inputs 沙箱可达、manifest 落盘（真实 staging，无沙箱 spawn）。
"""
from __future__ import annotations

import json


from app.services.session_data import session_data_manager

RUNS = "/api/v1/sessions/{}/python/runs"

_FC = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": "a"},
         "geometry": {"type": "Point", "coordinates": [115.0, 38.0]}},
    ],
}


def _conv(sid, user_id=None, owner_token=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id, owner_token=owner_token)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


async def test_unknown_ref_fails_run_with_input_ref_not_found(pyexec_env, owned_headers, new_session_id):
    """未知 ref → 真实 staging 拒绝（INPUT_REF_NOT_FOUND），运行收口 failed。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "pass", "input_refs": ["ref:does-not-exist"]})
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "INPUT_REF_NOT_FOUND"
    detail = await client.get(RUNS.format(sid) + "/" + body["run_id"], headers=owned_headers)
    assert detail.json()["error_code"] == "INPUT_REF_NOT_FOUND"


async def test_upload_ref_invalid_format_rejected(pyexec_env, owned_headers, new_session_id):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "pass", "input_refs": ["upload:not-a-number"]})
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "UPLOAD_NOT_FOUND"


async def test_upload_ref_not_in_session_rejected(pyexec_env, owned_headers, new_session_id):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "pass", "input_refs": ["upload:999999"]})
    body = resp.json()
    assert body["error_code"] == "UPLOAD_NOT_FOUND"


async def test_unavailable_ref_rejected(pyexec_env, owned_headers, new_session_id):
    """redis-unavailable 哨兵 ref 显式拒绝（不静默放行）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "pass", "input_refs": ["ref:redis-unavailable-x"]})
    body = resp.json()
    assert body["error_code"] == "INPUT_REF_NOT_FOUND"


async def test_empty_input_refs_no_staging_error(pyexec_env, owned_headers, new_session_id):
    """input_refs 缺省 / 空表 → 不触发 staging（走无输入路径）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers,
                             json={"code": "pass", "input_refs": []})
    assert resp.json()["status"] == "succeeded"


async def test_session_ref_staged_into_inputs_manifest(pyexec_env, owned_headers, new_session_id):
    """会话 ref 经 stage_inputs 序列化为 _inputs/*.geojson + manifest.json（服务级）。"""
    sid = new_session_id()
    from app.services.python_exec.models import PythonExecLimits
    from app.services.python_exec.staging import stage_inputs
    from app.services.python_exec.workspace import ensure_workspace

    ref = await session_data_manager.store(sid, _FC, prefix="geojson")
    try:
        root = ensure_workspace(sid)
        staged = await stage_inputs(sid, root, [ref], PythonExecLimits())
        assert len(staged) == 1
        assert staged[0].source_kind == "session_ref"
        assert staged[0].format == "geojson"
        staged_file = root / staged[0].relative_path
        assert staged_file.is_file()
        parsed = json.loads(staged_file.read_text(encoding="utf-8"))
        assert parsed["type"] == "FeatureCollection"
        manifest = json.loads((root / "_inputs/manifest.json").read_text(encoding="utf-8"))
        assert ref in manifest["inputs"]
    finally:
        session_data_manager._store.pop(sid, None)


async def test_staged_inputs_reachable_in_sandbox(pyexec_env, owned_headers, new_session_id):
    """真实沙箱一次：ref 暂存后代码可从 _inputs/ 读到文件（1 条沙箱冒烟）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    ref = await session_data_manager.store(sid, _FC, prefix="geojson")
    code = (
        "import json, glob\n"
        "files = glob.glob('_inputs/*.geojson')\n"
        "assert files, 'no staged input'\n"
        "data = json.load(open(files[0], encoding='utf-8'))\n"
        "print('features=', len(data['features']))\n"
    )
    try:
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": code, "input_refs": [ref]})
        body = resp.json()
        assert body["status"] == "succeeded", body
        assert "features= 1" in body["stdout"]
        staged = body["staged_inputs"]
        assert staged and staged[0]["ref_id"] == ref
    finally:
        session_data_manager._store.pop(sid, None)
