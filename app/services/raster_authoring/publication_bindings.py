"""G26 出版冻结：一次读 MapSpec + 逐层 owner 校验的栅格绑定。

复用 G20 的冻结纪律（``frozen_layers`` 的 CAS/单读/复检模式），但冻结的是
**整份文档**（矢量 + 栅格同修订）并产出可序列化的 per-layer 绑定
（scoped 安全路径 + stat 身份 + 已冻结 RasterExpressionSpec）—— 供同步
编译面（mapspec_to_svg / publication_export / worker 子进程）按窗口渲染。

纪律：
- 一次读 = 一个冻结快照；绑定解析后复检修订，移动即 ``CAS_SUPERSEDED``。
- ``resolve_source``（owner 三重校验）+ ``STALE_BINDING`` 复核 + stat 冻结；
  离线产物只携带嵌入 bytes，绝不写 session URL / owner token。
- 无 raster_style 的层不进绑定（矢量编译面自理）；绑定失败的层不静默：
  typed 失败上抛（blocking）或按调用方策略进 ``unbound`` 披露。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from app.schemas.raster_spec import RasterExpressionError


def _binding_payload(layer_id: str, source_id: str, ref_id: str, path: str,
                     stat_key: tuple[int, int], spec_payload: Dict[str, Any],
                     style_id: str, data_revision: str, crs: Optional[str],
                     source_bounds: Optional[List[float]]) -> Dict[str, Any]:
    """绑定 → JSON 可序列化 dict（跨 worker 子进程边界 / manifest 共用）。"""
    return {
        "layer_id": layer_id,
        "source_id": source_id,
        "ref_id": ref_id,
        "path": path,
        "stat_key": [int(stat_key[0]), int(stat_key[1])],
        "spec": spec_payload,
        "style_id": style_id,
        "data_revision": data_revision,
        "crs": crs,
        "source_bounds": source_bounds,
    }


async def freeze_raster_bindings(
    session_id: str,
    document: Dict[str, Any],
    *,
    revision: int,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
    on_unresolvable: str = "raise",
) -> Dict[str, Any]:
    """冻结文档 → 数值栅格层绑定（见模块 docstring）。

    ``document``/``revision`` 由调用方按 ``frozen_layers`` 同模式先行读取
    （一次读冻结）；本函数只做逐层 owner 校验 + 绑定，结束后由调用方复检
    修订（见 ``mixed_map_export``）。``on_unresolvable``：
    ``raise``（默认，blocking）或 ``disclose``（层进 unbound，partial 导出）。
    """
    from app.services.raster_authoring.service import (
        current_revision,
        resolve_committed_expression,
    )
    from app.services.raster_authoring.source import resolve_source

    if on_unresolvable not in ("raise", "disclose"):
        raise ValueError("on_unresolvable must be 'raise' or 'disclose'")

    sources = document.get("sources")
    sources = sources if isinstance(sources, dict) else {}
    bindings: Dict[str, Dict[str, Any]] = {}
    unbound: List[Dict[str, Any]] = []

    seen_refs: Dict[str, Any] = {}
    for layer in document.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        lid = str(layer.get("id") or "")
        if not isinstance(layer.get("raster_style"), dict):
            continue  # 矢量层 / 非数值栅格层 —— 编译面既有语义
        try:
            committed = await resolve_committed_expression(
                session_id, lid, mapspec=document, mapspec_revision=revision,
            )
        except RasterExpressionError as exc:
            if on_unresolvable == "disclose":
                unbound.append({"layer_id": lid, "code": exc.code,
                                "message": exc.message})
                continue
            raise
        ref_id = committed.ref_id
        if ref_id in seen_refs:
            src = seen_refs[ref_id]
        else:
            try:
                src = await resolve_source(
                    session_id, ref_id, owner_token,
                    trusted_dispatch=trusted_dispatch,
                )
            except RasterExpressionError as exc:
                if on_unresolvable == "disclose":
                    unbound.append({"layer_id": lid, "code": exc.code,
                                    "message": exc.message})
                    continue
                raise
            seen_refs[ref_id] = src
        if src.data_revision != committed.spec.data_revision:
            # 与 export_snapshot 同判：数据修订漂移 → 拒绝导出，不混版本。
            if on_unresolvable == "disclose":
                unbound.append({"layer_id": lid, "code": "STALE_BINDING",
                                "message": "raster source revision drifted from the committed expression"})
                continue
            raise RasterExpressionError(
                "STALE_BINDING",
                "the raster source data revision no longer matches the committed "
                "expression binding",
                status_code=409,
                correction_hint="Re-commit the raster expression against the current data revision.",
            )
        try:
            stat = os.stat(src.path)
            stat_key = (stat.st_mtime_ns, stat.st_size)
        except OSError as exc:
            if on_unresolvable == "disclose":
                unbound.append({"layer_id": lid, "code": "SOURCE_UNAVAILABLE",
                                "message": "frozen raster file is unreadable"})
                continue
            raise RasterExpressionError(
                "SOURCE_UNAVAILABLE", "frozen raster file is no longer readable",
                status_code=404,
            ) from exc
        source_entry = sources.get(committed.source_id)
        declared_bounds = None
        if isinstance(source_entry, dict) and isinstance(
                source_entry.get("bounds"), list) and len(source_entry["bounds"]) == 4:
            try:
                declared_bounds = [float(v) for v in source_entry["bounds"]]
            except (TypeError, ValueError):
                declared_bounds = None
        bindings[lid] = _binding_payload(
            lid, committed.source_id, ref_id, src.path, stat_key,
            committed.spec.model_dump(mode="json"), committed.spec.style_id,
            committed.spec.data_revision, src.crs, declared_bounds,
        )

    # 复检：绑定解析（含 IO）期间修订移动 → 拒绝，不拼两个修订。
    if await current_revision(session_id) != revision:
        raise RasterExpressionError(
            "CAS_SUPERSEDED",
            "MapSpec revision changed while the publication bindings were being frozen",
            status_code=409,
            correction_hint="Re-export the current committed state.",
        )
    return {"revision": revision, "bindings": bindings, "unbound": unbound}


#: raster-dem 源 url → 会话 terrain ref 的路径形态（terrain-tiles 路由同源）。
_TERRAIN_URL_RE_MARK = "/terrain-tiles"


def _terrain_ref_from_url(url: str) -> Optional[str]:
    """raster-dem 源 url（``…/layers/data/{ref}/terrain-tiles/…``）→ 会话 ref。

    摄入侧的 tiles_url_template 直接内嵌 ``ref:terrain-*``（冒号在路径段
    合法）；非 terrain-tiles 形态的 url（外部地形服务）返回 None —— 出版
    链离线嵌入消费不到它，按 DEM 缺席披露。
    """
    if not isinstance(url, str) or _TERRAIN_URL_RE_MARK not in url:
        return None
    marker = "/layers/data/"
    head, _, tail = url.partition(marker)
    if not tail:
        return None
    ref = tail.split("/", 1)[0]
    ref = ref.split("?", 1)[0]
    if not ref:
        return None
    return ref if ref.startswith("ref:") else f"ref:{ref}"


async def freeze_hillshade_bindings(
    session_id: str,
    document: Dict[str, Any],
    *,
    revision: int,
    on_unresolvable: str = "raise",
) -> Dict[str, Any]:
    """冻结文档 → hillshade 层绑定（P3 出版链地形晕渲嵌入）。

    与 :func:`freeze_raster_bindings` 同纪律（一次读冻结 / 尾部 revision
    复检 / 绑定失败不静默），差异面：

    - 数据面 = MapSpec raster-dem 源的**会话 terrain ref**（url 内嵌
      ``ref:terrain-*``；外部地形服务离线不可达 → ``hillshade_dem_missing``；
      会话 store 按 session 键隔离，owner 校验在导出入口已过 —— 同
      ``publication_export.hydrate_ref_sources`` 先例，无需 owner token）；
    - 绑定携带预渲染参数：``mode:"hillshade"`` + ``cell_size``（receipt
      ``ground_sample_distance_m``，冻结期固化 —— 导出期不重估）+
      ``azimuth``/``altitude``（层 paint 覆写或缺省 315/45）；
    - unbound code 词表：``hillshade_dem_missing``（DEM 数据面缺席/不可
      解析）/ ``hillshade_window_failed``（DEM 在但冻结身份/gsd 不合格
      —— 上层映射 ``hillshade_not_vectorizable`` 语义）。
    """
    import os

    if on_unresolvable not in ("raise", "disclose"):
        raise ValueError("on_unresolvable must be 'raise' or 'disclose'")

    sources = document.get("sources")
    sources = sources if isinstance(sources, dict) else {}

    def _unbound_or_raise(lid: str, code: str, message: str) -> None:
        if on_unresolvable == "disclose":
            unbound.append({"layer_id": lid, "code": code, "message": message})
            return
        raise RasterExpressionError(code, message, status_code=422)

    bindings: Dict[str, Dict[str, Any]] = {}
    unbound: List[Dict[str, Any]] = []
    seen_refs: Dict[str, Any] = {}
    for layer in document.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        if str(layer.get("type") or "") != "hillshade":
            continue
        lid = str(layer.get("id") or "")
        sid = layer.get("source")
        src = sources.get(sid) if isinstance(sid, str) else None
        if not isinstance(src, dict) or str(src.get("type") or "") != "raster-dem":
            _unbound_or_raise(lid, "hillshade_dem_missing",
                              f"hillshade layer {lid!r} has no resolvable raster-dem source")
            continue
        ref = _terrain_ref_from_url(str(src.get("url") or ""))
        if ref is None:
            _unbound_or_raise(lid, "hillshade_dem_missing",
                              "raster-dem source url does not reference a session terrain ref")
            continue

        from app.services.session_data import session_data_manager

        if ref in seen_refs:
            payload = seen_refs[ref]
        else:
            try:
                payload = await session_data_manager.get(session_id, ref)
            except Exception:  # noqa: BLE001 - per-ref best-effort → 诚实披露
                payload = None
            seen_refs[ref] = payload
        if not isinstance(payload, dict) or not payload.get("file_path"):
            _unbound_or_raise(lid, "hillshade_dem_missing",
                              f"terrain ref {ref} is unavailable in this session")
            continue
        if str(payload.get("kind") or "") != "terrain_dem":
            # P3（review C P3-1）：kind 判据与 terrain-tiles 路由一致 ——
            # 非摄入链 terrain payload 不充当 DEM（fail-closed，不猜）。
            _unbound_or_raise(lid, "hillshade_dem_missing",
                              f"session ref {ref} is not a terrain_dem payload")
            continue
        receipt = payload.get("receipt") if isinstance(payload.get("receipt"), dict) else {}
        gsd = receipt.get("ground_sample_distance_m")
        try:
            cell_size = float(gsd) if not isinstance(gsd, bool) else float("nan")
        except (TypeError, ValueError):
            cell_size = float("nan")
        bbox = receipt.get("bbox_epsg4326")
        source_bounds: Optional[List[float]] = None
        if isinstance(bbox, list) and len(bbox) == 4:
            try:
                vals = [float(v) for v in bbox]
                if all(v == v and abs(v) != float("inf") for v in vals) \
                        and vals[0] < vals[2] and vals[1] < vals[3]:
                    source_bounds = vals
            except (TypeError, ValueError):
                source_bounds = None
        if not (cell_size > 0) or cell_size != cell_size:
            _unbound_or_raise(
                lid, "hillshade_window_failed",
                "terrain receipt carries no usable ground_sample_distance_m "
                "(hillshade refuses to guess metres per pixel)")
            continue

        path = str(payload.get("file_path"))
        # SEC：scoped 路径校验（与 terrain-tiles 路由同款防御纵深 ——
        # payload.file_path 虽由摄入链写入，但 session store 写面不止
        # 摄入一条路；resolve 在允许数据根之外即拒绝，绝不渲染越界文件）。
        from app.services.scoped_raster_paths import resolve_scoped_raster_path

        try:
            path = str(resolve_scoped_raster_path(path, session_id=session_id))
        except ValueError:
            _unbound_or_raise(lid, "hillshade_window_failed",
                              "DEM file path is outside the session's scoped roots")
            continue
        try:
            stat = os.stat(path)
            stat_key = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            _unbound_or_raise(lid, "hillshade_window_failed",
                              "frozen DEM file is unreadable")
            continue

        paint = layer.get("paint") if isinstance(layer.get("paint"), dict) else {}

        def _paint_float(key: str, default: float) -> float:
            raw = paint.get(key, default)
            if isinstance(raw, bool):
                return default  # P3（review C P3-2）：bool 不是光源参数
            try:
                val = float(raw)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return default
            return val if val == val and abs(val) != float("inf") else default

        bindings[lid] = {
            "layer_id": lid,
            "source_id": str(sid or ""),
            "ref_id": ref,
            "path": path,
            "stat_key": [int(stat_key[0]), int(stat_key[1])],
            "mode": "hillshade",
            "cell_size": cell_size,
            "azimuth": _paint_float("azimuth", 315.0),
            "altitude": _paint_float("altitude", 45.0),
            "encoding": str(src.get("encoding") or ""),
            "spec": {},
            "style_id": "",
            "data_revision": str(payload.get("content_sha256") or ""),
            "crs": None,
            "source_bounds": source_bounds,
        }

    # 复检：绑定解析期间修订移动 → 拒绝，不拼两个修订（与数值栅格同判）。
    from app.services.raster_authoring.service import current_revision

    if await current_revision(session_id) != revision:
        raise RasterExpressionError(
            "CAS_SUPERSEDED",
            "MapSpec revision changed while the hillshade bindings were being frozen",
            status_code=409,
            correction_hint="Re-export the current committed state.",
        )
    return {"revision": revision, "bindings": bindings, "unbound": unbound}


__all__ = ["freeze_raster_bindings", "freeze_hillshade_bindings"]
