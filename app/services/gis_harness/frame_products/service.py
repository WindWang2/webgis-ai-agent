"""G15 frame_products 会话服务 —— bind/plan/update/unbind/status。

全部写入经 ``apply_gis_mutation``（origin=agent；用户面走 REST
SetFrameProductBody origin=user CAS），MapSpec 是唯一 desired state：
- 画幅几何身份 → ``layout.frames``（SetLayoutIntent.frames 写面）；
- 产品语义 → ``frame_product``（SetFrameProductIntent）。

科学诚实语义（与 temporal_products 同门）：
- 计划只来自真实数据桶/真实类别值/真实字段 —— 绝不虚构年份或类别；
- 单期数据不做 time_series 产品（typed refusal）；
- 共享分级资格由 shared_expression.compute 判定，拒绝时不降级伪共享；
- bind 失败不留空壳成功产品（frames 先写、产品后写；产品写失败时
  frames 登记保留 —— 注意其**不是完全惰性**：缺省（无 atlas 策略的）
  导出仍按 layout.frames 逐帧分页，每页渲染主文档整幅（无产品过滤）；
  回执如实披露该副作用）。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("gis_harness.frame_products")

#: 计划/绑定的画幅数上界（与 schema MAX_PRODUCT_FRAMES 同口径）。
MAX_PLAN_FRAMES = 12
#: F301：category_compare 去重类别基数硬上限（超出即 typed 拒绝，不截断冒充全量）。
MAX_CATEGORY_CARDINALITY = 10_000

_FRAME_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _frame_id_slug(prefix: str, value: Any) -> str:
    """值 → 稳定 frame id 片段（ASCII 可读；非拉丁值确定性短哈希保唯一）。"""
    import hashlib

    s = str(value)
    slug = _FRAME_ID_RE.sub("-", s).strip("-")
    if not slug:
        digest = hashlib.sha256(s.encode("utf-8")).hexdigest()[:8]
        return f"{prefix}-{digest}"
    return f"{prefix}-{slug}"[:64]


def _refusal(code: str, message: str, **extra: Any) -> dict[str, object]:
    out: dict[str, object] = {"status": "refused", "code": code, "message": message}
    out.update(extra)
    return out


def _extract_fc(data: Any) -> Optional[dict]:
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
            return nested
        if data.get("type") == "FeatureCollection":
            return data
    return None


async def _resolve_ref_fc(session_id: str, ref_id: str) -> Tuple[str, Dict, Optional[Dict]]:
    """ref → (resolved, descriptor, fc) —— 鉴权/缺失语义与 REST 路由一致。"""
    from app.services.session_data import session_data_manager

    resolved = await session_data_manager.resolve_alias(session_id, ref_id)
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    res = await session_data_manager.get_ref_data_shared(session_id, resolved)
    if not res.success:
        return resolved, descriptor or {}, None
    return resolved, descriptor or {}, _extract_fc(res.data)


async def _committed_spec(session_id: str) -> dict[str, object]:
    from app.services.mapspec.lifecycle_engine import mapspec_lifecycle_engine

    spec = await mapspec_lifecycle_engine.store.get_mapspec(session_id)
    return spec if isinstance(spec, dict) else {}


async def _apply(
    session_id: str,
    intent: Any,
    *,
    actor: str = "frame_products",
    expected_revision: Optional[int] = None,
    reason: Optional[str] = None,
):
    from app.services.gis_world_state import apply_gis_mutation

    return await apply_gis_mutation(
        session_id, intent, origin="agent", actor=actor,
        expected_revision=expected_revision, reason=reason,
    )


def _write_refusal(result: Any, *, step: str) -> Optional[dict[str, object]]:
    """写入结果 → typed refusal（is_error 或 superseded —— review R2-A：
    CAS 过期的 superseded 回执 is_error=False 但什么都没写，绝不能当
    成功上报（否则出现「回执 ok 而产品缺席」的空壳成功）。"""
    if getattr(result, "superseded", False):
        return _refusal(
            "mutation_superseded",
            f"frame_product {step}：MapSpec revision 已前进（CAS 过期），"
            "本次未写入 —— 重读 frame_product_status 后基于新 revision 重试。",
            correction_hint="重新 frame_product_status 取当前 revision 再提交。",
        )
    if getattr(result, "is_error", False):
        return _refusal(
            "mutation_rejected",
            f"frame_product {step} 被拒绝：{getattr(result, 'error_msg', '') or ''}",
            correction_hint=getattr(result, "correction_hint", "") or "",
        )
    return None


def _fc_bbox(fc: dict[str, object]) -> Optional[List[float]]:
    """FeatureCollection → WSEN bbox（坐标面有界遍历；非有限值跳过）。"""
    import math

    w = s = math.inf
    e = n = -math.inf
    count = 0

    def _walk(coords: Any) -> None:
        nonlocal w, s, e, n, count
        if count > 100_000:
            return
        if isinstance(coords, (list, tuple)) and coords:
            if isinstance(coords[0], (int, float)):
                count += 1
                if len(coords) >= 2:
                    x, y = float(coords[0]), float(coords[1])
                    if math.isfinite(x) and math.isfinite(y):
                        w, e = min(w, x), max(e, x)
                        s, n = min(s, y), max(n, y)
                return
            for c in coords:
                _walk(c)

    for f in (fc.get("features") or []):
        if isinstance(f, dict) and isinstance(f.get("geometry"), dict):
            _walk(f["geometry"].get("coordinates"))
    if count == 0 or not math.isfinite(w):
        return None
    return [w, s, e, n]


def _pad_bbox(bbox: List[float]) -> List[float]:
    pad_lng = max((bbox[2] - bbox[0]) * 0.05, 1e-4)
    pad_lat = max((bbox[3] - bbox[1]) * 0.05, 1e-4)
    return [bbox[0] - pad_lng, bbox[1] - pad_lat, bbox[2] + pad_lng, bbox[3] + pad_lat]


def _finite_field_values(fc: dict[str, object], field: str) -> List[float]:
    out: List[float] = []
    for f in (fc.get("features") or []):
        if not isinstance(f, dict):
            continue
        props = f.get("properties")
        if not isinstance(props, dict):
            continue
        v = props.get(field)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        fv = float(v)
        if fv == fv and fv not in (float("inf"), float("-inf")):
            out.append(fv)
    return out


def _filter_fc_where(fc: dict[str, object], where: dict[str, object]) -> dict[str, object]:
    """FC 按 where AST 过滤（evaluate_where 同词表）。"""
    from app.services.feature_pages import evaluate_where

    kept = [
        f for f in (fc.get("features") or [])
        if isinstance(f, dict) and evaluate_where(where, f)
    ]
    return {"type": "FeatureCollection", "features": kept}


# ── 计划（WP03）：真实数据 → 确定性帧计划。───────────────────────────────


def plan_from_data(
    fc: dict[str, object],
    *,
    product_kind: str,
    layer_id: str,
    ref_id: str,
    content_revision: Optional[int],
    field: Optional[str] = None,
    split_field: Optional[str] = None,
    fields: Optional[Sequence[str]] = None,
    time_field: Optional[str] = None,
    extents: Optional[Sequence[Sequence[float]]] = None,
    frames_limit: int = MAX_PLAN_FRAMES,
    title: Optional[str] = None,
) -> dict[str, object]:
    """纯函数：FeatureCollection + 参数 → 帧计划（无 IO、无写入）。

    返回 ``{"ok": True, "frames": [...], "disclosures": [...], "grid": {...}}``
    或 typed refusal dict。frames 每项携带 frame_id/title/binding
    （where 或 time_window）/参与共享分级的过滤后数据。
    """
    if frames_limit < 2 or frames_limit > MAX_PLAN_FRAMES:
        return _refusal(
            "frames_limit_invalid",
            f"frames_limit 必须在 2..{MAX_PLAN_FRAMES}（资源有界声明）",
        )
    disclosures: List[str] = []
    frames: List[dict[str, object]] = []

    if product_kind == "time_series":
        from app.services.gis_harness.temporal_products.frames import detect_time_binding

        probe = detect_time_binding(fc, time_field=time_field)
        if not probe.ok:
            return _refusal(
                "time_binding_failed", probe.message, time_field=probe.time_field)
        if "single_period" in probe.quality:
            return _refusal(
                "single_period_unsupported",
                f"数据仅覆盖单一时间期（{probe.buckets[0].label}），"
                "无法构成跨期小倍数产品；静态展示直接使用当前图层。",
                observed_label=probe.buckets[0].label,
            )
        buckets = probe.buckets
        if len(buckets) > frames_limit:
            disclosures.append(
                f"time_frames_truncated:{len(buckets)}→{frames_limit}")
            buckets = buckets[:frames_limit]
        for b in buckets:
            fid = _frame_id_slug("fp-t", b.label)
            b_start_iso = b.start.isoformat()
            b_end_iso = b.end.isoformat()
            frames.append({
                "frame_id": fid,
                "title": str(b.label),
                "time_window": {
                    "frame_id": fid, "label": str(b.label),
                    "start": b_start_iso, "end": b_end_iso,
                    "time_field": probe.time_field,
                    "time_representation": probe.representation,
                    "time_format_hint": probe.format_hint or None,
                    "granularity": probe.granularity,
                    "timezone": "UTC",
                    "layer_id": layer_id,
                },
                "binding_where": {
                    "op": "and",
                    "terms": [
                        {"op": "gte", "field": probe.time_field,
                         "value": _bucket_lo(b_start_iso, probe)},
                        {"op": "lt", "field": probe.time_field,
                         "value": _bucket_hi(b_end_iso, probe)},
                    ],
                },
                "shared_fc": None,
            })

    elif product_kind == "category_compare":
        if not split_field:
            return _refusal("category_compare_split_field_missing",
                            "category_compare 需要 split_field（类别字段名）")
        values: List[str] = []
        seen_values: set[str] = set()
        for f in (fc.get("features") or []):
            props = f.get("properties") if isinstance(f, dict) else None
            if isinstance(props, dict):
                v = props.get(split_field)
                if v is None or isinstance(v, (dict, list, bool)):
                    continue
                s = str(v)
                # F301：O(1) 集合查重（替代 O(N²) list 线性查找）；类别基数
                # 超硬上限立即 typed 拒绝并停止扫描，不做静默抽样截断。
                if s and s not in seen_values:
                    seen_values.add(s)
                    values.append(s)
                    if len(values) > MAX_CATEGORY_CARDINALITY:
                        return _refusal(
                            "category_cardinality_exceeded",
                            f"字段 {split_field!r} 的去重类别数超过硬上限 "
                            f"{MAX_CATEGORY_CARDINALITY}（小倍数对比仅适用于低基数类别字段）",
                            cardinality_limit=MAX_CATEGORY_CARDINALITY,
                            observed_values=sorted(values[:200])[:10],
                        )
        if len(values) < 2:
            return _refusal(
                "category_values_insufficient",
                f"字段 {split_field!r} 的去重类别值不足 2 个，无法构成对比产品",
                observed_values=values[:10],
            )
        if len(values) > frames_limit:
            disclosures.append(f"category_values_truncated:{len(values)}→{frames_limit}")
            values = sorted(values)[:frames_limit]
        for v in sorted(values):
            fid = _frame_id_slug("fp-c", v)
            where = {"op": "eq", "field": split_field, "value": v}
            frames.append({
                "frame_id": fid,
                "title": v,
                "time_window": None,
                "binding_where": where,
                "shared_fc": None,
            })

    elif product_kind == "variable_compare":
        if not fields or len(fields) < 2:
            return _refusal("variable_compare_fields_missing",
                            "variable_compare 需要 ≥2 个对比字段（fields）")
        for fld in fields[:frames_limit]:
            vals = _finite_field_values(fc, str(fld))
            if len(vals) < 2:
                return _refusal(
                    "field_not_quantitative",
                    f"字段 {fld!r} 有限数值不足（{len(vals)}）——不能作为对比变量",
                    field=str(fld),
                )
            fid = _frame_id_slug("fp-v", fld)
            frames.append({
                "frame_id": fid,
                "title": str(fld),
                "time_window": None,
                "binding_where": None,
                "variable_field": str(fld),
                "shared_fc": fc,  # 变量对比默认不共享分级（见 bind）
            })
        if len(fields) > frames_limit:
            disclosures.append(f"variable_fields_truncated:{len(fields)}→{frames_limit}")

    elif product_kind == "detail_frames":
        if not extents or len(extents) < 2:
            return _refusal("detail_frames_extents_missing",
                            "detail_frames 需要 ≥2 个显式 extent（主图+详图）")
        for i, ext in enumerate(extents[:frames_limit]):
            if not (isinstance(ext, (list, tuple)) and len(ext) == 4
                    and all(isinstance(v, (int, float)) for v in ext)
                    and ext[0] < ext[2] and ext[1] < ext[3]):
                return _refusal(
                    "detail_extent_invalid",
                    f"extent[{i}] 不是合法 WSEN（w<e, s<n）",
                )
            fid = _frame_id_slug("fp-d", i + 1)
            frames.append({
                "frame_id": fid,
                "title": f"视图 {i + 1}",
                "time_window": None,
                "binding_where": None,
                "extent": [float(v) for v in ext],
                "shared_fc": fc,
            })
        if len(extents) > frames_limit:
            disclosures.append(f"detail_extents_truncated:{len(extents)}→{frames_limit}")

    else:
        return _refusal("product_kind_unknown", f"未知产品种类 {product_kind!r}")

    if len(frames) < 2:
        return _refusal("plan_frames_insufficient",
                        "计划产出的画幅不足 2 个（小倍数产品的最低要求）")

    # review#9：frame_id 去重（长 slug 截断可碰撞 → 确定性哈希后缀）。
    seen_ids: set = set()
    for f in frames:
        fid = f["frame_id"]
        if fid in seen_ids:
            import hashlib

            digest = hashlib.sha256(
                str(f.get("title") or fid).encode("utf-8")).hexdigest()[:6]
            # 后缀必须**改变**字符串：fid 满 64 字符时 f"{fid}-{digest}"[:64]
            # 与 f"{fid}-x"[:64] 都是恒等变换 → while 永不退出挂死
            # plan_from_data（两类 slug 前 59 字符相同的长标签即触发）。
            # 先截断给后缀腾位再拼：哈希候选 64 字符、计数候选恒 64 字符且
            # 尾数递增两两互异 —— 每轮必生成未见 id，循环有限步收敛。
            candidate = f"{fid[:64 - len(digest) - 1]}-{digest}"
            n = 0
            while candidate in seen_ids:
                n += 1
                candidate = f"{fid[:64 - len(str(n)) - 1]}-{n}"
            f["frame_id"] = candidate
            fid = candidate
        seen_ids.add(fid)

    # 统一计算每帧参与共享分级的过滤后数据（binding_where 单一路径）。
    for f in frames:
        f["shared_fc"] = (
            _filter_fc_where(fc, f["binding_where"])
            if f.get("binding_where") else fc
        )

    bbox = _fc_bbox(fc)
    default_extent = _pad_bbox(bbox) if bbox else None
    columns = 3 if len(frames) >= 3 else len(frames)
    return {
        "ok": True,
        "product_kind": product_kind,
        "layer_id": layer_id,
        "ref_id": ref_id,
        "content_revision": content_revision,
        "field": field,
        "default_extent": default_extent,
        "frames": frames,
        "disclosures": disclosures,
        "grid": {"columns": columns, "title": title},
    }


def _bucket_lo(start_iso: str, probe: Any) -> Any:
    """桶下界值（按表示归一 —— year_int 转整数年份）。"""
    from app.services.gis_harness.temporal_products.time_filter import (
        normalize_boundary_value,
    )

    return normalize_boundary_value(
        start_iso, probe.representation, probe.granularity, "UTC",
        getattr(probe, "format_hint", "") or "")


def _bucket_hi(end_iso: str, probe: Any) -> Any:
    from app.services.gis_harness.temporal_products.time_filter import (
        normalize_boundary_value,
    )

    return normalize_boundary_value(
        end_iso, probe.representation, probe.granularity, "UTC",
        getattr(probe, "format_hint", "") or "")


# ── bind / update / unbind / status。─────────────────────────────────────


async def bind_frame_product(
    session_id: str,
    ref_id: str,
    *,
    product_kind: str,
    layer_id: Optional[str] = None,
    field: Optional[str] = None,
    split_field: Optional[str] = None,
    fields: Optional[Sequence[str]] = None,
    time_field: Optional[str] = None,
    extents: Optional[Sequence[Sequence[float]]] = None,
    frames_limit: int = MAX_PLAN_FRAMES,
    title: Optional[str] = None,
    shared: Optional[bool] = None,
    method: Optional[str] = None,
    k: Optional[int] = None,
    palette: Optional[str] = None,
    semantics: Optional[str] = None,
    unit: Optional[str] = None,
    denominator: Optional[str] = None,
    expected_revision: Optional[int] = None,
    force: bool = False,
) -> dict[str, object]:
    """ref + 参数 → 计划 → 帧登记 + 产品契约 + 共享分级（CAS 写入）。

    成功回执 refs-only：产品摘要 + 逐帧绑定 + 共享分级状态；失败 typed
    refusal（不写 MapSpec，或如披露所述仅惰性 frames 登记残留）。
    """
    resolved, descriptor, fc = await _resolve_ref_fc(session_id, ref_id)
    if fc is None:
        return _refusal(
            "ref_unavailable",
            f"ref {ref_id!r} 不可读或不是 FeatureCollection（resolved={resolved}）",
        )
    spec = await _committed_spec(session_id)
    revision = descriptor.get("content_revision")

    # 目标层：显式给出 → 必须已存在（不静默挂层）；缺省 → 首个引用该
    # ref 的层，找不到则要求先建层（诚实义务）。
    layer_ids = [
        str(layer.get("id"))
        for layer in (spec.get("layers") or [])
        if isinstance(layer, dict) and isinstance(layer.get("id"), str)
    ]
    if layer_id:
        if layer_id not in layer_ids:
            return _refusal(
                "layer_not_found",
                f"目标层 {layer_id!r} 不在当前 MapSpec —— 先建/挂载图层再绑定产品",
                available_layers=layer_ids[:8],
            )
    else:
        layer_id = layer_ids[0] if layer_ids else ""
        if not layer_id:
            return _refusal(
                "layer_not_found",
                "当前 MapSpec 没有图层 —— 先创建专题图层再绑定多画幅产品",
            )

    existing = spec.get("frame_product")
    if isinstance(existing, dict) and existing.get("enabled") and not force:
        return _refusal(
            "already_bound",
            "frame_product 已绑定；重新绑定请带 force=true（重建画幅与共享分级）",
            current_frames=len(existing.get("frames") or []),
        )

    import asyncio as _asyncio

    plan = await _asyncio.to_thread(
        plan_from_data,
        fc, product_kind=product_kind, layer_id=layer_id, ref_id=resolved,
        content_revision=revision, field=field, split_field=split_field,
        fields=fields, time_field=time_field, extents=extents,
        frames_limit=frames_limit, title=title,
    )
    if not plan.get("ok"):
        return plan

    # 共享分级（WP05）：time_series/category_compare 默认共享；
    # variable_compare/detail_frames 默认独立（显式 shared=true 才尝试）。
    want_shared = shared
    if want_shared is None:
        want_shared = product_kind in ("time_series", "category_compare")
    shared_cfg: Optional[dict[str, object]] = None
    shared_refusal: Optional[dict[str, object]] = None
    shared_field = field or plan.get("field")
    if want_shared and shared_field:
        from app.services.gis_harness.frame_products.shared_expression import (
            compute_shared_expression,
        )

        frame_datasets = [
            (f["frame_id"], f["shared_fc"]) for f in plan["frames"]
        ]
        outcome = compute_shared_expression(
            frame_datasets, shared_field,
            method=method, k=k, palette=palette,
            semantics=semantics or "other", unit=unit,
            denominator=denominator,
        )
        if outcome.refused:
            shared_refusal = {
                "code": outcome.refusal_code, "message": outcome.refusal_message,
            }
            # 资格拒绝 → 不伪共享：回落独立图例（逐帧 legend=independent）。
            want_shared = False
        else:
            shared_cfg = outcome.config
    elif want_shared and not shared_field:
        shared_refusal = {
            "code": "shared_field_missing",
            "message": "共享分级需要 field（跨画幅同一取值字段）",
        }
        want_shared = False

    # 帧登记（layout.frames 整表：保留既有非产品帧 + 新产品帧）。
    layout = spec.get("layout") if isinstance(spec.get("layout"), dict) else {}
    existing_frames = [
        f for f in (layout.get("frames") or [])
        if isinstance(f, dict)
        and str(f.get("id")) not in {fr["frame_id"] for fr in plan["frames"]}
    ]
    default_extent = plan.get("default_extent")
    new_frames: List[dict[str, object]] = []
    for f in plan["frames"]:
        entry: dict[str, object] = {
            "id": f["frame_id"],
            "title": f["title"],
            "enabled": True,
        }
        extent = f.get("extent") or default_extent
        if extent:
            entry["extent"] = extent
        new_frames.append(entry)
    frames_result = await _apply(
        session_id,
        _setlayout_frames_intent(existing_frames + new_frames),
        reason="frame_product bind: 画幅身份登记",
        expected_revision=expected_revision,
    )
    frames_refusal = _write_refusal(frames_result, step="bind frames")
    if frames_refusal is not None:
        return frames_refusal

    # 产品契约。
    product_frames: List[dict[str, object]] = []
    for f in plan["frames"]:
        slot: dict[str, object] = {
            "frame_id": f["frame_id"],
            "title": f["title"],
            "legend": "shared" if want_shared else "independent",
        }
        data: dict[str, object] = {
            "ref": resolved,
            "layer_id": layer_id,
        }
        if revision is not None:
            data["content_revision"] = int(revision)
        bind_field = f.get("variable_field") or shared_field
        if bind_field:
            data["field"] = bind_field
        if f.get("binding_where"):
            data["where"] = f["binding_where"]
        if f.get("time_window"):
            data["time_window"] = f["time_window"]
        slot["data"] = data
        product_frames.append(slot)

    config: dict[str, object] = {
        "schema_version": "frame_product.v1",
        "enabled": True,
        "product_kind": product_kind,
        "grid": plan["grid"],
        "frames": product_frames,
        "active_frame": product_frames[0]["frame_id"],
        "quality": [],
        "disclosures": [d for d in plan["disclosures"]][:8],
    }
    if shared_cfg is not None:
        config["shared_expression"] = shared_cfg
    if shared_refusal is not None:
        # 拒绝通知前置（截断不会吞掉科学拒绝原因 —— review#8）。
        config["disclosures"] = [f"shared_refused:{shared_refusal['code']}"] + (
            config["disclosures"] or [])[:7]

    # R2-A：两笔写是同一逻辑事务 —— 第二笔 CAS 基线 = 第一笔落定后的
    # revision（复用调用方旧基线必然 superseded；调用方未给基线则不 CAS）。
    chained_revision = (
        frames_result.mutation_revision
        if expected_revision is not None
        and getattr(frames_result, "mutation_revision", None) is not None
        else None
    )
    product_result = await _apply(
        session_id,
        _set_frame_product_intent(config=config),
        reason="frame_product bind: 产品契约",
        expected_revision=chained_revision,
    )
    product_refusal = _write_refusal(product_result, step="bind product")
    if product_refusal is not None:
        product_refusal["note"] = (
            "画幅登记已写入（注意：保留的 layout.frames 仍驱动缺省导出的"
            "逐帧分页 —— 每页为主文档整幅）；产品契约未写入，重试 bind 即可")
        return product_refusal

    return _product_summary(
        session_id, product_result.mutation_revision
        if hasattr(product_result, "mutation_revision") else None,
        plan=plan, shared_cfg=shared_cfg, shared_refusal=shared_refusal,
        layer_id=layer_id, ref=resolved,
    )


def _setlayout_frames_intent(frames: List[dict[str, object]]):
    from app.services.mapspec.intents import SetLayoutIntent

    return SetLayoutIntent(frames=frames)


def _set_frame_product_intent(
    *, config: Optional[dict[str, object]] = None,
    patch: Optional[dict[str, object]] = None,
    remove: bool = False,
):
    from app.services.mapspec.intents import SetFrameProductIntent

    return SetFrameProductIntent(config=config, patch=patch, remove=remove)


def _product_summary(
    session_id: str,
    revision: Optional[int],
    *,
    plan: Optional[dict[str, object]] = None,
    shared_cfg: Optional[dict[str, object]] = None,
    shared_refusal: Optional[dict[str, object]] = None,
    layer_id: str = "",
    ref: str = "",
) -> dict[str, object]:
    out: dict[str, object] = {"status": "ok", "session_id": session_id}
    if revision is not None:
        out["mutation_revision"] = revision
    if layer_id:
        out["layer_id"] = layer_id
    if ref:
        out["ref"] = ref
    if plan is not None:
        out["product_kind"] = plan.get("product_kind")
        out["frames"] = [
            {"frame_id": f["frame_id"], "title": f["title"]} for f in plan["frames"]
        ]
        out["disclosures"] = plan.get("disclosures", [])
    if shared_cfg is not None:
        out["shared_expression"] = {
            "domain_status": shared_cfg.get("domain_status"),
            "breaks": shared_cfg.get("breaks"),
            "k": shared_cfg.get("k"),
            "sample_size": shared_cfg.get("sample_size"),
        }
    if shared_refusal is not None:
        out["shared_expression_refused"] = shared_refusal
    return out


async def update_frame_product(
    session_id: str,
    patch: dict[str, object],
    *,
    expected_revision: Optional[int] = None,
) -> dict[str, object]:
    """增量控制（键级 patch：active_frame/frames/grid/shared_expression/…）。"""
    if not isinstance(patch, dict) or not patch:
        return _refusal("patch_empty", "patch 不能为空")
    result = await _apply(
        session_id, _set_frame_product_intent(patch=patch),
        reason="frame_product update", expected_revision=expected_revision,
    )
    refusal = _write_refusal(result, step="update")
    if refusal is not None:
        return refusal
    out: dict[str, object] = {"status": "ok"}
    if getattr(result, "mutation_revision", None) is not None:
        out["mutation_revision"] = result.mutation_revision
    return out


async def unbind_frame_product(
    session_id: str, *, expected_revision: Optional[int] = None
) -> dict[str, object]:
    """解绑产品语义（layout.frames 画幅登记保留 —— 身份不随产品消失）。"""
    result = await _apply(
        session_id, _set_frame_product_intent(remove=True),
        reason="frame_product unbind", expected_revision=expected_revision,
    )
    refusal = _write_refusal(result, step="unbind")
    if refusal is not None:
        return refusal
    return {
        "status": "ok",
        "note": "产品语义已移除；layout.frames 画幅登记保留（可重新绑定）",
        "disclosures": [
            "frames_registry_retained: 保留的 layout.frames 仍驱动缺省导出"
            "的逐帧分页（每页 = 主文档整幅，无产品过滤）；如不需要请经"
            "layout_set 清空 frames",
        ],
    }


async def frame_product_status(session_id: str) -> dict[str, object]:
    """refs-only 产品状态摘要（逐帧绑定/共享分级/资格，无要素载荷）。"""
    spec = await _committed_spec(session_id)
    product = spec.get("frame_product")
    if not isinstance(product, dict) or not product:
        return {"status": "ok", "bound": False}
    from app.services.gis_harness.frame_products.resolver import (
        resolve_frame_document,
    )

    frames_out: List[dict[str, object]] = []
    for slot in (product.get("frames") or []):
        if not isinstance(slot, dict):
            continue
        fid = str(slot.get("frame_id") or "")
        entry: dict[str, object] = {"frame_id": fid, "title": slot.get("title")}
        data = slot.get("data") if isinstance(slot.get("data"), dict) else {}
        if data:
            entry["binding"] = {
                "ref": data.get("ref"), "layer_id": data.get("layer_id"),
                "field": data.get("field"),
                "content_revision": data.get("content_revision"),
                "has_where": bool(data.get("where")),
                "has_time_window": bool(data.get("time_window")),
            }
        try:
            res = resolve_frame_document(spec, fid)
            entry["resolve"] = {
                "fingerprint": res.fingerprint,
                "applied": list(res.applied),
                "filtered_feature_count": res.filtered_feature_count,
            }
        except Exception as exc:  # noqa: BLE001 — 状态面如实披露解析失败
            entry["resolve"] = {"error": f"{type(exc).__name__}: {exc}"}
        frames_out.append(entry)
    shared = product.get("shared_expression")
    out = {
        "status": "ok",
        "bound": True,
        "enabled": product.get("enabled"),
        "product_kind": product.get("product_kind"),
        "grid": product.get("grid"),
        "active_frame": product.get("active_frame"),
        "frames": frames_out,
        "shared_expression": (
            {
                "field": shared.get("field"),
                "domain_status": shared.get("domain_status"),
                "breaks": shared.get("breaks"),
                "k": shared.get("k"),
                "eligibility": shared.get("eligibility"),
            }
            if isinstance(shared, dict) else None
        ),
        "quality": product.get("quality", []),
        "disclosures": product.get("disclosures", []),
    }
    # WP11：逐画幅终验（有界 frame 证据；观察回执缺席 = 诚实 not_observed）。
    # G25：浏览器多画幅运行时经 cartographic-observation 上报的 frames 行
    # （服务端 fingerprint 门已盖章 revision）接入 observed —— 逐画幅观察
    # 从「契约」变「真值」；缺席 = not_observed（绝不伪造 live_observed）。
    from app.services.gis_harness.frame_products.verification import (
        verify_frame_product,
    )

    observed: Dict[str, dict[str, object]] = {}
    current_mutation_revision: Optional[int] = None
    try:
        from app.services.session_data import session_data_manager

        state = await session_data_manager.get_map_state(session_id)
        mut_rev = state.get("_cartographic_mutation_revision")
        if isinstance(mut_rev, int):
            current_mutation_revision = mut_rev
        stored = state.get("_cartographic_observation")
        if isinstance(stored, dict) and isinstance(stored.get("frames"), list):
            stamped_revision = stored.get("mapspec_revision")
            for row in stored["frames"]:
                if not isinstance(row, dict):
                    continue
                fid = row.get("frame_id")
                mode = row.get("mode")
                if not isinstance(fid, str) or not isinstance(mode, str):
                    continue
                # 服务端盖章 revision 优先（客户端 mapspec_revision 是诊断值）。
                revision = (
                    stamped_revision
                    if isinstance(stamped_revision, int)
                    else row.get("mapspec_revision")
                )
                entry: dict[str, object] = {
                    "revision": revision if isinstance(revision, int) else -1,
                    "mode": mode,
                }
                if isinstance(row.get("fingerprint"), str):
                    entry["fingerprint"] = row["fingerprint"]
                observed[fid] = entry
    except Exception:  # noqa: BLE001 — 观察读取失败按缺席（不阻断 status）
        observed = {}

    out["verification"] = verify_frame_product(
        spec,
        observed or None,
        mapspec_revision=current_mutation_revision,
    )
    return out
