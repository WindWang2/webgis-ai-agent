"""Atlas preflight —— 出版预检（P3 v3 ADR-0333 WP4）。

提交前 / 执行前的结构化可行性预检：一次返回全部 check 的结构化结论
（不是首个失败即抛 —— 用户一次看到所有阻断项），不渲染、不落产物、
毫秒级（纯规划复用 + 一次进程级缓存的字体探测）。

checks 闭合词表（``{id, status, detail}``；status ∈ ok|failed|not_applicable）：

1. ``fonts_available`` —— CJK 字体可用性（复用 publication_export
   ``_probe_cjk_font`` 同一事实源：批量页头/图幅整饰的中文注入依赖它）；
2. ``page_budget_ok`` —— dry-run 规划页数 ≤ ``page_budget``（规划 typed
   失败 = 该项 failed，detail 携带原因码 —— 提交面同一词表）；
3. ``dem_available`` —— 文档含 raster-dem/晕渲层时源可解析（raster 载体
   在场判定）；无晕渲 = not_applicable（不出假阴性）。#2391 G-M1：
   **全部** raster-dem 源逐一检查（任一缺载体 → failed，与 sources 插入
   序无关）；有晕渲层而无 raster-dem 源 → failed（晕渲层缺 DEM 源，
   不假绿）；
4. ``index_page_request_valid`` —— ``include_index`` 请求时成员页 ≥
   ``MIN_INDEX_MEMBERS``（QA 第 5 门同判据提前披露）；未请求 = not_applicable；
5. ``sheeting_mutual_exclusion`` —— grid_sheeting / corridor_sheeting 互斥
   （AtlasJobSpec.validate_semantics 同词表的提前结构化披露）；
6. ``sheet_count_within_cap`` —— 分幅计划启用格数 ≤
   ``min(page_budget, MAX_ATLAS_PAGES)``（截断会破坏覆盖 → 拒绝式）；
   未分幅 = not_applicable。

REST：``POST /api/v1/atlas/jobs/preflight``（与提交同请求形状；200 恒
—— 失败在 checks 里，形状错误仍 400 沿既有码表）。QA 第 8 门
``preflight_passed``：executor 渲染前重跑同一 ``run_preflight``，失败 =
typed ``atlas_preflight_failed``（checks 投影进错误详情）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel

from app.lib.cartography.atlas_job_spec import AtlasJobSpec
from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES

#: check id 闭合词表（前端面板 / 契约快照共享）。
PREFLIGHT_CHECK_IDS = (
    "fonts_available",
    "page_budget_ok",
    "dem_available",
    "index_page_request_valid",
    "sheeting_mutual_exclusion",
    "sheet_count_within_cap",
)

_STATUS_OK = "ok"
_STATUS_FAILED = "failed"
_STATUS_NA = "not_applicable"


class PreflightCheck(BaseModel):
    """单项预检结论（status 闭合词表；detail 单行人读）。"""

    id: str
    status: str
    detail: str = ""


class PreflightReport(BaseModel):
    """出版预检报告（``ok`` = 无 failed 项；not_applicable 不阻断）。"""

    ok: bool
    checks: List[PreflightCheck]

    def failed_ids(self) -> List[str]:
        return [c.id for c in self.checks if c.status == _STATUS_FAILED]


def _check(cid: str, status: str, detail: str = "") -> PreflightCheck:
    return PreflightCheck(id=cid, status=status, detail=detail[:200])


def _raster_dem_sources(document: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """文档内全部 raster-dem 源（id → 源 dict）。"""
    sources = document.get("sources") \
        if isinstance(document.get("sources"), dict) else {}
    return {
        str(sid): src for sid, src in sources.items()
        if isinstance(src, dict) and str(src.get("type")) == "raster-dem"
    }


def _hillshade_layers(document: Dict[str, Any]) -> List[Dict[str, Any]]:
    layers = document.get("layers") if isinstance(document.get("layers"), list) else []
    return [layer for layer in layers
            if isinstance(layer, dict) and str(layer.get("type")) == "hillshade"]


def _dem_carrier_present(src: Dict[str, Any]) -> bool:
    """单个 raster-dem 源的载体在场（inlineData/data/url/tiles 或 ref: 引用）。"""
    for key in ("inlineData", "data", "url", "tiles"):
        value = src.get(key)
        if isinstance(value, (dict, str, list)) and value:
            return True
    for key in ("ref", "ref_id"):
        if str(src.get(key) or "").startswith("ref:"):
            return True
    return False


def _dem_availability(document: Dict[str, Any]) -> Tuple[str, str]:
    """``dem_available`` 结论（status, detail）—— #2391 G-M1。

    - 无 raster-dem 源且无晕渲层 → not_applicable；
    - 有晕渲层但文档没有任何 raster-dem 源 → **failed**（晕渲层缺 DEM
      源；旧实现此处 ``_dem_source_resolvable`` 返回 True → 假绿）；
    - 有 raster-dem 源 → **全量**检查每个源的载体：任一缺载体 → failed
      （detail 列出缺载体源 id），全部在场 → ok。旧实现遇首个源即
      return，结论依赖 dict 插入序（假阴 / 假阳）。

    ref: 载体源在提交/执行链经 ``hydrate_ref_sources`` 水合 —— 预检面对
    未水合文档只做**形态级**判定（ref: 键存在 = 可水合候选，不发起 IO）。
    """
    dem_sources = _raster_dem_sources(document)
    hillshades = _hillshade_layers(document)
    if not dem_sources:
        if hillshades:
            return (_STATUS_FAILED,
                    f"文档含 {len(hillshades)} 个晕渲（hillshade）层但无任何 "
                    "raster-dem 源（晕渲层缺 DEM 源）")
        return _STATUS_NA, "文档无 raster-dem/晕渲层（门不适用）"

    missing = sorted(sid for sid, src in dem_sources.items()
                     if not _dem_carrier_present(src))
    # 晕渲层引用了不存在 / 非 raster-dem 的源 → 该晕渲层无 DEM 数据面。
    dangling = sorted({
        str(layer.get("source"))
        for layer in hillshades
        if layer.get("source") and str(layer.get("source")) not in dem_sources
    })
    problems: List[str] = []
    if missing:
        problems.append(
            f"raster-dem 源缺载体（inlineData/url/ref 均缺席）：{missing[:8]}")
    if dangling:
        problems.append(
            f"晕渲层引用的源不是在册 raster-dem 源：{dangling[:8]}")
    if problems:
        return _STATUS_FAILED, "；".join(problems)
    return _STATUS_OK, f"raster-dem 源载体在场（{len(dem_sources)} 个全部可解析）"


def run_preflight(spec: AtlasJobSpec, document: Any) -> PreflightReport:
    """(spec, 文档) → :class:`PreflightReport`（只读；typed 规划失败进
    checks 而非上抛 —— 预检的面就是「把失败变成结构化结论」）。

    形状非法（非 dict 文档）不在本层挡 —— 提交面已 typed 400；此处按
    ``page_budget_ok`` failed 如实呈现（规划必然失败）。
    """
    checks: List[PreflightCheck] = []

    # ① 字体可用性（进程级缓存探测，单一事实源）
    from app.services.publication_export import _probe_cjk_font

    if _probe_cjk_font():
        checks.append(_check("fonts_available", _STATUS_OK,
                             "系统 CJK 字体可用（页头/整饰中文注入依赖）"))
    else:
        checks.append(_check("fonts_available", _STATUS_FAILED,
                             "系统无 CJK 字体（安装 fonts-noto-cjk）；中文页头"
                             "将退化为占位框"))

    # ② dry-run 规划 + 页预算（同一 planner 事实源；typed 失败进 checks）
    page_count: Optional[int] = None
    plan_error: Optional[str] = None
    plan: Any = None
    try:
        from app.services.atlas_batch.planner import plan_atlas_binding

        plan = plan_atlas_binding(spec, document)
        page_count = len(plan.bindings)
    except MapSpecSchemaError as ex:
        plan_error = f"{getattr(ex, 'code', 'atlas_plan_invalid')}: {ex}"
    except Exception as ex:  # noqa: BLE001 — 预检不炸端点，如实降级为 failed
        plan_error = f"preflight_plan_error: {ex}"
    budget = int(spec.atlas.page_budget)
    if page_count is None:
        checks.append(_check("page_budget_ok", _STATUS_FAILED,
                             plan_error or "规划失败"))
    elif page_count <= budget:
        checks.append(_check("page_budget_ok", _STATUS_OK,
                             f"规划 {page_count} 页 ≤ 预算 {budget}"))
    else:
        checks.append(_check("page_budget_ok", _STATUS_FAILED,
                             f"规划 {page_count} 页 > 预算 {budget}"))

    # ③ DEM 可用性（晕渲请求时；#2391 G-M1：全量 raster-dem 源 + 晕渲层
    # 缺 DEM 源 → failed，不假绿）
    dem_status, dem_detail = _dem_availability(
        document if isinstance(document, dict) else {})
    checks.append(_check("dem_available", dem_status, dem_detail))

    # ④ 索引页请求合法性（QA 第 5 门同判据；<3 成员沿既有口径 = 跳过并
    # 披露 —— 不是阻断项，预检如实预告而非改写既有语义）
    from app.services.atlas_batch.qa import MIN_INDEX_MEMBERS

    if not spec.atlas.include_index:
        checks.append(_check("index_page_request_valid", _STATUS_NA,
                             "未请求索引页"))
    elif page_count is None:
        checks.append(_check("index_page_request_valid", _STATUS_FAILED,
                             "规划失败，成员页数不可判"))
    else:
        # 成员页 ≈ 总页 − 封面（索引页本身不占成员预算，规划期已排除）
        members = max(0, page_count - (1 if spec.atlas.include_cover else 0))
        if members >= MIN_INDEX_MEMBERS:
            checks.append(_check("index_page_request_valid", _STATUS_OK,
                                 f"成员页 {members} ≥ {MIN_INDEX_MEMBERS}"
                                 "（索引页将生成）"))
        else:
            checks.append(_check(
                "index_page_request_valid", _STATUS_OK,
                f"成员页 {members} < {MIN_INDEX_MEMBERS}：索引页将不生成"
                "（既有口径：如实披露 index_page_skipped_few_members，"
                "不阻断交付）"))

    # ⑤ 分幅互斥（validate_semantics 同词表的提前结构化披露）
    has_grid = spec.atlas.grid_sheeting is not None
    has_corridor = spec.atlas.corridor_sheeting is not None
    if has_grid and has_corridor:
        checks.append(_check("sheeting_mutual_exclusion", _STATUS_FAILED,
                             "grid_sheeting 与 corridor_sheeting 互斥"
                             "（atlas_sheeting_conflict）"))
    else:
        checks.append(_check("sheeting_mutual_exclusion", _STATUS_OK,
                             "分幅请求单选（网格 / 走廊 / 无）"))

    # ⑥ 分幅数量帽（截断破坏覆盖 → 拒绝式；未分幅 not_applicable）
    if plan is None or (not has_grid and not has_corridor):
        checks.append(_check("sheet_count_within_cap", _STATUS_NA,
                             "未请求分幅（门不适用）"))
    elif plan.grid is None:
        checks.append(_check("sheet_count_within_cap", _STATUS_FAILED,
                             plan_error or "分幅计划不可用"))
    else:
        from app.services.atlas_batch.grid_sheeting import enabled_sheet_count

        enabled = int(enabled_sheet_count(plan.grid))
        cap = min(budget, MAX_ATLAS_PAGES)
        if enabled <= cap:
            checks.append(_check("sheet_count_within_cap", _STATUS_OK,
                                 f"启用图幅 {enabled} ≤ 帽 {cap}"))
        else:
            checks.append(_check("sheet_count_within_cap", _STATUS_FAILED,
                                 f"启用图幅 {enabled} > 帽 {cap}"
                                 "（截断破坏覆盖，提交将被拒绝）"))

    return PreflightReport(
        ok=not any(c.status == _STATUS_FAILED for c in checks),
        checks=checks,
    )


__all__ = [
    "PREFLIGHT_CHECK_IDS",
    "PreflightCheck",
    "PreflightReport",
    "run_preflight",
]
