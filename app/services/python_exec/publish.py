"""工作台产物直接出版（ADR-0354 WP5）—— 转发既有出版链，不新建第二套流程。

「出版」= 与地图出版同一套链：``plan_publication_from_session`` →
``create_draft``（同一产物登记与血缘）→ ``publish_blockers`` 快速门 →
``submit_durable_job``（``PUBLICATION_TASK_TYPE`` / ``JobKind.map_publication``）。
本模块只做工作台特有的四件事：

1. 校验运行与产物归属（run succeeded + ref 在该 run 的 outputs + 带
   ``geojson_ref`` —— 出版链物化的是地图图层，表格/图表产物诚实 422）；
2. MapSpec 面：会话无 MapSpec 时构建**最小合法 spec**，先**离线预演**
   （真实规划链对未保存的 spec 求值）再经 ``mapspec_store.save_mapspec``
   落盘 —— 全新会话 additive，无 CAS 冲突；已有引擎管理的 spec 时**不
   原地写入**（``save_mapspec`` 不带 revision 会破坏引擎 CAS 单调性），
   源未含该 ref → typed 422 引导先走制图面板；
3. **精确范围门**：本入口「出版这一个产物」且没有预览，出版范围必须恰为
   所选层 —— 既有链的 ``selected_layer_ids`` 并不限制快照层（快照遍历全部
   可投影层），不过门会把整张图出版却用这一个产物的标题 / 许可，或所选层
   源失效时「过门但缺层」仍返回成功。所选层不可投影 → 其自身 blocker 的
   reason（422）；spec 还有其他可投影层 → ``PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS``
   （422，引导到地图出版面板选范围）。快照硬阻断（预算 / 红线）在建草稿
   之前离线预演 —— fresh 路径不因建草稿失败而残留最小 spec；
4. 血缘补边：出版后向 artifact_registry 登记 ``publication:{id}`` 记录
   （inputs = 工作台导出 ref + geojson ref），``artifact_dependency_report``
   可查「工作台产物 → 出版物」边。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import weakref
from typing import Literal, Optional, Sequence, TypedDict

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import artifact_registry
from app.services.publication.contract import PublicationMeta
from app.services.publication.service import PublicationRequestError
from app.services.python_exec import runs as run_store

logger = logging.getLogger(__name__)

_PUBLICATION_TASK_TYPE = "publication_publish"
_PUBLICATION_DISPLAY_NAME = "Python 工作台出版"

#: 建草稿时拒绝发布的硬阻断（与 ``create_draft`` 的判定同一集合）。
_HARD_SNAPSHOT_REASONS = frozenset({"mapspec_invalid", "snapshot_budget_exceeded"})


class _MinimalMapSpecSource(TypedDict):
    type: Literal["geojson"]
    ref_id: str
    name: str


class _MinimalMapSpecLayer(TypedDict):
    id: str
    name: str
    source: str
    type: Literal["circle"]
    visible: bool
    paint: dict[str, int | str]


class _MinimalMapSpec(TypedDict):
    version: Literal["2"]
    meta: dict[str, str]
    sources: dict[str, _MinimalMapSpecSource]
    layers: list[_MinimalMapSpecLayer]


class _PublicationLayerPlan(TypedDict):
    layer_id: str
    projectable: bool
    blocker: dict[str, JsonValue] | None


class _PublicationPlanPayload(TypedDict):
    layers: list[_PublicationLayerPlan]


class _PublicationBundle(TypedDict):
    plan: _PublicationPlanPayload
    spec: dict[str, JsonValue]
    hydrated: dict[str, dict[str, JsonValue]]


class _JobSubmissionResult(TypedDict):
    status: str
    job_id: str
    task_id: Optional[str]
    idempotent_reuse: bool
    message: str


class _PublishRunResult(TypedDict):
    run_id: str
    ref_id: str
    publication_id: str
    product_id: str
    version: int
    status: str
    title: str
    job: _JobSubmissionResult


#: 会话内出版互斥：fresh 路径的「落最小 spec → 对 store 复核 → 建草稿」在
#: 本进程内原子（并发双击 / 双标签页不同 ref 时，后写者覆盖 spec 后先到
#: 请求会以自己的标题出版对方的数据）。弱值字典：无人持锁即回收。
_PUBLISH_GATES: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def _publish_gate(session_id: str) -> asyncio.Lock:
    lock = _PUBLISH_GATES.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _PUBLISH_GATES[session_id] = lock
    return lock


def _stable_suffix(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def _minimal_spec(geojson_ref: str, *, title: str) -> _MinimalMapSpec:
    """fresh 会话的最小合法 MapSpec（validate_spec_schema 可过；hydrate 走 ref）。"""
    suffix = _stable_suffix(geojson_ref)
    source_id = f"src-pyexec-{suffix}"
    layer_id = f"lyr-pyexec-{suffix}"
    return {
        "version": "2",
        "meta": {"title": title[:300]},
        "sources": {
            source_id: {
                "type": "geojson",
                "ref_id": geojson_ref,
                "name": title[:200],
            }
        },
        "layers": [
            {
                "id": layer_id,
                "name": title[:200],
                "source": source_id,
                "type": "circle",
                "visible": True,
                "paint": {"circle-radius": 6, "circle-color": "#3182bd"},
            }
        ],
    }


def _find_layer_for_ref(
    spec: dict[str, JsonValue], geojson_ref: str
) -> Optional[tuple[str, str]]:
    """既有 spec 中查找 (source_id, layer_id)：source 引用该 ref 且有图层指向它。"""
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    matching_sources = {
        str(key)
        for key, entry in sources.items()
        if isinstance(entry, dict)
        and entry.get("type") == "geojson"
        and (entry.get("ref_id") or entry.get("ref")) == geojson_ref
    }
    if not matching_sources:
        return None
    for layer in spec.get("layers") or []:
        if isinstance(layer, dict) and str(layer.get("source", "")) in matching_sources:
            layer_id = str(layer.get("id", ""))
            if layer_id:
                source_id = str(layer.get("source"))
                return source_id, layer_id
    return None


def _gate_selected_layers(plan: _PublicationPlanPayload, selected_layer_ids: Sequence[str]) -> None:
    """精确范围门：出版范围必须**恰为**所选层（任何写入之前过门）。

    既有链的 ``plan.publishable`` 对全部层求 any —— 既不保证所选层可投影，
    也不排除其他层被一并出版；本入口没有预览让作者看到范围，必须自守。
    """
    layers = [lp for lp in (plan.get("layers") or []) if isinstance(lp, dict)]
    projectable = {str(lp.get("layer_id")) for lp in layers if lp.get("projectable")}
    selected = set(selected_layer_ids)
    unprojectable_selected = selected - projectable
    if unprojectable_selected:
        # 所选层自身不可投影：透出它自己的 blocker（源数据不可用 / 预算 /
        # 白名单为空…），不笼统报「计划不可发布」。
        blocker = next(
            (
                lp.get("blocker")
                for lp in layers
                if str(lp.get("layer_id")) in unprojectable_selected
                and isinstance(lp.get("blocker"), dict)
            ),
            None,
        )
        reason = str((blocker or {}).get("reason") or "source_data_unavailable")
        message = str((blocker or {}).get("message") or "所选图层不可投影")
        raise PublicationRequestError(
            reason, f"发布被阻断：{message}", status_code=422
        )
    if projectable - selected:
        raise PublicationRequestError(
            "PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS",
            "会话制图 spec 还包含其他可投影图层：本入口只出版所选产物"
            "（标题与许可只对它负责）。请到地图出版面板选择图层范围后再出版",
            status_code=422,
        )


def _preflight_snapshot(planned: _PublicationBundle, meta: PublicationMeta) -> None:
    """离线预演建草稿的快照构建（纯函数，不写库）。

    把 ``create_draft`` 内才抛的硬阻断（预算超限 / 快照红线）前移到任何
    写入之前 —— fresh 路径不因建草稿失败而在用户会话残留最小 spec。
    """
    from app.services.publication.service import build_publication_snapshot

    try:
        _document, _fingerprint, blockers = build_publication_snapshot(
            spec=planned["spec"],
            plan=planned["plan"],
            hydrated=planned["hydrated"],
            meta=meta,
            product_id="preflight",
            version=1,
        )
    except ValueError as exc:
        raise PublicationRequestError(
            "snapshot_forbidden_content", f"快照红线违例：{exc}", status_code=422
        ) from exc
    hard = [b for b in blockers if b.reason.value in _HARD_SNAPSHOT_REASONS]
    if hard:
        raise PublicationRequestError(
            hard[0].reason.value, f"发布计划被阻断：{hard[0].message}", status_code=422
        )


async def publish_run_artifact(
    db: AsyncSession,
    *,
    session_id: str,
    run_id: str,
    ref_id: str,
    title: Optional[str],
    confirm: bool,
    owner_token: Optional[str],
    creator_id: Optional[str],
    org_id: Optional[str],
    license_note: Optional[str] = None,
    attribution: Optional[str] = None,
    purpose: Optional[str] = None,
) -> _PublishRunResult:
    """运行产物 → 既有出版链（draft + durable publish job + 血缘边）。

    typed 错误经 ``PublicationRequestError``（与 publications 路由同一
    翻译面：reason + message + status_code）。
    """
    from app.services.publication.service import (
        create_draft,
        license_blocker_if_missing,
        plan_publication_from_session,
        publish_blockers,
    )
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise PublicationRequestError("run_not_found", "运行记录不存在", status_code=404)
    if str(row.status) != "succeeded":
        raise PublicationRequestError(
            "run_not_succeeded",
            f"运行尚未成功（status={row.status}）；只有成功运行的产物可以出版",
            status_code=422,
        )
    outputs = run_store.outputs_view(row)
    artifact = next(
        (a for a in outputs["artifacts"] if a.ref_id == ref_id), None
    )
    if artifact is None:
        raise PublicationRequestError(
            "artifact_not_found", "产物不在本次运行的登记清单中", status_code=404
        )
    geojson_ref = artifact.geojson_ref
    if not geojson_ref:
        raise PublicationRequestError(
            "PYTHON_PUBLISH_UNSUPPORTED_KIND",
            "表格/图表产物没有 GeoJSON 引用，暂不支持直接出版"
            "（出版链物化的是地图图层；可先在沙箱里导出 .geojson）",
            status_code=422,
        )
    if not confirm:
        raise PublicationRequestError(
            "confirmation_required",
            "出版需要显式确认（confirm=true）——对外可见副作用由作者明确批准",
            status_code=400,
        )
    resolved_title = (title or artifact.filename or "").strip()[:300]
    if not resolved_title:
        raise PublicationRequestError("title_required", "发布标题必填", status_code=400)

    # 作者门先于任何副作用（与 publications 路由的 license 快速门同语义）。
    meta_probe = PublicationMeta(
        title=resolved_title,
        purpose=str(purpose or "")[:600],
        attribution=str(attribution or "")[:300],
        license=str(license_note or "")[:120],
        missing_values_note="",
    )
    lic = license_blocker_if_missing(meta_probe)
    if lic is not None:
        raise PublicationRequestError(
            lic.reason.value, f"发布被阻断：{lic.message}", status_code=422
        )

    spec = await mapspec_store.get_mapspec(session_id)
    fresh_spec: Optional[_MinimalMapSpec] = None
    if spec is None:
        fresh_spec = _minimal_spec(geojson_ref, title=resolved_title)
        selected_layer_ids = [str(fresh_spec["layers"][0]["id"])]
        # 离线预演：真实规划链对**未保存**的 spec 求值（``state_hint`` 直供
        # spec，不读 store、不落盘）—— 任何写入之前就知道全部阻断。
        planned = await plan_publication_from_session(
            session_id,
            selected_layer_ids=selected_layer_ids,
            state_hint={"mapspec": fresh_spec},
        )
        # 精确范围门 + 快照硬阻断预演：fresh 路径要先落 spec，建草稿会
        # 失败的情形都必须在落盘之前被拒（不残留最小 spec）。
        _gate_selected_layers(planned["plan"], selected_layer_ids)
        _preflight_snapshot(planned, meta_probe)
    else:
        found = _find_layer_for_ref(spec, geojson_ref)
        if found is None:
            raise PublicationRequestError(
                "PYTHON_PUBLISH_REQUIRES_MAP_LAYER",
                "会话已有制图 spec 但未包含该产物图层：请先在工作台/制图面板"
                "把该 GeoJSON 加入图层，再回来出版（不改写既有制图 spec）",
                status_code=422,
            )
        selected_layer_ids = [found[1]]
        # 既有 spec 路径在建草稿之前没有任何写入：``create_draft`` 自带
        # 硬阻断，这里只需（廉价地）先过精确范围门 —— 比起建完草稿才拒绝，
        # 作者更早看到「范围超出所选产物」；不做快照预演（省一次投影）。
        planned = await plan_publication_from_session(
            session_id, selected_layer_ids=selected_layer_ids
        )
        _gate_selected_layers(planned["plan"], selected_layer_ids)

    # 本入口跳过既有链的 preview（软性 blocker 的作者披露面），必须自守：
    # 「出版这一个产物」且没有预览，出版范围必须恰为所选层。
    async with _publish_gate(session_id):
        if fresh_spec is not None:
            # 进门后以 store 为准：并发请求可能已在本请求读 spec（得到 None）
            # 之后落了盘 —— 此时按既有 spec 路径处理，并发与顺序提交同一
            # 语义（后到者要么找到自己的图层，要么 422 引导加入图层）。
            current = await mapspec_store.get_mapspec(session_id)
            if current is None:
                await mapspec_store.save_mapspec(session_id, fresh_spec)
            else:
                found = _find_layer_for_ref(current, geojson_ref)
                if found is None:
                    raise PublicationRequestError(
                        "PYTHON_PUBLISH_REQUIRES_MAP_LAYER",
                        "会话的制图 spec 已变化且未包含该产物图层：请先在工作台/"
                        "制图面板把该 GeoJSON 加入图层，再回来出版",
                        status_code=422,
                    )
                selected_layer_ids = [found[1]]
            # 落盘后对 store 复核：以 store 为准再过一次精确门，杜绝
            #「后写者覆盖最小 spec 后，先到请求以自己的标题与许可出版对方的
            # 数据」。互斥让「落盘 → 复核 → 建草稿」在本进程内原子。
            planned = await plan_publication_from_session(
                session_id, selected_layer_ids=selected_layer_ids
            )
            _gate_selected_layers(planned["plan"], selected_layer_ids)
        publication = await create_draft(
            db,
            session_id=session_id,
            owner_token=owner_token,
            creator_id=creator_id,
            org_id=org_id,
            meta_params={
                "title": resolved_title,
                "purpose": str(purpose or "")[:600],
                "attribution": str(attribution or "")[:300],
                "license": str(license_note or "")[:120],
            },
            selected_layer_ids=selected_layer_ids,
        )
        hard = publish_blockers(publication.snapshot or {})
        lic2 = license_blocker_if_missing(
            PublicationMeta(**(publication.snapshot or {}).get("meta", {}))
        )
        if lic2 is not None:
            hard.append(lic2)
        if hard:
            raise PublicationRequestError(
                hard[0].reason.value, f"发布被阻断：{hard[0].message}", status_code=422
            )
        # 门与建草稿之间 spec 仍可能被改（agent 加图层 / 跨实例并发）——
        # ``create_draft`` 内部重读 store。提交任务（首个对外副作用）之前
        # 核对：快照层必须恰为所选层；不一致只留一个私有草稿，无对外副作用。
        published_layers = {
            str(layer.get("layer_id"))
            for layer in (publication.snapshot or {}).get("layers", [])
            if isinstance(layer, dict)
        }
        if published_layers != set(selected_layer_ids):
            raise PublicationRequestError(
                "PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS",
                "出版期间会话制图 spec 发生变化，出版范围不再恰为所选产物；"
                "请重新确认后出版，或到地图出版面板选择图层范围",
                status_code=422,
            )

        # submit_durable_job 同步做 durable-row 写入 + 认领 + broker 投递
        # （与 publications 路由同一 F-21 纪律：不占用 ASGI 事件循环）。
        submit_result = await _submit_publish_job(
            publication_id=publication.id,
            title=publication.title,
            session_id=session_id,
        )
    await _register_publication_lineage(
        session_id,
        publication_id=publication.id,
        export_ref=ref_id,
        geojson_ref=geojson_ref,
        title=resolved_title,
    )
    return {
        "run_id": run_id,
        "ref_id": ref_id,
        "publication_id": publication.id,
        "product_id": publication.product_id,
        "version": publication.version,
        "status": str(publication.status),
        "title": resolved_title,
        "job": submit_result,
    }


async def _submit_publish_job(*, publication_id: str, title: str, session_id: str) -> _JobSubmissionResult:
    from app.services.jobs.lifecycle import JobKind
    from app.services.jobs.submit import submit_durable_job
    from app.services.publication.tasks import run_publication_publish

    return await asyncio.to_thread(
        submit_durable_job,
        celery_task=run_publication_publish,
        task_type=_PUBLICATION_TASK_TYPE,
        display_name=f"{_PUBLICATION_DISPLAY_NAME} · {title[:24]}",
        params={"publication_id": publication_id},
        kind=JobKind.map_publication,
        session_id=session_id,
        idempotent=True,
    )


async def _register_publication_lineage(
    session_id: str,
    *,
    publication_id: str,
    export_ref: str,
    geojson_ref: str,
    title: str,
) -> None:
    """血缘补边（增值记录：失败不阻断出版）。"""
    try:
        await artifact_registry.register_artifact(
            session_id,
            artifact_id=f"publication:{publication_id}",
            artifact_type="map_publication",
            producer_tool="python_workbench_publish",
            inputs=[export_ref, geojson_ref],
            metadata={
                "publication_id": publication_id,
                "title": title[:200],
                "origin": "python_workbench",
            },
        )
    except Exception:  # noqa: BLE001 — 血缘是增值投影
        logger.warning(
            "[python_exec_publish] lineage registration failed publication=%s", publication_id
        )
