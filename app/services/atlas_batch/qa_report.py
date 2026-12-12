"""图集 QA 报告产品（ADR-0336 WP3）—— 8 门结果 + 出版预检 → JSON / PDF。

``export_qa_report``（同步；``asyncio.to_thread`` 内调用）把一份**已完成**
图册 job 的 QA 证据打包为可交付文件并落盘 exports 根：

- 报告体 = ``atlas_qa_report.v1``：job 元数据 + spec 投影 + 持久化 QA
  （8 门，executor 落账的 ``result_summary.qa``）+ 出版预检逐项
  （调用方重跑 ``run_preflight`` 后传入；数据缺失时 ``unavailable``
  诚实降级——旧 job / committed spec 已不在）+ 页清单 + 产物清单；
- JSON：UTF-8 缩进序列化；
- PDF：报告 HTML → ``publication_export.assemble_pages_pdf``（与索引图
  同一 WeasyPrint 域；WeasyPrint 缺席 → typed
  ``atlas_qa_report_pdf_unavailable``）。

血缘与 ``result_summary.artifacts`` 回填由调用方（async 路由）执行——
本函数不做 IO 之外的异步面（index_map.export_index_map 同款纪律）。
"""
from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

REPORT_VERSION = "atlas_qa_report.v1"
_QA_GATE_LABELS: List[tuple] = [
    # (qa 字段, 中文门名)——8 门观测面（AtlasQaReport 可选布尔/计数）。
    ("ordering_ok", "页序一致性"),
    ("classification_consistent", "分类一致性"),
    ("comparability_disclosed", "可比性披露"),
    ("index_page_present", "索引页在场"),
    ("sheet_grid_complete", "分幅完备性"),
    ("label_overrides_consistent", "标注覆写一致性"),
    ("preflight_passed", "出版预检"),
    ("page_count_match", "页数一致"),
]

_FMT_EXT = {"json": ".json", "pdf": ".pdf"}


class QaReportExportError(Exception):
    """typed QA 报告导出错误（路由映射：fmt 非法/未完成 → 400/409）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def build_qa_report(
    *,
    job_id: int,
    parameters: Any,
    summary: Any,
    preflight: Optional[Dict[str, object]],
    preflight_unavailable_reason: str = "",
) -> Dict[str, object]:
    """组装报告体（纯函数；typed dict，``atlas_qa_report.v1``）。

    ``parameters`` / ``summary`` = job 行的 ``parameters`` /
    ``result_summary``（dict 或 None 均可）；``preflight`` = 调用方重跑
    ``run_preflight`` 的 ``PreflightReport.model_dump()`` 或 None（不可得）。
    """
    params = parameters if isinstance(parameters, dict) else {}
    qa = summary.get("qa") if isinstance(summary, dict) else None
    qa = qa if isinstance(qa, dict) else {}
    atlas = params.get("atlas") if isinstance(params.get("atlas"), dict) else {}

    # 页数一致门（qa 自身的 expected/rendered 对账；与执行期门同口径）
    expected = qa.get("page_count_expected")
    rendered = qa.get("page_count_rendered")
    page_count_match: Optional[bool] = (
        (expected == rendered) if isinstance(expected, int) and isinstance(rendered, int) else None
    )

    gate_rows: List[Dict[str, object]] = []
    for field, label in _QA_GATE_LABELS:
        value = page_count_match if field == "page_count_match" else qa.get(field)
        gate_rows.append({
            "field": field,
            "label": label,
            "value": value if (value is True or value is False) else None,
            "applicable": value is not None,
        })

    if preflight is not None:
        preflight_block: Dict[str, object] = {
            "ok": bool(preflight.get("ok")),
            "checks": list(preflight.get("checks") or []),
            "unavailable": "",
        }
    else:
        preflight_block = {
            "ok": None,
            "checks": [],
            "unavailable": preflight_unavailable_reason or "preflight unavailable",
        }

    return {
        "report_version": REPORT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "job_id": str(job_id),
        "session_id": str(params.get("session_id") or ""),
        "atlas_title": str(atlas.get("atlas_title") or params.get("title") or ""),
        "job_status": str(summary.get("job_status") or "completed"),
        "spec": {
            "classification_scope": str(params.get("classification_scope") or ""),
            "target_dpi": params.get("target_dpi"),
            "title": str(params.get("title") or ""),
            "simulated_data": bool(params.get("simulated_data")),
            "driver": str(atlas.get("driver") or ""),
        },
        "plan_fingerprint": str(summary.get("plan_fingerprint") or ""),
        "qa": {
            "passed": qa.get("passed"),
            "page_count_expected": expected if isinstance(expected, int) else None,
            "page_count_rendered": rendered if isinstance(rendered, int) else None,
            "gates": gate_rows,
            "violations": list(qa.get("violations") or []),
            "disabled_sheet_count": qa.get("disabled_sheet_count"),
        },
        "preflight": preflight_block,
        "pages": list(summary.get("pages") or []) if isinstance(summary, dict) else [],
        "artifacts": (
            summary.get("artifacts") if isinstance(summary, dict) else None) or {},
    }


def _report_html(report: Dict[str, object]) -> str:
    """报告 HTML（全部文本经 html.escape；无外部资源引用）。"""

    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else "—"))

    def gate_cell(value: Any, applicable: bool) -> str:
        if not applicable:
            return "<td class=\"muted\">不适用</td>"
        if value is True:
            return "<td class=\"pass\">通过</td>"
        if value is False:
            return "<td class=\"fail\">未通过</td>"
        return "<td class=\"muted\">—</td>"

    passed = report.get("qa", {}).get("passed")
    passed_text = "通过" if passed is True else ("未通过" if passed is False else "—")
    gate_rows = "".join(
        f"<tr><td>{esc(g['label'])}</td>{gate_cell(g['value'], g['applicable'])}</tr>"
        for g in report.get("qa", {}).get("gates", [])
    )
    violations = [v for v in (report.get("qa", {}).get("violations") or [])
                  if isinstance(v, dict)]
    violation_rows = "".join(
        f"<tr><td>{esc(v.get('code'))}</td><td>{esc(v.get('detail'))}</td></tr>"
        for v in violations
    ) or "<tr><td colspan=\"2\" class=\"muted\">无违规项</td></tr>"
    checks = [c for c in (report.get("preflight", {}).get("checks") or [])
              if isinstance(c, dict)]
    check_rows = "".join(
        f"<tr><td>{esc(c.get('id'))}</td><td>{esc(c.get('status'))}</td>"
        f"<td>{esc(c.get('detail'))}</td></tr>"
        for c in checks
    ) or (
        f"<tr><td colspan=\"3\" class=\"muted\">预检不可得："
        f"{esc(report.get('preflight', {}).get('unavailable') or '—')}</td></tr>"
    )
    pages = [p for p in (report.get("pages") or []) if isinstance(p, dict)]
    page_rows = "".join(
        f"<tr><td>{esc(p.get('page_number'))}</td><td>{esc(p.get('page_id'))}</td>"
        f"<td>{esc(p.get('title'))}</td><td>{esc(p.get('status'))}</td></tr>"
        for p in pages[:200]
    ) or "<tr><td colspan=\"4\" class=\"muted\">—</td></tr>"
    spec = report.get("spec", {})
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{esc(report.get('atlas_title'))} · 图集 QA 报告</title>
<style>
body {{ font-family: "Noto Sans CJK SC", sans-serif; margin: 32px; color: #111; }}
h1 {{ font-size: 20px; margin-bottom: 4px; }}
.meta {{ color: #555; font-size: 12px; margin-bottom: 16px; }}
.badge {{ display: inline-block; padding: 2px 10px; border-radius: 4px;
  font-size: 12px; border: 1px solid #999; }}
.pass {{ color: #065f46; }} .fail {{ color: #7f1d1d; }} .muted {{ color: #777; }}
table {{ border-collapse: collapse; width: 100%; margin: 12px 0 20px; }}
th, td {{ border: 1px solid #ccc; padding: 5px 8px; font-size: 12px;
  text-align: left; }}
th {{ background: #f3f4f6; }}
h2 {{ font-size: 14px; margin-top: 20px; }}
</style></head><body>
<h1>图集 QA 报告 · {esc(report.get('atlas_title'))}</h1>
<div class="meta">job {esc(report.get('job_id'))} · 生成于
{esc(report.get('generated_at'))} · 报告 {esc(report.get('report_version'))}
· QA 结果 <span class="{'pass' if passed is True else ('fail' if passed is False else 'muted')}">{passed_text}</span></div>
<h2>规格投影</h2>
<table><tr><th>driver</th><td>{esc(spec.get('driver'))}</td></tr>
<tr><th>分类范围</th><td>{esc(spec.get('classification_scope'))}</td></tr>
<tr><th>目标 DPI</th><td>{esc(spec.get('target_dpi'))}</td></tr>
<tr><th>计划指纹</th><td>{esc(report.get('plan_fingerprint'))}</td></tr>
<tr><th>模拟数据</th><td>{'是' if spec.get('simulated_data') else '否'}</td></tr></table>
<h2>QA 八门</h2>
<table><tr><th>门</th><th>结果</th></tr>{gate_rows}</table>
<h2>违规项</h2>
<table><tr><th>码</th><th>明细</th></tr>{violation_rows}</table>
<h2>出版预检</h2>
<table><tr><th>检查项</th><th>状态</th><th>明细</th></tr>{check_rows}</table>
<h2>页清单</h2>
<table><tr><th>页码</th><th>页 id</th><th>标题</th><th>状态</th></tr>{page_rows}</table>
</body></html>"""


def export_qa_report(
    *,
    job_id: int,
    report: Dict[str, object],
    fmt: str,
    owner_id: str,
) -> Dict[str, object]:
    """报告落盘（同步；to_thread 内调用）→ ``{"filename", "url", "fmt", "bytes"}``。

    血缘与 artifacts 回填由调用方（async 路由）执行（index_map 同款纪律）。
    """
    fmt_l = str(fmt or "").lower()
    if fmt_l not in _FMT_EXT:
        raise QaReportExportError(
            "atlas_qa_report_fmt_invalid",
            f"fmt 非法: {fmt!r}（允许 json|pdf）")

    pages = 0  # JSON 非页制文档：血缘按契约缺省 0（= 未提供）
    if fmt_l == "json":
        payload = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
    else:
        html_doc = _report_html(report)
        try:
            from app.lib.cartography.render_diagnostics import DiagnosticSink
            from app.services.publication_export import (
                assemble_pages_pdf,
                count_pdf_pages,
            )

            payload = assemble_pages_pdf(
                [("qa0", html_doc, 210.0, 297.0)],
                title=f"Atlas QA report · {report.get('atlas_title') or report.get('job_id')}",
                sink=DiagnosticSink(),
            )
            # 报告内容长度驱动页数（8 门 + 页清单可能溢出到第 2 页）——
            # 血缘按真实页数记账，不硬编码 1。
            pages = count_pdf_pages(payload, fallback=1)
        except QaReportExportError:
            raise
        except Exception as ex:  # noqa: BLE001 — WeasyPrint 缺席/渲染失败 typed
            raise QaReportExportError(
                "atlas_qa_report_pdf_unavailable",
                f"PDF 组装不可用（WeasyPrint 缺席或渲染失败）：{str(ex)[:160]}") from ex

    from app.services.atlas_batch.executor import _atomic_write, _write_owner_sidecar
    from app.services.export_paths import ensure_exports_root

    exports_dir = str(ensure_exports_root())
    filename = f"atlas_qa_report_{int(job_id)}_{_now()}{_FMT_EXT[fmt_l]}"
    _atomic_write(os.path.join(exports_dir, filename), payload)
    _write_owner_sidecar(exports_dir, filename, owner_id or "anonymous")

    return {
        "filename": filename,
        "url": f"/api/v1/export/download/{filename}",
        "fmt": fmt_l,
        "bytes": len(payload),
        "pages": max(int(pages), 0),
    }


__all__ = [
    "QaReportExportError",
    "REPORT_VERSION",
    "build_qa_report",
    "export_qa_report",
]
