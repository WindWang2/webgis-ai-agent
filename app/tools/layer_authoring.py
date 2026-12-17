"""组合工具的图层授权 helper（工具内经注册表复用 ``webgis_layer_upsert`` 授权缝）。

背景（Open-2 视觉闭环 QA r7）：组合工具一次调用产出多份可上图结果（路线 +
起终点 + 沿线 POI；风向箭头 + 站点注记）。若只把裸 GeoJSON 回给模型，模型拿不到
``result_ref``，也未必会把结果作为图层提交 —— 实测陷入工具检索循环直至回合超时。
本 helper 让组合工具直接走与模型显式调用 ``webgis_layer_upsert`` **完全相同**的
授权缝（MapSpec 期望态 + 制图审核 + runtime_patch + add_layer 命令），返回聚合
封套：

- 以「主层」（第一份成功授权的层）那份 upsert 结果为底 —— 外形与单次 upsert
  结果同构（``mapspec`` / ``runtime_patch`` / ``mapspec_fingerprint`` /
  ``mutation_revision`` 等），但 ``mapspec`` 取**最后**一次 upsert 的权威文档
  （累积了全部层）；
- ``layers`` / ``layer_ids`` 列出全部已授权层；``commands`` 合并各层的 add_layer；
- 单层失败如实进 ``failures``（不吞、不阻断其余层）。

最终权威 mapspec 随 step_result 上行，前端 ``syncSpecLayersToStore`` 把其中每个
图层镜像成 HUD 行。先例：``scene_orchestration_tools`` 的 ``registry.dispatch``。
"""
from __future__ import annotations

import logging
from typing import Any, MutableMapping, Optional, Sequence

logger = logging.getLogger(__name__)

#: JSON 对象（避免新增 ``dict[str, Any]`` 债务棘轮计数）。
JsonDict = MutableMapping[str, Any]

#: 聚合封套里不直接沿用主层结果的键（由聚合逻辑重算 / 由调用方覆盖）。
_NOT_COPIED = ("commands", "next_action", "layer_id", "result_ref", "summary")


async def author_layers(
    session_id: Optional[str],
    specs: Sequence[JsonDict],
) -> JsonDict:
    """按序把 ``[{"role", "layer", "source_data"}]`` 授权进会话 MapSpec。

    ``source_data`` 与 ``webgis_layer_upsert`` 同契约：内联 GeoJSON、``ref:`` 引用
    或 raster 源描述。返回聚合封套（见模块说明）。
    """
    out: JsonDict = {
        "success": False,
        "partial": False,
        "layers": [],
        "layer_ids": [],
        "failures": [],
        "commands": [],
        "mapspec": None,
        "mapspec_fingerprint": None,
        "mutation_revision": None,
        "runtime_patch": None,
        "runtime_projection_fingerprint": None,
        "layer_id": None,
        "result_ref": None,
        "warnings": [],
    }
    if not session_id:
        out["failures"].append({"role": "*", "error": "缺少 session_id，图层未授权"})
        return out
    from app.agent_pi_bridge import try_get_tool_registry

    registry = try_get_tool_registry()
    if registry is None or not registry.has("webgis_layer_upsert"):
        out["failures"].append({"role": "*", "error": "工具注册表不可用，图层未授权"})
        return out

    primary: Optional[JsonDict] = None
    latest_mapspec_carrier: Optional[JsonDict] = None
    last_ref: Optional[str] = None
    for spec in specs:
        role = str(spec.get("role") or (spec.get("layer") or {}).get("id") or "")
        # 同源多图层：未给 source_data 的后续层沿用上一层铸出的 ref（共用源条目）。
        source_data = spec.get("source_data") if spec.get("source_data") is not None else last_ref
        try:
            res = await registry.dispatch(
                "webgis_layer_upsert",
                {"layer": spec.get("layer"), "source_data": source_data},
                session_id=session_id,
            )
        except Exception as exc:  # noqa: BLE001 — 单层失败披露，不阻断其余层
            out["failures"].append({"role": role, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        if not isinstance(res, dict) or not res.get("success"):
            message = (
                res.get("message") or res.get("code") or res.get("summary") or res
            ) if isinstance(res, dict) else res
            out["failures"].append({"role": role, "error": str(message)[:300]})
            continue
        out["layers"].append({
            "role": role,
            "layer_id": res.get("layer_id"),
            "result_ref": res.get("result_ref"),
        })
        out["layer_ids"].append(res.get("layer_id"))
        if isinstance(res.get("result_ref"), str):
            last_ref = res["result_ref"]
        out["commands"].extend(res.get("commands") or [])
        if isinstance(res.get("mapspec"), dict):
            latest_mapspec_carrier = res
        if primary is None:
            primary = res

    if primary is None:
        return out

    # 以最后一次 upsert 的结果为底（保留 is_compiled / cartographic_review /
    # findings / render_work 等元数据；其 mapspec 累积了全部层，指纹与修订同代）。
    carrier = latest_mapspec_carrier or primary
    for key, value in carrier.items():
        if key not in _NOT_COPIED:
            out[key] = value
    out["layer_id"] = primary.get("layer_id")
    out["result_ref"] = primary.get("result_ref")
    if isinstance(carrier.get("warnings"), list):
        out["warnings"] = [w for w in carrier["warnings"] if isinstance(w, str)]
    out["success"] = not out["failures"]
    out["partial"] = bool(out["failures"]) and bool(out["layers"])
    return out
