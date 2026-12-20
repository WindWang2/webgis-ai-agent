"""ADR-0354 WP5 —— 产物直接出版（转发既有出版链；不新建第二套流程）。

真实链面：plan_publication_from_session → create_draft（产物登记与血缘）
→ publish_blockers 快速门 → durable job 提交（monkeypatch 边界）→
artifact_registry 血缘补边（artifact_dependency_report 可查）。
typed 边界：run 未成功 / ref 不在 outputs / 无 GeoJSON / 未确认 /
license 缺失 / 既有 spec 未含图层 / 可投影门（fresh 与既有 spec 两条
路径的源 ref 失效 → 422 source_data_unavailable，不建任务、不残留 spec）。
"""
from __future__ import annotations

import asyncio
import json
import uuid

from sqlalchemy import select

from app.services.python_exec import publish as publish_service

RUNS = "/api/v1/sessions/{}/python/runs"
PUBLISH = "/api/v1/sessions/{}/python/runs/{}/publish"

HEADERS = {"X-Test-User": "alice"}

_FC = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": "a", "score": 42},
         "geometry": {"type": "Point", "coordinates": [115.0, 38.0]}},
        {"type": "Feature", "properties": {"name": "b", "score": 87},
         "geometry": {"type": "Point", "coordinates": [115.1, 38.1]}},
    ],
}


async def _make_session(sessions, sid):
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))


async def _seed_succeeded_run(sessions, sid, *, artifact, extra_artifacts=()):
    """直插一行 succeeded 运行（outputs 冻结快照含目标产物）。"""
    run_id = f"run-{uuid.uuid4().hex[:10]}"
    artifacts = [artifact, *extra_artifacts]
    async with sessions() as db:
        from app.models.python_exec_run import PythonExecRun

        db.add(PythonExecRun(
            id=run_id,
            session_id=sid,
            status="succeeded",
            mode="sync",
            script_label="<inline>",
            code_sha256="a" * 64,
            code_bytes=42,
            outputs=[a.to_dict() for a in artifacts],
            geojson_refs=[a.geojson_ref for a in artifacts if a.geojson_ref] or None,
        ))
        await db.commit()
    return run_id


def _artifact(**overrides):
    from app.services.python_exec.models import ExportedArtifact

    defaults = dict(
        workspace_path="out/stations.geojson",
        filename="pyexec_stations.geojson",
        ref_id="ref:export/pyexec_stations.geojson",
        download_url="/api/v1/export/download/pyexec_stations.geojson",
        media_type="application/geo+json; charset=utf-8",
        bytes=512,
        geojson_ref=None,
    )
    defaults.update(overrides)
    return ExportedArtifact(**defaults)


async def _store_geojson(sid) -> str:
    from app.services.session_data import session_data_manager

    ref = await session_data_manager.store(sid, json.loads(json.dumps(_FC)), prefix="geojson")
    assert ref and ref.startswith("ref:")
    return ref


def _stub_job_submission(monkeypatch):
    jobs: list[dict] = []

    async def _fake_submit(*, publication_id, title, session_id):
        jobs.append({"publication_id": publication_id, "title": title, "session_id": session_id})
        return {"job_id": 4242, "status": "submitted", "task_type": "publication_publish"}

    monkeypatch.setattr(publish_service, "_submit_publish_job", _fake_submit)
    return jobs


# ── 正链 ─────────────────────────────────────────────────────────────


async def test_publish_fresh_session_end_to_end(pyexec_env, new_session_id, monkeypatch):
    """fresh 会话全链：最小 spec 落盘 → 草稿 + durable job → 血缘边可查。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)

    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "站点评分图", "confirm": True,
              "license": "CC-BY-4.0"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"] == run_id and body["ref_id"] == artifact.ref_id
    assert body["title"] == "站点评分图"
    assert body["status"] == "draft"
    assert body["publication_id"]
    # durable job 提交边界被真实调用（publication_id 透传）。
    assert len(jobs) == 1 and jobs[0]["publication_id"] == body["publication_id"]
    assert jobs[0]["session_id"] == sid
    # 最小 spec 已落盘且 source 引用 geojson ref。
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    spec = await mapspec_store.get_mapspec(sid)
    assert spec is not None
    src = next(iter(spec["sources"].values()))
    assert src["type"] == "geojson" and src["ref_id"] == geojson_ref
    # 血缘边（artifact_dependency_report 的 oracle）：
    # publication:{id} 记录在案，inputs = [导出 ref, geojson ref]，
    # 且消费者图把导出 ref 指向出版物。
    from app.services import artifact_registry

    report = await artifact_registry.artifact_dependency_report(sid)
    artifacts_by_id = {a["artifact_id"]: a for a in report["artifacts"]}
    pub_entry = artifacts_by_id.get(f"publication:{body['publication_id']}")
    assert pub_entry is not None
    assert pub_entry["type"] == "map_publication"
    assert set(pub_entry["inputs"]) == {artifact.ref_id, geojson_ref}
    assert pub_entry["tool"] == "python_workbench_publish"


async def test_publish_persists_publication_row(pyexec_env, new_session_id, monkeypatch):
    """草稿行真实落库（map_publications），version=1，快照含图层。"""
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "t", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 200
    pub_id = resp.json()["publication_id"]
    async with sessions() as db:
        row = await db.get(MapPublication, pub_id)
        assert row is not None
        assert row.version == 1
        assert row.session_id == sid
        assert row.status == "draft"
        snapshot = row.snapshot or {}
        assert len(snapshot.get("layers") or []) >= 1


# ── typed 边界 ───────────────────────────────────────────────────────


async def test_publish_ref_not_in_run_outputs_404(pyexec_env, new_session_id, monkeypatch):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": "ref:export/not-this-run.csv", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"]["reason"] == "artifact_not_found"


async def test_publish_run_not_succeeded_422(pyexec_env, new_session_id, monkeypatch):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    async with sessions() as db:
        from app.models.python_exec_run import PythonExecRun

        row = await db.get(PythonExecRun, run_id)
        row.status = "failed"
        await db.commit()
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["reason"] == "run_not_succeeded"


async def test_publish_non_geojson_artifact_unsupported_422(pyexec_env, new_session_id, monkeypatch):
    """表格产物（无 geojson_ref）→ 422 诚实边界（入口存在但链路诚实）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    artifact = _artifact(geojson_ref=None)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["reason"] == "PYTHON_PUBLISH_UNSUPPORTED_KIND"


async def test_publish_requires_explicit_confirm(pyexec_env, new_session_id, monkeypatch):
    """confirm=false → 400（无任何副作用：spec 不创建）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": False, "license": "MIT"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["reason"] == "confirmation_required"
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    assert await mapspec_store.get_mapspec(sid) is None


async def test_publish_license_missing_blocked_422(pyexec_env, new_session_id, monkeypatch):
    """license 缺失 → 422（与地图出版同门；先于任何副作用）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": True},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["reason"] == "license_unknown"
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    assert await mapspec_store.get_mapspec(sid) is None


async def test_publish_existing_spec_without_layer_422(pyexec_env, new_session_id, monkeypatch):
    """已有引擎管理的 spec 未含该图层 → 422 引导走制图面板（不原地写 spec）。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _stub_job_submission(monkeypatch)
    # 预置一个不含该 ref 的既有 spec。
    await mapspec_store.save_mapspec(sid, {
        "version": "2",
        "sources": {"src-other": {"type": "geojson", "ref_id": "ref:geojson-other"}},
        "layers": [{"id": "lyr-other", "name": "o", "source": "src-other",
                    "type": "circle", "visible": True}],
    })
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["reason"] == "PYTHON_PUBLISH_REQUIRES_MAP_LAYER"
    # 既有 spec 未被改写。
    spec = await mapspec_store.get_mapspec(sid)
    assert "src-pyexec-" not in "".join(spec.get("sources", {}).keys())


async def test_publish_fresh_session_unresolvable_ref_422_no_residual_spec(
    pyexec_env, new_session_id, monkeypatch
):
    """review P1-3：fresh 会话的产物 ref 已失效 → 先只读核实再落盘 ——
    typed 422（不提交注定失败的出版任务）且**不残留最小 spec**。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    artifact = _artifact(geojson_ref="ref:geojson-vanished-xyz")
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "t", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "source_data_unavailable"
    assert await mapspec_store.get_mapspec(sid) is None  # 未落盘
    assert jobs == []  # 未提交出版任务


async def test_publish_existing_spec_unprojectable_layer_422(
    pyexec_env, new_session_id, monkeypatch
):
    """review P1-3：既有 spec 含该图层但源 ref 不可用 → 本入口跳过 preview，
    以 plan 的 publishable 位为门 —— 软阻断（源数据不可用）在此升级 422，
    零可投影层的出版不受理（不冒充成功响应）。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    dead_ref = "ref:geojson-vanished-abc"
    artifact = _artifact(geojson_ref=dead_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    await mapspec_store.save_mapspec(sid, {
        "version": "2",
        "sources": {"src-dead": {"type": "geojson", "ref_id": dead_ref}},
        "layers": [{"id": "lyr-dead", "name": "d", "source": "src-dead",
                    "type": "circle", "visible": True}],
    })
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "t", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "source_data_unavailable"
    assert jobs == []


async def test_publish_existing_spec_with_other_projectable_layers_422(
    pyexec_env, new_session_id, monkeypatch
):
    """review N1（精确范围门）：既有 spec 还有**其他**可投影图层时，出版范围
    会超出所选产物（整张图被出版，却用这一个产物的标题 / 许可）—— 本入口
    没有预览，typed 422 引导到地图出版面板选范围。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    other_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    await mapspec_store.save_mapspec(sid, {
        "version": "2",
        "sources": {
            "src-a": {"type": "geojson", "ref_id": geojson_ref},
            "src-b": {"type": "geojson", "ref_id": other_ref},
        },
        "layers": [
            {"id": "lyr-a", "name": "a", "source": "src-a", "type": "circle", "visible": True},
            {"id": "lyr-b", "name": "b", "source": "src-b", "type": "circle", "visible": True},
        ],
    })
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "只出版 a", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS"
    assert jobs == []


async def test_publish_selected_layer_unprojectable_is_422_even_if_others_project(
    pyexec_env, new_session_id, monkeypatch
):
    """review N1：所选层源 ref 失效而**其他层**可投影时，``plan.publishable``
    对全部层求 any 仍为 True —— 旧门会创建一份**不含该产物**的出版物却
    返回成功。精确门以所选层自身的 blocker 拒绝。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    dead_ref = "ref:geojson-vanished-abc"
    live_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=dead_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    await mapspec_store.save_mapspec(sid, {
        "version": "2",
        "sources": {
            "src-dead": {"type": "geojson", "ref_id": dead_ref},
            "src-live": {"type": "geojson", "ref_id": live_ref},
        },
        "layers": [
            {"id": "lyr-dead", "name": "d", "source": "src-dead", "type": "circle", "visible": True},
            {"id": "lyr-live", "name": "l", "source": "src-live", "type": "circle", "visible": True},
        ],
    })
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "t", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "source_data_unavailable"
    assert jobs == []


async def test_publish_fresh_session_preflights_snapshot_budget_no_residual_spec(
    pyexec_env, new_session_id, monkeypatch
):
    """review N5：建草稿内才抛的硬阻断（物化总字节超预算）被离线预演前移到
    落盘之前 —— 422 且**不残留最小 spec**、不建草稿。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store
    from app.services.publication import service as pub_service
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    monkeypatch.setattr(pub_service, "PUBLICATION_TOTAL_BUDGET_BYTES", 1)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "t", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "snapshot_budget_exceeded"
    assert await mapspec_store.get_mapspec(sid) is None  # 未落盘
    async with sessions() as db:
        rows = (await db.execute(
            select(MapPublication).where(MapPublication.session_id == sid)
        )).scalars().all()
        assert rows == []  # 未建草稿
    assert jobs == []


async def test_publish_concurrent_different_refs_never_cross_publish(
    pyexec_env, new_session_id, monkeypatch
):
    """并发出版同一运行的两个 GeoJSON（fresh 会话、不同 ref）：后到者进门时
    以 store 为准重判 —— 找不到自己的图层 → 422（与顺序提交同一语义），
    绝不出现「后写者覆盖最小 spec，先到请求以自己的标题 / 许可出版对方
    数据」（会话内互斥让「落盘 → 复核 → 建草稿」原子）。"""
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    ref_a = await _store_geojson(sid)
    ref_b = await _store_geojson(sid)
    art_a = _artifact(geojson_ref=ref_a)
    art_b = _artifact(
        geojson_ref=ref_b, workspace_path="out/other.geojson", filename="pyexec_other.geojson",
        ref_id="ref:export/pyexec_other.geojson",
        download_url="/api/v1/export/download/pyexec_other.geojson",
    )
    run_id = await _seed_succeeded_run(sessions, sid, artifact=art_a, extra_artifacts=[art_b])
    jobs = _stub_job_submission(monkeypatch)
    own_layer = {
        art_a.ref_id: publish_service._minimal_spec(ref_a, title="x")["layers"][0]["id"],
        art_b.ref_id: publish_service._minimal_spec(ref_b, title="x")["layers"][0]["id"],
    }
    r1, r2 = await asyncio.gather(
        client.post(PUBLISH.format(sid, run_id), headers=HEADERS,
                    json={"ref_id": art_a.ref_id, "title": "A 的标题", "confirm": True, "license": "MIT"}),
        client.post(PUBLISH.format(sid, run_id), headers=HEADERS,
                    json={"ref_id": art_b.ref_id, "title": "B 的标题", "confirm": True, "license": "MIT"}),
    )
    succeeded = [(ref, resp) for ref, resp in ((art_a.ref_id, r1), (art_b.ref_id, r2))
                 if resp.status_code == 200]
    rejected = [resp for resp in (r1, r2) if resp.status_code != 200]
    assert len(succeeded) == 1, (r1.text, r2.text)  # 恰一个成功
    assert len(rejected) == 1 and rejected[0].status_code == 422
    assert rejected[0].json()["detail"]["reason"] == "PYTHON_PUBLISH_REQUIRES_MAP_LAYER"
    assert len(jobs) == 1
    for ref, resp in succeeded:
        async with sessions() as db:
            row = await db.get(MapPublication, resp.json()["publication_id"])
        published_layers = [layer["layer_id"] for layer in (row.snapshot or {}).get("layers", [])]
        assert published_layers == [own_layer[ref]]  # 只物化自己的数据
        assert row.title == resp.json()["title"]


async def test_publish_verifies_scope_after_draft_when_spec_changes_mid_flight(
    pyexec_env, new_session_id, monkeypatch
):
    """review R3-1：精确门与建草稿之间 spec 仍可能被改（agent 加图层）——
    ``create_draft`` 内部重读 store。提交任务（首个对外副作用）之前核对
    「快照层 == 所选层」：不一致 422，只留一个私有草稿、不提交出版任务。"""
    from app.models.map_publication import MapPublication
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store
    from app.services.publication import service as pub_service

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid)
    other_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    original_create_draft = pub_service.create_draft

    async def create_draft_after_spec_change(db, **kwargs):
        # 门已过、建草稿之前：会话 spec 被（agent）加了一个可投影图层。
        spec = await mapspec_store.get_mapspec(sid)
        spec["sources"]["src-b"] = {"type": "geojson", "ref_id": other_ref}
        spec["layers"].append(
            {"id": "lyr-b", "name": "b", "source": "src-b", "type": "circle", "visible": True}
        )
        await mapspec_store.save_mapspec(sid, spec)
        return await original_create_draft(db, **kwargs)

    monkeypatch.setattr(pub_service, "create_draft", create_draft_after_spec_change)
    resp = await client.post(
        PUBLISH.format(sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "title": "只出版 a", "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS"
    assert jobs == []  # 未提交出版任务（无对外副作用）
    async with sessions() as db:
        drafts = (await db.execute(
            select(MapPublication).where(MapPublication.session_id == sid)
        )).scalars().all()
        assert len(drafts) == 1 and drafts[0].status == "draft"  # 只留私有草稿


async def test_publish_cross_session_not_visible(pyexec_env, new_session_id):
    """跨会话 run 不可见（require_owned_session + get_run_row 会话域）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other_sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions.begin() as db:
        from app.models.db_model import Conversation

        db.add(Conversation(id=other_sid, user_id="bob"))
    geojson_ref = await _store_geojson(sid)
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    resp = await client.post(
        PUBLISH.format(other_sid, run_id), headers=HEADERS,
        json={"ref_id": artifact.ref_id, "confirm": True, "license": "MIT"},
    )
    assert resp.status_code == 404
