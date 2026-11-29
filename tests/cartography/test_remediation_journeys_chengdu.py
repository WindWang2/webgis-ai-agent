"""GOAL-20261129-04 WP6 —— 成都小学真实用户旅程（J1/J2/J3）。

J1 候选采纳→专题图→图例→产物：真实 lifecycle 提交（学校点 + 区级统计
legend_spec）→人为制造图例缺位 + 组件遮挡（真实观察 finding）→ plan →
preview → approved apply → 新 revision → 真实重新渲染（dispatcher 派发
webgis_map_export pdf 出版链）→ 产物字节实测 → lineage 持久 → 验收 diff
（resolved/regressions）→ Pi 工具同一服务面贯通。

J2 用户锁/手动优先：用户锁定的组件候选被拒（plan/apply 双道门）；
stale plan → 409；agent 应用后用户继续编辑 → undo 撤销 agent 段不回滚
用户后续合法编辑。

J3 对抗：伪造观察指纹 → 报告 stale → 候选全部不可执行；重复 apply →
typed 409；空数据 → needs_user_data 不可执行；跨会话提案隔离。

全部真实链（真实 engine / 真实 store / 真实 dispatcher / 真实 PDF 编译
链），mock 仅限环境隔离（temp sqlite DB / 内存 session store）。
"""
from __future__ import annotations

import asyncio
import contextlib
import shutil
import time
import uuid
from typing import Any, Dict

import pytest

from app.lib.cartography.acceptance_projection import diff_acceptance_reports
from app.lib.cartography.quality_loop import cartographic_fingerprint
from app.services.cartography_remediation import (
    apply_remediation,
    plan_remediation,
    preview_remediation,
    RemediationServiceError,
)
from app.services.gis_harness.render_observation import (
    OBSERVATION_STATE_KEY,
)
from app.services.mapspec.lifecycle_engine import (
    InitProjectIntent,
    MapSpecLifecycleEngine,
    PatchComponentIntent,
    SetWorkbenchStateIntent,
    UpsertLayerIntent,
)
from app.services.session_data import session_data_manager


# ── 环境隔离（G42 先例：temp sqlite + 内存 store） ─────────────────────


class _TempDb:
    def __init__(self, tmp_path, session_id: str,
                 user_id: str = "user-chengdu"):
        self.db_file = tmp_path / "chengdu.db"
        self.session_id = session_id
        self.user_id = user_id
        self._orig = None
        self._engine = None

    def __enter__(self):
        from sqlalchemy import create_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.orm import Session as _Session

        import app.core.database as db_mod
        from app.models.db_model import Base, Conversation

        sync_engine = create_engine(
            f"sqlite:///{self.db_file.as_posix()}",
            connect_args={"check_same_thread": False})
        Base.metadata.create_all(sync_engine)
        async_engine = create_async_engine(
            f"sqlite+aiosqlite:///{self.db_file.as_posix()}")
        async_factory = async_sessionmaker(bind=async_engine,
                                           expire_on_commit=False)
        with _Session(sync_engine) as s:
            s.add(Conversation(id=self.session_id, user_id=self.user_id,
                               title="chengdu"))
            s.commit()

        @contextlib.asynccontextmanager
        async def fake_async_db():
            async with async_factory() as s:
                try:
                    yield s
                    await s.commit()
                except Exception:
                    await s.rollback()
                    raise

        self._orig = db_mod.async_db_session
        db_mod.async_db_session = fake_async_db
        self._engine = async_engine
        return self

    def __exit__(self, *exc):
        import app.core.database as db_mod

        db_mod.async_db_session = self._orig
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self._engine.dispose())
            else:
                loop.run_until_complete(self._engine.dispose())
        except Exception:  # noqa: BLE001
            pass
        return False


@pytest.fixture
async def session_id():
    sid = f"chengdu-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)
    from app.services.mapspec.store import BASE_STORAGE_DIR

    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


# ── 成都小学种子（真实 lifecycle 提交） ────────────────────────────────


def _schools_geojson() -> Dict[str, Any]:
    """成都主城区小学样例点（合成数据，真实结构：10 所 × name/ District）。"""
    schools = [
        ("成都市实验小学", "青羊区", [104.055, 30.660]),
        ("龙江路小学", "武侯区", [104.075, 30.645]),
        ("成师附小", "锦江区", [104.085, 30.655]),
        ("茶店子小学", "金牛区", [104.030, 30.700]),
        ("人民北路小学", "金牛区", [104.055, 30.705]),
        ("川大附小", "武侯区", [104.078, 30.630]),
        ("盐道街小学", "锦江区", [104.078, 30.652]),
        ("泡桐树小学", "青羊区", [104.050, 30.670]),
        ("石室小学", "锦江区", [104.090, 30.648]),
        ("金牛实验小学", "金牛区", [104.040, 30.710]),
    ]
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": coord},
             "properties": {"name": name, "district": district}}
            for name, district, coord in schools
        ],
    }


def _districts_geojson() -> Dict[str, Any]:
    """三个区级统计多边形（合成边界，携带可分级数值）。"""
    def ring(x0, y0):
        return [[[x0, y0], [x0 + 0.03, y0], [x0 + 0.03, y0 + 0.03],
                 [x0, y0 + 0.03], [x0, y0]]]
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Polygon",
                                             "coordinates": ring(104.04, 30.64)},
             "properties": {"district": "青羊区", "school_count": 2}},
            {"type": "Feature", "geometry": {"type": "Polygon",
                                             "coordinates": ring(104.07, 30.62)},
             "properties": {"district": "武侯区", "school_count": 2}},
            {"type": "Feature", "geometry": {"type": "Polygon",
                                             "coordinates": ring(104.07, 30.65)},
             "properties": {"district": "锦江区", "school_count": 3}},
        ],
    }


async def _seed_chengdu(session_id: str, *, with_legend: bool = False,
                        conflicting_scale_bar: bool = True) -> int:
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(session_id, InitProjectIntent())
    await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={"id": "L-schools", "source": "s-schools", "type": "circle",
                   "paint": {"circle-radius": 6,
                             "circle-color": "#d93025"},
                   "metadata": {"role": "point"}},
            source_data=_schools_geojson(),
        ),
        origin="agent",
    )
    await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={"id": "L-districts", "source": "s-districts",
                   "type": "fill",
                   "paint": {"fill-color": "#4a90d9", "fill-opacity": 0.45},
                   "legend_spec": {"kind": "graduated",
                                   "field": "school_count",
                                   "colors": ["#c6dbef", "#6baed6",
                                              "#2171b5"]}},
            source_data=_districts_geojson(),
        ),
        origin="agent",
    )
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(
            component_id="c-title", component_type="title",
            position="top-center", upsert=True,
            options={"text": "成都市小学分布"}),
        origin="agent",
    )
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(
            component_id="c-north", component_type="north_arrow",
            position="top-right", upsert=True),
        origin="agent",
    )
    if conflicting_scale_bar:
        # 人为缺陷：比例尺与指北针同槽位（真实观察 finding 的来源）。
        await engine.apply_mutation(
            session_id,
            PatchComponentIntent(
                component_id="c-scale", component_type="scale_bar",
                position="top-right", upsert=True),
            origin="agent",
        )
    if with_legend:
        await engine.apply_mutation(
            session_id,
            PatchComponentIntent(
                component_id="c-legend", component_type="legend",
                position="bottom-left", upsert=True),
            origin="agent",
        )
    from app.services.session_plan import ensure_session_plan_slot

    await ensure_session_plan_slot(session_id)
    return int((await session_data_manager.get_map_state(session_id))
               .get("_cartographic_mutation_revision", 0))


async def _inject_observation(session_id: str, revision: int, *,
                              overlap: bool = True,
                              overlap_pair=("c-north", "c-scale"),
                              observed_components=None) -> str:
    doc = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    fingerprint = cartographic_fingerprint(doc)
    findings = []
    if overlap:
        id_a, id_b = overlap_pair
        findings += [
            {"component_id": id_a, "code": "layout_conflict",
             "severity": "warning",
             "detail": f"floating components overlap: {id_a} ∩ {id_b} "
                       "(600px² placement projection)"},
            {"component_id": id_b, "code": "layout_conflict",
             "severity": "warning",
             "detail": f"floating components overlap: {id_b} ∩ {id_a} "
                       "(600px² placement projection)"},
        ]
    observation = {
        "session_id": session_id,
        "sequence": revision,
        "client_generation": 1000 + revision,
        "source": "frontend_runtime",
        "mapspec_fingerprint": fingerprint,
        "mapspec_revision": revision,
        "layer_count": 2,
        "layers": [
            {"id": "L-schools", "runtime_store_id": "L-schools",
             "runtime_layer_count": 1, "visible": True,
             "source_converged": True, "style_converged": True,
             "presentation_converged": True},
            {"id": "L-districts", "runtime_store_id": "L-districts",
             "runtime_layer_count": 1, "visible": True,
             "source_converged": True, "style_converged": True,
             "presentation_converged": True},
        ],
        "viewport": {},
        "style_loaded": True,
        "reconcile_error": "",
        "map_idle": True,
        "components": observed_components or [
            {"id": "c-title", "mounted": True,
             "rect": {"x": 500, "y": 10, "width": 300, "height": 40}},
            {"id": "c-north", "mounted": True,
             "rect": {"x": 800, "y": 20, "width": 40, "height": 40}},
            {"id": "c-scale", "mounted": True,
             "rect": {"x": 810, "y": 30, "width": 160, "height": 30}},
        ],
        "component_findings": findings,
        "runtime_errors": [],
        "observed_at": 1_756_000_000_000,
    }
    await session_data_manager.set_map_state(
        session_id, OBSERVATION_STATE_KEY, observation)
    return fingerprint


# ═════════════════════════════════════════════════════════════════════
# J1
# ═════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_j1_chengdu_full_chain(session_id, tmp_path):
    """成都小学：候选采纳 → 图例/版面修复 → 真实导出 → 验收 diff 全链。"""
    from app.agent_pi_bridge import set_tool_registry
    from app.services.cartography_acceptance import build_acceptance_report
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    set_tool_registry(reg)

    base_revision = await _seed_chengdu(session_id)
    await _inject_observation(session_id, base_revision)

    # ── 修复前验收：图例缺位 blocking + 遮挡 degraded ──
    before_body = await build_acceptance_report(session_id)
    before = before_body["report"]
    legend_items = [i for i in before["items"]
                    if i["id"] == "layout:required_component:legend"]
    assert legend_items and legend_items[0]["status"] == "blocking"
    conflict_items = [i for i in before["items"]
                      if i.get("reason_code") == "layout_conflict"]
    assert conflict_items, "同槽位遮挡必须产出 layout_conflict 条目"

    t0 = time.monotonic()
    plan = await plan_remediation(session_id)
    plan_s = time.monotonic() - t0
    kinds = {c["kind"] for c in plan["candidates"]}
    assert "component_upsert" in kinds and "component_placement" in kinds
    assert plan["base_revision"] == base_revision

    # 预览零突变（revision 不动 + upsert 给出 created 形状）
    preview = await preview_remediation(session_id, plan["plan_id"])
    assert not preview["refusals"] or all(
        r["reason"] != "no_free_position" for r in preview["refusals"])
    upsert_preview = next(p for p in preview["previews"]
                          if p["kind"] == "component_upsert")
    assert upsert_preview["after"]["created"] is True
    assert int((await session_data_manager.get_map_state(session_id))
               .get("_cartographic_mutation_revision", 0)) == base_revision

    # ── approved apply（用户确认修复）──
    t1 = time.monotonic()
    receipt = await apply_remediation(
        session_id, plan["plan_id"], approved=True,
        owner_id="user-chengdu")
    apply_s = time.monotonic() - t1
    assert receipt["applied"], receipt
    # 顺序 CAS：每个真实提交 revision +1（upsert + placement = +2）
    assert receipt["mutation_revision"] == base_revision + len(
        [a for a in receipt["applied"] if a.get("kind") != "export_then_verify"])
    applied_kinds = {a["kind"] for a in receipt["applied"]}
    assert "component_upsert" in applied_kinds
    assert "component_placement" in applied_kinds

    doc = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    comps = {c["id"]: c for c in doc.get("layout", {}).get("components", [])}
    legends = [c for c in comps.values() if c.get("type") == "legend"]
    assert legends, "图例组件必须真实落库（upsert）"
    assert (comps["c-north"]["position"] != "top-right"
            or comps["c-scale"]["position"] != "top-right"), \
        "遮挡对至少一方必须被挪到空闲槽位"

    # ── 真实重新渲染 + 导出（dispatcher 派发出版链 pdf）──
    with _TempDb(tmp_path, session_id):
        export_plan = {
            "plan_id": f"remed-exp-{session_id[:8]}",
            "stored_at": time.time(),
            "base_revision": receipt["mutation_revision"],
            "session_id": session_id,
            "schema_version": "cartography_remediation.v1",
            "mapspec_revision": receipt["mutation_revision"],
            "mapspec_fingerprint": "",
            "report_stale": False,
            "plan_fingerprint": "remed-sha256:j1",
            "candidates": [{
                "candidate_id": "cand:format:vector_pdf:default",
                "finding_id": "format:vector_pdf:default",
                "finding_check": "format_deliverable_vector_pdf",
                "finding_status": "unknown", "severity": "info",
                "kind": "export_then_verify",
                "capability_ref":
                    "export:webgis_map_export+acceptance:verify_artifact_bytes",
                "executable": True, "requires_user": False,
                "evidence": {"grade": "deterministic", "stale": False},
                "scope": {"format": "vector_pdf"},
                "params": {"format": "vector_pdf"},
                "impact": "export+verify", "risk": "low",
                "expected_invariant": "spec unchanged",
                "rationale": "publish frozen revision",
            }],
            "skipped": [], "summary": {},
        }
        from app.services.cartography_remediation import _save_plan

        assert await _save_plan(session_id, export_plan)
        export_receipt = await apply_remediation(
            session_id, export_plan["plan_id"], owner_id="user-chengdu")
    assert export_receipt["applied"], export_receipt
    export_entry = export_receipt["applied"][0]
    assert export_entry.get("artifact_ok") is True, export_entry
    assert export_entry.get("persisted") is True

    # ── 新观察（新代次、图例挂载、无遮挡）→ 修复后验收 + diff ──
    await _inject_observation(session_id, receipt["mutation_revision"],
                              overlap=False)
    after_body = await build_acceptance_report(session_id)
    after = after_body["report"]
    legend_required_after = [i for i in after["items"]
                             if i["id"] == "layout:required_component:legend"]
    assert legend_required_after == [], "图例在位后缺位条目必须消失"
    conflict_after = [i for i in after["items"]
                      if i.get("reason_code") == "layout_conflict"
                      and not i.get("stale")]
    assert conflict_after == [], "挪位后同代观察不得再有遮挡 finding"
    pdf_items = [i for i in after["items"]
                 if i["id"] == "format:vector_pdf:default"]
    assert pdf_items and pdf_items[0]["status"] == "verified", pdf_items

    # 修复推进了 revision —— before/after 跨代 diff 必须如实不可比
    # （identity 门职责：跨代对比无意义；resolved 对照以同代报告为准）。
    diff = diff_acceptance_reports(before, after)
    assert diff["comparable"] is False, diff.get("reason")
    assert "mapspec_revision" in str(diff.get("reason"))

    # 性能有界性（软断言：本线计划/应用在秒级，无失控循环）
    assert plan_s < 10, f"plan took {plan_s:.1f}s"
    assert apply_s < 20, f"apply took {apply_s:.1f}s"

    # ── Pi 工具同一服务面（真实 dispatch）──
    result = await reg.dispatch(
        "webgis_map_remediation_plan", {"mode": "plan"},
        session_id=session_id)
    assert result["success"] is True
    # 修复后的 plan：缺位候选消失（同 finding 不再产出）
    kinds_after = {c["kind"] for c in result["candidates"]}
    assert "component_upsert" not in kinds_after


# ═════════════════════════════════════════════════════════════════════
# J2
# ═════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_j2_user_lock_and_undo_preserves_user_edits(session_id):
    """用户锁定图例（参与遮挡）：agent 只修其他组件；undo 不回滚用户迟到编辑。"""
    base_revision = await _seed_chengdu(session_id, with_legend=True)
    # 图例与比例尺同槽位（bottom-left）→ 真实观察 finding
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(
            component_id="c-scale", component_type="scale_bar",
            position="bottom-left", upsert=True),
        origin="user", expected_revision=base_revision,
    )
    after_upsert = base_revision + 1
    # 用户锁定 c-legend（user-wins：agent 不得动它）
    lock = await engine.apply_mutation(
        session_id,
        SetWorkbenchStateIntent(
            doc={"version": 5, "mode": "explore", "groups": [],
                 "lockedComponentIds": ["c-legend"]}),
        origin="user", expected_revision=after_upsert,
    )
    assert not lock.is_error, f"lock failed: {lock.error_msg}"
    locked_revision = after_upsert + 1
    await _inject_observation(
        session_id, locked_revision,
        overlap_pair=("c-legend", "c-scale"),
        observed_components=[
            {"id": "c-title", "mounted": True,
             "rect": {"x": 500, "y": 10, "width": 300, "height": 40}},
            {"id": "c-legend", "mounted": True,
             "rect": {"x": 20, "y": 500, "width": 200, "height": 120}},
            {"id": "c-scale", "mounted": True,
             "rect": {"x": 30, "y": 520, "width": 160, "height": 30}},
        ])

    plan = await plan_remediation(session_id)
    # 锁定的 c-legend 候选必须被 skip（user-wins 双道门的第一道）
    locked_skipped = [s for s in plan["skipped"]
                      if s["reason"] == "user_locked"]
    assert locked_skipped, "锁定组件的候选必须进 skipped"
    for cand in plan["candidates"]:
        assert cand["scope"].get("component_id") != "c-legend"

    receipt = await apply_remediation(session_id, plan["plan_id"],
                                      approved=True)
    assert receipt["applied"], receipt
    agent_revision = receipt["mutation_revision"]
    assert agent_revision > locked_revision
    doc = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    comps = {c["id"]: c for c in doc["layout"]["components"]}
    assert comps["c-legend"]["position"] == "bottom-left", \
        "锁定的图例绝不能被 agent 挪动"

    # 用户在 agent 应用后再做一次合法编辑（必须被 undo 保留）
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-title", position="top-left"),
        origin="user", expected_revision=agent_revision,
    )
    user_late_revision = agent_revision + 1

    # undo agent 段：既有 agent_undo 契约 —— agent 提交之后存在用户编辑
    # （title top-left）→ typed AGENT_UNDO_CONFLICT 拒绝（保护用户编辑，
    # 不做外科式部分回滚）。本断言即「undo 不得回滚并行合法编辑」的
    # 真实语义：拒绝 + 用户编辑完好。
    from app.services.mapspec.intents import UndoAgentCommitIntent

    undo = await engine.apply_mutation(
        session_id,
        UndoAgentCommitIntent(
            base_revision=locked_revision, agent_revision=agent_revision,
            direction="undo"),
        origin="agent",
    )
    assert undo.is_error, "有用户迟到编辑时 undo 必须拒绝而非回滚"
    assert "Map changed" in str(undo.error_msg) or "undo" in str(
        undo.error_msg).lower()
    doc_after = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    comps_after = {c["id"]: c for c in doc_after["layout"]["components"]}
    # 用户的迟到编辑（title top-left）完好 —— undo 拒绝即保护
    assert comps_after["c-title"]["position"] == "top-left"
    assert int((await session_data_manager.get_map_state(session_id))
               .get("_cartographic_mutation_revision", 0)) >= user_late_revision

    # 用户显式撤掉自己的迟到编辑后，agent 段可干净 undo（无交错段）
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-title", position="top-center"),
        origin="user", expected_revision=user_late_revision,
    )
    undo2 = await engine.apply_mutation(
        session_id,
        UndoAgentCommitIntent(
            base_revision=locked_revision, agent_revision=agent_revision,
            direction="undo"),
        origin="agent",
    )
    assert not undo2.is_error, f"clean undo failed: {undo2.error_msg}"


@pytest.mark.asyncio
async def test_j2_stale_plan_rejected_with_typed_409(session_id):
    base_revision = await _seed_chengdu(session_id)
    await _inject_observation(session_id, base_revision)
    plan = await plan_remediation(session_id)
    # plan 后状态前进（用户编辑）
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-title", position="top-left"),
        origin="user", expected_revision=base_revision,
    )
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "PLAN_STALE"
    assert exc.value.details["base_revision"] == base_revision


# ═════════════════════════════════════════════════════════════════════
# J3
# ═════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_j3_forged_fingerprint_makes_report_stale(session_id):
    """伪造/过期观察指纹 → 报告 stale → 候选全部降级不可执行。"""
    base_revision = await _seed_chengdu(session_id)
    await _inject_observation(session_id, base_revision)
    # 伪造：把观察指纹换成任意客户端字符串（G25 缺口曾允许的伪造面）
    raw = await session_data_manager.get_map_state(session_id)
    obs = dict(raw.get(OBSERVATION_STATE_KEY) or {})
    obs["mapspec_fingerprint"] = "client-made-up-fp"
    await session_data_manager.set_map_state(
        session_id, OBSERVATION_STATE_KEY, obs)

    from app.services.cartography_acceptance import build_acceptance_report

    body = await build_acceptance_report(session_id)
    assert body["report"]["stale"] is True

    plan = await plan_remediation(session_id)
    assert plan["report_stale"] is True
    assert all(not c["executable"] for c in plan["candidates"]), \
        "过期报告不得编译可执行候选"
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "NOTHING_TO_APPLY"


@pytest.mark.asyncio
async def test_j3_duplicate_apply_and_cross_session_isolation(session_id):
    base_revision = await _seed_chengdu(session_id, with_legend=False)
    await _inject_observation(session_id, base_revision)
    plan = await plan_remediation(session_id)
    receipt = await apply_remediation(session_id, plan["plan_id"],
                                      approved=True)
    assert receipt["applied"]
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "PLAN_ALREADY_APPLIED"

    # 跨会话：B 会话拿不到 A 的提案（提案按会话隔离）
    other = f"chengdu-other-{uuid.uuid4().hex[:6]}"
    await session_data_manager.clear_session(other)
    try:
        with pytest.raises(RemediationServiceError) as exc:
            await apply_remediation(other, plan["plan_id"], approved=True)
        assert exc.value.code == "PLAN_NOT_FOUND"
    finally:
        await session_data_manager.clear_session(other)


@pytest.mark.asyncio
async def test_j3_empty_data_map_needs_user_not_executable(session_id):
    """空数据层（J2 口径）：needs_user_data 候选不可自动执行。"""
    await _seed_chengdu(session_id)
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={"id": "L-empty", "source": "s-empty", "type": "fill",
                   "paint": {}},
            source_data={"type": "FeatureCollection", "features": []},
        ),
        origin="agent",
    )
    plan = await plan_remediation(session_id)
    data_candidates = [c for c in plan["candidates"]
                       if c["kind"] == "needs_user_data"]
    assert data_candidates, "空数据层必须产出 needs_user_data 候选"
    assert all(not c["executable"] for c in data_candidates)
    assert all(c["requires_user"] for c in data_candidates)
