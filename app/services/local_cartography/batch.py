"""年鉴批量出图（ADR-0340 WP3）—— 多地区 × 多指标 × 模板 → durable job。

编排层（零新渲染器）：逐图走「查询 → 模板草稿（templates.build_map）→
QA（qa.qa_map）→ 既有 SVG 编译链（mapspec_to_svg.compile_mapspec_to_svg）」，
产物（每图一份 SVG + 批次索引清单）落 exports 根（与 atlas executor 同款
原子写 + ``.owner`` 侧车 —— 下载路由 fail-closed 所有权事实源）。

**分级口径（可比性）**：choropleth 逐图用 ``shared_breaks`` —— 同指标跨
区域以全体区域值集统一 quantile 断点（``_quantile_breaks`` 既有口径），
即审批 QA 第 2 门 classification_consistency 的年鉴语义（同指标地图
分级一致才可比）；单图模式不传 → 逐区域独立分级（既有行为不变）。

**发布门禁映射（8 门 + passed，approval 的 ``qa_gates_ok`` 直读）**：
每扇门在年鉴语义下的判定证据都落在 ``result_summary.qa``（词表与 atlas
兼容，逐门映射成文于 ADR-0340）。typed 失败沿 :class:`YearbookBatchError`
上抛（提交面 400）；逐图失败**不炸 job** —— 图级失败记录在案
（sheet_grid_complete / preflight_ok 门如实 False），job 照常完成交付
证据，发布被门禁拦截（不假成功）。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import Any, Dict, List, Optional, TypedDict

from app.services.jobs.lifecycle import JobKind
from app.services.local_cartography.qa import MapQaResult, qa_batch, qa_map
from app.services.local_cartography.templates import (
    TEMPLATES,
    TemplateError,
    build_map,
    extract_series,
)
from app.services.local_yearbook import (
    _quantile_breaks,
    query_county_panel,
)

logger = logging.getLogger(__name__)


class YearbookBatchItem(TypedDict):
    """单图作业项（regions × indicators 笛卡尔积的一格）。"""

    region: str
    indicator: str


class YearbookBatchSpec(TypedDict):
    """``normalize_batch_request`` 的规范化 spec（幂等键载体）。"""

    spec_version: str
    regions: List[str]
    indicators: List[str]
    template: str
    year: Optional[int]
    region_level: str
    title: str
    items: List[YearbookBatchItem]


class YearbookMapRecord(TypedDict, total=False):
    """逐图结果记录（失败图只有 error_code/error_detail，无 artifact/qa）。"""

    map_id: str
    region: str
    indicator: str
    template: str
    status: str
    artifact: Optional[str]
    qa: Optional[Dict[str, object]]
    shared_breaks: bool
    download_url: str
    error_code: str
    error_detail: str


class YearbookIndexEntry(TypedDict):
    """批次索引清单单条。"""

    map_id: str
    region: str
    indicator: str
    template: str
    artifact: str
    passed: bool
    disclosure_codes: List[str]


class YearbookGateVerdict(TypedDict):
    """8 门年鉴语义判定（字段 = approval.QA_GATE_FIELDS 权威词表）。"""

    ordering_ok: bool
    classification_consistent: bool
    comparability_disclosed: bool
    index_page_present: bool
    sheet_grid_complete: bool
    label_overrides_consistent: bool
    preflight_passed: bool
    page_count_match: bool
    page_count_expected: int
    page_count_rendered: int
    passed: bool


class YearbookJobResult(TypedDict):
    """``execute_yearbook_job`` 返回（与任务体 finish_job(result=…) 同形状）。"""

    status: str
    template: str
    maps: List[YearbookMapRecord]
    qa: YearbookGateVerdict
    yearbook_qa: Dict[str, object]
    index: Dict[str, object]
    artifacts: Dict[str, object]
    download_urls: List[str]

YEARBOOK_TASK_TYPE = "yearbook_batch"
YEARBOOK_DISPLAY_NAME = "年鉴批量出图"

#: 批量参数帽（有界作业；超额提交期 typed 拒绝，不让 job 跑起来才失败）。
MAX_REGIONS = 50
MAX_INDICATORS = 20
MAX_MAPS = 200
MAX_REGION_LEN = 64
MAX_INDICATOR_LEN = 120
QUERY_LIMIT_PER_MAP = 2000

#: 8 门字段 = approval.QA_GATE_FIELDS（单一事实源直 import，零漂移）；
#: 年鉴语义下的逐门判定映射见 ``_gate_verdict`` 与 ADR-0340。
from app.services.atlas_batch.approvals import QA_GATE_FIELDS as YEARBOOK_QA_GATE_FIELDS


class YearbookBatchError(Exception):
    """typed 批量提交错误（路由映射 400；code 闭词表）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def normalize_batch_request(payload: Any) -> YearbookBatchSpec:
    """提交 payload → 规范化 spec（词表/帽校验；typed 400）。

    形状：``{regions: [str], indicators: [str], template: str,
    year?: int, region_level?: "province"|"city", title?: str}``。
    图集 = regions × indicators 的笛卡尔积（提交序即执行序，确定性）。
    """
    if not isinstance(payload, dict):
        raise YearbookBatchError("yearbook_batch_invalid", "payload 必须为对象")
    regions = payload.get("regions")
    indicators = payload.get("indicators")
    template = str(payload.get("template") or "").strip()
    if not isinstance(regions, list) or not regions:
        raise YearbookBatchError(
            "yearbook_batch_regions_required", "regions 至少 1 项")
    if not isinstance(indicators, list) or not indicators:
        raise YearbookBatchError(
            "yearbook_batch_indicators_required", "indicators 至少 1 项")
    if len(regions) > MAX_REGIONS:
        raise YearbookBatchError(
            "yearbook_batch_too_large", f"regions {len(regions)} > {MAX_REGIONS}")
    if len(indicators) > MAX_INDICATORS:
        raise YearbookBatchError(
            "yearbook_batch_too_large",
            f"indicators {len(indicators)} > {MAX_INDICATORS}")
    if template not in TEMPLATES:
        raise YearbookBatchError(
            "yearbook_template_invalid",
            f"template {template!r} 词表外（{'|'.join(TEMPLATES)}）")
    regions = [str(r).strip() for r in regions if str(r).strip()]
    indicators = [str(i).strip() for i in indicators if str(i).strip()]
    if not regions or not indicators:
        raise YearbookBatchError(
            "yearbook_batch_invalid", "regions/indicators 含空白项")
    if any(len(r) > MAX_REGION_LEN for r in regions):
        raise YearbookBatchError(
            "yearbook_region_too_long",
            f"region 单项长度 > {MAX_REGION_LEN}（防注入超长字面量）")
    if any(len(i) > MAX_INDICATOR_LEN for i in indicators):
        raise YearbookBatchError(
            "yearbook_indicator_too_long",
            f"indicator 单项长度 > {MAX_INDICATOR_LEN}（防注入超长字面量）")
    if len(regions) * len(indicators) > MAX_MAPS:
        raise YearbookBatchError(
            "yearbook_batch_too_large",
            f"图数 {len(regions)}×{len(indicators)} > {MAX_MAPS}")
    region_level = str(payload.get("region_level") or "province").strip().lower()
    if region_level not in ("province", "city"):
        raise YearbookBatchError(
            "yearbook_batch_invalid",
            f"region_level {region_level!r} 词表外（province|city）")
    year = payload.get("year")
    if year is not None:
        try:
            year = int(year)
        except (TypeError, ValueError) as ex:
            raise YearbookBatchError(
                "yearbook_batch_invalid", f"year 不可解析: {year!r}") from ex
    items = [
        {"region": region, "indicator": indicator}
        for region in regions
        for indicator in indicators
    ]
    return {
        "spec_version": "yearbook_batch.v1",
        "regions": regions,
        "indicators": indicators,
        "template": template,
        "year": year,
        "region_level": region_level,
        "title": str(payload.get("title") or "").strip(),
        "items": items,
    }


def _atomic_write(path: str, data: bytes) -> None:
    """临时文件 + os.replace（与既有导出纪律一致：半文件不可见）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as tmp:
            tmp_name = tmp.name
            tmp.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError as unlink_ex:  # noqa: BLE001 — 清理失败只披露，不吞主异常
                logger.warning("[yearbook] temp cleanup failed file=%s: %s",
                               tmp_name, unlink_ex)
        raise


def _write_owner_sidecar(exports_dir: str, filename: str, owner_id: str) -> None:
    """属主 sidecar（与 map._set_export_owner / atlas executor 同格式）。"""
    try:
        # 原子写（tmpfile + os.replace，与产物同纪律：半写 sidecar 会让
        # 下载侧把无人认领的文件判 fail-closed）。
        tmp_path = os.path.join(exports_dir, f"{filename}.owner.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(owner_id)
        os.replace(tmp_path, os.path.join(exports_dir, f"{filename}.owner"))
    except OSError as ex:  # noqa: BLE001 — sidecar 失败：下载侧 fail-closed 兜底
        logger.warning("[yearbook] owner sidecar write failed file=%s: %s",
                       filename, ex)


def _shared_breaks_by_indicator(
    spec: YearbookBatchSpec,
) -> Dict[str, List[float]]:
    """同指标全体区域值集 → 统一 quantile 断点（choropleth 可比性基座）。"""
    out: Dict[str, List[float]] = {}
    for indicator in spec["indicators"]:
        rows: List[Dict[str, object]] = []
        for region in spec["regions"]:
            result = _query_rows(spec, region)
            if isinstance(result, dict) and not result.get("error"):
                rows.extend(result.get("rows") or [])
        try:
            series = extract_series(rows, indicator, region_key="county")
        except TemplateError:
            continue
        values = [v for _, v in series if v is not None]
        if len(values) >= 2:
            out[indicator] = _quantile_breaks(values, 5)
    return out


def _query_rows(spec: YearbookBatchSpec, region: str) -> Dict[str, object]:
    """单区域查询（province/city 按 region_level；年份定界）。"""
    level = spec["region_level"]
    year = spec.get("year")
    return query_county_panel(
        province=region if level == "province" else "",
        city=region if level == "city" else "",
        year_from=year,
        year_to=year,
        indicators=list(spec["indicators"]),
        limit=QUERY_LIMIT_PER_MAP,
    )


def _boundaries_for(region: str, level: str) -> Dict[str, object]:
    """行政区边界（本地 admin 库；不可用 = dict error → 图级失败记录）。"""
    from app.tools.local_admin import query_child_districts

    return query_child_districts(region, level, to_wgs84=True, simplified=True)


def execute_yearbook_job(job_id: int, job: Any = None) -> YearbookJobResult:
    """durable job 执行体（typed 失败上抛 → 任务体落 failed 终态）。

    返回 result dict（与任务体 ``finish_job(result=...)`` 同形状）：
    ``{status, maps, qa, yearbook_qa, artifacts, index}``。
    """
    from app.services.export_paths import ensure_exports_root
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session
    from app.services.mapspec_to_svg import compile_mapspec_to_svg

    with db_session() as db:
        record = DurableJobStore.get_sync(db, int(job_id))
        if record is None:
            raise YearbookBatchError("yearbook_job_not_found", f"job {job_id} 不存在")
        params = record.parameters if isinstance(record.parameters, dict) else {}
        owner_id = str(record.creator_id or "")
    spec = normalize_batch_request(params.get("batch") or params)
    exports_dir = str(ensure_exports_root())

    def _progress(pct: int, message: str) -> None:
        if job is not None:
            job.progress(max(0, min(100, pct)), message[:255])

    def _checkpoint() -> None:
        if job is not None:
            job.checkpoint()

    _progress(3, f"规划 {len(spec['items'])} 张专题图")
    shared = (_shared_breaks_by_indicator(spec)
              if spec["template"] == "choropleth" else {})

    maps: List[YearbookMapRecord] = []
    qa_results: List[MapQaResult] = []
    index_entries: List[YearbookIndexEntry] = []
    for index, item in enumerate(spec["items"]):
        if job is not None and job.cancelled:
            raise YearbookBatchError(
                "yearbook_batch_cancelled", f"job {job_id} 已取消（图 {index}）")
        map_id = f"map-{index:03d}"
        region, indicator = item["region"], item["indicator"]
        _progress(3 + int(90 * index / max(1, len(spec["items"]))),
                  f"出图 {map_id}（{region}·{indicator}）")
        record_map: YearbookMapRecord = {
            "map_id": map_id,
            "region": region,
            "indicator": indicator,
            "template": spec["template"],
            "status": "ok",
            "artifact": None,
            "qa": None,
        }
        try:
            rows_result = _query_rows(spec, region)
            if rows_result.get("error"):
                raise TemplateError(
                    "yearbook_query_failed", str(rows_result["error"]))
            rows = rows_result.get("rows") or []
            if spec["template"] == "choropleth":
                boundaries = _boundaries_for(region, spec["region_level"])
                if isinstance(boundaries, dict) and boundaries.get("error"):
                    raise TemplateError(
                        "yearbook_boundaries_unavailable",
                        str(boundaries["error"]))
            else:
                boundaries = None
            draft = build_map(
                spec["template"], rows, indicator, boundaries,
                year=spec.get("year"),
                region_key="county",
                title=spec.get("title") or "",
                shared_breaks=shared.get(indicator),
            )
            record_map["shared_breaks"] = indicator in shared
            qa = qa_map(draft, map_id=map_id)
            qa_results.append(qa)
            svg = compile_mapspec_to_svg(draft["mapspec"], width=1200, height=800)
            filename = f"yearbook-{job_id}-{map_id}.svg"
            _atomic_write(os.path.join(exports_dir, filename),
                          svg.encode("utf-8"))
            _write_owner_sidecar(exports_dir, filename, owner_id)
            record_map["artifact"] = filename
            record_map["download_url"] = f"/api/v1/export/download/{filename}"
            record_map["qa"] = qa.to_dict()
            index_entries.append({
                "map_id": map_id,
                "region": region,
                "indicator": indicator,
                "template": spec["template"],
                "artifact": filename,
                "passed": qa.passed,
                "disclosure_codes": [i.code for i in qa.issues],
            })
        except (TemplateError, YearbookBatchError) as ex:
            code = getattr(ex, "code", "yearbook_map_failed")
            record_map["status"] = "failed"
            record_map["error_code"] = code
            record_map["error_detail"] = str(ex)
        maps.append(record_map)
        _checkpoint()

    index_manifest = {
        "job_id": str(job_id),
        "template": spec["template"],
        "regions": spec["regions"],
        "indicators": spec["indicators"],
        "year": spec.get("year"),
        "region_level": spec["region_level"],
        "maps": index_entries,
    }
    index_filename = f"yearbook-{job_id}-index.json"
    index_written = True
    try:
        _atomic_write(
            os.path.join(exports_dir, index_filename),
            json.dumps(index_manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        _write_owner_sidecar(exports_dir, index_filename, owner_id)
    except OSError as ex:  # noqa: BLE001 — 索引写失败：门 4 如实 False
        logger.warning("[yearbook] index manifest write failed job=%s: %s",
                       job_id, ex)
        index_written = False

    yearbook_qa = qa_batch(qa_results)
    gates = _gate_verdict(spec, maps, yearbook_qa, index_written)
    _progress(100, f"批量出图完成（{gates['page_count_rendered']}/{len(spec['items'])} 图）")

    rendered = [m for m in maps if m["status"] == "ok"]
    return {
        "status": "completed",
        "template": spec["template"],
        "maps": maps,
        "qa": gates,
        "yearbook_qa": yearbook_qa,
        "index": {
            "artifact": index_filename,
            "download_url": (
                f"/api/v1/export/download/{index_filename}"
                if index_written else None),
            "written": index_written,
        },
        "artifacts": {
            "index": index_filename if index_written else None,
            "svg_count": len(rendered),
        },
        "download_urls": [m["download_url"] for m in rendered if m.get("download_url")],
    }


def _gate_verdict(
    spec: YearbookBatchSpec,
    maps: List[YearbookMapRecord],
    yearbook_qa: Dict[str, object],
    index_written: bool,
) -> YearbookGateVerdict:
    """8 门年鉴语义判定（字段 = approval.QA_GATE_FIELDS 权威词表）。

    - ordering_ok：落图顺序 == 提交 items 序（确定性执行证据）；
    - classification_consistent：choropleth 同指标图共享统一断点
      （执行器以 shared_breaks 构造 → 构造后校验断点一致）；占比/排名
      模板无分级，语义空真（成文 ADR-0340）；
    - comparability_disclosed：每图都有披露记录（issues 列表在场）；
    - index_page_present：索引清单产物已落盘；
    - sheet_grid_complete：items 全覆盖（逐图 status=ok）；
    - label_overrides_consistent：批量面不接受图级标注覆写（恒 True，
      证据 = 无覆写通道）；
    - preflight_passed：年鉴 QA 无 failure 级问题（= yearbook_qa.passed）；
    - page_count_match：期望图数 == 落盘图数。
    """
    expected = len(spec["items"])
    rendered = [m for m in maps if m["status"] == "ok"]
    ordering_ok = (
        [m["map_id"] for m in maps]
        == [f"map-{i:03d}" for i in range(expected)]
    )
    if spec["template"] == "choropleth":
        # 断点一致性以构造面为证：执行期为每图记录 shared_breaks 布尔
        # （指标入共享断点表才为 True）；任一图独立分级 → 不一致。
        classification_ok = all(
            bool(m.get("shared_breaks")) for m in rendered) and bool(rendered)
    else:
        classification_ok = True
    comparability_ok = all(
        isinstance(m.get("qa"), dict) and isinstance(m["qa"].get("issues"), list)
        for m in rendered)
    complete = (len(rendered) == expected
                and [m["map_id"] for m in rendered] == [m["map_id"] for m in maps])
    gates = {
        "ordering_ok": bool(ordering_ok),
        "classification_consistent": bool(classification_ok),
        "comparability_disclosed": bool(comparability_ok),
        "index_page_present": bool(index_written),
        "sheet_grid_complete": bool(complete),
        "label_overrides_consistent": True,
        "preflight_passed": bool(yearbook_qa.get("passed")),
        "page_count_match": len(rendered) == expected,
    }
    gates["page_count_expected"] = expected
    gates["page_count_rendered"] = len(rendered)
    gates["passed"] = (
        all(gates[f] for f in YEARBOOK_QA_GATE_FIELDS)
        and bool(yearbook_qa.get("passed"))
    )
    return gates


def submit_yearbook_batch(
    spec: YearbookBatchSpec,
    *,
    session_id: Optional[str] = None,
) -> Dict[str, object]:
    """提交 durable job（幂等键 = 规范化 spec；返回 submit_durable_job dict）。"""
    from app.services.jobs.submit import submit_durable_job
    from app.services.local_cartography.tasks import run_yearbook_batch

    return submit_durable_job(
        celery_task=run_yearbook_batch,
        task_type=YEARBOOK_TASK_TYPE,
        display_name=f"{YEARBOOK_DISPLAY_NAME} · "
                     f"{len(spec['items'])} 图（{spec['template']}）",
        params={"batch": spec, "session_id": session_id or ""},
        kind=JobKind.yearbook_batch,
        session_id=session_id,
        idempotent=True,
    )


__all__ = [
    "MAX_INDICATORS",
    "MAX_MAPS",
    "MAX_REGIONS",
    "YEARBOOK_DISPLAY_NAME",
    "YEARBOOK_QA_GATE_FIELDS",
    "YEARBOOK_TASK_TYPE",
    "YearbookBatchError",
    "execute_yearbook_job",
    "normalize_batch_request",
    "submit_yearbook_batch",
]
