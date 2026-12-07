"""Atlas QA —— 图册级质量门（证据化；全部失败可机器复核）。

门（任何一扇不过 → 图册不交付，job failed 带逐项证据）：

1. **完整性**：计划页集合 ⊆ 渲染页集合（无缺页）、无重复页 id、渲染序 =
   计划序（目录/页码与实际页面一一对应）；
2. **页数相等**：expected（计划）== rendered（实际渲染）== PDF 实际页数
   （pypdf 计数，组装后复核——杜绝 page_count 与实际输出不符）；
3. **分类一致性**：``shared`` scope 下全部内容页 legend_digest 必须一致
   （同一绝对阈值/图例跨册复用是科学语义，不是渲染偏好）；``local`` scope
   不做一致性门，但 manifest 必须披露跨页不可比；
4. **内容页范围在场**：每内容页有 bounds（范围驱动地图，无范围 = 空白页）；
5. **索引页在场（P3）**：请求索引页（``include_index``）且成员页 ≥3 时，
   索引页必须存在且其页码集合 == 成员页页码集合（页码取最终启用页序，
   与 print_layout_authoring 一致）；成员页 <3 不生成并如实披露
   （``index_page_skipped_few_members``），出现索引页反而违规。
6. **网格分幅完备（P2 ADR-0323）**：请求网格分幅（``grid_sheeting``）时
   ``sheet_grid_complete`` 断言 ① 成员页数 == 启用格数（ADR-0330：未编辑
   计划 == rows×cols；编辑后计划剔除禁用格）；② 图幅并集覆盖
   请求范围（投影 + WGS84 双面复算；禁用格不参与包络）；③ 每页邻接标注
   （binding ``grid_sheet``，页编译注入源）与计划输出逐页一致。
   未请求网格时为 ``None``（门不适用）。

输出 :class:`AtlasQaReport`（violations 有界，code + 单行 detail）。索引页
是导航结构页：不参与门 3（分类一致性）/门 4（范围在场）—— 与封面同款
豁免；``MAX_ATLAS_PAGES`` 口径只数成员页（ADR-0322）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.lib.cartography.atlas_job_spec import ClassificationScope

_MAX_VIOLATIONS = 32

#: P3：索引页生成的成员页下限（目标书 Oracle 口径）。
MIN_INDEX_MEMBERS = 3


def _is_index_page(binding: Any) -> bool:
    return getattr(binding, "index_members", None) is not None


class AtlasQaReport(BaseModel):
    """图册 QA 报告（进 manifest 与 job result_summary；门内累加非 frozen）。"""

    model_config = ConfigDict(validate_assignment=True)

    passed: bool = True
    page_count_expected: int = 0
    page_count_rendered: int = 0
    duplicate_page_ids: List[str] = Field(default_factory=list)
    missing_page_ids: List[str] = Field(default_factory=list)
    ordering_ok: bool = True
    classification_consistent: Optional[bool] = None
    comparability_disclosed: bool = False
    #: P3 第 5 门：索引页在场性（None = 未请求索引页，门不适用）。
    index_page_present: Optional[bool] = None
    #: P3：请求索引页但成员页 <3 → 不生成并如实披露（非失败）。
    index_page_skipped_few_members: bool = False
    #: P2 第 6 门：网格分幅完备性（None = 未请求网格，门不适用）。
    sheet_grid_complete: Optional[bool] = None
    #: P3 v3 ADR-0333 第 7 门：标注覆写一致性（None = 无覆写，门不适用）。
    label_overrides_consistent: Optional[bool] = None
    #: P3 v3 ADR-0333 第 8 门：出版预检（executor 渲染前重跑
    #: ``run_preflight``；None = 未运行 —— 旧 job / 直接 QA 构造面）。
    preflight_passed: Optional[bool] = None
    #: P3 ADR-0330：编辑后计划中的禁用格数（None = 无禁用格 / 门不适用）。
    #: 禁用格不出图（成员页剔除）但保留在计划与索引页灰显示意中 ——
    #: 如实计数披露，不伪造成员页口径。
    disabled_sheet_count: Optional[int] = None
    violations: List[Dict[str, str]] = Field(default_factory=list)

    def _fail(self, code: str, detail: str) -> None:
        self.passed = False
        if len(self.violations) < _MAX_VIOLATIONS:
            self.violations.append({
                "code": code[:64], "detail": detail[:200],
            })


def verify_atlas_pages(
    bindings: List[Any],
    rendered_page_ids: List[str],
    *,
    classification_scope: ClassificationScope,
    classification_scope_disclosed: bool,
    rendered_legend_digests: Optional[Dict[str, Optional[str]]] = None,
) -> AtlasQaReport:
    """页级门（1/3/4 + 页数的前两元）。``rendered_page_ids`` = 渲染序。"""
    report = AtlasQaReport(page_count_expected=len(bindings),
                           page_count_rendered=len(rendered_page_ids))
    expected_ids = [b.page_id for b in bindings]

    # 完整性：重复
    seen: Dict[str, int] = {}
    for pid in rendered_page_ids:
        seen[pid] = seen.get(pid, 0) + 1
    dups = sorted(pid for pid, n in seen.items() if n > 1)
    if dups:
        report.duplicate_page_ids = dups[:20]
        report._fail("atlas_page_duplicate", f"重复页: {', '.join(dups[:8])}")
    # 完整性：缺页（重复计数下缺页判断按集合语义）
    missing = [pid for pid in expected_ids if pid not in seen]
    if missing:
        report.missing_page_ids = missing[:20]
        report._fail("atlas_page_missing", f"缺页: {', '.join(missing[:8])}")
    # 渲染序 = 计划序（页码/目录与实际页面一一对应的前提）
    plan_rendered_order = [pid for pid in expected_ids if pid in seen]
    if [pid for pid in rendered_page_ids if seen.get(pid)] != plan_rendered_order:
        report.ordering_ok = False
        report._fail("atlas_page_order", "渲染序与计划页序不一致")
    # 页数（expected == rendered）
    if report.page_count_expected != report.page_count_rendered:
        report._fail(
            "atlas_page_count_mismatch",
            f"计划 {report.page_count_expected} 页 vs 渲染 {report.page_count_rendered} 页")
    # 分类一致性（shared 硬门；local 只要求披露）
    report.comparability_disclosed = classification_scope_disclosed
    if classification_scope == ClassificationScope.shared:
        digests = set()
        for b in bindings:
            if b.cover or _is_index_page(b):
                continue  # 封面/索引页是导航结构页 —— 不参与分类一致性
            digests.add(b.legend_digest)
        digests.discard(None)
        consistent = len(digests) <= 1
        report.classification_consistent = consistent
        if not consistent:
            report._fail(
                "atlas_classification_inconsistent",
                f"shared scope 下内容页 legend_digest 不一致（{len(digests)} 种）")
        if rendered_legend_digests:
            rendered_digests = {v for v in rendered_legend_digests.values()
                                if v is not None}
            if len(rendered_digests) > 1:
                report.classification_consistent = False
                report._fail(
                    "atlas_classification_inconsistent",
                    f"渲染面复核：内容页 legend_digest {len(rendered_digests)} 种")
    else:
        report.classification_consistent = None
        if not classification_scope_disclosed:
            report._fail(
                "atlas_comparability_undisclosed",
                "local scope 未披露跨页不可比（manifest 缺 comparability 披露）")
    # 内容页范围在场（索引页无地图范围是结构事实 —— 豁免）
    for b in bindings:
        if b.cover or _is_index_page(b):
            continue
        if not b.bounds:
            report._fail("atlas_page_bounds_missing", f"页 {b.page_id} 无地图范围")
            break
    return report


def verify_index_page(
    report: AtlasQaReport,
    bindings: List[Any],
    *,
    index_requested: bool,
    min_members: int = MIN_INDEX_MEMBERS,
) -> AtlasQaReport:
    """门 5：``index_page_present``（沿 ``verify_pdf_page_count`` 累加风格）。

    - 请求索引页且成员页 ≥ ``min_members``：索引页必须存在，且其成员页码
      集合 == 全体成员页页码集合（缺员/多员都违规）；
    - 请求索引页但成员页 < ``min_members``：不生成（``index_page_present``
      保持 None）并如实披露 ``index_page_skipped_few_members``；出现索引页
      反而违规（导航页指向不存在的成员语义）；
    - 未请求索引页：门不适用（``index_page_present=None``）。
    """
    members = [b for b in bindings if not b.cover and not _is_index_page(b)]
    indexes = [b for b in bindings if _is_index_page(b)]
    if not index_requested:
        report.index_page_present = None
        return report
    if len(members) < min_members:
        report.index_page_skipped_few_members = True
        if len(indexes) > 1:
            # P3（review C P2-3）：重复索引页是形状违规，独立于少员披露。
            report._fail(
                "atlas_index_page_duplicate",
                f"索引页出现 {len(indexes)} 次")
            return report
        if indexes:
            report.index_page_present = True
            report._fail(
                "atlas_index_page_unexpected",
                f"成员页 {len(members)} < {min_members}，不应生成索引页")
        return report
    if len(indexes) > 1:
        report.index_page_present = True
        report._fail(
            "atlas_index_page_duplicate",
            f"索引页出现 {len(indexes)} 次")
        return report
    if len(indexes) != 1:
        report.index_page_present = False
        report._fail(
            "atlas_index_page_missing",
            f"成员页 {len(members)} >= {min_members} 但索引页缺席")
        return report
    report.index_page_present = True
    want = {b.page_number for b in members}
    got = set()
    for m in (indexes[0].index_members or []):
        if not isinstance(m, dict):
            continue
        # P3（review C P2-3）：页码逐项类型化 —— 非整数页码不计入集合
        #（got != want 必然违规），绝不抛未捕获 ValueError 炸 executor。
        raw = m.get("page_number")
        if isinstance(raw, bool):
            continue
        try:
            got.add(int(raw))
        except (TypeError, ValueError):
            continue
    if got != want:
        report._fail(
            "atlas_index_members_mismatch",
            f"索引页页码集合与成员页不一致"
            f"（缺 {sorted(want - got)[:8]}，多 {sorted(got - want)[:8]}）")
    return report


def verify_sheet_grid(
    report: AtlasQaReport,
    bindings: List[Any],
    *,
    grid_plan: Any,
) -> AtlasQaReport:
    """门 6：``sheet_grid_complete``（沿 ``verify_index_page`` 累加风格）。

    仅在请求网格分幅时由 executor 调用（未请求 → 字段保持 None）。断言：

    1. **图幅数 == 启用格数**（ADR-0330 起：未编辑计划启用格数 ==
       rows×cols，等值；编辑后计划按 ``enabled_sheet_count`` 断言 ——
       禁用格不计页）：成员页数与携带图幅身份（``grid_sheet``）的页数
       都必须等于启用格数；
    2. **并集覆盖**：``union_covers_request`` 独立复算（投影面 + WGS84
       面；不是复述 plan 构造期标志；禁用格不参与包络）；
    3. **邻接标注逐页一致**：每页 ``binding.grid_sheet`` 的 sheet_id 与
       neighbors 与分幅计划逐一相等 —— 页编译注入源即本字段，QA 锁
       binding ↔ plan 一致即锁「纸面标注 ↔ 分幅输出」一致。

    违规码：``grid_sheet_count_mismatch`` / ``grid_coverage_insufficient`` /
    ``grid_annotation_mismatch``。
    """
    from app.services.atlas_batch.grid_sheeting import (
        enabled_sheet_count,
        union_covers_request,
    )

    expected = int(enabled_sheet_count(grid_plan))
    disabled_n = len(getattr(grid_plan, "sheets", []) or []) - expected
    report.disabled_sheet_count = disabled_n if disabled_n else None
    members = [b for b in bindings if not b.cover and not _is_index_page(b)]
    annotated = [b for b in members if getattr(b, "grid_sheet", None)]
    if len(members) != expected or len(annotated) != expected:
        report.sheet_grid_complete = False
        report._fail(
            "grid_sheet_count_mismatch",
            f"网格期望 {expected} 页（启用格数；编辑后计划含 "
            f"{disabled_n} 禁用格），实际成员页 {len(members)}"
            f"（携带图幅身份 {len(annotated)}）")
    else:
        report.sheet_grid_complete = True
    if not union_covers_request(grid_plan):
        report.sheet_grid_complete = False
        report._fail(
            "grid_coverage_insufficient",
            "图幅并集未覆盖请求范围（投影/WGS84 复算不通过）")
    sheets_by_rc = {
        (int(s.row), int(s.col)): s for s in grid_plan.sheets
    }
    for b in annotated:
        gs = dict(b.grid_sheet or {})
        # 行列号 0 是合法值（最北行/最西列）—— 禁用 falsy 兜底，逐键
        # 类型化（与门 5 页码类型化同纪律）。
        try:
            key = (int(gs.get("row")), int(gs.get("col")))
        except (TypeError, ValueError):
            key = (-1, -1)
        sheet = sheets_by_rc.get(key)
        if sheet is None or gs.get("sheet_id") != sheet.sheet_id \
                or gs.get("neighbors") != dict(sheet.neighbors):
            report.sheet_grid_complete = False
            report._fail(
                "grid_annotation_mismatch",
                f"页 {b.page_id} 图幅标注与 grid_sheeting 输出不一致"
                f"（{gs.get('sheet_id')} @ {key}）")
    return report


def verify_label_overrides(
    report: AtlasQaReport,
    bindings: List[Any],
    *,
    label_overrides: Optional[Dict[str, Dict[str, str]]],
    grid_plan: Any,
) -> AtlasQaReport:
    """门 7：``label_overrides_consistent``（P3 v3 ADR-0333）。

    仅在请求标注覆写时由 executor 调用（无覆写 → 字段保持 None）。断言：

    1. **引用图幅在场**：覆写键引用的图幅必须存在于分幅计划
       （``label_override_unknown_sheet``）；
    2. **禁用格禁改**：``disabled`` 格不出页，覆写它 = 违规
       （``label_override_disabled_sheet``）；
    3. **覆写后标题非空**：title 键在场的条目剥离空白后必须非空
       （``label_override_empty_title``）。

    与 planner 规划期 ``_resolve_label_overrides`` 同一词表（规划期 typed
    拒绝 + 执行期门复算双面 fail-closed —— 两个消费面不各说各话）。
    """
    if not label_overrides:
        report.label_overrides_consistent = None
        return report
    report.label_overrides_consistent = True
    for sheet_id in sorted(label_overrides):
        ov = label_overrides[sheet_id] or {}
        sheet = grid_plan.sheet_by_id(sheet_id) \
            if grid_plan is not None else None
        if sheet is None:
            report.label_overrides_consistent = False
            report._fail(
                "label_override_unknown_sheet",
                f"覆写引用图幅 {sheet_id} 不在分幅计划中")
            continue
        if sheet.disabled:
            report.label_overrides_consistent = False
            report._fail(
                "label_override_disabled_sheet",
                f"禁用格 {sheet_id} 不出页，不得覆写标注")
            continue
        if "title" in ov and not str(ov.get("title") or "").strip():
            report.label_overrides_consistent = False
            report._fail(
                "label_override_empty_title",
                f"图幅 {sheet_id} 覆写后标题为空")
    return report


def verify_pdf_page_count(report: AtlasQaReport, pdf_page_count: int) -> AtlasQaReport:
    """门 2 的第三元：pypdf 实际页数 == expected（组装后复核）。"""
    if pdf_page_count != report.page_count_expected:
        report._fail(
            "atlas_page_count_mismatch",
            f"PDF 实际 {pdf_page_count} 页 vs 计划 {report.page_count_expected} 页")
    return report


__all__ = ["AtlasQaReport", "verify_atlas_pages", "verify_pdf_page_count",
           "verify_index_page", "verify_sheet_grid", "verify_label_overrides",
           "MIN_INDEX_MEMBERS"]
