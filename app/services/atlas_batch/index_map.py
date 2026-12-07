"""Atlas index map export —— 索引图独立产品面（ADR-0330 WP4）。

把图册索引页升格为可独立导出的产品（PNG/SVG/PDF）：内容 = 网格/走廊
示意 + 图幅 id + 页码 + 范围框 + 标题，与册内索引页**同一渲染器**
（``page_compiler.render_grid_index_svg`` —— 单一事实源，禁用格灰显
语义一致）。数据源 = job 完成时落定的 ``result_summary.index_map_source``
计划快照（稳定历史：不重规划，会话 spec 后续变更不使已交付图册的索引
图漂移）。

导出链（publication_export 出版链复用）：
- SVG：渲染产物原样交付（矢量）；
- PDF：``assemble_pages_pdf`` 单页组装（WeasyPrint，与图册同一渲染器
  与互斥域）；
- PNG：``rsvg-convert``（librsvg2-bin 系统依赖；固定参数子进程、无
  shell、超时守卫 —— 失败 typed 拒绝，不静默交付空白位图）。

产物落 exports（属主 sidecar）→ 血缘 ``record_export_lineage``（进
generated_files 的 ``ref:export`` 台账）→ ``result_summary.artifacts
["index_map"]``（generated_files atlas 适配器成员行投影）。
"""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from typing import Any, Dict, Tuple

from app.services.export_paths import ensure_exports_root

logger = logging.getLogger(__name__)

#: PNG 光栅化超时（秒）——索引页是纯文本/矢量小页，2s 级即完成。
_RSVG_TIMEOUT_S = 15
#: PNG 导出最大边长（px）——A4 @4px/mm ≈ 1188px；帽 4000px 防极端纸张。
_PNG_MAX_EDGE_PX = 4000

#: fmt → (扩展名, media type)。PDF 的 media type 与既有导出面同词表。
_FMT_EXT: Dict[str, Tuple[str, str]] = {
    "png": (".png", "image/png"),
    "svg": (".svg", "image/svg+xml"),
    "pdf": (".pdf", "application/pdf"),
}


class IndexMapExportError(Exception):
    """索引图导出 typed 失败（code 进响应 detail，绝不裸异常）。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def render_index_map_svg(source: Dict[str, Any]) -> str:
    """计划快照 → 索引图 SVG（与册内索引页同一渲染器；确定性）。

    ADR-0333 WP5：独立索引图走增强版面（``embellish=True``）—— 图例
    （网格/走廊/禁用格）、比例尺（20mm 纸面 × 比例尺）、指北针、图幅
    清单表（id/页码/范围）；mode/scale 取自计划快照；PNG/SVG/PDF 三格式
    共用本 SVG 自动全部获得。
    """
    from app.services.atlas_batch.page_compiler import render_grid_index_svg

    sheets = [s for s in (source.get("sheets") or []) if isinstance(s, dict)]
    width_mm = float(source.get("width_mm") or 297.0)
    height_mm = float(source.get("height_mm") or 210.0)
    return render_grid_index_svg(
        rows=int(source.get("rows") or 0),
        cols=int(source.get("cols") or 0),
        sheets=sheets,
        title_text=str(source.get("atlas_title") or "Index"),
        width_px=int(width_mm * 4),
        height_px=int(height_mm * 4),
        ir_version=str(source.get("ir_version") or "atlas-index-map"),
        embellish=True,
        mode=str(source.get("mode") or "grid"),
        scale=int(source.get("scale") or 0),
    )


def _rasterize_png(svg: str, width_px: int, height_px: int) -> bytes:
    """SVG → PNG（rsvg-convert 固定参数子进程；无 shell、有界超时）。"""
    w = max(16, min(int(width_px), _PNG_MAX_EDGE_PX))
    h = max(16, min(int(height_px), _PNG_MAX_EDGE_PX))
    with tempfile.TemporaryDirectory(prefix="atlas-index-map-") as td:
        svg_path = os.path.join(td, "index.svg")
        png_path = os.path.join(td, "index.png")
        with open(svg_path, "w", encoding="utf-8") as f:
            f.write(svg)
        try:
            proc = subprocess.run(
                ["rsvg-convert", "--format", "png",
                 "--width", str(w), "--height", str(h),
                 "--keep-aspect-ratio", "--output", png_path, svg_path],
                capture_output=True, timeout=_RSVG_TIMEOUT_S, check=False,
            )
        except FileNotFoundError as ex:
            raise IndexMapExportError(
                "atlas_index_map_rasterizer_missing",
                "PNG 光栅化器不可用（需系统安装 librsvg2-bin / rsvg-convert）"
            ) from ex
        except subprocess.TimeoutExpired as ex:
            raise IndexMapExportError(
                "atlas_index_map_rasterize_timeout",
                f"PNG 光栅化超时（>{_RSVG_TIMEOUT_S}s）") from ex
        if proc.returncode != 0 or not os.path.isfile(png_path):
            raise IndexMapExportError(
                "atlas_index_map_rasterize_failed",
                f"rsvg-convert 退出码 {proc.returncode}："
                f"{proc.stderr.decode('utf-8', 'replace')[:160]}")
        with open(png_path, "rb") as f:
            return f.read()


def export_index_map(
    *,
    job_id: int,
    summary: Dict[str, Any],
    fmt: str,
    owner_id: str,
    title: str = "",
) -> Dict[str, Any]:
    """索引图渲染 + 落盘（同步；在 ``asyncio.to_thread`` 内调用）。

    血缘与 ``result_summary.artifacts`` 回填由调用方（async 路由）用
    请求会话执行 —— 本函数不做 IO 之外的异步面，避免 AsyncSession 跨
    loop 使用。

    前置校验（typed ``IndexMapExportError``）：
    - ``atlas_index_map_source_missing``：无计划快照（旧 job / 非分幅
      提交 / 成员页 <3 未生成索引）—— 独立索引图无内容可交付，如实
      披露而非静默空白页；
    - ``atlas_index_map_fmt_invalid``：fmt 不在 {png, svg, pdf}。
    成功返回 ``{"filename", "url", "fmt", "bytes"}``。
    """
    fmt_l = str(fmt or "").lower()
    if fmt_l not in _FMT_EXT:
        raise IndexMapExportError(
            "atlas_index_map_fmt_invalid",
            f"fmt 非法: {fmt!r}（允许 png|svg|pdf）")
    source = summary.get("index_map_source") if isinstance(summary, dict) else None
    if not isinstance(source, dict) or not source.get("sheets"):
        raise IndexMapExportError(
            "atlas_index_map_source_missing",
            "本图册无分幅计划快照（非网格/走廊提交、成员页 <3 或旧 job）"
            "—— 无索引内容可独立导出，请重新提交含分幅计划的图册任务")

    svg = render_index_map_svg(source)
    width_px = int(float(source.get("width_mm") or 297.0) * 4)
    height_px = int(float(source.get("height_mm") or 210.0) * 4)
    ext, _media = _FMT_EXT[fmt_l]
    if fmt_l == "svg":
        payload = svg.encode("utf-8")
    elif fmt_l == "png":
        payload = _rasterize_png(svg, width_px, height_px)
    else:  # pdf：publication_export 单页组装（与图册同一 WeasyPrint 域）
        from app.services.publication_export import assemble_pages_pdf
        from app.lib.cartography.render_diagnostics import DiagnosticSink

        payload = assemble_pages_pdf(
            [("p0", svg, float(source.get("width_mm") or 297.0),
              float(source.get("height_mm") or 210.0))],
            title=str(title or source.get("atlas_title") or "Atlas index map"),
            sink=DiagnosticSink(),
        )

    exports_dir = str(ensure_exports_root())
    filename = f"atlas_{int(job_id)}_index_{int(_now())}{ext}"
    from app.services.atlas_batch.executor import _atomic_write, _write_owner_sidecar

    _atomic_write(os.path.join(exports_dir, filename), payload)
    _write_owner_sidecar(exports_dir, filename, owner_id or "anonymous")

    return {
        "filename": filename,
        "url": f"/api/v1/export/download/{filename}",
        "fmt": fmt_l,
        "bytes": len(payload),
    }


def _now() -> float:
    import time

    return time.time()


__all__ = [
    "IndexMapExportError",
    "export_index_map",
    "render_index_map_svg",
]
