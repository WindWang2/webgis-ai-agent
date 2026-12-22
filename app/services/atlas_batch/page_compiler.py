"""Atlas page compiler —— 批量路径的单页编译 + 页头/页码注入。

编译本体 100% 复用 ``publication_export.compile_publication_page`` 接缝
（与同步矢量链同一事实源）。批量路径**独有**的增量是页头注入：内容页
SVG 右上角追加确定性文本（页题 + ``第 n / N 页``）—— 用户验收"每页能
对应行政区 + 有页号"的最小诚实实现。

P2 ADR-0323（网格分幅）增量（仍然只发生在批量路径）：

- **图幅整饰**：网格成员页左下角追加最小整饰块（图幅 id · 比例尺 ·
  四向邻接图幅 id）—— 注入源 = binding ``grid_sheet``（planner 从
  ``GridSheetingPlan`` 逐幅投影；QA 第 6 门锁同一事实源）；
- **索引页网格示意**：网格模式索引页改为 rows×cols 网格（每格
  ``render_inset_locator`` 图幅缩略 + 图幅 id + 页码；缩略生产者与
  #2348 ``_render_index_svg`` 同源），替换 legacy 成员列表渲染；
  ``publication_export.py`` 本身零改动。

红线：注入只发生在批量图册路径（同步 vector-pdf 路由输出**字节不变**，
由既有 golden/atlas 测试锁定）；注入元素只用页纸张像素（4px/mm 同源），
不改 viewBox/既有元素；文本 XML 转义。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.publication_export import (
    PageCompileFailure,
    PageCompileOutcome,
    compile_publication_page,
)

#: 注入字号（px；≈4.5mm @4px/mm——页眉级小字，避开共享 chrome 的标题带）。
_HEADER_FONT_PX_TITLE = 22
_HEADER_FONT_PX_NUMBER = 18
_GRID_FONT_PX = 14
_GRID_FONT_PX_LABEL = 13

#: 页号字体族（CJK 优先）：整串落在同一字体 run 才能保证 PDF 文本层的
#: ``第 n / N 页`` 空格在任意 fontconfig 环境下可提取（CI 实证回归，
#: 见 inject_page_header 内注释与 test_page_compiler_number_font_family）。
_PAGE_NUMBER_FONT_FAMILY = "'Noto Sans CJK SC','Noto Sans CJK JP',sans-serif"

#: 注入文本字体族（页题/副题/注记/图幅整饰/索引页，ADR-0357）：
#: **JP 面优先**。根因（weasyprint 实验，exp1-exp4 双 fontconfig 环境矩阵）：
#: weasyprint 对 SVG <text> 逐字符成框绘制，``draw_first_line`` 对「只含
#: 不可见字符」的框直接跳过（weasyprint/draw/text.py:90）——空格字形**从不
#: 进入 PDF**，提取全靠 pypdf 的 Tm 间隙推断，而推断阈值取自字体子集宽度
#: 表（面相关、环境相关）。裸 ``sans-serif`` 在 CI（DejaVu 截走 Latin）丢
#: CJK↔Latin 边界空格；**SC-first 栈两环境全丢**——SC 面（Noto Sans CJK SC）
#: 给中点 U+00B7 全宽 advance（1em），pypdf 的 spacewidth 回退值随之失配。
#: JP/KR 面给 U+00B7 比例宽（~0.59em），整串单字体 run 后间隙推断在本地
#: 与模拟 CI（DejaVu-first sans-serif）两环境均稳定成立。KR/SC 兜底、
#: sans-serif 末位：CJK 缺席时退化为既有行为，不硬失败。
_HEADER_TEXT_FONT_FAMILY = (
    "'Noto Sans CJK JP','Noto Sans CJK KR','Noto Sans CJK SC',sans-serif"
)

_NEIGHBOR_DIR_LABELS = (("n", "N"), ("s", "S"), ("e", "E"), ("w", "W"))


def _esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def inject_page_header(
    svg: str,
    *,
    page_number: int,
    page_count: int,
    page_title: str,
    width_px: int,
    height_px: int,
    atlas_title: str = "",
    subtitle: str = "",
    note: str = "",
) -> str:
    """内容页 SVG 右上角注入页题/页码/图册题（确定性；批量路径专属）。

    插入点 = 最后一个 ``</svg>`` 之前；不解析/不改写既有内容。布局：
    右上角右对齐 —— 第一行页题（+ 可选图册题前缀），``subtitle`` 非空时
    插入次行（小一号，ADR-0333 标注覆写），随后 ``第 n / N 页``；
    ``note`` 非空时在右下角注入单行注记（与左下角图幅整饰块对角互补）。
    subtitle/note 缺省空串 = 既有输出字节不变（v3 覆写专用增量）。
    """
    if "</svg>" not in svg:
        return svg  # 结构异常（非编译面产物）→ 不注入不破坏
    x = int(width_px * 0.975)
    y1 = int(height_px * 0.045)
    y2 = y1 + _HEADER_FONT_PX_TITLE + 6
    title_text = f"{atlas_title} · {page_title}" if atlas_title else page_title
    lines = [
        f'<text x="{x}" y="{y1}" text-anchor="end" '
        f'font-family="{_HEADER_TEXT_FONT_FAMILY}" '
        f'font-size="{_HEADER_FONT_PX_TITLE}" font-weight="600" fill="#0f172a">'
        f'{_esc(title_text[:80])}</text>',
    ]
    if subtitle:
        lines.append(
            f'<text x="{x}" y="{y2}" text-anchor="end" '
            f'font-family="{_HEADER_TEXT_FONT_FAMILY}" '
            f'font-size="15" fill="#475569">{_esc(subtitle[:160])}</text>')
        y2 += 15 + 6
    # 页号格式契约：``第 n / N 页``（真实空格，见 test_page_compiler_and_qa 与
    # 旗舰 PDF 层断言）。字体必须 CJK 优先整串同族：weasyprint 对 SVG <text>
    # 逐字符布局绘制，``sans-serif`` 在 CI runner（Ubuntu fontconfig）上把
    # Latin 字形解析给 DejaVu Sans，CJK→Latin 字体切换边界处 pypdf 的位移
    # 推断会丢空格（CI 实证「第 2 / 13 页」被提取为「第2 / 13 页」）。
    # CJK 字体自带比例 Latin 字形，整串单字体 run 后空格是真实字形，提取稳定。
    lines.append(
        f'<text x="{x}" y="{y2}" text-anchor="end" '
        f'font-family="{_PAGE_NUMBER_FONT_FAMILY}" '
        f'font-size="{_HEADER_FONT_PX_NUMBER}" fill="#475569">'
        f'{_esc(f"第 {page_number} / {page_count} 页")}</text>')
    if note:
        lines.append(
            f'<text x="{x}" y="{int(height_px * 0.972)}" text-anchor="end" '
            f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="13" fill="#64748b">'
            f'{_esc(note[:400])}</text>')
    idx = svg.rfind("</svg>")
    return svg[:idx] + "".join(lines) + svg[idx:]


def inject_grid_annotations(
    svg: str,
    *,
    sheet_id: str,
    scale: int,
    neighbors: Dict[str, Any],
    width_px: int,
    height_px: int,
    bearing_deg: Optional[float] = None,
    band_label: Optional[str] = None,
) -> str:
    """网格成员页左下角注入图幅整饰块（确定性；批量路径专属）。

    两行小字：第一行 ``图幅 <id> · 1:<scale>``（走廊图幅追加
    `` · 方位角 <az>°``；多排带追加 `` · 排 r/n``）；第二行四向邻接
    ``N:<id> S:<id> E:<id> W:<id>``（无邻接方向记 ``—``）。布局 = 左下角
    左对齐（与右上角页头对角互补）；不改 viewBox/既有元素。ADR-0330：
    走廊页方位角经 ``bearing_deg`` 参数注入（网格页缺省 None 不注入该段
    —— 既有输出字节不变）。ADR-0333：``band_label``（``排 r/n``）仅多排
    带注入（单排/网格传 None —— 字节不变）。
    """
    if "</svg>" not in svg:
        return svg
    x = int(width_px * 0.025)
    y2 = int(height_px * 0.972)
    y1 = y2 - _GRID_FONT_PX - 6
    first = f"图幅 {sheet_id} · 1:{scale}"
    if bearing_deg is not None:
        first += f" · 方位角 {float(bearing_deg):.1f}°"
    if band_label:
        first += f" · {band_label}"
    neighbor_txt = " · ".join(
        f"{label}:{neighbors.get(key) or '—'}" for key, label in _NEIGHBOR_DIR_LABELS
    )
    lines = [
        f'<text x="{x}" y="{y1}" font-family="{_HEADER_TEXT_FONT_FAMILY}" '
        f'font-size="{_GRID_FONT_PX}" fill="#475569">'
        f'{_esc(first)}</text>',
        f'<text x="{x}" y="{y2}" font-family="{_HEADER_TEXT_FONT_FAMILY}" '
        f'font-size="{_GRID_FONT_PX_LABEL}" fill="#64748b">'
        f'{_esc(neighbor_txt)}</text>',
    ]
    idx = svg.rfind("</svg>")
    return svg[:idx] + "".join(lines) + svg[idx:]


def render_grid_index_svg(
    *,
    rows: int,
    cols: int,
    sheets: List[Dict[str, Any]],
    title_text: str,
    width_px: int,
    height_px: int,
    ir_version: str,
    embellish: bool = False,
    mode: str = "grid",
    scale: int = 0,
) -> str:
    """网格模式索引页（rows×cols 示意；确定性文本页，无数据访问）。

    每格 = ``render_inset_locator`` 图幅缩略（#2348 同一缩略生产者）+
    ``图幅 id · p<页码>`` 标注；格子位置 = 图幅 row/col（真实网格拓扑，
    非 legacy ≤3 列流式排布）。成员帽 20（``MAX_ATLAS_PAGES``）。
    ADR-0330：``disabled=True`` 的格灰显（描边浅灰 + 「禁用」标注）——
    诚实示意「计划在册、不出页」，与成员页剔除口径一致。

    ADR-0333（WP5 ``embellish=True``，独立索引图产品面）：图例（网格/
    走廊/禁用格）、比例尺（20mm 纸面 × 比例尺 → 实地距离）、指北针、
    图幅清单表（id / 页码 / 范围）—— 版面压缩地图区让位清单；PNG/SVG/
    PDF 三格式共用本渲染器自动全部获得。``embellish=False``（册内索引
    页）输出与既有版本**逐字节一致**（缺省参数零行为变化）。
    """
    from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
    from app.lib.cartography.svg_marginalia import render_inset_locator

    members = [m for m in sheets if isinstance(m, dict)][:MAX_ATLAS_PAGES]
    w, h = int(width_px), int(height_px)
    lines: List[str] = []
    if not embellish:
        # ── 既有版面（册内索引页；字节不变域）─────────────────────────
        lines.append(
            f'<text x="{w / 2:.1f}" y="{h * 0.12:.1f}" text-anchor="middle" '
            f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="32" font-weight="bold" '
            f'fill="#0f172a">{_esc(title_text)}</text>')
        spans = [m.get("bounds") for m in members
                 if isinstance(m.get("bounds"), list) and len(m["bounds"]) == 4]
        if spans and rows > 0 and cols > 0:
            context_bounds = [
                min(s[0] for s in spans), min(s[1] for s in spans),
                max(s[2] for s in spans), max(s[3] for s in spans),
            ]
            grid_w = w * 0.84
            grid_h = h * 0.70
            cell_w = grid_w / cols
            cell_h = grid_h / rows
            x0 = w * 0.08
            y0 = h * 0.20
            for m in members:
                row = int(m.get("row") or 0)
                col = int(m.get("col") or 0)
                disabled = bool(m.get("disabled"))
                cell_x = x0 + col * cell_w
                cell_y = y0 + row * cell_h
                box_w = cell_w * 0.86
                box_h = cell_h * 0.78
                mb = m.get("bounds")
                if isinstance(mb, list) and len(mb) == 4:
                    locator = render_inset_locator(
                        cell_x, cell_y, (box_w, box_h), context_bounds, mb,
                        color="#94a3b8" if disabled else "#1e3a8a")
                    if locator:
                        lines.append(locator)
                if disabled:
                    label = f"{m.get('sheet_id')} · 禁用"
                    fill = "#94a3b8"
                else:
                    label = f"{m.get('sheet_id')} · p{m.get('page_number')}"
                    fill = "#0f172a"
                lines.append(
                    f'<text x="{cell_x + 4:.1f}" y="{cell_y + box_h + 16:.1f}" '
                    f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="13" fill="{fill}">'
                    f'{_esc(label)}</text>')
        footer = f"{rows}×{cols} sheets · PublicationIR {ir_version}"
        lines.append(
            f'<text x="{w / 2:.1f}" y="{h * 0.96:.1f}" text-anchor="middle" '
            f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="11" fill="#94a3b8">{_esc(footer)}</text>')
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}"><rect width="{w}" height="{h}" fill="#ffffff"/>'
            + "".join(lines) + "</svg>"
        )

    # ── 增强版面（独立索引图；图例 + 比例尺 + 指北针 + 清单表）────────
    lines.append(
        f'<text x="{w / 2:.1f}" y="{h * 0.09:.1f}" text-anchor="middle" '
        f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="30" font-weight="bold" '
        f'fill="#0f172a">{_esc(title_text)}</text>')
    spans = [m.get("bounds") for m in members
             if isinstance(m.get("bounds"), list) and len(m["bounds"]) == 4]
    if spans and rows > 0 and cols > 0:
        context_bounds = [
            min(s[0] for s in spans), min(s[1] for s in spans),
            max(s[2] for s in spans), max(s[3] for s in spans),
        ]
        grid_w = w * 0.84
        grid_h = h * 0.40
        cell_w = grid_w / cols
        cell_h = grid_h / rows
        x0 = w * 0.08
        y0 = h * 0.16
        for m in members:
            row = int(m.get("row") or 0)
            col = int(m.get("col") or 0)
            disabled = bool(m.get("disabled"))
            cell_x = x0 + col * cell_w
            cell_y = y0 + row * cell_h
            box_w = cell_w * 0.86
            box_h = cell_h * 0.78
            mb = m.get("bounds")
            if isinstance(mb, list) and len(mb) == 4:
                locator = render_inset_locator(
                    cell_x, cell_y, (box_w, box_h), context_bounds, mb,
                    color="#94a3b8" if disabled else "#1e3a8a")
                if locator:
                    lines.append(locator)
            label = (f"{m.get('sheet_id')} · 禁用" if disabled
                     else f"{m.get('sheet_id')} · p{m.get('page_number')}")
            lines.append(
                f'<text x="{cell_x + 4:.1f}" y="{cell_y + box_h + 14:.1f}" '
                f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="12" '
                f'fill="{"#94a3b8" if disabled else "#0f172a"}">'
                f'{_esc(label)}</text>')

    # 指北针（右上角；箭头 + N —— 示意用简单几何，确定性）
    nx, ny = w * 0.93, h * 0.10
    lines.append(
        f'<polygon points="{nx},{ny - 26} {nx - 8},{ny + 10} {nx},{ny + 2} '
        f'{nx + 8},{ny + 10}" fill="#0f172a"/>')
    lines.append(
        f'<text x="{nx}" y="{ny + 24:.1f}" text-anchor="middle" '
        f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="13" font-weight="bold" '
        f'fill="#0f172a">N</text>')

    # 图例（网格 / 走廊 / 禁用格三态样 + 文本；走廊态仅 corridor 模式）
    lg_x, lg_y = w * 0.08, h * 0.63
    legend_items = [("网格图幅", "#1e3a8a")]
    if mode == "corridor":
        legend_items = [("走廊图幅", "#1e3a8a")]
    legend_items.append(("禁用格（在册不出页）", "#94a3b8"))
    lines.append(
        f'<text x="{lg_x}" y="{lg_y:.1f}" font-family="{_HEADER_TEXT_FONT_FAMILY}" '
        f'font-size="12" font-weight="bold" fill="#0f172a">图例</text>')
    lx = lg_x
    for name, color in legend_items:
        lines.append(
            f'<rect x="{lx:.1f}" y="{lg_y + 8:.1f}" width="16" height="10" '
            f'fill="none" stroke="{color}" stroke-width="2"/>')
        lines.append(
            f'<text x="{lx + 20:.1f}" y="{lg_y + 17:.1f}" '
            f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="11" fill="#475569">'
            f'{_esc(name)}</text>')
        lx += 20 + len(name) * 12 + 24

    # 比例尺（20mm 纸面段 × 比例尺 → 实地距离；4px/mm 同源）
    sb_y = lg_y + 34
    if scale > 0:
        real_m = 20.0 * scale / 1000.0
        sb_label = (f"{real_m / 1000.0:.1f} km" if real_m >= 1000
                    else f"{real_m:.0f} m")
        sb_text = f"0 ── {sb_label}（20 mm 纸面 @ 1:{scale}）"
    else:
        sb_text = "0 ── 20 mm 纸面（比例尺未提供）"
    lines.append(
        f'<text x="{lg_x}" y="{sb_y:.1f}" font-family="{_HEADER_TEXT_FONT_FAMILY}" '
        f'font-size="11" fill="#475569">{_esc(sb_text)}</text>')

    # 图幅清单表（id / 页码 / 范围；双栏 × n/2 行，超帽按成员帽截断披露）
    tb_y0 = h * 0.72
    col2_x = w * 0.52
    lines.append(
        f'<text x="{w * 0.08:.1f}" y="{tb_y0 - 8:.1f}" '
        f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="12" font-weight="bold" '
        f'fill="#0f172a">图幅清单（{len(members)} 幅）</text>')
    for idx_m, m in enumerate(members):
        column = idx_m % 2
        row_i = idx_m // 2
        mx = w * 0.08 if column == 0 else col2_x
        my = tb_y0 + 14 + row_i * 15
        mb = m.get("bounds") if isinstance(m.get("bounds"), list) \
            and len(m.get("bounds") or []) == 4 else None
        if mb:
            span = (f"{mb[0]:.2f},{mb[1]:.2f} – {mb[2]:.2f},{mb[3]:.2f}")
        else:
            span = "范围不可用"
        page_no = m.get("page_number")
        page_txt = f"p{page_no}" if page_no else "—"
        row_txt = f"{m.get('sheet_id')} · {page_txt} · {span}"
        if m.get("disabled"):
            row_txt += "（禁用）"
        lines.append(
            f'<text x="{mx:.1f}" y="{my:.1f}" font-family="{_HEADER_TEXT_FONT_FAMILY}" '
            f'font-size="10" fill="#475569">{_esc(row_txt)}</text>')

    footer = f"{rows}×{cols} sheets · PublicationIR {ir_version}"
    lines.append(
        f'<text x="{w / 2:.1f}" y="{h * 0.97:.1f}" text-anchor="middle" '
        f'font-family="{_HEADER_TEXT_FONT_FAMILY}" font-size="11" fill="#94a3b8">{_esc(footer)}</text>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}"><rect width="{w}" height="{h}" fill="#ffffff"/>'
        + "".join(lines) + "</svg>"
    )


def compile_atlas_page(
    document: Dict[str, Any],
    page: Any,
    pub_ir: Any,
    *,
    frames_lookup: List[Any],
    target_dpi: int,
    max_labels: int,
    svg_budget_remaining: int,
    atlas_title: str = "",
    grid_sheet: Optional[Dict[str, Any]] = None,
    grid_index: Optional[Dict[str, Any]] = None,
    band_label: Optional[str] = None,
    label_override: Optional[Dict[str, Any]] = None,
) -> PageCompileOutcome:
    """单页编译（接缝）+ 批量页头注入（内容页）。

    ``page`` = PublicationIR 的 :class:`~app.lib.cartography.publication_ir.
    PageLayoutIR`（编译接缝的既有输入；封面不注入——TOC 自带页码表）。失败沿
    :class:`PageCompileFailure` 上抛（调用方证据化）；返回的 ``svg`` 即最终
    页面体（含注入）。P2 网格增量：``grid_sheet``（成员页图幅整饰）与
    ``grid_index``（索引页网格示意）；两者缺席 = 既有路径零变化。
    ADR-0333：``label_override``（{title?, subtitle?, note?}）— title 替换
    页题、subtitle/note 增量注入；缺席 = 既有路径字节不变。
    """
    outcome = compile_publication_page(
        document, page, pub_ir,
        frames_lookup=frames_lookup,
        target_dpi=target_dpi,
        max_labels=max_labels,
        svg_budget_remaining=svg_budget_remaining,
    )
    if page.cover:
        return outcome
    if getattr(page, "index_members", None) is not None:
        # P3：索引页自带成员页码表（导航结构页）—— 不叠加 legacy 页头
        #（封面同款豁免）。P2：网格模式改为 rows×cols 网格示意（同一
        # 字节预算闸；publication_export 既有索引渲染零改动）。
        if grid_index is not None:
            from app.services.publication_export import _MAX_PAGE_SVG_BYTES

            svg = render_grid_index_svg(
                rows=int(grid_index.get("rows") or 0),
                cols=int(grid_index.get("cols") or 0),
                sheets=list(grid_index.get("sheets") or []),
                title_text=str(pub_ir.atlas_title or page.title or "Index"),
                width_px=page.paper.width_px,
                height_px=page.paper.height_px,
                ir_version=str(getattr(pub_ir, "ir_version", "")),
            )
            byte_count = len(svg.encode("utf-8"))
            if byte_count > min(svg_budget_remaining, _MAX_PAGE_SVG_BYTES):
                raise PageCompileFailure(
                    "atlas_page_limit_truncated", "index page exceeds SVG byte budget")
            return PageCompileOutcome(
                svg=svg, width_mm=outcome.width_mm, height_mm=outcome.height_mm,
                page=outcome.page, svg_bytes=byte_count,
                frame_diagnostics=outcome.frame_diagnostics,
                rendered_component_types=outcome.rendered_component_types,
                omitted_components=outcome.omitted_components,
            )
        return outcome
    if getattr(page, "print_layout", None):
        # G34：页码/页标题由作者计划的受控绑定组件承载（最终启用页序），
        # 不再叠加 legacy 页头，避免两个标题/两套字体口径。
        return outcome
    _ov = label_override or {}
    injected = inject_page_header(
        outcome.svg,
        page_number=page.page_number,
        page_count=page.page_count,
        page_title=str(_ov.get("title") or page.title or page.page_id),
        width_px=page.paper.width_px,
        height_px=page.paper.height_px,
        atlas_title=atlas_title,
        subtitle=str(_ov.get("subtitle") or ""),
        note=str(_ov.get("note") or ""),
    )
    if grid_sheet is not None:
        _bearing = grid_sheet.get("bearing_deg")
        injected = inject_grid_annotations(
            injected,
            sheet_id=str(grid_sheet.get("sheet_id") or ""),
            scale=int(grid_sheet.get("scale") or 0),
            neighbors=dict(grid_sheet.get("neighbors") or {}),
            width_px=page.paper.width_px,
            height_px=page.paper.height_px,
            bearing_deg=(float(_bearing) if _bearing is not None else None),
            band_label=band_label,
        )
    # svg_bytes 反映最终页面体（缓存/预算记账与实际载荷一致）
    return PageCompileOutcome(
        svg=injected,
        width_mm=outcome.width_mm,
        height_mm=outcome.height_mm,
        page=outcome.page,
        svg_bytes=len(injected.encode("utf-8")),
        frame_diagnostics=outcome.frame_diagnostics,
        rendered_component_types=outcome.rendered_component_types,
        omitted_components=outcome.omitted_components,
    )


def diagnostic_dicts(items: List[Any], *, cap: int = 32) -> List[Dict[str, Any]]:
    """RenderDiagnostic 列表 → 有界 dict 投影（manifest/status 用）。"""
    out: List[Dict[str, Any]] = []
    for d in items[:cap]:
        code = getattr(d, "code", "")
        if not code:
            continue
        out.append({
            "code": str(code)[:64],
            "severity": str(getattr(d, "severity", "info"))[:16],
            "detail": str(getattr(d, "detail", ""))[:160],
        })
    return out


__all__ = [
    "inject_page_header",
    "inject_grid_annotations",
    "render_grid_index_svg",
    "compile_atlas_page",
    "diagnostic_dicts",
    "PageCompileFailure",
]
