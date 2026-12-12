"""Atlas Plan Diff —— 两版图册计划的差异（ADR-0336 WP2，additive）。

``diff_atlas_plans(plan_a, plan_b)`` 是**纯函数**：输入两个 atlas job 的
「计划投影」（``AnalysisTask`` 行 / 同形 dict 均可——需要 ``parameters``
与 ``result_summary`` 两个键），输出 typed ``AtlasPlanDiff``（pydantic）。
风格与确定性承诺与 workflow ``compare.diff_runs`` 同款：不触 DB、全部
列表按键排序、同一对输入 ``model_dump()`` 逐字节相等。

数据面（字段可得性）：
- 图幅集合与页码：优先 ``result_summary.index_map_source.sheets``（计划
  快照：sheet_id/row/col/disabled/page_number——网格/走廊分幅图册）；
  任一侧缺失时降级 ``result_summary.pages``（page_id + page_number——
  category/frames 驱动图册），``sheet_set_source`` 如实披露取数面；
- 标注覆写：``parameters.atlas.label_overrides``（sheet_id →
  {title, subtitle, note}，field 词表闭合）；
- QA：``result_summary.qa``（AtlasQaReport dump；8 门布尔/计数字段 +
  violations）。
- 字段缺失 → 该维度 ``unavailable``（诚实降级，不编造）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from pydantic import BaseModel, Field

#: 标注覆写的字段词表（AtlasPolicy.label_overrides 值对象闭合集）。
LABEL_OVERRIDE_FIELDS = ("title", "subtitle", "note")
#: QA 门观测面（AtlasQaReport 的可选布尔/计数字段；None = 门不适用）。
#: 口径注：文案「8 门」= 本表 7 个 AtlasQaReport 字段 + 页数一致门
#: （page_count_match 由 qa_report.build_qa_report 现算，报告体独有）；
#: plan_diff 只能观测落账面，故为 7。
QA_GATE_FIELDS = (
    "ordering_ok",
    "classification_consistent",
    "comparability_disclosed",
    "index_page_present",
    "sheet_grid_complete",
    "label_overrides_consistent",
    "preflight_passed",
)

#: 单侧图幅/页数上界（防御畸形快照；与 MAX_ATLAS_PAGES 同量级）。
_MAX_SHEETS = 256
_MAX_STR = 96


# ── 投影访问（ORM 行 / dict 两态兼容）────────────────────────────────────


def _get(job: Any, name: str, default: Any = None) -> Any:
    if job is None:
        return default
    if isinstance(job, Mapping):
        return job.get(name, default)
    return getattr(job, name, default)


def _as_dict(value: Any) -> Dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _clean_str(value: Any) -> str:
    return str(value)[:_MAX_STR] if value is not None else ""


def _result_summary(job: Any) -> Dict[str, object]:
    return _as_dict(_get(job, "result_summary"))


def _atlas_params(job: Any) -> Dict[str, object]:
    params = _as_dict(_get(job, "parameters"))
    atlas = _as_dict(params.get("atlas"))
    return atlas if atlas else {}


# ── typed 契约 ───────────────────────────────────────────────────────────


class SheetPresence(BaseModel):
    """单图幅的两侧状态（disabled / 页码；None = 该侧不可得）。"""

    sheet_id: str
    disabled_a: Optional[bool] = None
    disabled_b: Optional[bool] = None
    page_number_a: Optional[int] = None
    page_number_b: Optional[int] = None


class PageNumberChange(BaseModel):
    """共同图幅的页码变化。"""

    sheet_id: str
    number_a: int
    number_b: int


class LabelOverrideChange(BaseModel):
    """单图幅标注覆写的字段级变化（field 词表闭合 title/subtitle/note）。"""

    sheet_id: str
    #: 发生变化的字段名（排序）。
    changed_fields: List[str] = Field(default_factory=list)
    values_a: Dict[str, Optional[str]] = Field(default_factory=dict)
    values_b: Dict[str, Optional[str]] = Field(default_factory=dict)


class QaDiff(BaseModel):
    """QA 结果差异（8 门观测面 + violations 增删）。"""

    passed_a: Optional[bool] = None
    passed_b: Optional[bool] = None
    #: 值发生变化的门字段（排序；词表 QA_GATE_FIELDS）。
    gates_changed: List[str] = Field(default_factory=list)
    violations_added: List[str] = Field(default_factory=list)
    violations_removed: List[str] = Field(default_factory=list)


class AtlasPlanDiffSummary(BaseModel):
    counts_sheets_added: int = 0
    counts_sheets_removed: int = 0
    counts_page_number_changed: int = 0
    counts_overrides_changed: int = 0
    overrides_added: int = 0
    overrides_removed: int = 0
    qa_passed_same: Optional[bool] = None
    plan_fingerprint_same: Optional[bool] = None
    #: 图幅集合取数面（``index_map_source`` / ``pages`` / ``unavailable``）。
    sheet_set_source: str = "unavailable"
    #: 本对比中不可得的维度名（排序去重；诚实降级）。
    unavailable_fields: List[str] = Field(default_factory=list)
    identical: bool = False


class AtlasPlanDiff(BaseModel):
    job_a_id: str
    job_b_id: str
    same_session: Optional[bool] = None
    #: 图幅/页集合增删（排序 id）。
    sheets_added: List[str] = Field(default_factory=list)
    sheets_removed: List[str] = Field(default_factory=list)
    #: 共同图幅的 disabled 状态变化（id 排序）。
    sheets_disabled_changed: List[str] = Field(default_factory=list)
    page_number_changes: List[PageNumberChange] = Field(default_factory=list)
    label_override_changes: List[LabelOverrideChange] = Field(default_factory=list)
    qa_diff: QaDiff = Field(default_factory=QaDiff)
    summary: AtlasPlanDiffSummary = Field(default_factory=AtlasPlanDiffSummary)


# ── 内部投影 ─────────────────────────────────────────────────────────────


def _sheet_entries(summary: Dict[str, object]) -> Optional[Dict[str, Dict[str, object]]]:
    """index_map_source.sheets → {sheet_id: entry}（计划快照面）。"""
    source = _as_dict(summary.get("index_map_source"))
    sheets = _as_list(source.get("sheets"))
    if not sheets and not source:
        return None
    out: Dict[str, Dict[str, object]] = {}
    for sheet in sheets[:_MAX_SHEETS]:
        if isinstance(sheet, Mapping) and sheet.get("sheet_id"):
            out[str(sheet["sheet_id"])[:64]] = dict(sheet)
    return out


def _page_entries(summary: Dict[str, object]) -> Dict[str, Dict[str, object]]:
    """result_summary.pages → {page_id: entry}（渲染结果面）。"""
    out: Dict[str, Dict[str, object]] = {}
    for page in _as_list(summary.get("pages"))[:_MAX_SHEETS]:
        if isinstance(page, Mapping) and page.get("page_id"):
            out[str(page["page_id"])[:64]] = dict(page)
    return out


def _plan_faces(job: Any, use_index: bool) -> Dict[str, object]:
    """单侧计划面投影：sheets（约定取数面）+ overrides + qa + 指纹。

    ``use_index``：True = index_map_source 计划快照面（网格/走廊分幅）；
    False = result_summary.pages 渲染面（category/frames 驱动）。取数面由
    **双侧共同决定**（任一侧缺快照 → 双侧统一走 pages 面），避免一侧按
    计划 id、另一侧按渲染 id 的混合比较。
    """
    summary = _result_summary(job)
    index_entries = _sheet_entries(summary)
    has_index_source = index_entries is not None
    if use_index and has_index_source:
        sheets = index_entries
        sheet_source = "index_map_source"
    else:
        sheets = _page_entries(summary)
        sheet_source = "pages"
    return {
        "sheets": sheets,
        "sheet_source": sheet_source,
        "has_index_source": has_index_source,
        "overrides": _as_dict(_atlas_params(job).get("label_overrides")),
        "qa": _as_dict(summary.get("qa")),
        "qa_present": isinstance(summary.get("qa"), Mapping),
        "plan_fingerprint": _clean_str(summary.get("plan_fingerprint")) or None,
        "session_id": _clean_str(_get(job, "session_id")
                                 or _as_dict(_get(job, "parameters")).get("session_id")) or None,
    }


def _override_values(raw: Any) -> Dict[str, Optional[str]]:
    values: Dict[str, Optional[str]] = {}
    entry = _as_dict(raw)
    for field in LABEL_OVERRIDE_FIELDS:
        value = entry.get(field)
        values[field] = _clean_str(value) if value is not None else None
    return values


def _violation_codes(qa: Dict[str, object]) -> List[str]:
    codes = []
    for v in _as_list(qa.get("violations")):
        if isinstance(v, Mapping) and v.get("code"):
            codes.append(_clean_str(v["code"]))
    return sorted(codes)


# ── 纯函数 ───────────────────────────────────────────────────────────────


def diff_atlas_plans(job_a: Any, job_b: Any) -> AtlasPlanDiff:
    """两版图册计划的差异（纯函数、确定性；语义见模块 docstring）。"""
    # 取数面双侧共同决定：任一侧缺计划快照 → 双侧统一走渲染页面。
    use_index = (
        _sheet_entries(_result_summary(job_a)) is not None
        and _sheet_entries(_result_summary(job_b)) is not None
    )
    face_a = _plan_faces(job_a, use_index=use_index)
    face_b = _plan_faces(job_b, use_index=use_index)

    sheets_a: Dict[str, Dict[str, object]] = face_a["sheets"]
    sheets_b: Dict[str, Dict[str, object]] = face_b["sheets"]
    ids_a = set(sheets_a)
    ids_b = set(sheets_b)
    added = sorted(ids_b - ids_a)
    removed = sorted(ids_a - ids_b)
    common = sorted(ids_a & ids_b)

    if not sheets_a and not sheets_b:
        sheet_set_source = "unavailable"
    elif use_index:
        sheet_set_source = "index_map_source"
    else:
        sheet_set_source = "pages"

    disabled_changed: List[str] = []
    number_changes: List[PageNumberChange] = []
    unavailable: set[str] = set()
    for sid in common:
        entry_a = sheets_a[sid]
        entry_b = sheets_b[sid]
        dis_a = entry_a.get("disabled")
        dis_b = entry_b.get("disabled")
        if isinstance(dis_a, bool) and isinstance(dis_b, bool) and dis_a != dis_b:
            disabled_changed.append(sid)
        num_a = entry_a.get("page_number")
        num_b = entry_b.get("page_number")
        if isinstance(num_a, int) and isinstance(num_b, int):
            if num_a != num_b:
                number_changes.append(
                    PageNumberChange(sheet_id=sid, number_a=num_a, number_b=num_b))
        else:
            unavailable.add("page_number")

    # 标注覆写（sheet_id 并集；added/removed 单侧覆写也计入 changed 计数）。
    overrides_a: Dict[str, object] = face_a["overrides"]
    overrides_b: Dict[str, object] = face_b["overrides"]
    override_ids = set(overrides_a) | set(overrides_b)
    override_changes: List[LabelOverrideChange] = []
    overrides_added = overrides_removed = 0
    for sid in sorted(override_ids)[:_MAX_SHEETS]:
        vals_a = _override_values(overrides_a.get(sid))
        vals_b = _override_values(overrides_b.get(sid))
        changed = sorted(f for f in LABEL_OVERRIDE_FIELDS if vals_a[f] != vals_b[f])
        if sid not in overrides_a:
            overrides_added += 1
        elif sid not in overrides_b:
            overrides_removed += 1
        if changed:
            override_changes.append(LabelOverrideChange(
                sheet_id=sid, changed_fields=changed,
                values_a=vals_a, values_b=vals_b))

    # QA 差异（门观测面 + violations code 增删）。
    qa_a: Dict[str, object] = face_a["qa"]
    qa_b: Dict[str, object] = face_b["qa"]
    if not face_a["qa_present"] or not face_b["qa_present"]:
        unavailable.add("qa")
    gates_changed = sorted(
        gate for gate in QA_GATE_FIELDS
        if face_a["qa_present"] and face_b["qa_present"]
        and qa_a.get(gate) != qa_b.get(gate)
    )
    codes_a = _violation_codes(qa_a) if face_a["qa_present"] else []
    codes_b = _violation_codes(qa_b) if face_b["qa_present"] else []
    qa_diff = QaDiff(
        passed_a=qa_a.get("passed") if face_a["qa_present"] else None,
        passed_b=qa_b.get("passed") if face_b["qa_present"] else None,
        gates_changed=gates_changed,
        violations_added=sorted(set(codes_b) - set(codes_a)),
        violations_removed=sorted(set(codes_a) - set(codes_b)),
    )

    fp_a = face_a["plan_fingerprint"]
    fp_b = face_b["plan_fingerprint"]
    if not fp_a or not fp_b:
        unavailable.add("plan_fingerprint")
    session_a = face_a["session_id"]
    session_b = face_b["session_id"]

    # identical 口径（review P2-6 文档化）：判定面 = 四维可观测差异
    # （图幅集合/禁用态/页码/覆写）+ QA 差异。plan_fingerprint 不同但四维
    # 全同时 identical=true 与 plan_fingerprint_same=False **并存**——指纹
    # 覆盖更快照细节（如坐标规整位差），不回灌 identical 判定；消费方
    # 需要位级等价断言时用 plan_fingerprint_same。
    identical = not (
        added or removed or disabled_changed or number_changes
        or override_changes or qa_diff.passed_a != qa_diff.passed_b
        or gates_changed or qa_diff.violations_added or qa_diff.violations_removed
    )
    summary = AtlasPlanDiffSummary(
        counts_sheets_added=len(added),
        counts_sheets_removed=len(removed),
        counts_page_number_changed=len(number_changes),
        counts_overrides_changed=len(override_changes),
        overrides_added=overrides_added,
        overrides_removed=overrides_removed,
        qa_passed_same=(
            (qa_diff.passed_a == qa_diff.passed_b)
            if (qa_diff.passed_a is not None and qa_diff.passed_b is not None)
            else None),
        plan_fingerprint_same=(fp_a == fp_b) if (fp_a and fp_b) else None,
        sheet_set_source=sheet_set_source,
        unavailable_fields=sorted(unavailable),
        identical=identical,
    )

    return AtlasPlanDiff(
        job_a_id=_clean_str(_get(job_a, "id")),
        job_b_id=_clean_str(_get(job_b, "id")),
        same_session=(
            (session_a == session_b)
            if (session_a and session_b) else None),
        sheets_added=added,
        sheets_removed=removed,
        sheets_disabled_changed=disabled_changed,
        page_number_changes=number_changes,
        label_override_changes=override_changes,
        qa_diff=qa_diff,
        summary=summary,
    )


__all__ = [
    "AtlasPlanDiff",
    "AtlasPlanDiffSummary",
    "LABEL_OVERRIDE_FIELDS",
    "QA_GATE_FIELDS",
    "diff_atlas_plans",
]
