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

幂等（review F187）：进程内的 ``_publish_gate`` 不跨 worker。``product_id``
由 (会话, 运行, 产物 ref) 确定，``uq(product_id, version)`` 因此成为数据库
级的出版幂等锚点 —— 同一产物已有在途出版时 typed 409
``PYTHON_PUBLISH_IN_PROGRESS``；预检之后仍同时建行的，后到者被唯一键顺延到
更高版本，据此判重并撤掉自己的草稿。同一产物的再次出版 = 同一 product_id
的新版本（version 递增）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
import weakref
from datetime import datetime, timedelta, timezone
from typing import Literal, NamedTuple, Optional, Sequence, TypedDict

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_model import AnalysisTask
from app.models.map_publication import PUBLICATION_STATUS_DRAFT, MapPublication
from app.services import artifact_registry
from app.services.publication.contract import PublicationMeta
from app.services.publication.service import PublicationRequestError
from app.services.python_exec import runs as run_store

logger = logging.getLogger(__name__)

_PUBLICATION_TASK_TYPE = "publication_publish"
_PUBLICATION_DISPLAY_NAME = "Python 工作台出版"

#: 在途出版（同产物的出版任务仍在跑 / 草稿刚建）时的 typed 原因码（409）。
PUBLISH_IN_PROGRESS_REASON = "PYTHON_PUBLISH_IN_PROGRESS"

#: 同一产物的「提交宽限窗」：草稿已建、任务行尚不可见（另一 worker 正处在
#: 建草稿与提交任务之间）时，新草稿按「提交进行中」对待。超过窗口仍无任务的
#: 草稿是孤儿（建草稿后被拒 / 提交前崩溃），不算在途 —— 允许重新出版。
PUBLISH_SUBMISSION_GRACE_S = 60.0

#: 在途判定扫描的出版 job 数上限（每会话个位数；取最新的若干条足够）。
_PUBLISH_JOB_SCAN_CAP = 200

#: 工作台产物 → 出版产品的稳定命名空间（uuid5）：同一 (会话, 运行, 产物 ref)
#: 的多次出版共享 product_id —— 跨 worker 确定性，不依赖进程内状态。
_PUBLISH_PRODUCT_NAMESPACE = uuid.UUID("6f1c0a5e-3b7d-4e8f-9a21-5c4d2b8e7f10")

#: 建草稿时拒绝发布的硬阻断（与 ``create_draft`` 的判定同一集合）。
_HARD_SNAPSHOT_REASONS = frozenset({"mapspec_invalid", "snapshot_budget_exceeded"})

_MinimalLayerType = Literal["circle", "line", "fill"]

#: 最小 spec 各图层类型的缺省 paint（键与图层类型同族；MapLibre 开放面）。
_MINIMAL_LAYER_PAINT: dict[str, dict[str, int | float | str]] = {
    "circle": {"circle-radius": 6, "circle-color": "#3182bd"},
    "line": {"line-color": "#3182bd", "line-width": 2},
    "fill": {"fill-color": "#3182bd", "fill-opacity": 0.5, "fill-outline-color": "#1f6ea8"},
}

_POINT_GEOMETRIES = frozenset({"Point", "MultiPoint"})
_LINE_GEOMETRIES = frozenset({"LineString", "MultiLineString"})
_POLYGON_GEOMETRIES = frozenset({"Polygon", "MultiPolygon"})
#: 几何扫描的要素上限（推断在请求循环上做；多数判定取前缀足够）。
_GEOMETRY_SCAN_CAP = 20_000


class _MinimalMapSpecSource(TypedDict):
    type: Literal["geojson"]
    ref_id: str
    name: str


class _MinimalMapSpecLayer(TypedDict):
    id: str
    name: str
    source: str
    type: _MinimalLayerType
    visible: bool
    paint: dict[str, int | float | str]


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


class _PublicationVersion(NamedTuple):
    """出版产品里一个版本的只读列值快照（在途判定 / 判重的数据面）。"""

    id: str
    version: int
    status: str
    created_at: Optional[datetime]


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
#: 只管进程内的 spec 写读序列；跨 worker 的重复出版由数据库级幂等兜住
#: （``_artifact_product_id`` + 在途预检 + uq 竞争，见模块 docstring）。
_PUBLISH_GATES: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def _publish_gate(session_id: str) -> asyncio.Lock:
    lock = _PUBLISH_GATES.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _PUBLISH_GATES[session_id] = lock
    return lock


def _stable_suffix(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _artifact_product_id(session_id: str, run_id: str, ref_id: str) -> str:
    """(会话, 运行, 产物 ref) → 稳定 ``product_id``（32 位 hex，列宽 String(36) 内）。"""
    return uuid.uuid5(
        _PUBLISH_PRODUCT_NAMESPACE, f"{session_id}\x1f{run_id}\x1f{ref_id}"
    ).hex


def _infer_layer_type(feature_collection: object) -> _MinimalLayerType:
    """GeoJSON 几何 → 图层类型（与 mapspec ``composite_builder`` 同一映射：面 →
    fill、线 → line、其余 → circle；review F174）。

    混合几何：单层只能表达一类 —— 点在 fill/line 层、面/线在 circle 层都不
    渲染。按**非点几何**的多数定（并列取先出现的非点几何）：面/线产物落到
    circle 层会让地图整片空白，混入的点被舍弃是更小的损失。无几何 / 不可解析
    → circle（既有行为）。
    """
    counts = {"line": 0, "fill": 0}
    points = 0
    first_non_point: Optional[_MinimalLayerType] = None
    features = (
        feature_collection.get("features")
        if isinstance(feature_collection, dict)
        else None
    )
    for feature in features[:_GEOMETRY_SCAN_CAP] if isinstance(features, list) else ():
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        geometry_type = str(geometry.get("type") or "") if isinstance(geometry, dict) else ""
        if geometry_type in _LINE_GEOMETRIES:
            layer_type: _MinimalLayerType = "line"
        elif geometry_type in _POLYGON_GEOMETRIES:
            layer_type = "fill"
        else:
            points += geometry_type in _POINT_GEOMETRIES
            continue
        counts[layer_type] += 1
        if first_non_point is None:
            first_non_point = layer_type
    if first_non_point is None:
        return "circle"
    if counts["fill"] > counts["line"]:
        chosen: _MinimalLayerType = "fill"
    elif counts["line"] > counts["fill"]:
        chosen = "line"
    else:
        chosen = first_non_point
    if points:
        logger.info(
            "[python_exec_publish] mixed geometry: %d point feature(s) are not rendered "
            "on the %s layer",
            points, chosen,
        )
    return chosen


async def _infer_layer_type_for_ref(session_id: str, geojson_ref: str) -> _MinimalLayerType:
    """产物 ref → 几何推断的图层类型。

    推断是增值面：ref 读不到时回落 circle，由后续规划链给出既有的 typed 拒绝
    （``source_data_unavailable``）—— 拒绝口径不变。共享只读读取
    （``get_shared``）：只扫描几何类型，不需要深拷贝整份要素。
    """
    from app.services.session_data import session_data_manager

    try:
        payload = await session_data_manager.get_shared(session_id, geojson_ref)
    except Exception:  # 读取失败回落 circle，规划链照常给出 typed 拒绝
        logger.warning(
            "[python_exec_publish] geometry inference unavailable session=%s ref=%s",
            session_id[:16], geojson_ref, exc_info=True,
        )
        return "circle"
    return _infer_layer_type(payload)


def _minimal_spec(
    geojson_ref: str, *, title: str, layer_type: _MinimalLayerType = "circle"
) -> _MinimalMapSpec:
    """fresh 会话的最小合法 MapSpec（validate_spec_schema 可过；hydrate 走 ref）。

    ``layer_type`` 随产物几何推断（review F174）—— 此前固定 circle，面/线
    产物发布后地图空白。
    """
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
                "type": layer_type,
                "visible": True,
                "paint": dict(_MINIMAL_LAYER_PAINT[layer_type]),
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


async def _publish_jobs_by_publication(db: AsyncSession, session_id: str) -> dict[str, str]:
    """本会话出版 job 的 ``publication_id → status`` 投影（在途判定的数据面）。

    按会话 + 任务类型取有界的一批（每会话个位数），``publication_id`` 在
    Python 侧比对 —— 不依赖各方言的 JSON 查询。durable job 表不可读（部分
    测试环境未建表）时回滚会话并按「无任务」降级：真正的竞争仍由
    uq(product_id, version) 兜底。调用方只持列值快照（``_PublicationVersion``），
    不受回滚导致的实例过期影响。
    """
    try:
        rows = await db.execute(
            select(AnalysisTask.parameters, AnalysisTask.status)
            .where(
                AnalysisTask.session_id == session_id,
                AnalysisTask.task_type == _PUBLICATION_TASK_TYPE,
            )
            .order_by(AnalysisTask.created_at.desc())
            .limit(_PUBLISH_JOB_SCAN_CAP)
        )
    except DBAPIError:
        await db.rollback()
        logger.warning(
            "[python_exec_publish] publish job lookup unavailable session=%s",
            session_id[:16], exc_info=True,
        )
        return {}
    jobs: dict[str, str] = {}
    for parameters, status in rows.all():
        publication_id = (
            str(parameters.get("publication_id") or "") if isinstance(parameters, dict) else ""
        )
        if publication_id:
            jobs.setdefault(publication_id, str(status))  # 新→旧：保留最新一次尝试
    return jobs


def _is_inflight_draft(
    version: _PublicationVersion, jobs: dict[str, str], *, now: datetime
) -> bool:
    """草稿是否在途：出版任务活跃，或草稿刚建、任务行尚不可见（提交宽限窗内）。"""
    from app.services.jobs.lifecycle import ACTIVE_STATUSES

    status = jobs.get(version.id)
    if status is not None:
        return status in {item.value for item in ACTIVE_STATUSES}
    created_at = version.created_at
    return (
        created_at is not None
        and now - created_at <= timedelta(seconds=PUBLISH_SUBMISSION_GRACE_S)
    )


async def _product_versions(
    db: AsyncSession, product_id: str
) -> list[_PublicationVersion]:
    """同一出版产品的全部版本（新→旧）—— 列值快照。

    不返回 ORM 实例：在途判定里的任务表查询可能回滚会话（见
    ``_publish_jobs_by_publication``），回滚会让已加载实例过期，异步会话上
    再读属性即 MissingGreenlet。
    """
    rows = await db.execute(
        select(
            MapPublication.id, MapPublication.version,
            MapPublication.status, MapPublication.created_at,
        )
        .where(MapPublication.product_id == product_id)
        .order_by(MapPublication.version.desc())
    )
    return [
        _PublicationVersion(
            id=str(row.id), version=int(row.version),
            status=str(row.status), created_at=row.created_at,
        )
        for row in rows.all()
    ]


async def _artifact_publication_state(
    db: AsyncSession, session_id: str, product_id: str
) -> tuple[Optional[str], int]:
    """同一产物的出版族状态：(在途草稿 id | None, 本次出版期望的 version)。

    期望 version 与 ``create_draft`` 的插入路径对齐：它总是先试 v1，被占才
    经 uq 重试顺延到「最高版本 + 1」。预检之后仍并发建行时，后到者会被唯一键
    再顺延一格（或直接撞键失败）—— 与期望不符即判重。
    """
    versions = await _product_versions(db, product_id)
    drafts = [item for item in versions if item.status == PUBLICATION_STATUS_DRAFT]
    inflight_id: Optional[str] = None
    if drafts:
        jobs = await _publish_jobs_by_publication(db, session_id)
        now = _utcnow()
        inflight_id = next(
            (item.id for item in drafts if _is_inflight_draft(item, jobs, now=now)), None
        )
    v1_taken = any(item.version == 1 for item in versions)
    expected_version = versions[0].version + 1 if v1_taken else 1
    return inflight_id, expected_version


async def _version_row_id(db: AsyncSession, product_id: str, version: int) -> Optional[str]:
    """产品下指定版本的行 id（并发建行时占住期望版本的那一份；无则 None）。"""
    return next(
        (item.id for item in await _product_versions(db, product_id) if item.version == version),
        None,
    )


def _in_progress_error(competitor_id: Optional[str]) -> PublicationRequestError:
    """同产物的出版已在途 → typed 409（不建第二份出版物 / 任务）。"""
    target = f"（publication {competitor_id}）" if competitor_id else ""
    return PublicationRequestError(
        PUBLISH_IN_PROGRESS_REASON,
        f"该产物的出版已在进行{target}：请等待当前出版任务结束后再操作",
        status_code=409,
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
    from app.services.jobs.context import JobOrigin, use_origin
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
    # 同一产物 = 同一出版产品（确定性 product_id）：数据库级幂等的锚点。
    product_id = _artifact_product_id(session_id, run_id, ref_id)
    fresh_spec: Optional[_MinimalMapSpec] = None
    if spec is None:
        # review F174：图层类型随产物几何 —— 面固定成 circle 时发布后地图空白。
        layer_type = await _infer_layer_type_for_ref(session_id, geojson_ref)
        fresh_spec = _minimal_spec(geojson_ref, title=resolved_title, layer_type=layer_type)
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
        # review F187：进程内互斥不跨 worker —— 出版幂等落到数据库。product_id 由
        # (会话, 运行, 产物 ref) 确定，uq(product_id, version) 是跨 worker 的锚点：
        # ① 在途预检：同产物已有任务活跃（或草稿刚建）→ typed 409，不建第二份；
        # ② 预检后仍同时建行：后到者被唯一键顺延到更高版本（或直接撞键失败），
        #    与预检时算好的期望版本不符即判重 —— 撤掉自己的草稿、typed 409 让位。
        inflight, expected_version = await _artifact_publication_state(
            db, session_id, product_id
        )
        if inflight is not None:
            raise _in_progress_error(inflight)
        try:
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
                product_id=product_id,
            )
        except DBAPIError as exc:
            # 撞唯一键的另一种形态（第二个版本号也被并发占住 / 方言锁等待后
            # 失败）：回滚后确有在途对手 → typed 409 让位；没有 → 无关的存储
            # 故障，原样上抛（不把存储故障误报成「出版进行中」）。
            await db.rollback()
            competitor, _expected = await _artifact_publication_state(db, session_id, product_id)
            if competitor is None:
                raise
            raise _in_progress_error(competitor) from exc
        if publication.version != expected_version:
            # 后到者：唯一键把自己顺延了一格 —— 占住期望版本的就是对手。这份
            # 草稿从未可见（私有、无任务、无分享链接）：直接撤掉，不留孤儿行。
            competitor = await _version_row_id(db, product_id, expected_version)
            await db.delete(publication)
            await db.commit()
            raise _in_progress_error(competitor)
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
        # review F173：REST 提交的 job 绑定 JobOrigin（contextvar，``asyncio.to_thread``
        # 复制上下文）—— submit_durable_job 据此写 creator_id / owner_token 归属列。
        # 不绑定时归属两列皆空，提交者经 /tasks/jobs/{id} 查看 / 取消 / 重试恒 404
        # （get_for_owner 只认归属二元组）。principal 与出版行同一来源，他人仍不可见。
        with use_origin(JobOrigin(
            session_id=session_id, owner_id=creator_id, owner_token=owner_token,
        )):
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
