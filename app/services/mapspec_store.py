"""MapSpecStore Adapter (app/services/mapspec_store.py).

向后兼容 Adapter，内部统一委派给 deep `MapSpecLifecycleEngine` (app.services.mapspec)。
保持所有旧的导出的方法签名与逻辑完全兼容。
"""
import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.mapspec import (
    mapspec_lifecycle_engine,
    InitProjectIntent,
    SetViewIntent,
    SetSceneIntent,
    SetSceneAssetsIntent,
    UpsertSourceIntent,
    UpsertLayerIntent,
    PatchComponentIntent,
    RemoveComponentIntent,
    DuplicateComponentIntent,
    RebindComponentIntent,
    RemoveLayerIntent,
    SetLayoutIntent,
    CheckpointIntent,
    RollbackIntent,
)
from app.services.mapspec.store import (
    BASE_STORAGE_DIR,
    PROJECT_ROOT,
    LABEL_LAYER_SUFFIX,
    _should_remove_layer,
    view_has_center,
)
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import is_unavailable_ref

logger = logging.getLogger(__name__)


def _with_evidence(res, base: dict[str, object]) -> dict[str, object]:
    """Merge real MapSpec-result evidence into an adapter return dict.

    HARNESS-V2 / CARTO-LOOP: the harness MapSpecValidity ladder reads
    ``is_compiled`` (real validate() outcome) and ``success`` from the recorded
    tool result. Without this forwarding the harness is starved of evidence and
    every production run scores 0% validity. Also surfaces ``correction_hint`` /
    ``message`` on rejection so the agent gets actionable guidance (not a bare
    failure). Review P1-3 / P2-2.
    """
    base["is_compiled"] = res.is_compiled
    if res.warnings:
        base["warnings"] = res.warnings
    if res.checkpoint_id:
        base["checkpoint_id"] = res.checkpoint_id
    # ADR-0078: forward deterministic cartography-semantic findings (paint↔legend
    # drift, cardinality, domain, …) so the Harness semantic_errors evidence
    # channel is not starved in production. Structural validity (is_compiled) ≠
    # thematic correctness; these findings are what make drift detectable.
    if getattr(res, "cartography_findings", None):
        base["cartography_findings"] = res.cartography_findings
    if getattr(res, "cartographic_review", None) is not None:
        base["cartographic_review"] = res.cartographic_review
    if getattr(res, "mapspec_fingerprint", None) is not None:
        base["mapspec_fingerprint"] = res.mapspec_fingerprint
    # review R2 MAJOR-2：机器可读错误码 + 锁拒绝载荷三行转发 —— 锁拒绝的
    # error_code（单码契约 layer_locked）与 locked_* 目标清单必须随 adapter
    # 结果透出，否则调用方只见 message 文本，无法机器判定 LOCK_CONFLICT。
    if getattr(res, "error_code", ""):
        base["error_code"] = res.error_code
    if getattr(res, "locked_layer_ids", None):
        base["locked_layer_ids"] = list(res.locked_layer_ids)
    if getattr(res, "locked_component_ids", None):
        base["locked_component_ids"] = list(res.locked_component_ids)
    base["runtime_observation_seq"] = getattr(res, "runtime_observation_seq", 0)
    base["mutation_revision"] = getattr(res, "mutation_revision", 0)
    if getattr(res, "superseded", False):
        base["success"] = False
        base["status"] = "superseded"
        base["mapspec"] = res.mapspec
        # 与 MapSpecResult.to_dict 同义：CAS 落后 = 参数级确定性错误（validation）。
        base["code"] = "VALIDATION_ERROR"
        if res.error_msg:
            base["message"] = res.error_msg
        if res.correction_hint:
            base["correction_hint"] = res.correction_hint
        return base
    if res.is_error:
        base["message"] = res.error_msg
        if res.correction_hint:
            base["correction_hint"] = res.correction_hint
    return base


# ── 外观参数 → MapSpec 层表达（update_layer_appearance 的持久翻译面）──────
# 纯函数：规范里同时存在抽象 paint 键（converter 写的 color/width/radius/
# opacity）与 MapLibre 原生键（composite_builder 写的 fill-color/line-width…），
# 翻译时沿用该层既有的键词汇表，避免同一属性两套键并存。

_RENDER_TYPES: Tuple[str, ...] = ("fill", "line", "circle")
#: 渲染类型能画出的几何（源 profile 缺失时不校验）。
_GEOMETRY_FOR_RENDER_TYPE: Dict[str, Tuple[str, ...]] = {
    "fill": ("Polygon", "MultiPolygon"),
    "line": ("LineString", "MultiLineString", "Polygon", "MultiPolygon"),
    "circle": ("Point", "MultiPoint"),
}


def _parse_dash_array(raw: Any) -> List[float]:
    parts: Any = raw
    if isinstance(raw, str):
        parts = raw.replace(",", " ").split()
    if not isinstance(parts, (list, tuple)):
        return []
    values: List[float] = []
    for part in parts:
        try:
            value = float(part)
        except (TypeError, ValueError):
            return []
        if value < 0:
            return []
        values.append(value)
    return values


def _paint_key(previous: Dict[str, object], abstract: str, native: str) -> str:
    """沿用该层既有词汇表：已有抽象键用抽象键，已有原生键用原生键，否则抽象键。"""
    if abstract in previous:
        return abstract
    if native in previous:
        return native
    return abstract or native


def _source_geometry_types(spec: dict[str, object], layer: dict[str, object]) -> List[str]:
    sources = spec.get("sources")
    source = sources.get(layer.get("source")) if isinstance(sources, dict) else None
    profile = source.get("profile") if isinstance(source, dict) else None
    types = (
        profile.get("geometryTypes") or profile.get("geometry_types")
        if isinstance(profile, dict) else None
    )
    return [str(t) for t in types] if isinstance(types, (list, tuple)) else []


def _appearance_target_layers(spec: dict[str, object], layer_id: str) -> List[dict[str, object]]:
    """layer_id → 规范层：先按层 id 精确命中，再按该层数据 ref 命中（一个 ref
    可背多层 —— 同 resolveLayerTargetsByRef 的 group 语义）。"""
    layers = [
        layer for layer in (spec.get("layers") or [])
        if isinstance(layer, dict)
    ]
    exact = [layer for layer in layers if str(layer.get("id") or "") == layer_id]
    if exact:
        return exact
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}

    def _carries_ref(layer: dict[str, object]) -> bool:
        provenance = (
            layer.get("provenance") if isinstance(layer.get("provenance"), dict) else {}
        )
        if provenance.get("result_ref") == layer_id:
            return True
        source = sources.get(layer.get("source"))
        return isinstance(source, dict) and layer_id in (
            source.get("ref_id"), source.get("ref"),
        )

    return [layer for layer in layers if _carries_ref(layer)]


def layer_appearance_patch(
    layer: dict[str, object],
    style: dict[str, object],
    geometry_types: Sequence[str] = (),
) -> Optional[dict[str, object]]:
    """把外观参数翻译成规范层的表达。

    返回 ``{"type": 渲染类型或 None, "paint": {...}}``：``type`` 为 None 表示
    类型不变，``paint`` 是待合并的键；类型变化（面层改画边界等）时 ``paint``
    是该类型的完整表达（旧类型的键不再适用）。无可持久化内容 → None。
    渲染类型与数据几何冲突 → ValueError。
    """
    current_type = str(layer.get("type") or "")
    previous = dict(layer.get("paint") or {}) if isinstance(layer.get("paint"), dict) else {}
    requested = str(style.get("renderType") or "")
    target_type = current_type
    if requested:
        if requested not in _RENDER_TYPES:
            raise ValueError(
                f"不支持的渲染类型 {requested!r}（可选 {' / '.join(_RENDER_TYPES)}）"
            )
        target_type = requested
    elif current_type == "fill" and style.get("fill") is False:
        # 面层关闭填充 = 只画边界 → 线层（与前端 HUD 行 fill:false 的语义一致）。
        target_type = "line"
    retype = bool(target_type) and target_type != current_type
    if retype and geometry_types:
        renderable = _GEOMETRY_FOR_RENDER_TYPE[target_type]
        if not any(geom in renderable for geom in geometry_types):
            raise ValueError(
                f"图层 {layer.get('id')!r} 的数据几何为 {', '.join(geometry_types)}，"
                f"不能按 {target_type} 渲染"
            )
    # 类型变化：只有颜色可跨类型携带；透明度/线宽/半径都是类型专属。
    paint: Dict[str, object] = {}
    if retype:
        if "color" in previous:
            paint["color"] = previous["color"]
    else:
        paint.update(previous)

    delta: Dict[str, object] = {}
    color = style.get("color")
    stroke_color = style.get("strokeColor")
    stroke_width = style.get("strokeWidth")
    point_size = style.get("pointSize")
    if color is not None:
        delta[_paint_key(paint, "color", f"{target_type}-color")] = color
    if target_type == "fill":
        if stroke_color is not None:
            delta["fill-outline-color"] = stroke_color
    elif target_type == "line":
        # 线层的「描边色」就是线色。
        if stroke_color is not None:
            delta[_paint_key(paint, "color", "line-color")] = stroke_color
        if stroke_width is not None:
            delta[_paint_key(paint, "width", "line-width")] = float(stroke_width)
        dash = _parse_dash_array(style.get("dashArray")) if "dashArray" in style else []
        if dash:
            delta["line-dasharray"] = dash
    elif target_type == "circle":
        if stroke_color is not None:
            delta["circle-stroke-color"] = stroke_color
        if stroke_width is not None:
            delta["circle-stroke-width"] = float(stroke_width)
        if point_size is not None:
            delta[_paint_key(paint, "radius", "circle-radius")] = float(point_size)
    if not delta and not retype:
        return None
    paint.update(delta)
    return {"type": target_type if retype else None, "paint": paint}


class MapSpecStore:
    """MapSpecStore 兼容 Adapter 代理"""

    def __init__(self):
        self.engine = mapspec_lifecycle_engine
        self.raw_store = self.engine.store

    def get_session_dir(self, session_id: str) -> Path:
        return self.raw_store.get_session_dir(session_id)

    async def get_mapspec(self, session_id: str) -> Optional[dict[str, object]]:
        return await self.raw_store.get_mapspec(session_id)

    async def _apply(
        self,
        session_id: str,
        intent,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        expected_revision: Optional[int] = None,
        mutation_id: Optional[str] = None,
    ):
        """经 GISMutation 门面执行适配器突变（方向 8 / U5 生产接线）。

        此前适配器直调 engine.apply_mutation —— 默认 origin="agent"、无
        actor：突变绕过 provenance、协作 op 事件与 user-presentation 守卫环
        （工具 authoring 路径的归因缺口）。统一改走 apply_gis_mutation：
        守卫/溯源/事件语义与其余生产入口一致，引擎事务面不变。信封缺省由
        门面铸造（每笔突变必有 mutation_id/producer_class 身份）。

        取消令牌在提交前检查。已取消的 Pi 回合若已越过 HTTP 409 门，
        仍不得把图层写入 MapSpec。无 token 时 checkpoint 是空操作。
        """
        from app.lib.cancellation import checkpoint

        checkpoint()
        from app.services.gis_world_state import apply_gis_mutation

        return await apply_gis_mutation(
            session_id,
            intent,
            origin=origin,
            actor=actor,
            expected_revision=expected_revision,
            engine=self.engine,
            mutation_id=mutation_id,
        )


    async def save_mapspec(self, session_id: str, mapspec: dict[str, object]) -> dict[str, object]:
        return await self.raw_store.save_mapspec(session_id, mapspec)

    async def init_project(
        self,
        session_id: str,
        view: Optional[dict[str, object]] = None,
        thresholds: Optional[dict[str, object]] = None,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        res = await self._apply(session_id, InitProjectIntent(view=view, thresholds=thresholds), origin=origin, actor=actor)
        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
        })

    async def set_view(
        self,
        session_id: str,
        center: Optional[List[float]] = None,
        zoom: Optional[float] = None,
        pitch: Optional[float] = None,
        bearing: Optional[float] = None,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        res = await self._apply(
            session_id, SetViewIntent(center=center, zoom=zoom, pitch=pitch, bearing=bearing),
            origin=origin, actor=actor,
        )
        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
        })

    async def set_scene(
        self,
        session_id: str,
        scene: Optional[dict[str, object]] = None,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        expected_revision: Optional[int] = None,
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """顶层场景配置写入（ADR-0199；presentation 面，不触碰数据/图例）。

        ``scene=None`` = 清除场景配置（回到既有 2d 语义）。shape 校验在
        引擎内（MapSceneConfig），非法值整笔拒绝；terrain 悬空源在
        pre-compile 阻塞（SCENE_TERRAIN_SOURCE_REF）。
        """
        res = await self._apply(
            session_id,
            SetSceneIntent(scene=scene),
            origin=origin,
            actor=actor,
            expected_revision=expected_revision,
            mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
        })

    async def set_scene_assets(
        self,
        session_id: str,
        assets: Optional[List[dict[str, object]]] = None,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        expected_revision: Optional[int] = None,
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """三维场景资产表写入（v1.7 G3D02；presentation 面）。

        整表替换 ``scene.assets``（mode/terrain/camera 原样保留）；空列表 =
        清空；``None`` 拒绝（语义显式区分）。域校验单源走 scene_quality
        的 SCENE_ASSET_* blocking 码（handler 内）；悬空引用由
        coordinator.validate 写路径双闸阻塞。
        """
        res = await self._apply(
            session_id,
            SetSceneAssetsIntent(assets=assets),
            origin=origin,
            actor=actor,
            expected_revision=expected_revision,
            mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
        })

    async def source_profile(
        self,
        session_id: str,
        source_id: str,
        geojson_data: Any,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        task_scope: Optional[dict[str, object]] = None,
    ) -> dict[str, object]:
        """``task_scope``（G03 GD-05，可选）：``{place?, bbox?}`` 任务范围
        声明——记录在 source 绑定（``task_scope_fingerprint``），重绑定时
        与既有绑定对账；城市/视口切换 → 复用裁决 RECOMPUTE +
        TASK_SCOPE_CHANGED（旧范围资格不得凭指纹复用）。缺省不记录、
        不对账（向后兼容）。"""
        from app.services.spatial_meta_profiler import profile_geojson_source
        descriptor: Optional[dict[str, object]] = None
        if not isinstance(geojson_data, dict) and not (
            isinstance(geojson_data, str) and geojson_data.startswith("ref:")
        ):
            raise ValueError("source profile requires inline GeoJSON or a session-owned ref")
        if isinstance(geojson_data, str) and geojson_data.startswith("ref:"):
            canonical_ref = await session_data_manager.resolve_alias(session_id, geojson_data)
            descriptor = await session_data_manager.get_ref_descriptor(
                session_id, canonical_ref
            )
            if not isinstance(descriptor, dict):
                raise ValueError("source ref is missing or not owned by this session")
            # #688 收敛：descriptor→profile 投影与授权路径同源，委托
            # spatial_meta_profiler.profile_from_descriptor（形状属主）；
            # feature_count 缺失的 legacy descriptor 走原内联形状兜底。
            from app.services.spatial_meta_profiler import profile_from_descriptor

            profile = profile_from_descriptor(descriptor) or {
                "bbox": descriptor.get("bbox"),
                "crs": None,
                "crs_status": "unknown",
                "featureCount": descriptor.get("feature_count"),
                "geometryTypes": descriptor.get("geometry_types") or [],
                "fields": {},
                "fields_status": "unknown",
                "suggestedView": {},
                "temporalProfile": None,
            }
            ref_id = canonical_ref
        else:
            # Profiling is the one authorized full-data scan. Persist the body
            # once behind a session-owned ref; MapSpec/review retain metadata.
            profile = await asyncio.to_thread(profile_geojson_source, geojson_data)
            ref_id = (
                await session_data_manager.store(session_id, geojson_data, prefix="geojson")
                if isinstance(geojson_data, dict)
                else None
            )
            # R3-3 (sibling path): a Redis outage makes store() return the
            # unavailable-ref sentinel. UpsertSourceIntent would persist a
            # source pointing at a ref with no payload anywhere — and unlike
            # the tool path there is no result_ref for the dispatch-level
            # check to catch. Refuse before the MapSpec write.
            if is_unavailable_ref(ref_id):
                raise RuntimeError(
                    "session store unavailable: refusing to persist source "
                    "with an unreadable ref; retry shortly"
                )

        profile_payload = json.dumps(
            profile, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        source: dict[str, object] = {
            "type": "geojson",
            "profile": profile,
            "profile_fingerprint": "profile-sha256:" + hashlib.sha256(profile_payload).hexdigest(),
        }
        # ADR-0265：source 携带 dataset 语义契约指纹（引用 + 指纹，不搬运
        # 数据/全量 schema）。解析优先级：① store 已有（ref 曾被 ingest
        # 铸造）→ 同一指纹复用；② ref descriptor 元数据在场 → 零扫描补铸；
        # ③ inline 载荷 → 从授权扫描产物就地投影。additive evidence：任一步
        # 失败只少一个键，绝不阻断制图链（消费面按 DESCRIPTOR_MISSING 披露）。
        descriptor_fingerprint = ""
        descriptor_license = ""
        descriptor_attribution = ""
        ref_descriptor_dict = descriptor if isinstance(descriptor, dict) else None
        try:
            from app.services.dataset_semantics import (
                build_descriptor_from_ref_descriptor,
                derive_descriptor_from_spatial_profile,
                get_dataset_semantic_store,
            )

            sem_store = get_dataset_semantic_store()
            if ref_id:
                rec = await sem_store.get(session_id, ref_id)
                if rec.ok and rec.descriptor is not None:
                    descriptor_fingerprint = rec.descriptor.descriptor_fingerprint
                    descriptor_license = str(rec.descriptor.license or "")[:128]
                    descriptor_attribution = str(rec.descriptor.attribution or "")[:256]
            if not descriptor_fingerprint:
                inline_features = (
                    geojson_data.get("features")
                    if isinstance(geojson_data, dict)
                    and isinstance(geojson_data.get("features"), list)
                    else []
                )
                if ref_descriptor_dict is not None:
                    dsd = build_descriptor_from_ref_descriptor(
                        ref_descriptor_dict,
                        dataset_key=ref_id or "",
                        provenance=[{"producer": "mapspec_store",
                                     "method": "ref_descriptor"}],
                    )
                else:
                    dsd = derive_descriptor_from_spatial_profile(
                        profile,
                        dataset_key=ref_id or "",
                        features=inline_features,
                        provenance=[{"producer": "mapspec_store",
                                     "method": "profile_geojson_source"}],
                    )
                if ref_id:
                    put = await sem_store.put(session_id, ref_id, dsd)
                    if put.ok:
                        descriptor_fingerprint = put.fingerprint
                    descriptor_license = str(dsd.license or "")[:128]
                    descriptor_attribution = str(dsd.attribution or "")[:256]
                else:
                    descriptor_fingerprint = dsd.descriptor_fingerprint
                    descriptor_license = str(dsd.license or "")[:128]
                    descriptor_attribution = str(dsd.attribution or "")[:256]
        except Exception as e:  # noqa: BLE001 — additive evidence 不阻断
            logger.warning(
                "[mapspec_store] descriptor fingerprint skipped: %s", e)
        if descriptor_fingerprint:
            source["descriptor_fingerprint"] = descriptor_fingerprint
        if descriptor_license:
            source["license"] = descriptor_license
        if descriptor_attribution:
            source["attribution"] = descriptor_attribution
        if ref_id:
            source.update({
                "ref": ref_id,
                "ref_id": ref_id,
                "data_fingerprint": "ref-sha256:" + hashlib.sha256(ref_id.encode()).hexdigest(),
            })
        elif isinstance(geojson_data, str):
            source["url"] = geojson_data
            source["data_fingerprint"] = (
                "url-sha256:" + hashlib.sha256(geojson_data.encode()).hexdigest()
            )

        # H08 绑定复用门（ADR-0265 D7 消费面生产接线）：同 source 重绑定时，
        # 记录面（上一次持久化绑定的 descriptor_fingerprint）vs 当前（本次
        # 解析的 descriptor）经 evaluate_reuse_with_history 语义对账 → 有界
        # 复用裁决随 source 落图面（数据语义变了 → stale/recompute + 字段级
        # delta；首次绑定 / 证据缺席 → 无对账键，诚实缺席，绝不虚构裁决）。
        # G03 GD-05：本次声明的 task_scope → 范围指纹记录 + 与旧绑定范围
        # 对账（evaluate_scoped_reuse；城市切换 → RECOMPUTE/TASK_SCOPE_CHANGED）。
        current_scope_fp = ""
        if isinstance(task_scope, dict) and task_scope:
            try:
                from app.services.dataset_semantics.task_scope import (
                    scope_fingerprint_from_task_scope,
                )

                current_scope_fp = scope_fingerprint_from_task_scope(task_scope)
            except Exception:  # noqa: BLE001 — 范围指纹失败按未声明（有痕）
                logger.warning(
                    "[mapspec_store] task scope fingerprint skipped",
                    exc_info=True)
                current_scope_fp = ""
            if current_scope_fp:
                source["task_scope_fingerprint"] = current_scope_fp
        recorded_fp = ""
        recorded_scope_fp = ""
        # P3 并发：CAS 基线必须先于旧绑定指纹读（下）—— 读与写之间若落入
        # 同 session 的其他 mutation，绑定写以落后 expected_revision 提交 →
        # superseded，不拿过期记录落复用裁决、不覆盖并发结果。读失败
        # （缺字段/存储异常）按无 CAS（None = 既有 tool 兼容路径），有痕。
        base_revision: Optional[int] = None
        try:
            raw_rev = await session_data_manager.get_state_field(
                session_id, "_cartographic_mutation_revision"
            )
            if raw_rev is not None:
                base_revision = int(raw_rev)
        except Exception:  # noqa: BLE001 — CAS 基线缺失按无并发保护
            logger.warning(
                "[mapspec_store] cas baseline revision read skipped",
                exc_info=True)
            base_revision = None
        try:
            spec = await self.get_mapspec(session_id)
            prev_sources = (spec or {}).get("sources")
            prev = (
                prev_sources.get(source_id)
                if isinstance(prev_sources, dict) else None
            )
            if isinstance(prev, dict):
                recorded_fp = str(prev.get("descriptor_fingerprint") or "")
                recorded_scope_fp = str(prev.get("task_scope_fingerprint") or "")
        except Exception:  # noqa: BLE001 — 读旧绑定失败按无记录（有痕）
            logger.warning(
                "[mapspec_store] previous binding fingerprint read skipped",
                exc_info=True)
            recorded_fp = ""
        if recorded_fp and ref_id and descriptor_fingerprint:
            try:
                from app.services.dataset_semantics import (
                    evaluate_reuse_with_history,
                    get_dataset_semantic_store as _get_store,
                )
                from app.services.dataset_semantics.reuse import (
                    evaluate_scoped_reuse,
                )

                reuse_store = _get_store()
                current_rec = await reuse_store.get(session_id, ref_id)
                scoped = evaluate_scoped_reuse(
                    recorded_fp, current_rec,
                    recorded_scope_fingerprint=recorded_scope_fp,
                    current_scope_fingerprint=current_scope_fp,
                )
                if scoped.verdict == "recompute" and any(
                    c == "TASK_SCOPE_CHANGED" for c in scoped.reason_codes
                ):
                    # 范围变化：数据指纹可能未变，但旧范围资格已过期 ——
                    # 直接落 recompute 裁决（无需历史 delta 回查）。
                    decision = scoped
                else:
                    decision = await evaluate_reuse_with_history(
                        recorded_fp, current_rec,
                        store=reuse_store, session_id=session_id,
                        dataset_key=ref_id,
                    )
                if decision.verdict != "valid" or decision.delta is not None:
                    source["descriptor_reuse"] = decision.to_bounded_dict()
            except Exception:  # noqa: BLE001 — 对账失败按无键（不阻断制图链）
                logger.warning(
                    "[mapspec_store] descriptor reuse verdict skipped",
                    exc_info=True)

        res = await self._apply(
            session_id, UpsertSourceIntent(source_id=source_id, source=source),
            origin=origin, actor=actor,
            # P3 并发：绑定写携带读时 CAS 基线 —— 并发改同一 source 时
            # 落后 → superseded，拒绝基于过期记录的复用裁决落图。
            expected_revision=base_revision,
        )
        if res.is_error:
            raise RuntimeError(res.error_msg)
        if res.superseded:
            # 引擎锁内发现 revision 已推进 → 本次绑定未持久化。不得返回
            # profile 谎报成功（调用方会以为绑定已落图）；抛错交调用方
            # 重试（重读新基线后再对账）。
            raise RuntimeError(
                res.error_msg or "MapSpec revision has changed."
            )
        if ref_id:
            # H08：绑定成功 → 数据绑定 durable facts（同 ingest 6b）。
            try:
                from app.services.gis_harness.durable_context import (
                    record_source_fingerprints,
                )

                await record_source_fingerprints(session_id, [
                    {"ref": ref_id,
                     "fingerprint": str(source.get("data_fingerprint") or "")[:32]},
                ])
            except Exception:  # noqa: BLE001 — additive 证据面不阻断
                logger.warning(
                    "[mapspec_store] source fingerprint record skipped",
                    exc_info=True)
        return profile

    async def layer_upsert(
        self,
        session_id: str,
        layer: dict[str, object],
        source_data: Optional[Any] = None,
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        mutation_id: Optional[str] = None,
        expected_revision: Optional[int] = None,
    ) -> dict[str, object]:
        # GOAL-20261129-02：expected_revision 透传（origin="user" 的 CAS
        # 纪律 —— 引擎要求 user 突变必须带期望 revision）。
        res = await self._apply(
            session_id, UpsertLayerIntent(layer=layer, source_data=source_data),
            origin=origin, actor=actor, mutation_id=mutation_id,
            expected_revision=expected_revision,
        )
        # Find processed layer in updated mapspec
        processed_layer = layer
        if res.mapspec and "layers" in res.mapspec:
            for existing_layer in res.mapspec["layers"]:
                if existing_layer.get("id") == layer.get("id"):
                    processed_layer = existing_layer
                    break

        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
            "layer": processed_layer,
        })

    async def layer_remove(
        self, session_id: str, layer_id: str,
        *, origin: str = "agent", actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        res = await self._apply(session_id, RemoveLayerIntent(layer_id=layer_id), origin=origin, actor=actor)
        return _with_evidence(res, {
            "success": not res.is_error,
            "mapspec": res.mapspec,
            "removed_id": layer_id,
        })

    async def compile_mapspec_cli(self, session_id: str, out_dir: Optional[Path] = None) -> dict[str, object]:
        mapspec = await self.get_mapspec(session_id)
        if not mapspec:
            return {"success": False, "message": "MapSpec not found"}
        session_dir = self.get_session_dir(session_id)
        target_out_dir = out_dir or (session_dir / "compiled")
        mapspec_file = session_dir / "mapspec.json"
        from app.services.mapspec.coordinator import compile_via_cli
        return await compile_via_cli(mapspec_file, target_out_dir)

    async def validate_mapspec(self, session_id: str) -> dict[str, object]:
        mapspec = await self.get_mapspec(session_id)
        if not mapspec:
            return {"success": False, "message": "MapSpec not found", "errors": ["MapSpec not initialized"]}
        from app.services.mapspec.validation_review import validate_snapshot
        return await asyncio.to_thread(validate_snapshot, mapspec)

    async def set_basemap(
        self, session_id: str, provider_id: str,
        *, origin: str = "agent", actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        """#722: sanctioned basemap mutation so the persisted spec tracks
        BASE_LAYER_CHANGE commands emitted by the legacy basemap tools."""
        from app.services.mapspec.lifecycle_engine import SetBasemapIntent
        res = await self._apply(
            session_id, SetBasemapIntent(provider_id=provider_id),
            origin=origin, actor=actor,
        )
        return _with_evidence(res, {
            "success": not res.is_error,
            "basemap": {"providerId": provider_id},
        })

    async def layer_appearance(
        self,
        session_id: str,
        layer_id: str,
        style: dict[str, object],
        *,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        """外观工具（update_layer_appearance）的持久落点（与 set_basemap 的 #722
        同一纪律）：MapSpec 承载的层只改运行时 paint 会在下一次同层重编译
        （finalize_display / webgis_map_product）回滚成规范里的旧样式。把
        外观参数翻译成规范层的 paint / 渲染类型一并提交，desired 与运行时
        不再分叉；结果形状与其它受控写工具一致（mapspec + revision 随结果
        回带由 dispatcher 调用的 mapspec_committed_revision 负责）。

        目标不在会话 MapSpec 里（纯运行时图层）→ 空字典，调用方保持运行时
        指令路径。参数与该层数据几何冲突（如点层按 fill 渲染）→ 拒绝并
        带修正提示，不静默降级。
        """
        from app.services.mapspec.intents import PatchLayerStyleIntent

        spec = await self.get_mapspec(session_id)
        if not isinstance(spec, dict) or not spec:
            return {}
        targets = _appearance_target_layers(spec, layer_id)
        if not targets:
            return {}
        patches: List[tuple[str, dict[str, object]]] = []
        for layer in targets:
            try:
                patch = layer_appearance_patch(
                    layer, style, _source_geometry_types(spec, layer),
                )
            except ValueError as exc:
                return {
                    "success": False,
                    "code": "VALIDATION_ERROR",
                    "message": str(exc),
                    "correction_hint": "按该层支持的方式改样式，或改用 webgis_layer_upsert 重新 authoring 该层。",
                }
            if patch:
                patches.append((str(layer.get("id") or ""), patch))
        if not patches:
            return {}
        out: dict[str, object] = {}
        for target_id, patch in patches:
            res = await self._apply(
                session_id,
                PatchLayerStyleIntent(
                    layer_id=target_id,
                    paint=dict(patch.get("paint") or {}),
                    layer_type=patch.get("type"),
                ),
                origin=origin, actor=actor,
            )
            out = _with_evidence(res, {
                "success": not res.is_error,
                "mapspec": res.mapspec,
                "layer_id": target_id,
            })
            if res.is_error:
                return out
        out["layer_ids"] = [target_id for target_id, _ in patches]
        return out

    async def layout_set(
        self,
        session_id: str,
        legend: Optional[dict[str, object]] = None,
        controls: Optional[List[dict[str, object]]] = None,
        margins: Optional[dict[str, object]] = None,
        components: Optional[List[dict[str, object]]] = None,
        *,
        labels: Optional[dict[str, object]] = None,
        component_links: Optional[List[dict[str, object]]] = None,
        composition: Optional[dict[str, object]] = None,
        expected_revision: Optional[int] = None,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        res = await self._apply(
            session_id,
            SetLayoutIntent(
                legend=legend, controls=controls, margins=margins,
                labels=labels, components=components,
                # ADR-0214 D2/D3：契约 apply 通道（None = 不触碰）。
                component_links=component_links, composition=composition,
            ),
            # 乐观并发：落后 → superseded（用户最新交互优先于旧 Agent 决策）。
            expected_revision=expected_revision,
            origin=origin, actor=actor,
        )
        return _with_evidence(res, {
            "success": not res.is_error,
            "layout": res.mapspec.get("layout", {}) if res.mapspec else {},
            "mapspec": res.mapspec,
        })

    async def patch_component(
        self,
        session_id: str,
        *,
        component_id: str,
        component_type: Optional[str] = None,
        enabled: Optional[bool] = None,
        position: Optional[str] = None,
        placement: Optional[dict[str, object]] = None,
        variant: Optional[str] = None,
        style: Optional[dict[str, object]] = None,
        options: Optional[dict[str, object]] = None,
        upsert: bool = False,
        expected_revision: Optional[int] = None,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """组件局部突变（单组件事务；Agent 工具与用户 UI 同一入口）。

        与 layout_set 的整表替换相对；expected_revision 提供乐观并发
        （落后 → superseded，用户最新交互优先于旧 Agent 决策）。
        """
        res = await self._apply(
            session_id,
            PatchComponentIntent(
                component_id=component_id,
                component_type=component_type,
                enabled=enabled,
                position=position,
                placement=placement,
                variant=variant,
                style=style,
                options=options,
                upsert=upsert,
            ),
            expected_revision=expected_revision,
            origin=origin, actor=actor, mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error and not res.superseded,
            "mapspec": res.mapspec,
        })

    async def remove_component(
        self,
        session_id: str,
        *,
        component_id: str,
        expected_revision: Optional[int] = None,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """Component Lifecycle V3（Runtime V4 §18）：组件真删除。"""
        res = await self._apply(
            session_id,
            RemoveComponentIntent(component_id=component_id),
            expected_revision=expected_revision,
            origin=origin, actor=actor, mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error and not res.superseded,
            "mapspec": res.mapspec,
        })

    async def duplicate_component(
        self,
        session_id: str,
        *,
        component_id: str,
        new_id: Optional[str] = None,
        expected_revision: Optional[int] = None,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """Component Lifecycle V3（§19）：复制多实例组件。"""
        res = await self._apply(
            session_id,
            DuplicateComponentIntent(component_id=component_id, new_id=new_id),
            expected_revision=expected_revision,
            origin=origin, actor=actor, mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error and not res.superseded,
            "mapspec": res.mapspec,
        })

    async def rebind_component(
        self,
        session_id: str,
        *,
        component_id: str,
        bindings: Dict[str, str],
        expected_revision: Optional[int] = None,
        origin: str = "agent",
        actor: str = "mapspec_adapter",
        mutation_id: Optional[str] = None,
    ) -> dict[str, object]:
        """Component Lifecycle V3（§19）：重绑定引用字段。"""
        res = await self._apply(
            session_id,
            RebindComponentIntent(component_id=component_id, bindings=dict(bindings)),
            expected_revision=expected_revision,
            origin=origin, actor=actor, mutation_id=mutation_id,
        )
        return _with_evidence(res, {
            "success": not res.is_error and not res.superseded,
            "mapspec": res.mapspec,
        })

    async def checkpoint(
        self, session_id: str, checkpoint_id: Optional[str] = None,
        *, origin: str = "agent", actor: str = "mapspec_adapter",
    ) -> dict[str, object]:
        res = await self._apply(session_id, CheckpointIntent(checkpoint_id=checkpoint_id), origin=origin, actor=actor)
        return _with_evidence(res, {
            "success": not res.is_error,
            "checkpoint_id": res.checkpoint_id,
            "ref_count": res.ref_count,
            "summary": f"Checkpoint '{res.checkpoint_id}' created",
        })

    async def rollback(
        self, session_id: str, checkpoint_id: str,
        *, origin: str = "agent", actor: str = "mapspec_adapter",
        expected_revision: Optional[int] = None,
    ) -> dict[str, object]:
        res = await self._apply(
            session_id, RollbackIntent(checkpoint_id=checkpoint_id),
            origin=origin, actor=actor, expected_revision=expected_revision,
        )
        superseded = bool(getattr(res, "superseded", False))
        return _with_evidence(res, {
            "success": (not res.is_error) and not superseded,
            "superseded": superseded,
            "checkpoint_id": checkpoint_id,
            "mapspec": res.mapspec,
            "summary": f"Rolled back to checkpoint '{checkpoint_id}'",
        })


mapspec_store = MapSpecStore()
