"""年鉴质量门（ADR-0340 WP4）—— 批量出图 QA 的结构化报告与原因码。

门（逐图判定；失败项逐条披露原因码，**不假成功**）：

1. 分级有效性 —— 模板层披露码透传：``choropleth_zero_variance``（零方差
   无有效分级 → **失败**）、``choropleth_null_dominant`` /
   ``choropleth_outlier_dominant``（诚实披露 → **警告**，分级仍基于真值）；
2. 标注遮挡 —— ``label_collision``：label mode=all 且要素数超预算
   （**失败**；模板默认 top_n 有界标注不受影响）；
3. 色带可辨性 —— ``ramp_low_contrast``：相邻档对比度 < 1.15 或最浅档在
   白底上不可辨（< 1.2，WCAG 相对亮度口径，``palettes.contrast_ratio``）
   （**失败**）。

严重度闭词表：``failure``（阻断发布）/ ``warning``（披露不阻断）。
报告版本 ``yearbook_qa_report.v1``；``passed = False`` 当且仅当存在
failure 级 issue —— 判定与代码同源（``SEVERITY`` 单一事实源）。

确定性：纯输入函数，零时间戳/零随机源；同输入两次报告逐字节相同。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from app.lib.cartography.palettes import contrast_ratio

#: 报告产品版本（与 atlas_qa_report.v1 并列的年鉴 QA 产品面）。
REPORT_VERSION = "yearbook_qa_report.v1"

#: 原因码 → 严重度（闭映射；词表外码一律按 warning 诚实透传不吞）。
SEVERITY: Dict[str, str] = {
    "choropleth_zero_variance": "failure",
    "choropleth_null_dominant": "warning",
    "choropleth_outlier_dominant": "warning",
    "label_collision": "failure",
    "ramp_low_contrast": "failure",
    "share_total_nonpositive": "warning",
    "ranked_capped_12": "warning",
}

#: mode=all 标注要素预算（超出 → 遮挡判定）。
LABEL_ALL_MAX_FEATURES = 24
#: 相邻档对比度下限（低于 → 档位不可辨）。
RAMP_ADJACENT_MIN_RATIO = 1.15
#: 最浅档白底对比度下限（低于 → 图例/填充不可见）。
RAMP_CANVAS_MIN_RATIO = 1.2


@dataclass
class YearbookQaIssue:
    """单条 QA 结论（code ∈ DISCLOSURE_CODES；severity ∈ SEVERITY 值域）。"""

    code: str
    severity: str
    detail: str
    map_id: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "detail": self.detail,
            "map_id": self.map_id,
        }


@dataclass
class MapQaResult:
    """逐图 QA 结果（passed 与 issues.failure 同源判定）。"""

    map_id: str
    template: str
    issues: List[YearbookQaIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(i.severity == "failure" for i in self.issues)

    def to_dict(self) -> Dict[str, object]:
        return {
            "map_id": self.map_id,
            "template": self.template,
            "passed": self.passed,
            "issues": [i.to_dict() for i in self.issues],
        }


def _label_issues(draft: Dict[str, object], map_id: str) -> List[YearbookQaIssue]:
    """标注遮挡门：mode=all 且要素数超预算（有界 top_n 不判遮挡）。"""
    issues: List[YearbookQaIssue] = []
    for layer in draft.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        label = layer.get("label")
        if not isinstance(label, dict):
            continue
        if str(label.get("mode") or "") != "all":
            continue
        source = (draft.get("sources") or {}).get(layer.get("source") or "")
        features = []
        if isinstance(source, dict):
            data = source.get("inlineData")
            if isinstance(data, dict):
                features = data.get("features") or []
        if len(features) > LABEL_ALL_MAX_FEATURES:
            issues.append(YearbookQaIssue(
                code="label_collision",
                severity=SEVERITY["label_collision"],
                detail=f"全量标注 {len(features)} 要素 > 预算 "
                       f"{LABEL_ALL_MAX_FEATURES}——预计遮挡，改 top_n 或降密度",
                map_id=map_id,
            ))
    return issues


def _ramp_issues(legend_spec: Any, map_id: str) -> List[YearbookQaIssue]:
    """色带可辨性门：相邻档对比 + 最浅档白底可辨（未知调色板不编造）。"""
    issues: List[YearbookQaIssue] = []
    if not isinstance(legend_spec, dict):
        return issues
    colors = legend_spec.get("palette_colors")
    if not isinstance(colors, list) or len(colors) < 2:
        return issues
    adjacent = [contrast_ratio(colors[i], colors[i + 1])
                for i in range(len(colors) - 1)]
    worst = min(adjacent)
    if worst < RAMP_ADJACENT_MIN_RATIO:
        issues.append(YearbookQaIssue(
            code="ramp_low_contrast",
            severity=SEVERITY["ramp_low_contrast"],
            detail=f"相邻档最小对比度 {worst:.2f} < "
                   f"{RAMP_ADJACENT_MIN_RATIO}——档位不可辨",
            map_id=map_id,
        ))
    canvas_ratio = contrast_ratio(colors[0], "#ffffff")
    if canvas_ratio < RAMP_CANVAS_MIN_RATIO:
        issues.append(YearbookQaIssue(
            code="ramp_low_contrast",
            severity=SEVERITY["ramp_low_contrast"],
            detail=f"最浅档 {colors[0]} 白底对比度 {canvas_ratio:.2f} < "
                   f"{RAMP_CANVAS_MIN_RATIO}——填充不可见",
            map_id=map_id,
        ))
    return issues


def qa_map(template_result: Dict[str, object], *, map_id: str = "") -> MapQaResult:
    """模板构造结果 → 逐图 QA 结果（失败项逐条原因码，不假成功）。"""
    result = MapQaResult(
        map_id=map_id,
        template=str(template_result.get("template") or ""),
    )
    seen_codes: List[str] = []
    for disclosure in template_result.get("disclosures") or []:
        if not isinstance(disclosure, dict):
            continue
        code = str(disclosure.get("code") or "")
        if not code or code in seen_codes:
            continue
        seen_codes.append(code)
        severity = SEVERITY.get(code, "warning")
        result.issues.append(YearbookQaIssue(
            code=code, severity=severity,
            detail=str(disclosure.get("detail") or ""), map_id=map_id))
    draft = template_result.get("mapspec")
    if isinstance(draft, dict):
        result.issues.extend(_label_issues(draft, map_id))
        if result.template == "choropleth" and not any(
                i.code == "ramp_low_contrast" for i in result.issues):
            result.issues.extend(_ramp_issues(
                template_result.get("legend_spec"), map_id))
    return result


def qa_batch(map_results: List[MapQaResult]) -> Dict[str, object]:
    """逐图结果 → 批量 QA 报告（report_version + passed + summary）。

    ``passed`` = 存在图且全部图 passed（failure 级零存在；空集 = 没有任何
    图被验证 → **不**通过，诚实语义非 ``all([])`` 空真）；警告不阻断但逐条
    披露在 maps[].issues 里（诚实降级不吞码）。
    """
    maps = [r.to_dict() for r in map_results]
    passed = bool(maps) and all(m["passed"] for m in maps)
    failure_count = sum(
        1 for m in maps for i in m["issues"] if i["severity"] == "failure")
    warning_count = sum(
        1 for m in maps for i in m["issues"] if i["severity"] == "warning")
    return {
        "report_version": REPORT_VERSION,
        "passed": passed,
        "maps": maps,
        "summary": {
            "total_maps": len(maps),
            "passed_maps": sum(1 for m in maps if m["passed"]),
            "failure_issues": failure_count,
            "warning_issues": warning_count,
        },
    }


__all__ = [
    "LABEL_ALL_MAX_FEATURES",
    "REPORT_VERSION",
    "RAMP_ADJACENT_MIN_RATIO",
    "RAMP_CANVAS_MIN_RATIO",
    "SEVERITY",
    "MapQaResult",
    "YearbookQaIssue",
    "qa_batch",
    "qa_map",
]
