"""Inline raster-result mounting for the unified tool dispatch seam."""
from __future__ import annotations

import logging
import uuid

from app.lib.cancellation import OperationCancelled

logger = logging.getLogger(__name__)


def _raster_source_has_array(raster_source: dict[str, object]) -> bool:
    """Return whether a raster_source contract carries a live ndarray."""
    import numpy as np

    return any(
        isinstance(raster_source.get(key), np.ndarray)
        for key in ("array", "ndvi_array", "raster_array", "dem_array")
    )


async def mount_inline_raster_source(
    result: dict[str, object],
    *,
    session_id: str,
    tool_name: str,
) -> dict[str, object]:
    """Mount an inline raster result and strip ndarray payloads before dispatch.

    The raster tool family returns ``raster_source`` contracts containing live
    ndarrays.  They must be mounted through the authoritative MapSpec store and
    removed from the LLM-facing payload, which crosses a JSON boundary.
    Mounting failures degrade honestly: arrays are still stripped and the error
    is reported on the result.
    """
    raster_source = result.get("raster_source")
    if not isinstance(raster_source, dict) or not _raster_source_has_array(raster_source):
        return result

    mounted_result = dict(result)
    raster_id = f"{tool_name}_{uuid.uuid4().hex[:12]}"
    mount_error: str | None = None
    try:
        from app.services.mapspec_store import mapspec_store

        upsert_res = await mapspec_store.layer_upsert(
            session_id,
            {"id": raster_id, "type": "raster", "source": raster_id},
            # The converter owns the nested raster_source contract; pass it
            # through intact so array/bounds/palette/render_params survive.
            source_data={
                "type": "raster",
                "raster_source": dict(raster_source),
            },
            actor="tool_dispatch_raster_seam",
        )
        if (
            not isinstance(upsert_res, dict)
            or upsert_res.get("success") is not True
            or upsert_res.get("is_error")
            or upsert_res.get("superseded")
        ):
            detail = ""
            if isinstance(upsert_res, dict):
                detail = str(
                    upsert_res.get("error")
                    or upsert_res.get("message")
                    or upsert_res.get("error_code")
                    or ""
                )
            raise RuntimeError(detail or "layer_upsert did not commit layer")
        mounted_result["raster_layer_id"] = raster_id
    except OperationCancelled:
        # F352：取消绝不在挂载 seam 被吞 —— 原样上抛给工具管道记为 cancelled。
        raise
    except Exception as exc:  # noqa: BLE001 — degradation must remain truthful
        logger.warning(
            "[dispatch] raster_source mount failed for %s: %s",
            tool_name,
            exc,
        )
        mount_error = f"栅格图层挂载失败: {exc}"

    # ndarray values can never cross the pi-tools JSON serialization boundary.
    import numpy as np

    slim_raster_source = {
        key: value
        for key, value in raster_source.items()
        if key != "array" and not isinstance(value, np.ndarray)
    }
    slim_raster_source["mounted"] = mount_error is None
    if mount_error is None:
        slim_raster_source["layer_id"] = raster_id
    mounted_result["raster_source"] = slim_raster_source
    if mount_error is not None:
        mounted_result.pop("raster_layer_id", None)
        mounted_result["raster_mount_error"] = mount_error
    return mounted_result


__all__ = ["mount_inline_raster_source"]
