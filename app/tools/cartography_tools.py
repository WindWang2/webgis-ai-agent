"""webgis_* Canonical Cartography Tools for MapSpec Harness."""
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool
from app.services.mapspec_store import mapspec_store
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import is_unavailable_ref
from app.utils.best_effort import best_effort
from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    DictArg,
    OptDictArg,
    OptDictListArg,
    OptNumListArg,
    OptStrDictArg,
)

logger = logging.getLogger(__name__)

# HARNESS-V3 / BE-3: adapter 结果中的证据字段，必须透传到工具结果——
# harness MapSpecValidity 阶梯读 is_compiled；被拒绝的 mutation 需要
# message + correction_hint 让 LLM 自愈（此前包装层硬编码 success:True，
# 丢弃全部证据，导致生产证据链断裂）。
_EVIDENCE_KEYS = (
  "is_compiled",
  "warnings",
  "checkpoint_id",
  "correction_hint",
  "message",
  "cartography_findings",
  "cartographic_review",
  "mapspec_fingerprint",
  "runtime_observation_seq",
  "runtime_projection_fingerprint",
  "mutation_revision",
)


def _forward_evidence(res: Dict[str, Any], out: Dict[str, Any]) -> Dict[str, Any]:
  """透传 adapter 证据字段，并从 adapter 结果推导 success（不再硬编码 True）。"""
  out["success"] = bool(res.get("success", False))
  for key in _EVIDENCE_KEYS:
    if key in res and res[key] is not None:
      out[key] = res[key]
  return out


def _descriptor_profile(descriptor: Dict[str, Any]) -> Dict[str, Any]:
  """Project an O(1) ref descriptor into truthful spatial review metadata.

  #688 投影族注：本函数是**空间审查元数据**的精简投影（无 view/temporal）；
  授权路径的完整 profile 派生用 spatial_meta_profiler.profile_from_descriptor
  （形状属主），mapspec_store 侧已委托之。改 descriptor 键名时三处同查。
  """
  return {
      "featureCount": descriptor.get("feature_count"),
      "geometryTypes": list(descriptor.get("geometry_types") or []),
      "bbox": descriptor.get("bbox"),
      "fields": {},
      "fields_status": "unknown",
      # RFC 7946 convention is not proof of the stored dataset's CRS. Unknown
      # remains unknown until the producing tool supplies explicit metadata.
      "crs": None,
      "crs_status": "unknown",
  }


# ── G29（WP06-A）：裸名数据源的目录解析与同名歧义决策 ────────────────────

_URL_PATH_HINTS = ("http://", "https://", "://", "file://")
_FILE_EXT_HINTS = (
    ".geojson", ".json", ".csv", ".gpkg", ".shp", ".zip", ".tif", ".tiff",
    ".png", ".jpg", ".parquet", ".topojson", ".kml", ".gpx",
)


def _looks_like_url_or_path(name: str) -> bool:
  """URL/文件路径形态（保持既有直通语义，不进目录解析）。"""
  lowered = name.lower()
  return (
      any(h in lowered for h in _URL_PATH_HINTS)
      or lowered.startswith(("/", "\\\\", "C:\\"))
      or lowered.endswith(_FILE_EXT_HINTS)
  )


import re as _re

_PSEUDO_REF_RE = _re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_PSEUDO_REF_ALLOWED_SCHEMES = ("http:", "https:", "ftp:", "file:", "data:", "ref:")


def _is_unresolvable_pseudo_ref(value: str) -> bool:
  """scheme 样伪 ref 串判定（QA-25 Case-10 r2：upload:25 静默沦为伪 URL）。

  `upload:25`/`export:3` 这类串不是合法 URL（无 `//`、scheme 非受信词表），
  MapLibre 永远取不到数；它们穿透别名/目录解析后会被 store_data 当作 url
  静默写入 source entry——图层空载、agent 零反馈。此处只认形态：scheme 样
  前缀 + 无 `//` + scheme 不在受信词表。合法 data:URI 与 ref: 显式引用放行。
  """
  if not isinstance(value, str) or "://" in value:
    return False
  m = _PSEUDO_REF_RE.match(value)
  if not m:
    return False
  lowered = value.lower()
  # data: 仅当构成合法 data URI（含逗号分隔的载荷）时放行——`data:7`
  # 这类裸串不是 data URI，按伪 ref 处理。
  if lowered.startswith("data:"):
    return "," not in value
  return not any(lowered.startswith(s) for s in _PSEUDO_REF_ALLOWED_SCHEMES)


async def _bare_name_catalog_candidates(
    session_id: str, name: str
) -> List[Dict[str, Any]]:
  """按**精确显示名**解析会话数据目录（session 范围、可绑定 ref）。

  返回候选列表（display/ref/extent/date/feature_count）。目录查询失败时
  返回空列表（退回既有 URL/path 行为，绝不因目录故障阻断图层操作）。
  """
  try:
    from app.services.data_catalog.catalog import CatalogFilter, get_data_catalog

    result = await get_data_catalog().search(
        session_id=session_id, filter_=CatalogFilter(keyword=name), limit=30,
        owner=session_id,
    )
  except Exception:  # noqa: BLE001 — 目录是增值解析面，失败退回原语义
    logger.debug("[webgis_layer_upsert] catalog name lookup failed", exc_info=True)
    return []
  candidates: List[Dict[str, Any]] = []
  for entry in result.entries:
    if (entry.name or "") != name:
      continue  # 精确同名（关键词命中但异名的不是歧义对象）
    if entry.scope != "session" or not entry.entry_id:
      continue  # 只绑定会话 ref（upload/fabric 引用不经 layer_upsert 直取）
    updated = ""
    for tag in (getattr(entry, "tags", None) or []):
      # 版本标签（如 as_of=2024-05-01）：同名的不同数据版本以业务日期区分，
      # 注册时间只是兜底（G29 §5：范围/日期等必要信息区分候选）。
      tag_text = str(tag)
      if tag_text.startswith("as_of=") and len(tag_text) >= 11:
        updated = tag_text[len("as_of="):][:10]
        break
    if not updated:
      if getattr(entry, "updated_at", None):
        updated = str(entry.updated_at)[:10]
      elif getattr(entry, "created_at", None):
        updated = str(entry.created_at)[:10]
    extent = entry.extent if isinstance(entry.extent, list) and len(entry.extent) == 4 else None
    display = name
    extra = []
    if updated:
      extra.append(f"版本日期 {updated}")
    if extent:
      extra.append(f"范围 [{extent[0]:.2f},{extent[1]:.2f},{extent[2]:.2f},{extent[3]:.2f}]")
    if entry.feature_count:
      extra.append(f"{entry.feature_count} 要素")
    if extra:
      display = f"{name}（{'；'.join(extra)}）"
    candidates.append({
        "display": display[:160],
        "value": entry.entry_id,
        "extent": extent,
        "date": updated,
        "feature_count": entry.feature_count,
    })
  return candidates


async def _resolve_bare_name_source(
    session_id: str, name: str
) -> Optional[Dict[str, Any]]:
  """裸名 source 的目录解析结果。

  返回 None（无候选 → 既有 URL/path 语义不变）/ {"ref": ...}（唯一命中 →
  直接绑定，输出披露）/ {"envelope_result": ...}（同名 ≥2 → 运行中决策
  封套；用户选择后模型以返回 ref 续做图层绑定）。
  """
  if not name or _looks_like_url_or_path(name):
    return None
  candidates = await _bare_name_catalog_candidates(session_id, name)
  if not candidates:
    return None
  if len(candidates) == 1:
    return {"ref": candidates[0]["value"]}
  # 同名 ≥2：铸造受信决策封套（全量候选过 mint —— >8 由 mint 上限拒绝，
  # 引导缩小范围；不静默截断，见 review P2-2）。
  from app.services.chat.pi_interaction_envelope import (
      envelope_result,
      mint_envelope,
  )

  token, error = mint_envelope(
      tool_name="webgis_layer_upsert",
      kind="select",
      title=f"检测到 {len(candidates)} 个同名数据源「{name}」，请选择要使用的一个",
      options=[{"display": c["display"], "value": c["value"]} for c in candidates],
      timeout_ms=10 * 60 * 1000,
      business={"target": "dataset_choice", "dataset_name": name[:80]},
  )
  if error:
    return {"error": error, "candidate_count": len(candidates)}
  return {"envelope_result": envelope_result(token)}


def fingerprint_metadata(value: Any, prefix: str) -> str:
  payload = json.dumps(
      value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
  ).encode("utf-8")
  return f"{prefix}-sha256:{hashlib.sha256(payload).hexdigest()}"


def runtime_patch(
    reviewed_layer: Dict[str, Any],
    result_ref: Optional[str],
    mapspec_fingerprint: Optional[str],
    repair_attempts: List[Dict[str, Any]],
) -> Dict[str, Any]:
  paint = reviewed_layer.get("paint") if isinstance(reviewed_layer.get("paint"), dict) else {}
  opacity = next(
    (
      float(paint[key]) for key in (
        "opacity", "fill-opacity", "line-opacity", "circle-opacity", "raster-opacity"
      )
      if isinstance(paint.get(key), (int, float)) and not isinstance(paint.get(key), bool)
    ),
    1.0,
  )
  patch: Dict[str, Any] = {
    "layer_id": reviewed_layer.get("id"),
    "result_ref": result_ref,
    "visible": (
      reviewed_layer.get("visible") is not False
      and (reviewed_layer.get("layout") or {}).get("visibility") != "none"
    ),
    "opacity": opacity,
    "legend_spec": reviewed_layer.get("legend_spec"),
    "mapspec_fingerprint": mapspec_fingerprint,
    "repair_attempts": repair_attempts[:2],
  }
  runtime_style: Dict[str, Any] = {}
  color = next(
    (
      paint[key] for key in ("color", "fill-color", "line-color", "circle-color")
      if isinstance(paint.get(key), str)
    ),
    None,
  )
  if color:
    runtime_style["color"] = color
  for source_key, target_key in (
    ("fill-outline-color", "strokeColor"),
    ("line-width", "strokeWidth"),
    ("circle-radius", "pointSize"),
  ):
    value = paint.get(source_key)
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
      runtime_style[target_key] = value
  # 热力图层：把契约记录里的显式 radius_px 投影进 HUD style（旧路径只靠
  # legend 重建 paint，radius 一律回落默认——显式像素语义就此到达前端）。
  if reviewed_layer.get("type") == "heatmap":
    heat_meta = reviewed_layer.get("heatmap")
    if isinstance(heat_meta, dict) and isinstance(heat_meta.get("radius_px"), int):
      runtime_style["radius_px"] = heat_meta["radius_px"]
  if runtime_style:
    patch["style"] = runtime_style
  patch["projection_fingerprint"] = fingerprint_metadata(
      {
        key: patch.get(key)
        for key in ("layer_id", "result_ref", "visible", "opacity", "legend_spec", "style")
      },
      "runtime",
  )
  return patch


# Back-compat private aliases (ARCH-19): services-layer callers now import the
# public names; any remaining private consumers keep working.
_fingerprint_metadata = fingerprint_metadata
_runtime_patch = runtime_patch


class WebgisProjectInitArgs(BaseModel):
  view: OptDictArg = Field(default=None, description="初始视图，如 {'center': [120.1, 30.2], 'zoom': 10}")
  thresholds: OptDictArg = Field(default=None, description="运行阈值，如 {'maxFeatures': 50000}")


class WebgisViewSetArgs(BaseModel):
  center: OptNumListArg = Field(default=None, description="中心点经纬度 [lng, lat]")
  zoom: Optional[float] = Field(default=None, description="缩放级别 (1~20)")
  pitch: Optional[float] = Field(default=None, description="倾角 (0~85)")
  bearing: Optional[float] = Field(default=None, description="旋转角 (-180~180)")


class WebgisStateGetArgs(BaseModel):
  pass


class WebgisSourceProfileArgs(BaseModel):
  source_id: str = Field(..., description="数据源唯一标识符，如 'earthquakes'")
  geojson_data: OptStrDictArg = Field(..., description="GeoJSON 数据对象、数据引用 ref:xxx 或 URL/文件路径")


class WebgisLayerUpsertArgs(BaseModel):
  layer: DictArg = Field(..., description="图层规范（id/source/type/paint/layout/label；label={field:'name'} 标注）")
  source_data: OptStrDictArg = Field(default=None, description="可选的 GeoJSON 数据对象或引用 ref:xxx，供自动分析与视图计算")


class WebgisLayerRemoveArgs(BaseModel):
  layer_id: str = Field(..., description="要移除的图层 ID")


class WebgisLayoutSetArgs(BaseModel):
  legend: OptDictArg = Field(default=None, description="图例配置，如 {'title': '标题', 'position': 'top-right', 'visible': True}")
  controls: OptDictListArg = Field(default=None, description="地图控件配置列表")
  margins: OptDictArg = Field(default=None, description="边距配置")
  labels: OptDictArg = Field(
      default=None,
      description="导出注记配置：collision='deterministic'、maxLabels、obstaclePolicy、forbiddenZones")
  components: OptDictListArg = Field(
      default=None,
      description="组件列表（整体替换；局部用webgis_component_update）："
                  "CartographyComponent={id,type,enabled,position,priority,style,options};"
                  "type为制图组件封闭词表（图例/色条/指北针/比例尺/统计/图表/导出布局等）")


class WebgisValidateArgs(BaseModel):
  pass


class WebgisCompileMaplibreArgs(BaseModel):
  pass


class WebgisCheckpointArgs(BaseModel):
  checkpoint_id: Optional[str] = Field(default=None, description="可选的快照名称 ID")


class WebgisRollbackArgs(BaseModel):
  checkpoint_id: str = Field(..., description="要回滚到的快照 ID")
  confirm: bool = Field(False, description="必须显式 true（回滚整份覆盖当前 MapSpec 与图层，需用户确认）")
  expected_revision: Optional[int] = Field(None, description="可选 CAS 基线（不匹配则 superseded 拒绝）")


class WebgisRuntimeValidateArgs(BaseModel):
  pass


class WebgisCartographyStatusArgs(BaseModel):
  pass


def _coerce_stringified_paint(layer_dict: Dict[str, Any]) -> Dict[str, Any]:
  """信任边界归一（Open-16/17 QA 根因）：LLM 常把 paint 表达式写成 JSON
  字符串而非数组——原样透传则表达式永不生效且全线 fallback。对 ``paint``
  （及 ``layout``）中以 ``[``/``{`` 起首的字符串值试 ``json.loads``：出
  list/dict 则矫正，解析失败或合法颜色串原样保留（诚实缺省不猜测）。
  合法颜色（hsla/rgba/#hex/具名色）永不以括号起首，零误伤面。"""
  import json as _json
  for slot in ("paint", "layout"):
    bag = layer_dict.get(slot)
    if not isinstance(bag, dict):
      continue
    for key, value in list(bag.items()):
      if not isinstance(value, str):
        continue
      stripped = value.strip()
      if not stripped or stripped[0] not in "[{":
        continue
      try:
        parsed = _json.loads(stripped)
      except Exception:  # noqa: BLE001 — 坏串保留原样
        continue
      if isinstance(parsed, (list, dict)):
        bag[key] = parsed
  return layer_dict


#: maplibre style-spec 的 layout 属性格式键（按图层类型）。QA-25 Case-10 根因：
#: LLM 高频把 line-cap/line-join 写进 paint——style-spec 校验 error 级，前端
#: addLayer 静默吞错整层不上图且 agent 零反馈。写边界归位比渲染边界试错诚实。
_LAYOUT_ONLY_PROPS: Dict[str, frozenset] = {
  "line": frozenset({
    "line-cap", "line-join", "line-miter-limit", "line-round-limit",
    "line-sort-key",
  }),
  "fill": frozenset({"fill-sort-key"}),
  "circle": frozenset({"circle-sort-key"}),
}


def _rebucket_misplaced_layout_props(
  layer_dict: Dict[str, Any],
) -> "tuple[Dict[str, Any], list[str]]":
  """paint 桶中发现的 layout-only 属性格式键移入 layout，返回 (layer, 披露)。

  layout 已有同名键时不覆盖（agent 显式 layout 优先）——paint 侧键丢弃并
  如实披露。跨类型零误伤：只匹配当前图层 type 的 layout-only 键，paint
  合法属性（line-offset/line-width 等）不动。
  """
  corrections: list[str] = []
  layer_type = str(layer_dict.get("type") or "")
  layout_only = _LAYOUT_ONLY_PROPS.get(layer_type)
  paint = layer_dict.get("paint")
  if not layout_only or not isinstance(paint, dict):
    return layer_dict, corrections
  misplaced = [k for k in list(paint) if k in layout_only]
  if not misplaced:
    return layer_dict, corrections
  layout = layer_dict.get("layout")
  if not isinstance(layout, dict):
    layout = {}
    layer_dict["layout"] = layout
  for key in misplaced:
    value = paint.pop(key)
    if key in layout:
      corrections.append(
        f"{key} 属 layout 非 paint 且 layout 已有显式值——paint 侧重复键已丢弃"
      )
      continue
    layout[key] = value
    corrections.append(f"{key} 属 layout 非 paint——已自动归位 layout")
  return layer_dict, corrections



def register_mapspec_cartography_tools(registry: ToolRegistry) -> None:
  """注册 MapSpec Harness 规范化 webgis_* 工具。"""

  @tool(
      registry,
      name="webgis_project_init",
      capabilities=['map_export_publishing'],
      description="初始化当前会话的 MapSpec 制图 Intent 文档与基线配置。",
      args_model=WebgisProjectInitArgs,
      # #993: tier-2 — a once-per-session MapSpec bootstrap is clearly
      # low-frequency; demoted to stay under the #678 tier-1 ≤40 cap after
      # webgis_map_intent moved to tier 1. domains=["mapspec"] keeps it
      # reachable via 图层/版面/布局 keywords (same gating as its siblings
      # webgis_layer_remove / webgis_layout_set), avoiding the "demoted =
      # permanently invisible" regression class from #678.
      tier=2, domains=["mapspec"],
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("mapspec", "初始化", "制图项目", "intent 文档", "基线配置"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      data_mutations=("session_state",),
  )
  async def webgis_project_init(
      view: Optional[dict] = None,
      thresholds: Optional[dict] = None,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    res = await mapspec_store.init_project(session_id, view, thresholds)
    out: Dict[str, Any] = {"mapspec": res.get("mapspec")}
    if res.get("success"):
      out["summary"] = "MapSpec project initialized"
    return _forward_evidence(res, out)

  @tool(
      registry,
      name="webgis_state_get",
      description="读取当前会话的 MapSpec 制图 Intent 文档与 MapMeta Profile。",
      args_model=WebgisStateGetArgs,
      tier=1,
      side_effect="pure",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("mapspec", "状态查询", "制图文档", "图层清单", "视图"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      summary=(
          "读取当前会话 MapSpec 制图意图文档（视图、数据源、图层、版面）与 Meta "
          "Profile。只读，参数为空对象。用于在继续制图操作前确认当前地图规格；"
          "尚无 MapSpec 时会自动初始化空项目。"
      ),
      examples=(
          "看一下当前地图的制图规格状态",
          "MapSpec 里现在有哪些图层和数据源",
      ),
      anti_examples=(
          "把视图中心设为北京——那是视角写入，用 webgis_view_set",
      ),
      capabilities=['workspace_state_inspection'],
  )
  async def webgis_state_get(session_id: Optional[str] = None) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    mapspec = await mapspec_store.get_mapspec(session_id)
    if not mapspec:
      res = await mapspec_store.init_project(session_id)
      mapspec = res.get("mapspec")
      if not mapspec:
        # init 失败（引擎拒绝 / 存储故障，或结果缺 mapspec 键）：不得硬编码
        # success:True + mapspec:None 上报假成功，也不得 KeyError——经
        # _forward_evidence 透传 message / correction_hint / is_compiled
        # 等失败证据（与 webgis_project_init 同一模式），优雅失败。
        return _forward_evidence(res, {"mapspec": None})
    return {
        "success": True,
        "mapspec": mapspec,
        "summary": "MapSpec state retrieved",
    }

  @tool(
      registry,
      name="webgis_view_set",
      capabilities=['map_viewport_control'],
      description="设置或覆盖地图视图参数 (center, zoom, pitch, bearing)，并同步重新编译 runtime map_state。",
      args_model=WebgisViewSetArgs,
      tier=1,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("视图", "缩放", "中心点", "camera", "fly_to", "倾角", "旋转"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("map_state",),
      map_mutations=("camera",),
      summary=(
          "设置地图视图（center/zoom/pitch/bearing）：写入 MapSpec 视图并下发 "
          "fly_to 指令同步 runtime 相机。用于『缩放到某城市』『旋转地图』『加大"
          "倾角』等视角调整。参数均可选，只传需要变更的字段；下发不代表前端已"
          "落定，落定以 ACK 为准。"
      ),
      examples=(
          "把地图缩放到成都市，zoom 级别 10",
          "地图顺时针旋转 45 度，加一点倾角",
      ),
      anti_examples=(
          "添加一个新图层——那是显示变更，用 webgis_layer_upsert",
      ),
  )
  async def webgis_view_set(
      center: Optional[List[float]] = None,
      zoom: Optional[float] = None,
      pitch: Optional[float] = None,
      bearing: Optional[float] = None,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    res = await mapspec_store.set_view(session_id, center, zoom, pitch, bearing)
    view = (res.get("mapspec") or {}).get("view", {})
    out: Dict[str, Any] = {"view": view}
    if res.get("success"):
      # Round-2 P2：LLM 可见文本绝不声称相机已移动 —— 工具层只完成了 mapspec.view
      # 写入 + 下发 fly_to 指令，前端是否真正落定相机由 ACK 证据闭环判定
      # （后端 _is_verifiable_ack 从 actual 重算收敛）。此前 "View updated to …"
      # 在没有任何实时 ACK 前就向 LLM 宣称更新完成，属于"假成功"自我表扬。
      out["summary"] = "视图指令已下发，等待前端执行"
      # HARNESS-V3 / BE-3: 此前只写 mapspec.view，实时相机从不动。这里在调用方
      # 确实传了视图参数时，同步 runtime map_state.viewport（无 seq 的服务端真相
      # 写入，同 ws_service 的 viewport 契约），并下发 fly_to 命令让前端相机移动。
      fly_params: Dict[str, Any] = {}
      if center is not None:
        fly_params["center"] = center
      if zoom is not None:
        fly_params["zoom"] = zoom
      if pitch is not None:
        fly_params["pitch"] = pitch
      if bearing is not None:
        fly_params["bearing"] = bearing
      if fly_params:
        current = (await session_data_manager.get_map_state(session_id)).get("viewport") or {}
        merged = {**current, **fly_params}
        await session_data_manager.set_map_state(session_id, "viewport", merged)
        out["command"] = "fly_to"
        # P2 fix: 下发合并后的完整视口（当前视口 ∪ 本次参数）。此前只透传
        # fly_params —— 部分参数（如仅 pitch）会产出 center-less 的 fly_to，
        # 前端按缺 center 判 invalid_params，相机永不移动、viewport 失步。
        out["params"] = merged
    return _forward_evidence(res, out)

  @tool(
      registry,
      tier=2, domains=["dataset"], name="webgis_source_profile",
      description="剖析 GeoJSON 数据源生成 Spatial Meta Profile (BBOX, 建议视图, 字段统计, 数值分布)。",
      args_model=WebgisSourceProfileArgs,
      side_effect="state_mutation",
      network=False,
      deterministic=True,
      latency_class="medium",
      memory_class="medium",
      scale_class="medium",
      tags=("数据剖析", "profile", "bbox", "字段统计", "建议视图", "geojson"),
      output_semantic_type="stats",
      result_size_policy="inline_small",
      data_mutations=("session_state",),
  )
  async def webgis_source_profile(
      source_id: str,
      geojson_data: Any,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    # The adapter profiles once, stores the body behind a session ref, then
    # commits metadata through the serialized MapSpec lifecycle.
    try:
      profile = await mapspec_store.source_profile(session_id, source_id, geojson_data)
    except Exception as e:
      logger.warning(f"[webgis_source_profile] profile failed for '{source_id}': {e}")
      return {
          "success": False,
          "source_id": source_id,
          "message": f"Source profile failed: {e}",
          "correction_hint": "请检查 geojson_data 是否为合法 GeoJSON、ref:xxx 引用或可读 URL/路径后重试。",
      }
    return {
        "success": True,
        "source_id": source_id,
        "profile": profile,
        "summary": f"Profile generated for source '{source_id}'",
    }

  @tool(
      registry,
      name="webgis_layer_upsert",
      capabilities=['thematic_cartography'],
      description="创建或更新 MapSpec 图层规范，自动剖析数据源并设置建议视角，且同步编译发布到 runtime map_state。",
      args_model=WebgisLayerUpsertArgs,
      tier=1,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="medium",
      memory_class="medium",
      scale_class="medium",
      tags=("图层", "add layer", "样式", "paint", "显示数据", "制图"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("map_state", "cartography_state"),
      map_mutations=("add_layer", "style_layer", "camera"),
      data_mutations=("session_state",),
      failure_modes=("invalid_args", "missing_data"),
      summary=(
          "创建或更新 MapSpec 图层（id/source/type/paint/layout），自动剖析数据"
          "源、推导建议视角并编译发布到 runtime 地图。数据可传内联 GeoJSON 或会"
          "话 ref:xxx。所有『把数据画到地图上』『改图层颜色/透明度/可见性』的显"
          "示变更都走本工具。"
      ),
      examples=(
          "把这个 ref 数据画到地图上，用蓝色圆点",
          "把热力图层的透明度改成 0.6",
      ),
      anti_examples=(
          "删除这个图层——那是移除操作，用 webgis_layer_remove",
          "成都市人口分布分析——那是空间分析请求，不是图层操作",
      ),
  )
  async def webgis_layer_upsert(
      layer: Dict[str, Any],
      source_data: Optional[Any] = None,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    layer = _coerce_stringified_paint(dict(layer))
    layer, rebucket_corrections = _rebucket_misplaced_layout_props(layer)
    source_ref: Optional[str] = None
    source_descriptor: Optional[Dict[str, Any]] = None
    if isinstance(source_data, str):
      resolved_alias = await session_data_manager.resolve_alias(session_id, source_data)
      # G29（WP06-A）：裸名（非 ref、非别名、非 URL/path）先过会话数据目录
      # —— 唯一命中直接绑定；同名 ≥2 发起运行中用户决策（封套经扩展以原生
      # ctx.ui 呈现，选择结果回到本任务后续工具调用）。无命中保持既有
      # URL/path 语义（零漂移）。
      if (
          not source_data.startswith("ref:")
          and resolved_alias == source_data
      ):
        bare = await _resolve_bare_name_source(session_id, source_data)
        if bare is not None:
          if "envelope_result" in bare:
            out = {
                "success": True,
                "summary": (
                    f"数据源「{source_data}」存在多个同名版本，已向用户发起选择；"
                    "用户选择后结果会回到本任务，请用返回的引用继续图层绑定。"
                ),
            }
            out.update(bare["envelope_result"])
            return out
          if "error" in bare:
            return {
                "success": False,
                "code": bare["error"],
                "message": (
                    f"同名数据源候选超过可询问上限（{bare.get('candidate_count')} 个）。"
                    "请改用 list_datasets 查看后以精确 ref 指定。"
                ),
            }
          resolved_alias = bare["ref"]
          # 唯一命中披露：模型应知道 ref 是按名解析的结果（非用户显式 ref）。
      # QA-25 Case-10 r2 守卫：伪 ref 串（upload:25 等）到此仍未解析，
      # 继续下去会被 store_data 当 URL 静默写入 source entry——前端永远取
      # 不到数，图层空载而 agent 零反馈。写边界拒收并给出纠正路径。
      if (
          not source_data.startswith("ref:")
          and resolved_alias == source_data
          and _is_unresolvable_pseudo_ref(source_data)
      ):
        return {
            "success": False,
            "code": "UNRESOLVABLE_SOURCE_REF",
            "message": (
                f"数据源引用「{source_data}」无法解析：它不是已注册的 ref（ref: 前缀）、"
                "会话别名或目录中的数据集名。请用 list_datasets 查看可用引用，"
                "并使用完整的 ref:xxx 形式重新绑定。"
            ),
            "correction_hint": "Use list_datasets to find the exact ref:xxx reference, then pass it as source_data.",
        }
      # URL/path sources are valid MapSpec inputs.  Only an explicit ref or a
      # session-known alias is dereferenced; arbitrary strings must not become
      # fabricated session cursors.
      if source_data.startswith("ref:") or resolved_alias != source_data:
        source_ref = resolved_alias
        source_descriptor = await session_data_manager.get_ref_descriptor(
            session_id, source_ref
        )
        if source_descriptor is None:
          return {
            "success": False,
            "code": "REFERENCE_NOT_FOUND",
            "message": f"Source reference '{source_data}' is unavailable in this session",
            "correction_hint": "Use a result ref created in the current session.",
          }
        profile = _descriptor_profile(source_descriptor)
        source_data = {
            "type": "geojson",
            "ref_id": source_ref,
            "profile": profile,
            "profile_fingerprint": fingerprint_metadata(profile, "profile"),
            "data_fingerprint": fingerprint_metadata(
                {"ref_id": source_ref, "descriptor": source_descriptor}, "data"
            ),
        }
        provenance = (
          dict(layer.get("provenance"))
          if isinstance(layer.get("provenance"), dict) else {}
        )
        provenance["result_ref"] = source_ref
        layer["provenance"] = provenance
    elif (
        isinstance(source_data, dict)
        and source_data.get("type") in ("Feature", "FeatureCollection")
    ):
      # Inline inputs are already in memory; persist them once and let MapSpec
      # retain only the resulting opaque identity plus its derived profile.
      source_ref = await session_data_manager.store(
          session_id, source_data, prefix="geojson"
      )
      # R2-2 (tool-level): a Redis outage makes store() return the
      # unavailable-ref sentinel. Bailing out HERE keeps the phantom ref out
      # of MapSpec desired state — the dispatch-level check fires after
      # layer_upsert has already persisted a layer pointing at a ref with no
      # payload anywhere.
      if is_unavailable_ref(source_ref):
        return {
            "success": False,
            "code": "SESSION_STORE_UNAVAILABLE",
            "message": "会话存储暂时不可用，无法保存图层数据；请稍后重试，无需改变参数。",
        }
      provenance = (
          dict(layer.get("provenance"))
          if isinstance(layer.get("provenance"), dict) else {}
      )
      provenance["result_ref"] = source_ref
      layer["provenance"] = provenance
    res = await mapspec_store.layer_upsert(session_id, layer, source_data)
    out: Dict[str, Any] = {
        "layer_id": layer.get("id"),
        "mapspec": res.get("mapspec"),
    }
    if rebucket_corrections:
      out["layout_corrections"] = rebucket_corrections
    if res.get("success"):
      out["summary"] = f"Layer '{layer.get('id')}' upserted into MapSpec"
      out["next_action"] = {
          "tool": "webgis_map_product",
          "instruction": "若这是本次最后一个数据层，请带全部 layer_ids 调用 webgis_map_product 完成整饰与 composite 图例，再 finalize_display 收口；不要重复检索工具面。",
      }
      mapspec = res.get("mapspec") if isinstance(res.get("mapspec"), dict) else {}
      reviewed_layer = next(
          (
            item for item in mapspec.get("layers", [])
            if isinstance(item, dict) and item.get("id") == layer.get("id")
          ),
          layer,
      )
      source_id = reviewed_layer.get("source")
      source_entry = (
          mapspec.get("sources", {}).get(source_id, {})
          if isinstance(mapspec.get("sources"), dict) else {}
      )
      authoritative_ref = (
          source_ref
          or source_entry.get("ref")
          or source_entry.get("ref_id")
          or source_entry.get("imageRef")
      )
      runtime_attempts = (
          (res.get("cartographic_review") or {}).get("attempts", [])
          if isinstance(res.get("cartographic_review"), dict) else []
      )
      runtime_patch_payload = runtime_patch(
          reviewed_layer,
          authoritative_ref if isinstance(authoritative_ref, str) else None,
          res.get("mapspec_fingerprint"),
          runtime_attempts if isinstance(runtime_attempts, list) else [],
      )
      commands: List[Dict[str, Any]] = []
      if source_entry.get("type") == "raster":
        image_ref = source_entry.get("imageRef")
        bounds = source_entry.get("bounds")
        if isinstance(image_ref, str) and image_ref.startswith("ref:raster/"):
          raster_id = image_ref[len("ref:raster/"):]
          image_url = f"/api/v1/sessions/{session_id}/raster/{raster_id}.png"
          # SEC-08/#408：路由要求所有权校验；MapLibre 图片请求带不了请求头。
          # security F-13：此前把匿名会话的 owner_token（整会话长期凭证）
          # 拼进 ``?token=``，落入 nginx/uvicorn access log 与 Referer。改为
          # 仅对该 PNG 路径有效的限时 HMAC 签名（static 同款 sig/exp）。
          try:
            # #1678：签名 helper 归属 app/core/signing.py（原从 api/routes/raster
            # 反向 import，tools→api 跨层边违反 ADR-0216 §6.5）。
            from app.core.signing import signed_raster_query

            image_url = f"{image_url}?{signed_raster_query(image_url)}"
          except Exception:  # noqa: BLE001 — 签名失败退化为需认证的裸 URL
            logger.debug("raster URL signing failed; serving unsigned URL", exc_info=True)
          out.update({
              "type": "heatmap_raster",
              "image": image_url,
              "bbox": bounds,
              "result_ref": image_ref,
          })
          runtime_patch_payload["image_ref"] = image_ref
          # Raster Artifact V4（ADR-0091 §22）：磁盘栅格铸造即登记 ——
          # registry 持 ref/血缘/bbox（一等产物记录），PNG 路径与 URL 只是
          # 实现细节。注册失败绝不阻断图层挂载（增值记录纪律）。
          # #1549：登记是增值记录；失败经 best_effort 可见降级。
          with best_effort(
            "raster-artifact-register",
            "tools-cartography-raster-register-best-effort",
            ctx={"session": session_id},
          ):
            from app.services.artifact_registry import register_artifact

            await register_artifact(
              session_id,
              artifact_id=image_ref,
              artifact_type="raster_surface",
              producer_tool="add_layer",
              descriptor=(
                {"bbox": bounds}
                if isinstance(bounds, list) and len(bounds) == 4 else None
              ),
              metadata={
                "storage": "disk_png",
                "layer_id": str(reviewed_layer.get("id") or ""),
                "serving_route": f"/api/v1/sessions/{session_id}/raster/{raster_id}.png",
              },
            )
          commands.append({
              "command": "add_heatmap_raster",
              "params": {
                  "id": reviewed_layer.get("id"),
                  "image": image_url,
                  "bbox": bounds,
                  "mapspec_fingerprint": res.get("mapspec_fingerprint"),
              },
          })
      elif isinstance(authoritative_ref, str) and authoritative_ref.startswith("ref:"):
        out["result_ref"] = authoritative_ref
        # Existing runtime seam: the step result mounts/updates a ref-backed
        # HUD layer, then MapSpecRuntime reconciles it into MapLibre.  The ACK
        # proves only store mounting; a later live observation proves quality.
        commands.append({
          "command": "add_layer",
          "params": {
            "layerId": reviewed_layer.get("id"),
            "result_ref": authoritative_ref,
            "mapspec_fingerprint": res.get("mapspec_fingerprint"),
          },
        })
      desired_view = mapspec.get("view") if isinstance(mapspec.get("view"), dict) else {}
      if commands and (
          isinstance(desired_view.get("center"), (list, tuple))
          and len(desired_view["center"]) >= 2
          and isinstance(desired_view.get("zoom"), (int, float))
      ):
        commands.append({
            "command": "set_map_view",
            "params": {
              key: desired_view[key]
              for key in ("center", "zoom", "bearing", "pitch")
              if key in desired_view
            },
        })
      if commands:
        out["commands"] = commands
        out["runtime_patch"] = runtime_patch_payload
        out["runtime_projection_fingerprint"] = runtime_patch_payload["projection_fingerprint"]
    return _forward_evidence(res, out)

  @tool(
      registry,
      # #713: mapspec-intent domain (图层/删除/布局 keywords) — gating MapSpec
      # removal behind `report` keywords left plain 『把这个图层删掉』 follow-ups
      # with only the runtime-only legacy remove_layer, so the desired MapSpec
      # kept the layer and the harness failed RUNTIME_RESULT_PRESENCE forever.
      tier=2, domains=["mapspec"], name="webgis_layer_remove",
      capabilities=['thematic_cartography'],
      description="从 MapSpec 中移除指定图层并同步从 runtime map_state 擦除。",
      args_model=WebgisLayerRemoveArgs,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("图层", "删除图层", "remove layer", "移除", "mapspec"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("map_state", "cartography_state"),
      map_mutations=("remove_layer",),
      failure_modes=("invalid_args",),
  )
  async def webgis_layer_remove(
      layer_id: str,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    res = await mapspec_store.layer_remove(session_id, layer_id)
    out: Dict[str, Any] = {"removed_id": layer_id}
    if res.get("success"):
      out["summary"] = f"Layer '{layer_id}' removed from MapSpec"
      # #713: forward the authoritative doc so the frontend committed spec
      # advances, and emit the runtime command so the map layer actually
      # disappears and the ACK loop can verify convergence (previously this
      # tool mutated desired state with no runtime effect and no ACK).
      if isinstance(res.get("mapspec"), dict):
        out["mapspec"] = res["mapspec"]
      out["commands"] = [{
          "command": "REMOVE_LAYER",
          "params": {"layer_id": layer_id},
      }]
    return _forward_evidence(res, out)

  @tool(
      registry,
      # #713: mapspec-intent domain (was report-gated, same rationale as
      # webgis_layer_remove).
      tier=2, domains=["mapspec"], name="webgis_layout_set",
      capabilities=['thematic_cartography'],
      description="设置 MapSpec 版面配置 (图例位置、控件、边距、制图组件列表)。",
      args_model=WebgisLayoutSetArgs,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("版面", "布局", "图例", "图名", "指北针", "比例尺", "组件", "layout"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("cartography_state",),
      map_mutations=("component",),
      failure_modes=("invalid_args",),
  )
  async def webgis_layout_set(
      legend: Optional[Dict[str, Any]] = None,
      # V5: 与 SetLayoutIntent.controls / SetLayoutBody.controls /
      # 前端 MapSpecControlConfig[] 同形 —— 控件是列表，不是 dict。
      controls: Optional[List[Dict[str, Any]]] = None,
      margins: Optional[Dict[str, Any]] = None,
      labels: Optional[Dict[str, Any]] = None,
      components: Optional[List[Dict[str, Any]]] = None,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    if components is not None:
      # Pydantic 契约校验在工具边界（lifecycle 只做结构性 id/type 检查）
      try:
        from app.contracts.cartography_components import CartographyComponent
        validated = [CartographyComponent.model_validate(c).to_mapspec()
                     for c in components]
      except Exception as exc:  # noqa: BLE001 - fail loud with correction
        return {
          "success": False,
          "message": f"Invalid layout.components entry: {exc}",
          "correction_hint": "每个组件需要 {'id': str, 'type': 合法组件类型, ...}，"
                             "类型见 CartographyComponent。",
        }
      components = validated
    res = await mapspec_store.layout_set(session_id, legend, controls, margins, components, labels=labels)
    out: Dict[str, Any] = {"layout": res.get("layout", {})}
    if res.get("success"):
      out["summary"] = "MapSpec layout updated"
      # #713: forward the doc — layout/component changes flow to the runtime
      # through the committed MapSpec reconcile (MapSpecRuntime), not through
      # an imperative map command.
      if isinstance(res.get("mapspec"), dict):
        out["mapspec"] = res["mapspec"]
    return _forward_evidence(res, out)

  @tool(
      registry,
      tier=2, domains=["report"], name="webgis_validate",
      capabilities=['map_export_publishing'],
      description="在编译前检验 MapSpec 规范性 (CRS, 字段存在性, stops 严格单调性, view 合理性)。",
      args_model=WebgisValidateArgs,
      side_effect="pure",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("校验", "validate", "规范性", "crs", "stops", "编译前检查"),
      output_semantic_type="text",
      result_size_policy="inline_small",
  )
  async def webgis_validate(session_id: Optional[str] = None) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    return await mapspec_store.validate_mapspec(session_id)

  @tool(
      registry,
      tier=2, domains=["report"], name="webgis_compile_maplibre",
      capabilities=['map_export_publishing'],
      description="执行 MapSpec 编译，产出 style.json, index.html 与 compile-report.json。",
      args_model=WebgisCompileMaplibreArgs,
      side_effect="artifact_creation",
      network=False,
      deterministic=False,
      latency_class="medium",
      memory_class="medium",
      scale_class="medium",
      tags=("编译", "compile", "style.json", "maplibre", "发布", "地图产品"),
      output_semantic_type="report",
      result_size_policy="inline_small",
      required_context=("cartography_state",),
      data_mutations=("artifact_write",),
      failure_modes=("invalid_args",),
  )
  async def webgis_compile_maplibre(session_id: Optional[str] = None) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    return await mapspec_store.compile_mapspec_cli(session_id)

  @tool(
      registry,
      tier=2, domains=["report"], name="webgis_checkpoint",
      capabilities=['workspace_snapshot'],
      description="创建 MapSpec 快照并具象化落地所引用的全部 ref_id 数据载荷。",
      args_model=WebgisCheckpointArgs,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="medium",
      memory_class="medium",
      scale_class="medium",
      tags=("快照", "checkpoint", "存档", "回滚点", "数据落地"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("cartography_state", "ref_cursor"),
      data_mutations=("session_state", "artifact_write"),
  )
  async def webgis_checkpoint(
      checkpoint_id: Optional[str] = None,
      session_id: Optional[str] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    return await mapspec_store.checkpoint(session_id, checkpoint_id)

  @tool(
      registry,
      tier=2, domains=["report"], name="webgis_rollback",
      anti_examples=("恢复工作区快照版本（用 restore_workspace_snapshot）",),
      capabilities=['workspace_snapshot'],
      description="回滚 MapSpec 与 runtime map_state 到指定的快照点。",
      args_model=WebgisRollbackArgs,
      side_effect="state_mutation",
      network=False,
      deterministic=False,
      latency_class="medium",
      memory_class="medium",
      scale_class="medium",
      tags=("回滚", "rollback", "快照恢复", "撤销", "checkpoint"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      required_context=("map_state", "cartography_state"),
      map_mutations=("add_layer", "remove_layer", "style_layer", "camera"),
      data_mutations=("session_state",),
      failure_modes=("invalid_args", "missing_data"),
  )
  async def webgis_rollback(
      checkpoint_id: str,
      session_id: Optional[str] = None,
      confirm: bool = False,
      expected_revision: Optional[int] = None,
  ) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    # F313：整份覆盖 MapSpec/运行时图层的高危操作需显式确认 + 可选 CAS。
    if not confirm:
      return {
          "success": False,
          "code": "confirm_required",
          "message": "回滚将整份覆盖当前 MapSpec 与运行时图层；请先向用户确认并以 confirm=true 重试",
      }
    return await mapspec_store.rollback(
        session_id, checkpoint_id, origin="agent",
        actor="webgis_rollback", expected_revision=expected_revision,
    )

  @tool(
      registry,
      tier=2, domains=["report"], name="webgis_runtime_validate",
      capabilities=['map_export_publishing'],
      description="重新编译当前 MapSpec 并在 Headless 环境下进行运行时验收与 5-维度评分 (80% max)。",
      args_model=WebgisRuntimeValidateArgs,
      side_effect="artifact_creation",
      # Runtime rendering may fetch basemap tiles and fonts.
      network=True,
      deterministic=False,
      latency_class="slow",
      memory_class="medium",
      scale_class="medium",
      tags=("运行时验收", "评分", "headless", "质量检查", "runtime validate"),
      output_semantic_type="report",
      result_size_policy="bounded",
      required_context=("cartography_state",),
      data_mutations=("artifact_write",),
      failure_modes=("timeout",),
  )
  async def webgis_runtime_validate(session_id: Optional[str] = None) -> dict:
    from app.services.runtime_validator import runtime_validator
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    return await runtime_validator.validate_runtime(session_id)

  @tool(
      registry,
      tier=2, domains=["report", "mapspec"], name="webgis_cartography_status",
      capabilities=['map_export_publishing'],
      description=(
          "查询制图 harness 对当前地图状态的服务端验证结论（desired↔runtime "
          "收敛判定、失败检查项与修复进度）。只读，不触发重评估或修复。"
          "不接受 city/topic/scope/query——那些是分析参数；分布/密度请求先调 "
          "webgis_map_intent。本工具参数必须是空对象 {}，且只在地图已发生 "
          "display 变更之后调用。"
      ),
      args_model=WebgisCartographyStatusArgs,
      side_effect="pure",
      network=False,
      deterministic=False,
      latency_class="fast",
      memory_class="light",
      scale_class="small",
      tags=("制图审查", "验收结论", "收敛", "verdict", "地图状态", "harness"),
      output_semantic_type="text",
      result_size_policy="inline_small",
      summary=(
          "查询制图 harness 对当前地图状态的服务端验收结论（desired↔runtime 收"
          "敛判定、失败检查项与修复进度）。只读，参数必须是空对象 {}，且只在地图"
          "发生 display 变更之后调用。不要传 city/topic/scope/query——分析请求应"
          "先走 webgis_map_intent。"
      ),
      examples=(
          "刚才的图层修改在前端生效了吗",
          "看一下当前地图的验收状态和失败项",
      ),
      anti_examples=(
          "成都市的人口密度分布——那是分析请求，应先调 webgis_map_intent",
          "还没做任何 display 变更就查验收结论",
      ),
  )
  async def webgis_cartography_status(session_id: Optional[str] = None) -> dict:
    if not session_id:
      return {"success": False, "message": "Missing session_id"}
    from app.lib.cartography.verdict_summary import render_verdict_for_llm
    state = await session_data_manager.get_map_state(session_id)
    review = state.get("_cartographic_review")
    if not isinstance(review, dict):
      return {
          "success": True,
          "summary": "No cartography harness verdict yet (no MapSpec mutation evaluated).",
          "cartography": {"status": "not_evaluated", "termination_reason": "no_session_harness"},
          "overall_passed": False,
      }
    cartography = review.get("cartography") if isinstance(review.get("cartography"), dict) else {}
    return {
        "success": True,
        # summary 驱动 slim LLM payload；渲染器已封顶，不会搬运数据体。
        "summary": render_verdict_for_llm(review),
        "cartography": cartography,
        "gate": review.get("gate"),
        "overall_passed": bool(review.get("overall_passed")),
    }
