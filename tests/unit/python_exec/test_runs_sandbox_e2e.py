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
