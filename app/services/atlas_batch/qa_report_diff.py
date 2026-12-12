"""QA 报告对比（ADR-0338 WP4）—— 两版图集 QA 报告的结构化 diff。

``qa_report_diff(old_report, new_report)`` 是**纯函数**：输入两份
``atlas_qa_report.v1``（``build_qa_report`` 产物 dict；缺字段诚实降级），
输出 typed ``QaReportDiff``（pydantic）。风格与确定性承诺与
``plan_diff.diff_atlas_plans`` / workflow ``compare.diff_runs`` 同款：
不触 DB、全部列表按键排序、同一对输入 ``model_dump()`` 逐字节相等。

三维（任务书口径）+ 总览：
1. **门结果变化**：``qa.gates`` 按 ``field`` 配对——value/applicable
   任一变化即入 ``gates_changed``（旧/新值如实投影；单侧缺席 =
   该侧 unavailable，不编造）；
2. **预检变化**：``preflight.ok`` 变化 + ``checks`` 按 ``id`` 配对
   （status 变化入 ``preflight_status_changed``，单侧缺席按 missing
   披露——报告体 checks 词表 = ``PREFLIGHT_CHECK_IDS`` 六项闭合集）；
3. **图幅集合变化**：``pages`` 按 ``page_id`` 配对（added/removed；
   共同页 page_number 变化入 ``page_number_changed``）；
4. 总览：``qa.passed`` 变化 + violations code 增删（``plan_diff`` 同款
   观测面）。

纯读面：对比两侧 job 的报告由路由层组装（双侧属主 404 语义沿用
plan-diff 路由纪律）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from pydantic import BaseModel, Field

# 预检 check 词表——直接 import 权威源（单一事实源，零漂移）。
from app.services.atlas_batch.preflight import PREFLIGHT_CHECK_IDS

_MAX_STR = 96
_MAX_LISTED = 64


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_dict(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _clean_str(value: Any) -> str:
    return str(value)[:_MAX_STR] if value is not None else ""


class GateChange(BaseModel):
    """单门的两侧投影（field 词表 = QA_GATE_FIELDS 8 门）。"""

    field: str
    label: str = ""
    value_old: Optional[bool] = None
    value_new: Optional[bool] = None
    applicable_old: bool = False
    applicable_new: bool = False


class PreflightCheckChange(BaseModel):
    """单预检项的两侧投影（id 词表 = PREFLIGHT_CHECK_IDS）。"""

    check_id: str
    status_old: Optional[str] = None
    status_new: Optional[str] = None


class PageSetChange(BaseModel):
    """单图幅/页的两侧投影（page_id 配对）。"""

    page_id: str
    page_number_old: Optional[int] = None
    page_number_new: Optional[int] = None


class QaReportDiff(BaseModel):
    """两版 QA 报告差异（三维 + 总览；列表全按键排序）。"""

    report_version_old: str = ""
    report_version_new: str = ""
    # 总览
    passed_old: Optional[bool] = None
    passed_new: Optional[bool] = None
    violations_added: List[str] = Field(default_factory=list)
    violations_removed: List[str] = Field(default_factory=list)
    # 维度 1：门结果
    gates_changed: List[GateChange] = Field(default_factory=list)
    # 维度 2：预检
    preflight_ok_old: Optional[bool] = None
    preflight_ok_new: Optional[bool] = None
    preflight_unavailable_old: str = ""
    preflight_unavailable_new: str = ""
    preflight_status_changed: List[PreflightCheckChange] = Field(default_factory=list)
    # 维度 3：图幅集合
    pages_added: List[PageSetChange] = Field(default_factory=list)
    pages_removed: List[PageSetChange] = Field(default_factory=list)
    page_number_changed: List[PageSetChange] = Field(default_factory=list)

    def has_change(self) -> bool:
        return bool(
            self.passed_old != self.passed_new
            or self.violations_added or self.violations_removed
            or self.gates_changed
            or self.preflight_ok_old != self.preflight_ok_new
            or self.preflight_status_changed
            or self.pages_added or self.pages_removed
            or self.page_number_changed
        )


def _gate_rows(report: Any) -> Dict[str, Dict[str, Any]]:
    qa = _as_dict(_get(report, "qa"))
    rows: Dict[str, Dict[str, Any]] = {}
    for row in _as_list(qa.get("gates")):
        if isinstance(row, Mapping) and isinstance(row.get("field"), str):
            rows[row["field"]] = dict(row)
    return rows


def _violations(report: Any) -> List[str]:
    qa = _as_dict(_get(report, "qa"))
    codes = sorted({
        _clean_str(v.get("code"))
        for v in _as_list(qa.get("violations"))
        if isinstance(v, Mapping)
    })
    return [c for c in codes if c]


def _pages(report: Any) -> Dict[str, Optional[int]]:
    pages: Dict[str, Optional[int]] = {}
    for page in _as_list(_get(report, "pages")):
        if not isinstance(page, Mapping):
            continue
        pid = _clean_str(page.get("page_id"))
        if not pid:
            continue
        number = page.get("page_number")
        pages[pid] = int(number) if isinstance(number, int) and not isinstance(number, bool) else None
    return pages


def qa_report_diff(old_report: Any, new_report: Any) -> QaReportDiff:
    """两份 ``atlas_qa_report.v1`` 的结构化 diff（纯函数）。"""
    diff = QaReportDiff(
        report_version_old=_clean_str(_get(old_report, "report_version")),
        report_version_new=_clean_str(_get(new_report, "report_version")),
    )

    # ── 总览：passed + violations 增删 ────────────────────────────────
    qa_old = _as_dict(_get(old_report, "qa"))
    qa_new = _as_dict(_get(new_report, "qa"))
    diff.passed_old = qa_old.get("passed") if isinstance(qa_old.get("passed"), bool) else None
    diff.passed_new = qa_new.get("passed") if isinstance(qa_new.get("passed"), bool) else None
    viol_old = set(_violations(old_report))
    viol_new = set(_violations(new_report))
    diff.violations_added = sorted(viol_new - viol_old)[:_MAX_LISTED]
    diff.violations_removed = sorted(viol_old - viol_new)[:_MAX_LISTED]

    # ── 维度 1：门结果（按 field 配对）────────────────────────────────
    gates_old = _gate_rows(old_report)
    gates_new = _gate_rows(new_report)
    for field in sorted(set(gates_old) | set(gates_new)):
        row_old = gates_old.get(field)
        row_new = gates_new.get(field)
        value_old = row_old.get("value") if row_old else None
        value_new = row_new.get("value") if row_new else None
        applicable_old = bool(row_old.get("applicable")) if row_old else False
        applicable_new = bool(row_new.get("applicable")) if row_new else False
        if not (value_old == value_new and applicable_old == applicable_new):
            diff.gates_changed.append(GateChange(
                field=field,
                label=_clean_str((row_new or row_old or {}).get("label")),
                value_old=value_old if isinstance(value_old, bool) else None,
                value_new=value_new if isinstance(value_new, bool) else None,
                applicable_old=applicable_old,
                applicable_new=applicable_new,
            ))

    # ── 维度 2：预检（ok + checks 按 id 配对）─────────────────────────
    pre_old = _as_dict(_get(old_report, "preflight"))
    pre_new = _as_dict(_get(new_report, "preflight"))
    ok_old = pre_old.get("ok")
    ok_new = pre_new.get("ok")
    diff.preflight_ok_old = ok_old if isinstance(ok_old, bool) else None
    diff.preflight_ok_new = ok_new if isinstance(ok_new, bool) else None
    diff.preflight_unavailable_old = _clean_str(pre_old.get("unavailable"))
    diff.preflight_unavailable_new = _clean_str(pre_new.get("unavailable"))
    checks_old = {
        _clean_str(c.get("id")): c
        for c in _as_list(pre_old.get("checks"))
        if isinstance(c, Mapping) and _clean_str(c.get("id"))
    }
    checks_new = {
        _clean_str(c.get("id")): c
        for c in _as_list(pre_new.get("checks"))
        if isinstance(c, Mapping) and _clean_str(c.get("id"))
    }
    for check_id in sorted(set(checks_old) | set(checks_new)):
        status_old = checks_old.get(check_id, {}).get("status") if checks_old.get(check_id) else None
        status_new = checks_new.get(check_id, {}).get("status") if checks_new.get(check_id) else None
        if status_old != status_new:
            diff.preflight_status_changed.append(PreflightCheckChange(
                check_id=check_id,
                status_old=_clean_str(status_old) or None,
                status_new=_clean_str(status_new) or None,
            ))

    # ── 维度 3：图幅集合（page_id 配对）──────────────────────────────
    pages_old = _pages(old_report)
    pages_new = _pages(new_report)
    for pid in sorted(set(pages_new) - set(pages_old)):
        diff.pages_added.append(PageSetChange(
            page_id=pid, page_number_new=pages_new.get(pid)))
    for pid in sorted(set(pages_old) - set(pages_new)):
        diff.pages_removed.append(PageSetChange(
            page_id=pid, page_number_old=pages_old.get(pid)))
    for pid in sorted(set(pages_old) & set(pages_new)):
        n_old, n_new = pages_old.get(pid), pages_new.get(pid)
        if n_old != n_new:
            diff.page_number_changed.append(PageSetChange(
                page_id=pid, page_number_old=n_old, page_number_new=n_new))
    return diff


__all__ = ["PREFLIGHT_CHECK_IDS", "QaReportDiff", "qa_report_diff"]
