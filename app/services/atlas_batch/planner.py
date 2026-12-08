"""Atlas batch planner —— AtlasJobSpec + MapSpec 文档 → 页绑定/指纹/分类摘要。

确定性纯函数：同一 (spec, document) 恒产生同一绑定集与指纹（canonical JSON
sha256，``plan_ir.digest_of`` 同口径）。页面规划 100% 复用
``publication_ir.plan_publication_pages`` —— 本模块只在其上叠加：

- **页级数据身份**：每页绑定要素计数（经渲染面同一过滤事实源
  ``_page_filtered_doc`` 计数，规划与渲染永不各说各话）、过滤描述符、bounds；
- **分类身份**：每页有效文档（含 frames 驱动的 layerOverrides）全部图层的
  ``legend_spec`` canonical digest —— shared scope 下 QA 逐页比对一致性；
- **页指纹**：上述全部 + 纸张/页码/DPI/编译器键 —— 数据或版面任一变化即变，
  是页缓存与"只刷新该页"的单一身份依据。

红线：不携带要素载荷（digest/计数）；typed 失败沿 ``MapSpecSchemaError``。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.lib.cartography.atlas_job_spec import AtlasJobSpec
from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
from app.lib.cartography.plan_ir import digest_of
from app.lib.cartography.publication_ir import (
    PUBLICATION_IR_VERSION,
    PublicationIR,
    plan_publication_pages,
)
from app.services.atlas_batch.grid_sheeting import (
    GridSheetingRequest,
    edit_grid_plan,
    enabled_sheet_count,
    plan_grid_sheets,
    sheet_binding_view,
)

#: 页编译语义键（指纹输入）：渲染语义（PublicationIR 版本 + SVG 编译面代次 +
#: 页头注入代次）任一变化 → 全部页指纹失效重渲染，杜绝旧缓存误命中。
ATLAS_COMPILER_KEY = f"{PUBLICATION_IR_VERSION}|atlas-svg-v1|pagehdr-v1"

#: 图册结构指纹前缀（与 publication_export._structural_fingerprint 区分命名域）。
_ATLAS_PAGE_FP_PREFIX = "atlaspage-sha256:"


class AtlasPageBinding(BaseModel):
    """单页绑定（数据身份 + 指纹；无载荷）。"""

    model_config = ConfigDict(frozen=True)

    page_id: str = Field(max_length=120)
    title: str = Field(default="", max_length=200)
    page_number: int = Field(ge=1)
    page_count: int = Field(ge=1)
    cover: bool = False
    #: P3 图集索引页：成员索引条目（page_id/title/page_number/bounds）。
    #: None = 非索引页。索引页是导航结构页：不参与分类一致性/范围门，
    #: 页头注入豁免（page_compiler），QA 第 5 门以其在场性裁决。
    index_members: Optional[List[Dict[str, Any]]] = None
    bounds: Optional[List[float]] = None
    filter_layer_id: str = Field(default="", max_length=120)
    filter_property: str = Field(default="", max_length=120)
    filter_value: str = Field(default="", max_length=160)
    feature_offset: Optional[int] = Field(default=None, ge=0)
    feature_limit: Optional[int] = Field(default=None, ge=1)
    #: 本页实际绑定的目标图层要素数（封面 = 0；与渲染过滤同一事实源）。
    feature_count: int = Field(ge=0)
    #: P2 ADR-0323：网格图幅身份（sheet_id/row/col/scale/bounds/neighbors）。
    #: None = 非网格页。页编译注入源（图幅 id/比例尺/邻接标注）与 QA 第 6 门
    #: 逐页一致判据共用本字段 —— 单一事实源。
    grid_sheet: Optional[Dict[str, Any]] = None
    #: 页数据内容 digest（过滤后要素 canonical JSON；无过滤页 = 文档级全量
    #: digest）。**数据值变化（含属性覆写）必须轮换指纹** —— 否则内容寻址
    #: 页缓存会误命中旧页（计数/几何不变的属性变更是最小反例）。
    data_digest: str = ""
    #: P3 v3 ADR-0333：本页的标注覆写（{title?, subtitle?, note?}；仅分幅
    #: 页且有覆写时非 None）。进页指纹投影（纸面标注变化必须换缓存键）
    #: 与页编译注入源；不在 binding 数据身份（filter/digest）域内。
    label_override: Optional[Dict[str, str]] = None
    #: 本页有效文档全部图层 legend_spec 的 canonical digest（无 legend = None）。
    legend_digest: Optional[str] = None
    #: 目标图层（过滤层或首个带 legend 的层）的分类摘要（manifest 投影用）。
    classification: Dict[str, Any] = Field(default_factory=dict)
    #: time 驱动（GOAL 03）：本页时间窗（帧身份/窗口/表示/字段）。
    time_window: Optional[Dict[str, Any]] = None
    fingerprint: str = Field(default="")


class AtlasPlan(BaseModel):
    """图册计划（绑定集 + 版面 IR + 降级；确定性）。"""

    model_config = ConfigDict(frozen=True)

    ir: PublicationIR
    bindings: List[AtlasPageBinding]
    compiler_key: str = ATLAS_COMPILER_KEY
    #: P2 ADR-0323：分幅计划（非分幅请求 = None —— 旧计划零变化）。
    #: P3 ADR-0330：双形态鸭子类型 —— :class:`GridSheetingPlan`（网格）
    #: 或 :class:`CorridorSheetingPlan`（走廊；rows=1 / col=里程序号 /
    #: bearing_deg），消费面（executor 索引示意 / QA 门 6 / manifest 摘要）
    #: 全部按属性鸭子类型读取，不区分分支。
    grid: Optional[Any] = None

    @property
    def ir_fingerprint(self) -> str:
        return self.ir.ir_fingerprint()

    @property
    def content_pages(self) -> List[AtlasPageBinding]:
        return [b for b in self.bindings if not b.cover]


def _page_effective_doc(
    document: Dict[str, Any], page: Any, frames_lookup: List[Any],
) -> Dict[str, Any]:
    """页有效文档（帧覆盖 / 过滤；与渲染面同一事实源）。

    过滤路径委托 ``publication_export._page_filtered_doc``（已测、已锁）——
    规划计数与渲染输入必须出自同一函数，否则指纹语义失真。
    """
    if page.frame_index is not None:
        frame = frames_lookup[page.frame_index] if page.frame_index < len(frames_lookup) else None
        from app.services.publication_export import _apply_frame_overrides

        return _apply_frame_overrides(document, frame)
    if getattr(page, "time_window", None):
        # GOAL 03：time 页 —— temporal_products 的窗口过滤 + 页帧 cursor
        # 盖章（与渲染面同一 apply_time_window_to_doc，单一事实源）。
        from app.services.gis_harness.temporal_products.time_filter import (
            apply_time_window_to_doc,
        )

        return apply_time_window_to_doc(document, page.time_window)
    if page.filter_layer_id:
        from app.services.publication_export import _page_filtered_doc

        return _page_filtered_doc(document, page)
    return document


def _layer_feature_count(doc: Dict[str, Any], layer_id: str) -> int:
    """目标图层内联要素计数（inlineData/data 同键口径；无载荷 → 0）。"""
    if not layer_id:
        return 0
    layers = doc.get("layers")
    sources = doc.get("sources") if isinstance(doc.get("sources"), dict) else {}
    target_sid = None
    if isinstance(layers, list):
        for layer in layers:
            if isinstance(layer, dict) and layer.get("id") == layer_id:
                target_sid = layer.get("source")
                break
    if not isinstance(target_sid, str):
        return 0
    src = sources.get(target_sid)
    if not isinstance(src, dict):
        return 0
    payload = src.get("inlineData")
    if not isinstance(payload, dict):
        payload = src.get("data") if isinstance(src.get("data"), dict) else {}
    feats = payload.get("features")
    return len(feats) if isinstance(feats, list) else 0


def _legend_digest_and_classification(
    doc: Dict[str, Any], layer_id: str,
) -> tuple[Optional[str], Dict[str, Any]]:
    """页有效文档 → (全图层 legend canonical digest, 目标层分类摘要)。

    digest 输入按 layer id 排序（顺序无关）；目标层 = 过滤层（在场）否则
    首个带 legend_spec 的层。摘要字段与 product_manifest 的 legend 语义
    面对齐（type/field/method/palette/class_count），便于跨页比对与披露。
    """
    layers = [ly for ly in (doc.get("layers") or []) if isinstance(ly, dict)]
    legends: Dict[str, Any] = {}
    target: Optional[Dict[str, Any]] = None
    for layer in layers:
        lid = str(layer.get("id") or "")
        legend = layer.get("legend_spec")
        if not isinstance(legend, dict):
            continue
        legends[lid] = legend
        if layer_id and lid == layer_id:
            target = layer
        elif target is None and not layer_id:
            target = layer
    digest: Optional[str] = None
    if legends:
        digest = "atlaslegend-sha256:" + digest_of(legends)[:40]
    summary: Dict[str, Any] = {}
    if target is not None and isinstance(target.get("legend_spec"), dict):
        legend = target["legend_spec"]
        summary = {
            "type": str(legend.get("type") or "")[:24],
            "field": str(legend.get("field") or legend.get("class_field") or "")[:64],
            "method": str(legend.get("method") or "")[:32],
            "palette_id": str(legend.get("palette_id") or "")[:48],
        }
        if isinstance(legend.get("categories"), list):
            summary["class_count"] = len(legend["categories"])
        elif isinstance(legend.get("colors"), list):
            summary["class_count"] = len(legend["colors"])
        elif isinstance(legend.get("breaks"), list):
            summary["class_count"] = len(legend["breaks"]) + 1
    return digest, {k: v for k, v in summary.items() if v != "" or k == "field"}


def _page_fingerprint(
    binding_fields: Dict[str, Any], *, spec: AtlasJobSpec, ir_fingerprint: str,
    structural_fingerprint: str, print_layout_digest: str = "",
) -> str:
    projection = {
        "binding": binding_fields,
        "classification_scope": spec.classification_scope.value,
        "atlas_title": spec.atlas.atlas_title,
        "target_dpi": spec.target_dpi,
        "ir_fingerprint": ir_fingerprint,
        # G34：纸面作者计划（含页级覆写）必须参与页缓存指纹，否则
        # executor 的按 fingerprint 缓存会把 A 页的整饰复用到 B 页。
        "print_layout_digest": print_layout_digest,
        # R1-P1：页有效文档的结构指纹（layers/paint/thresholds/view/scene/
        # scenario_mode + 源描述符与 feature_count —— 同步链 C14 review P2
        # 同款投影）。样式/阈值/视角变化必须轮换页指纹，否则缓存误命中。
        "structural_fingerprint": structural_fingerprint,
        "compiler_key": ATLAS_COMPILER_KEY,
    }
    return _ATLAS_PAGE_FP_PREFIX + digest_of(projection)[:40]


def _inline_feature_collections(doc: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """全部内联 geojson 源 → {source_id: features}（只读引用，不拷贝）。"""
    sources = doc.get("sources") if isinstance(doc.get("sources"), dict) else {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for sid, src in sources.items():
        if not isinstance(src, dict):
            continue
        payload = src.get("inlineData")
        if not isinstance(payload, dict):
            payload = src.get("data") if isinstance(src.get("data"), dict) else {}
        feats = payload.get("features")
        if isinstance(feats, list):
            out[str(sid)] = [f for f in feats if isinstance(f, dict)]
    return out


def _page_features_digest(effective_doc: Dict[str, Any], layer_id: str) -> str:
    """页数据内容 digest（R1-P1 修复：页渲染输入的**全部**数据内容）。

    页面渲染不止画过滤层 —— 其余内联层照常入图，其内容变化必须轮换指纹
    （否则缓存命中旧页）。``effective_doc`` 已由 ``_page_effective_doc``
    把目标源过滤为本页要素，其余源为全量 —— 直接投影全部源即得
    「目标源页粒度 + 其余源全敏感」的正确身份。
    """
    _ = layer_id  # 过滤已发生在 effective_doc（保留签名便于阅读调用意图）
    collections = _inline_feature_collections(effective_doc)
    projection = {sid: feats for sid, feats in sorted(collections.items())}
    return "atlasdata-sha256:" + digest_of(projection)[:40]


def _page_feature_count(effective_doc: Dict[str, Any], layer_id: str) -> int:
    """页要素计数：过滤层（category/feature）否则全部内联源合计（帧/整幅页
    的页数据体量身份 —— 不虚构单目标层语义）。"""
    if layer_id:
        return _layer_feature_count(effective_doc, layer_id)
    return sum(len(v) for v in _inline_feature_collections(effective_doc).values())


def _resolve_label_overrides(
    sheet_plan: Any, overrides: Optional[Dict[str, Any]],
) -> Dict[str, Dict[str, str]]:
    """标注覆写语义校验 + 归一化（planner 规划期 typed 拒绝；ADR-0333）。

    判定序：引用图幅必须在分幅计划（``label_override_unknown_sheet``）→
    禁用格禁改（``label_override_disabled_sheet``）→ title 在场但剥离后
    为空（``label_override_empty_title``）。归一化：值剥离空白、空值键
    剔除、全空条目剔除（空覆写 = 无覆写，不是错误）。QA 第 7 门对同一
    词表复算（规划期拒绝 + 执行期门双面 fail-closed）。
    """
    out: Dict[str, Dict[str, str]] = {}
    if not overrides:
        return out
    for sheet_id in sorted(overrides):
        ov = overrides[sheet_id]
        if not isinstance(ov, dict):
            raise MapSpecSchemaError(
                "label_overrides_invalid",
                f"label_overrides[{sheet_id}] 必须为对象")
        sheet = sheet_plan.sheet_by_id(str(sheet_id)) \
            if sheet_plan is not None else None
        if sheet is None:
            raise MapSpecSchemaError(
                "label_override_unknown_sheet",
                f"标注覆写引用的图幅 {sheet_id} 不在分幅计划中"
                "（编辑/重排后 id 可能已变）")
        if sheet.disabled:
            raise MapSpecSchemaError(
                "label_override_disabled_sheet",
                f"禁用格 {sheet_id} 不出页，不得覆写标注")
        if "title" in ov and not str(ov.get("title") or "").strip():
            raise MapSpecSchemaError(
                "label_override_empty_title",
                f"图幅 {sheet_id} 覆写后标题为空（title 必须非空）")
        norm: Dict[str, str] = {}
        for key in ("title", "subtitle", "note"):
            if key not in ov:
                continue
            val = str(ov.get(key) or "").strip()
            if not val:
                continue
            norm[key] = val[:200 if key == "title" else
                            (160 if key == "subtitle" else 400)]
        if not norm:
            continue
        out[str(sheet_id)] = norm
    return out


def apply_grid_edits(plan: Any, edits: Any, *, cap: Optional[int] = None) -> Any:
    """编辑操作序列重放（planner 与 REST 摘要共用；ADR-0330 review P2-1）。

    逐条 ``GridPlanEditOp`` 校验 + ``edit_grid_plan`` 纯函数重放；拒绝码
    typed 透传。``cap``：重放后启用格数帽（超帽 typed ``grid_too_many_sheets``
    ——截断破坏覆盖，拒绝式）。
    """
    from app.services.atlas_batch.grid_sheeting import GridPlanEditOp

    for _op_raw in (edits or []):
        if not isinstance(_op_raw, dict):
            raise MapSpecSchemaError(
                "grid_edit_invalid",
                f"grid_edits 成员必须是对象，得到 {type(_op_raw).__name__}")
        try:
            _op = GridPlanEditOp.model_validate(_op_raw)
        except Exception as ex:  # noqa: BLE001 — 校验面 → typed
            raise MapSpecSchemaError(
                "grid_edit_invalid",
                f"grid_edits 操作非法: {str(ex)[:200]}") from ex
        plan = edit_grid_plan(plan, _op)
    if cap is not None and enabled_sheet_count(plan) > cap:
        raise MapSpecSchemaError(
            "grid_too_many_sheets",
            f"编辑后启用格 {enabled_sheet_count(plan)} 幅超成员页预算 {cap}")
    return plan


def plan_atlas_binding(spec: AtlasJobSpec, document: Dict[str, Any]) -> AtlasPlan:
    """AtlasJobSpec + MapSpec 文档 → :class:`AtlasPlan`（typed 失败）。"""
    if not isinstance(document, dict):
        raise MapSpecSchemaError("atlas_plan_invalid", "MapSpec 文档必须为对象")
    # ── P2/P3 ADR-0323/0330：分幅请求 → 图幅计划 → 成员页来源替换 ─────
    # 网格（grid_sheeting + grid_edits 编辑重放）与走廊（corridor_sheeting）
    # 二选一（互斥在 AtlasJobSpec.validate_semantics typed 拒绝）；产出计划
    # 同构，走同一条 plan_publication_pages(grid_sheets=…) 通道。
    sheet_plan: Optional[Any] = None
    _corridor_raw = getattr(spec.atlas, "corridor_sheeting", None)
    _grid_raw = getattr(spec.atlas, "grid_sheeting", None)
    if _corridor_raw is not None:
        from app.services.atlas_batch.corridor_sheeting import (
            CorridorSheetingRequest,
            corridor_binding_view,
            plan_corridor_sheets,
        )

        if not isinstance(_corridor_raw, dict):
            raise MapSpecSchemaError(
                "corridor_sheeting_invalid",
                f"corridor_sheeting 必须为对象，得到 {type(_corridor_raw).__name__}")
        try:
            _corridor_req = CorridorSheetingRequest.model_validate(_corridor_raw)
        except MapSpecSchemaError:
            raise
        except Exception as ex:  # noqa: BLE001 — pydantic/ValueError 校验面 → typed
            raise MapSpecSchemaError(
                "corridor_sheeting_invalid",
                f"corridor_sheeting 请求非法: {str(ex)[:200]}") from ex
        sheet_plan = plan_corridor_sheets(
            _corridor_req, max_sheets=min(spec.atlas.page_budget, MAX_ATLAS_PAGES))
        pub_ir = plan_publication_pages(
            document, atlas=spec.atlas,
            grid_sheets=[s.model_dump() for s in sheet_plan.sheets])
    elif _grid_raw is not None:
        if not isinstance(_grid_raw, dict):
            raise MapSpecSchemaError(
                "grid_sheeting_invalid",
                f"grid_sheeting 必须为对象，得到 {type(_grid_raw).__name__}")
        _layout = document.get("layout") if isinstance(document.get("layout"), dict) else None
        if isinstance(_layout, dict) and isinstance(_layout.get("print_layout"), dict) \
                and _layout.get("print_layout"):
            # G34 作者计划拥有版面（纸张/组件/页码）——与网格分幅请求的
            # 页面尺寸和整饰注入互斥；静默让 G34 覆写会丢图幅整饰，typed
            # 拒绝比双语义并存的隐蔵降级诚实。
            raise MapSpecSchemaError(
                "atlas_grid_conflicts_print_layout",
                "grid_sheeting 与 layout.print_layout 互斥：作者计划拥有版面"
                "（纸张/整饰），网格分幅拥有页面尺寸与图幅整饰 —— 二选一")
        try:
            _grid_req = GridSheetingRequest.model_validate(_grid_raw)
        except MapSpecSchemaError:
            raise
        except Exception as ex:  # noqa: BLE001 — pydantic/ValueError 校验面 → typed
            raise MapSpecSchemaError(
                "grid_sheeting_invalid",
                f"grid_sheeting 请求非法: {str(ex)[:200]}") from ex
        sheet_plan = plan_grid_sheets(
            _grid_req, max_sheets=min(spec.atlas.page_budget, MAX_ATLAS_PAGES))
        # P3 ADR-0330：编辑操作序列依序重放（纯函数、确定性；拒绝码
        # typed 透传 —— REST/dry-run/执行面同一拒绝词表；review P2-1 起
        # 与 REST 摘要共用同一重放函数）。
        sheet_plan = apply_grid_edits(
            sheet_plan, getattr(spec.atlas, "grid_edits", None),
            cap=min(spec.atlas.page_budget, MAX_ATLAS_PAGES))
        # 禁用格不出成员页（索引页灰显走计划本体）；成员页 = 启用格。
        pub_ir = plan_publication_pages(
            document, atlas=spec.atlas,
            grid_sheets=[
                s.model_dump() for s in sheet_plan.sheets if not s.disabled])
    else:
        pub_ir = plan_publication_pages(document, atlas=spec.atlas)
    from app.lib.cartography.publication_ir import enabled_frames

    frames_lookup: List[Any] = []
    if spec.atlas.driver == "frames":
        frames_lookup, _ = enabled_frames(document, cap=spec.atlas.page_budget)

    # P3 v3 ADR-0333：frame 级标注覆写（规划期语义校验 typed 拒绝；
    # 详见 _resolve_label_overrides）。title 覆写进 pub_ir 页标题（页头/
    # 目录渲染源 —— 页指纹随之轮换），覆写块进 binding（页指纹投影 +
    # 页编译注入源）。binding 数据身份（filter/digest 域）不变。
    label_overrides = _resolve_label_overrides(
        sheet_plan, getattr(spec.atlas, "label_overrides", None))
    if label_overrides:
        _pages = list(pub_ir.pages)
        _changed = False
        for _i, _p in enumerate(_pages):
            _ov = label_overrides.get(str(_p.page_id))
            if _ov and _ov.get("title"):
                _pages[_i] = _p.model_copy(update={"title": _ov["title"]})
                _changed = True
        if _changed:
            pub_ir = pub_ir.model_copy(update={"pages": _pages})

    ir_fp = pub_ir.ir_fingerprint()
    # G34：layout.print_layout 的确定性摘要（含每页 overrides / 模板版本）。
    _pl = (document.get("layout") or {}).get("print_layout") \
        if isinstance(document.get("layout"), dict) else None
    _pl_digest = digest_of(_pl)[:40] if isinstance(_pl, dict) and _pl else ""
    bindings: List[AtlasPageBinding] = []
    for page in pub_ir.pages:
        if page.cover or getattr(page, "index_members", None) is not None:
            # P3：封面/索引页 = 导航结构页 —— 无数据绑定（feature_count=0、
            # digest 空），索引页携带成员页码表（进指纹投影）。
            layer_id = ""
            feature_count = 0
            data_digest = ""
            effective = document
        else:
            effective = _page_effective_doc(document, page, frames_lookup)
            layer_id = page.filter_layer_id
            feature_count = _page_feature_count(effective, layer_id)
            data_digest = _page_features_digest(effective, layer_id)
        legend_digest, classification = _legend_digest_and_classification(effective, layer_id)
        if getattr(page, "index_members", None) is not None:
            legend_digest = None
            classification = {}
        # P2 ADR-0323 / P3 ADR-0330：分幅成员页 → 图幅身份（编译注入源
        # + QA 门判据 + 指纹输入；仅分幅页有该键 —— 旧页指纹投影字节
        # 不变）。走廊页额外携带 bearing_deg（轴线方位角标注）。
        binding_grid: Optional[Dict[str, Any]] = None
        if sheet_plan is not None and not page.cover \
                and getattr(page, "index_members", None) is None:
            _sheet = sheet_plan.sheet_by_id(str(page.page_id))
            if _sheet is not None:
                if getattr(sheet_plan, "plan_kind", "grid") == "corridor":
                    from app.services.atlas_batch.corridor_sheeting import (
                        corridor_binding_view,
                    )

                    binding_grid = corridor_binding_view(_sheet)
                else:
                    binding_grid = sheet_binding_view(_sheet)
        binding_fields = {
            "page_id": page.page_id,
            "title": page.title,
            "page_number": page.page_number,
            "page_count": page.page_count,
            "cover": page.cover,
            "index_members": getattr(page, "index_members", None),
            "bounds": page.bounds,
            "paper": {
                "width_mm": page.paper.width_mm,
                "height_mm": page.paper.height_mm,
                "profile": page.paper.profile,
            },
            "filter_layer_id": layer_id,
            "filter_property": page.filter_property,
            "filter_value": page.filter_value,
            "feature_offset": page.feature_offset,
            "feature_limit": page.feature_limit,
            "feature_count": feature_count,
            "data_digest": data_digest,
            "legend_digest": legend_digest,
            "time_window": page.time_window,
        }
        if binding_grid is not None:
            binding_fields["grid_sheet"] = binding_grid
        _lo = label_overrides.get(str(page.page_id)) \
            if not page.cover and getattr(page, "index_members", None) is None \
            else None
        if _lo:
            binding_fields["label_override"] = _lo
        bindings.append(AtlasPageBinding(
            **binding_fields,
            classification=classification,
            fingerprint=_page_fingerprint(
                binding_fields, spec=spec, ir_fingerprint=ir_fp,
                structural_fingerprint=_effective_structural_fingerprint(effective),
                print_layout_digest=_pl_digest),
        ))
    return AtlasPlan(ir=pub_ir, bindings=bindings, grid=sheet_plan)


def _effective_structural_fingerprint(effective_doc: Dict[str, Any]) -> str:
    """页有效文档结构指纹（委托同步链同一投影 —— 单一事实源）。"""
    from app.services.publication_export import _structural_fingerprint

    return _structural_fingerprint(effective_doc)


__all__ = [
    "ATLAS_COMPILER_KEY",
    "AtlasPageBinding",
    "AtlasPlan",
    "apply_grid_edits",
    "plan_atlas_binding",
    "plan_grid_sheets",
    "_resolve_label_overrides",
]
