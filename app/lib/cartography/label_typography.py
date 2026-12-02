"""Label Typography — 标注排版公共原语（V11 W0.2，ADR-0160）。

``label_engine``（harness 工具链：shapely 候选 + 退让 + callout）与
``label_collision``（导出孪生便携子集：单锚点 + 预算抑制）在 V10 各自带
了一份同语义的排版原语（8 组重复：CJK 判定 / 标签框估算 / 角度归一与
keep-upright / AABB 判定 / 盒构造 / 均匀格网 / 8 方位候选表 / 文本常量）。
本模块把它们收敛为**单一实现**，两个旧模块改为薄适配层（公共名 re-export，
行为零变化；golden corpus 与既有测试不动）。

**keep-upright 的两种语义（诚实登记，W4 C3 统一前不合并）**：

- :func:`keep_upright`（引擎语义）：归一 → 翻转 → 再归一，输出恒落
  ``(-90, 90]``。``label_engine.solve_labels`` 的沿线标注用它保证
  「标注不头朝下」的输出不变量。
- :func:`keep_upright_export_twin`（导出孪生语义）：翻转后只做一次
  ``fmod(…, 360)``。与 TS 孪生 ``frontend/lib/mapspec-compiler/
  label-solver.ts`` 的 ``keepUpright`` 逐分支等价，并被 parity corpus
  **冻结**（``tests/cartography/golden_corpus/label_collision/
  line_keep_upright.json``：angle 135 → 315.0）。改它必须与 TS 同步改
  （W4 的 C3 LabelPlan 波次），单侧改动会打破跨孪生 parity。

两语义在调用方实际传入域（已被上游 upright 过的角度）上不可区分；
分歧域 (90°, 180°] 由上述冻结语料锁定，属已知且受控的差异。

确定性契约：纯函数、无随机、无 locale；同输入恒同输出。
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from app.lib.cartography.font_metrics import (
    MAX_MEASURE_CODE_POINTS, FontProfile, iter_graphemes,
)

# ── 点标注 8 方位候选序（GIS 惯例：右上最优，代价 = 序号）────────────────
DECLUTTER_CANDIDATE_OFFSETS: Tuple[Tuple[float, float], ...] = (
    (1.0, 1.0),    # 右上（首选 —— Imhof/ESRI 惯例最优位）
    (1.0, 0.0),    # 正右
    (1.0, -1.0),   # 右下
    (0.0, -1.0),   # 正下
    (-1.0, -1.0),  # 左下
    (-1.0, 0.0),   # 正左
    (-1.0, 1.0),   # 左上
    (0.0, 1.0),    # 正上
)

#: CJK 字符占 1em、其余按 0.6em 估宽（与 semantic_checks collision_est 同口径）
CJK_RANGES: Tuple[Tuple[int, int], ...] = (
    (0x3000, 0x303F),   # CJK 标点
    (0x3400, 0x4DBF),   # CJK 扩展 A
    (0x4E00, 0x9FFF),   # CJK 统一表意文字
    (0xF900, 0xFAFF),   # CJK 兼容表意文字
    (0xFF00, 0xFFEF),   # 全角形式
)

#: AABB (x1, y1, x2, y2)
Box = Tuple[float, float, float, float]

# ── 文本适配契约常量（W4 SVG 编译器 / W5 前端 exporter 共享口径）──────────
#: 单标签进入导出产物的最大字符数（Unicode code point 口径）。超过即由
#: :func:`fit_label_text` 截断并发出 ``label_truncated`` 诊断。
MAX_SVG_LABEL_CHARS = 60
#: solve_labels 判定 ``label_too_long`` 抑制理由的文本长度阈值（code point）。
LABEL_TOO_LONG_THRESHOLD = 80


def is_cjk(ch: str) -> bool:
    """单字符是否 CJK（按 :data:`CJK_RANGES` 五段码位表）。"""
    o = ord(ch)
    return any(lo <= o <= hi for lo, hi in CJK_RANGES)


def estimate_label_box(
    text: str,
    font_size: float = 12.0,
    *,
    font_profile: Optional[FontProfile] = None,
    letter_spacing: float = 0.0,
    line_height: float = 1.2,
    halo: float = 0.0,
    rotation_deg: float = 0.0,
) -> Tuple[float, float]:
    """估算标签框 ``(width, height)``（纯函数）。

    无 ``font_profile`` 且无新增排版参数时，保留历史 CJK 1.0em / 其他
    0.6em 口径（含多行 1.2em 行高），既有 golden 不变。提供字体配置后，
    使用 bundled font 的 cmap/hmtx advance，并支持字距、行高、halo 与旋转
    AABB；旋转结果见 :func:`measure_label_layout` 的完整元数据。
    """
    legacy_options = (
        font_profile is None and letter_spacing == 0.0 and line_height == 1.2
        and halo == 0.0 and rotation_deg == 0.0
    )
    if not legacy_options:
        layout = measure_label_layout(
            text, font_size=font_size, font_profile=font_profile,
            letter_spacing=letter_spacing, line_height=line_height,
            halo=halo, rotation_deg=rotation_deg,
        )
        if rotation_deg != 0.0:
            box = layout.box
            return (box[2] - box[0], box[3] - box[1])
        return (layout.width, layout.height)
    if "\n" in text:
        lines = text.split("\n")
        widths = [estimate_label_box(ln, font_size)[0] for ln in lines]
        return (max(widths), len(lines) * font_size * 1.2)
    if not text:
        return (0.0, font_size * 1.2)
    em_sum = sum(1.0 if is_cjk(ch) else 0.6 for ch in text)
    return (em_sum * font_size, font_size * 1.2)


def fit_label_text(
    text: str,
    *,
    max_chars: int = MAX_SVG_LABEL_CHARS,
    ellipsis: str = "…",
    font_profile: Optional[FontProfile] = None,
    max_width: Optional[float] = None,
    font_size: float = 12.0,
    letter_spacing: float = 0.0,
    min_font_size: Optional[float] = None,
    shrink_step: float = 1.0,
) -> Tuple[str, bool]:
    """把标签文本截到 ``max_chars`` 内，返回 ``(fitted, was_truncated)``。

    无字体配置时保留 code point 截断 golden。提供 ``max_width`` 后改为
    grapheme-safe、真实度量单行适配，返回相同的二元组；详细省略文本与
    fallback 披露使用 :func:`fit_label_text_layout`。
    """
    if font_profile is not None or max_width is not None:
        if max_width is None:
            raise ValueError("max_width is required when a font profile is supplied")
        result = fit_label_text_layout(
            text, max_width=max_width, font_size=font_size,
            font_profile=font_profile, letter_spacing=letter_spacing,
            ellipsis=ellipsis, min_font_size=min_font_size, shrink_step=shrink_step,
        )
        return (result.lines[0], result.truncated)
    s = text if isinstance(text, str) else str(text)
    if max_chars < 1:
        max_chars = 1
    if len(s) <= max_chars:
        return s, False
    return s[: max_chars - 1] + ellipsis, True


def wrap_label_text(
    text: str,
    *,
    max_chars: int = MAX_SVG_LABEL_CHARS,
    max_lines: int = 2,
    font_profile: Optional[FontProfile] = None,
    max_width: Optional[float] = None,
    font_size: float = 12.0,
    letter_spacing: float = 0.0,
    line_height: float = 1.2,
    ellipsis: str = "…",
    min_font_size: Optional[float] = None,
    shrink_step: float = 1.0,
) -> List[str]:
    """按宽度口径贪心断行，返回行列表（1..max_lines 行）。

    缺省保留历史 0.1em 整数预算与 code point 切分。提供 ``max_width`` 后
    使用 grapheme-safe 度量换行；可用 ``font_profile`` 选择 bundled font。
    """
    if font_profile is not None or max_width is not None:
        if max_width is None:
            raise ValueError("max_width is required when a font profile is supplied")
        return list(wrap_label_text_layout(
            text, max_width=max_width, max_lines=max_lines,
            font_size=font_size, font_profile=font_profile,
            letter_spacing=letter_spacing, line_height=line_height,
            ellipsis=ellipsis, min_font_size=min_font_size,
            shrink_step=shrink_step, wrap_mode="cjk_char",
        ).lines)
    s = text if isinstance(text, str) else str(text)
    if max_lines < 1:
        max_lines = 1
    if max_chars < 1:
        max_chars = 1
    budget = max_chars * 6  # 0.1em 单位：max_chars 个窄字符位

    lines: List[str] = []
    cur: List[str] = []
    cur_w = 0
    for ch in s:
        w = 10 if is_cjk(ch) else 6
        if cur and cur_w + w > budget:
            if len(lines) == max_lines - 1:
                break  # 最后一行已就位：剩余内容按宽度截断
            lines.append("".join(cur))
            cur = []
            cur_w = 0
        cur.append(ch)
        cur_w += w
    lines.append("".join(cur))
    return lines


# ── 角度工具（确定性）────────────────────────────────────────────────────
def normalize_angle(deg: float) -> float:
    """归一化到 (-180, 180]。"""
    a = math.fmod(deg, 360.0)
    if a > 180.0:
        a -= 360.0
    elif a <= -180.0:
        a += 360.0
    return a


def keep_upright(deg: float) -> float:
    """keep-upright（引擎语义）：输出恒落 ``(-90, 90]``（沿线标注不头朝下）。

    归一 → 越出 ±90 则 +180 翻转 → 再归一。
    """
    a = normalize_angle(deg)
    if a > 90.0 or a < -90.0:
        a = normalize_angle(a + 180.0)
    return a


def keep_upright_export_twin(deg: float) -> float:
    """keep-upright（导出孪生语义）：与 TS ``keepUpright`` 逐分支等价。

    翻转后只做一次 ``fmod(a + 180, 360)`` —— 输出可能落在 (180, 360]
    （如 135° → 315.0）。该行为被 parity corpus 冻结，详见模块 docstring；
    仅 ``label_collision.solve_export_labels``（Python/TS 双端同表驱动）
    使用。
    """
    a = math.fmod(deg, 360.0)
    if a > 180.0:
        a -= 360.0
    elif a <= -180.0:
        a += 360.0
    if a > 90.0 or a < -90.0:
        a = math.fmod(a + 180.0, 360.0)
    return a


# ── AABB 工具 ────────────────────────────────────────────────────────────
def corner_box(x: float, y: float, w: float, h: float) -> Box:
    """(x, y) 为左下角的轴对齐盒（点标注，角度恒 0）。"""
    return (x, y, x + w, y + h)


def centered_box(x: float, y: float, w: float, h: float, angle_deg: float) -> Box:
    """(x, y) 为中心的盒，按角度旋转四个角后取 AABB（线/面标注）。"""
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    hw, hh = w / 2.0, h / 2.0
    xs: List[float] = []
    ys: List[float] = []
    for sx in (-hw, hw):
        for sy in (-hh, hh):
            xs.append(x + sx * c - sy * s)
            ys.append(y + sx * s + sy * c)
    return (min(xs), min(ys), max(xs), max(ys))


def overlaps(a: Box, b: Box) -> bool:
    """严格重叠（贴边不算碰撞）。"""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def inside_viewport(box: Box, vp: List[float]) -> bool:
    """标签框须完整落在视口内（贴边允许）。"""
    return vp[0] <= box[0] and box[2] <= vp[2] and vp[1] <= box[1] and box[3] <= vp[3]


# ── 均匀格网空间索引（dict[cell] → 已放置框；插入序确定性）───────────────
class LabelGrid:
    """按格宽切片的 AABB 索引：查询时只遍历候选框覆盖的格子。

    自动格宽 = 平均标签最大边 ×2，典型标签每维跨 1–2 格、邻域 3×3 量级；
    格宽被调用方调小则退化为精确范围查询（正确性不受影响）。
    """

    def __init__(self, cell: float) -> None:
        self.cell = cell if cell > 0.0 else 1e-6
        self._cells: Dict[Tuple[int, int], List[Box]] = {}

    def _span(self, box: Box) -> Tuple[int, int, int, int]:
        return (
            math.floor(box[0] / self.cell), math.floor(box[2] / self.cell),
            math.floor(box[1] / self.cell), math.floor(box[3] / self.cell),
        )

    def insert(self, box: Box) -> None:
        cx0, cx1, cy0, cy1 = self._span(box)
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                self._cells.setdefault((cx, cy), []).append(box)

    def collides(self, box: Box) -> bool:
        cx0, cx1, cy0, cy1 = self._span(box)
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                for other in self._cells.get((cx, cy), ()):
                    if overlaps(box, other):
                        return True
        return False


__all__ = [
    "wrap_label_multilingual",
    "LabelLayoutResult",
    "measure_label_layout",
    "wrap_label_text_layout",
    "fit_label_text_layout",
    "polygon_label_point",
    "DECLUTTER_CANDIDATE_OFFSETS",
    "CJK_RANGES",
    "Box",
    "MAX_SVG_LABEL_CHARS",
    "LABEL_TOO_LONG_THRESHOLD",
    "is_cjk",
    "estimate_label_box",
    "fit_label_text",
    "wrap_label_text",
    "normalize_angle",
    "keep_upright",
    "keep_upright_export_twin",
    "corner_box",
    "centered_box",
    "overlaps",
    "inside_viewport",
    "LabelGrid",
]


# ── W4.3 专业排版（ADR-0164）：多语言断行 + 面内标注点 ───────────────────

def _cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    return sum(1 for ch in text if is_cjk(ch)) / len(text)


def wrap_label_multilingual(
    text: str,
    *,
    max_chars: int = 25,
    max_lines: int = 2,
    wrap_mode: str = "auto",
    font_profile: Optional[FontProfile] = None,
    max_width: Optional[float] = None,
    font_size: float = 12.0,
    letter_spacing: float = 0.0,
    line_height: float = 1.2,
    ellipsis: str = "…",
    min_font_size: Optional[float] = None,
    shrink_step: float = 1.0,
) -> List[str]:
    """多语言断行（W4.3）：CJK 按字、拉丁按词、auto 按占比选。

    缺省保持历史 ``max_chars`` 输出。提供 ``max_width`` 后使用真实度量与
    grapheme-safe 标点规则，并返回相同的行列表；截断披露使用
    :func:`wrap_label_text_layout`。
    """
    if font_profile is not None or max_width is not None:
        if max_width is None:
            raise ValueError("max_width is required when a font profile is supplied")
        return list(wrap_label_text_layout(
            text, max_width=max_width, max_lines=max_lines,
            font_size=font_size, font_profile=font_profile,
            letter_spacing=letter_spacing, line_height=line_height,
            ellipsis=ellipsis, min_font_size=min_font_size,
            shrink_step=shrink_step, wrap_mode=wrap_mode,
        ).lines)
    s = text if isinstance(text, str) else str(text)
    if max_lines < 1:
        max_lines = 1
    if max_chars < 1:
        max_chars = 1
    mode = wrap_mode
    if mode == "auto":
        mode = "cjk_char" if _cjk_ratio(s) >= 0.3 else "latin_word"
    if mode == "cjk_char":
        return wrap_label_text(s, max_chars=max_chars, max_lines=max_lines)

    # latin_word：词边界贪心（三步；诚实语义 = 溢出**可见截断**，不静默
    # 丢词：截断点之后的内容由调用方按 max_lines 预算预期 —— 与 CJK
    # 分支的末行宽截断同规）：
    #   1) 分词；超预算词按字符硬断为原子单元（长 URL/编号不断行更糟）；
    #   2) 单元贪心装箱（" " 连接，行预算 max_chars 窄字符位）；
    #   3) 超出 max_lines 时尾部行合并并截断进末行（可见截断）。
    units: List[str] = []
    for word in s.split(" "):
        while len(word) > max_chars:
            units.append(word[:max_chars])
            word = word[max_chars:]
        if word:
            units.append(word)
    packed: List[str] = []
    cur = ""
    for unit in units:
        candidate = unit if not cur else f"{cur} {unit}"
        if len(candidate) <= max_chars or not cur:
            cur = candidate[:max_chars] if len(candidate) > max_chars else candidate
        else:
            packed.append(cur)
            cur = unit[:max_chars] if len(unit) > max_chars else unit
    if cur:
        packed.append(cur)
    if not packed:
        # 空串/纯空白：契约要求 1..max_lines 行（与 cjk_char 分支的 [""] 一致）。
        return [""]
    if len(packed) <= max_lines:
        return packed
    tail = " ".join(packed[max_lines - 1:])[:max_chars]
    return packed[: max_lines - 1] + [tail]


# ── Measured grapheme-safe layout (opt-in; legacy defaults above stay frozen) ──

def _validate_label_text_bound(text: str) -> None:
    if len(text) > MAX_MEASURE_CODE_POINTS:
        raise ValueError(f"label text exceeds {MAX_MEASURE_CODE_POINTS} code points")


_ALIGNMENTS = {"start", "center", "end", "left", "right"}
_BASELINES = {"alphabetic", "top", "middle", "bottom", "hanging", "ideographic"}
_OPEN_PUNCTUATION = frozenset("（《「『【〔〈“‘([{")
_CLOSE_PUNCTUATION = frozenset("，。、；：？！）》」』】〕〉”’…,.!?;:%‰°℃℉")
_CJK_UNITS = (
    "平方公里", "平方千米", "平方米", "公顷", "公里", "千米", "厘米", "毫米",
    "摄氏度", "千克", "公斤", "吨", "秒", "分钟", "小时", "天", "月", "年",
    "人", "所", "户", "元", "亿元", "万元", "百分比", "％",
)
_CJK_UNIT_PATTERN = "|".join(re.escape(unit) for unit in _CJK_UNITS)
_NUMBER_OR_UNIT_RE = re.compile(
    rf"[+-]?(?:\d+(?:[.,]\d+)*)(?:\s*(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*|{_CJK_UNIT_PATTERN}))?\Z"
)
_BARE_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:[.,]\d+)*)\Z")
_UNIT_RE = re.compile(rf"(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*|{_CJK_UNIT_PATTERN})\Z")
_CJK_NUMBER_UNIT_RE = re.compile(
    rf"[+-]?(?:\d+(?:[.,]\d+)*)\s*(?:{_CJK_UNIT_PATTERN})"
)
_WORD_RE = re.compile(
    r"[+-]?(?:\d+(?:[.,]\d+)*)(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*)?"
    r"|[^\W\d_]+(?:[-'’][^\W\d_]+)*[0-9]*"
    r"|[^\s]",
    re.UNICODE,
)


@dataclass(frozen=True)
class LabelLayoutResult:
    """Typed layout receipt; truncation always exposes the omitted source text."""

    lines: Tuple[str, ...]
    line_widths: Tuple[float, ...]
    font_size: float
    applied_font_size: float
    width: float
    height: float
    line_height: float
    line_extent: float
    baseline_offset: float
    ascent: float
    descent: float
    alignment: str
    baseline: str
    halo: float
    rotation_deg: float
    font_identity: Dict[str, object]
    missing_glyphs: Tuple[str, ...]
    fallback_used: bool
    fallback_reasons: Tuple[str, ...]
    truncated: bool
    overflow: bool
    omitted_text: str
    truncated_graphemes: int
    source_text: str

    @property
    def visible_text(self) -> str:
        return "\n".join(self.lines)

    @property
    def box(self) -> Box:
        """Rotated AABB around the origin, including halo padding."""
        if self.rotation_deg == 0.0:
            return (0.0, 0.0, self.width, self.height)
        return centered_box(0.0, 0.0, self.width, self.height, self.rotation_deg)


@dataclass(frozen=True)
class _Token:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class _PackedLine:
    tokens: Tuple[_Token, ...]
    start: int
    end: int

    @property
    def text(self) -> str:
        return "".join(token.text for token in self.tokens).rstrip()


def _is_wide_grapheme(grapheme: str) -> bool:
    return any(
        unicodedata.east_asian_width(ch) in {"W", "F"} or ord(ch) >= 0x1F000
        for ch in grapheme
    )


def _tokenize_paragraph(paragraph: str, base: int) -> List[_Token]:
    """Keep Latin words/number+unit runs whole; CJK breaks at graphemes."""
    raw: List[_Token] = []
    graphemes = []
    character_offset = 0
    for grapheme in iter_graphemes(paragraph):
        graphemes.append((grapheme, character_offset, character_offset + len(grapheme)))
        character_offset += len(grapheme)
    cursor = 0
    while cursor < len(graphemes):
        grapheme, start, end = graphemes[cursor]
        cjk_unit_match = _CJK_NUMBER_UNIT_RE.match(paragraph, start)
        if cjk_unit_match is not None:
            end = cjk_unit_match.end()
            raw.append(_Token(paragraph[start:end], base + start, base + end))
            while cursor < len(graphemes) and graphemes[cursor][2] <= end:
                cursor += 1
            continue
        if grapheme.isspace():
            cursor += 1
            while cursor < len(graphemes) and graphemes[cursor][0].isspace():
                end = graphemes[cursor][2]
                cursor += 1
        elif _is_wide_grapheme(grapheme) or grapheme in _OPEN_PUNCTUATION | _CLOSE_PUNCTUATION:
            cursor += 1
        else:
            cursor += 1
            while cursor < len(graphemes):
                next_grapheme, _next_start, next_end = graphemes[cursor]
                if (next_grapheme.isspace() or _is_wide_grapheme(next_grapheme)
                        or next_grapheme in _OPEN_PUNCTUATION | _CLOSE_PUNCTUATION):
                    break
                end = next_end
                cursor += 1
            for match in _WORD_RE.finditer(paragraph[start:end]):
                raw.append(_Token(match.group(), base + start + match.start(),
                                  base + start + match.end()))
            continue
        raw.append(_Token(paragraph[start:end], base + start, base + end))

    # A spaced number+unit is still one unbreakable typographic unit.
    coherent: List[_Token] = []
    raw_index = 0
    while raw_index < len(raw):
        token = raw[raw_index]
        if (raw_index + 2 < len(raw)
                and _BARE_NUMBER_RE.fullmatch(token.text)
                and raw[raw_index + 1].text.isspace()
                and _UNIT_RE.fullmatch(raw[raw_index + 2].text)):
            unit = raw[raw_index + 2]
            coherent.append(_Token(
                token.text + raw[raw_index + 1].text + unit.text,
                token.start, unit.end,
            ))
            raw_index += 3
        else:
            coherent.append(token)
            raw_index += 1

    # Attach closing punctuation to the preceding token and opening punctuation
    # to the following token. This makes forbidden line edges unrepresentable.
    tokens: List[_Token] = []
    pending_open = ""
    for token in coherent:
        text = pending_open + token.text
        start = token.start - len(pending_open)
        pending_open = ""
        combined = _Token(text, start, token.end)
        if text and text[0] in _OPEN_PUNCTUATION:
            pending_open = text
        elif text and text[0] in _CLOSE_PUNCTUATION and tokens and not tokens[-1].text.isspace():
            previous = tokens.pop()
            tokens.append(_Token(previous.text + text, previous.start, combined.end))
        else:
            tokens.append(combined)
    if pending_open:
        tokens.append(_Token(pending_open, base + len(paragraph) - len(pending_open),
                             base + len(paragraph)))
    return tokens


def _line_width(
    text: str,
    *,
    font_size: float,
    font_profile: Optional[FontProfile],
    letter_spacing: float,
) -> float:
    if font_profile is not None:
        return font_profile.measure(text, font_size=font_size, letter_spacing=letter_spacing).width
    width = estimate_label_box(text, font_size)[0]
    clusters = max(0, len(tuple(iter_graphemes(text))) - 1)
    return width + clusters * letter_spacing


def _split_long_token(
    token: _Token,
    *,
    max_width: float,
    measure,
    letter_spacing: float,
) -> List[_Token]:
    """Split only an overwide Latin word, never a grapheme or number+unit."""
    if _NUMBER_OR_UNIT_RE.fullmatch(token.text):
        return [token]
    pieces: List[_Token] = []
    current = ""
    current_width = 0.0
    current_start = token.start
    offset = 0
    for grapheme in iter_graphemes(token.text):
        grapheme_width = measure(grapheme)
        candidate_width = current_width + (letter_spacing if current else 0.0) + grapheme_width
        if current and candidate_width > max_width + 1e-6:
            pieces.append(_Token(current, current_start, token.start + offset))
            current = ""
            current_width = 0.0
            current_start = token.start + offset
            candidate_width = grapheme_width
        current += grapheme
        current_width = candidate_width
        offset += len(grapheme)
    if current:
        pieces.append(_Token(current, current_start, token.end))
    return pieces or [token]


def _pack_tokens(
    tokens: Sequence[_Token], *, max_width: float, measure, letter_spacing: float,
) -> List[_PackedLine]:
    lines: List[_PackedLine] = []
    current: List[_Token] = []
    current_width = 0.0

    def flush() -> None:
        nonlocal current, current_width
        if current:
            lines.append(_PackedLine(tuple(current), current[0].start, current[-1].end))
            current = []
            current_width = 0.0

    for token in tokens:
        token_width = measure(token.text)
        if token.text.isspace():
            candidate_width = current_width + (letter_spacing if current else 0.0) + token_width
            if current and candidate_width <= max_width + 1e-6:
                current.append(token)
                current_width = candidate_width
            else:
                flush()
            continue
        pieces = [token]
        if token_width > max_width + 1e-6:
            pieces = _split_long_token(
                token, max_width=max_width, measure=measure, letter_spacing=letter_spacing,
            )
        for piece in pieces:
            piece_width = measure(piece.text)
            if not current:
                current = [piece]
                current_width = piece_width
                continue
            candidate_width = current_width + letter_spacing + piece_width
            if candidate_width <= max_width + 1e-6:
                current.append(piece)
                current_width = candidate_width
            else:
                flush()
                current = [piece]
                current_width = piece_width
    flush()
    return lines or [_PackedLine((), 0, 0)]


def _fit_prefix_tokens(
    tokens: Sequence[_Token],
    *,
    budget: float,
    measure,
    letter_spacing: float,
) -> Tuple[int, str]:
    """Consume a maximal token prefix, splitting only overwide Latin words."""
    """Return ``(omitted_source_offset, maximal_prefix)`` for a width budget."""
    omitted_offset = tokens[0].start if tokens else 0
    text = ""
    text_width = 0.0
    for token in tokens:
        token_width = measure(token.text)
        if token.text.isspace():
            candidate_width = text_width + (letter_spacing if text else 0.0) + token_width
            if text and candidate_width <= budget + 1e-6:
                text += token.text
                text_width = candidate_width
            omitted_offset = token.end
            continue
        pieces = [token]
        if not text and token_width > budget + 1e-6:
            pieces = _split_long_token(
                token, max_width=budget, measure=measure, letter_spacing=letter_spacing,
            )
        for piece in pieces:
            piece_width = measure(piece.text)
            candidate_width = text_width + (letter_spacing if text else 0.0) + piece_width
            if candidate_width <= budget + 1e-6:
                text += piece.text
                text_width = candidate_width
                omitted_offset = piece.end
            else:
                return omitted_offset, text.rstrip()
    return omitted_offset, text.rstrip()


def _make_layout_result(
    source_text: str,
    lines: Sequence[str],
    *,
    font_size: float,
    line_height: float,
    letter_spacing: float,
    halo: float,
    rotation_deg: float,
    alignment: str,
    baseline: str,
    font_profile: Optional[FontProfile],
    truncated: bool = False,
    omitted_text: str = "",
    max_width: Optional[float] = None,
) -> LabelLayoutResult:
    widths = tuple(round(_line_width(
        line, font_size=font_size, font_profile=font_profile,
        letter_spacing=letter_spacing,
    ), 6) for line in lines)
    if any(not math.isfinite(width) or width < 0 for width in widths):
        raise ValueError("measured line widths must be finite and non-negative")
    width = max(widths, default=0.0) + 2.0 * halo
    ascent = (font_profile.ascent / font_profile.upem * font_size
              if font_profile is not None else font_size)
    descent = (font_profile.descent / font_profile.upem * font_size
               if font_profile is not None else 0.0)
    line_extent = max(font_size * line_height, ascent - descent)
    height = len(lines) * line_extent + 2.0 * halo
    baseline_offset = halo + ascent + max(0.0, (line_extent - (ascent - descent)) / 2.0)
    if not all(math.isfinite(value) for value in (width, height, line_extent, baseline_offset)):
        raise ValueError("measured layout geometry must be finite")
    missing = font_profile.missing_glyphs(source_text) if font_profile is not None else ()
    reasons = list(font_profile.fallback_reasons) if font_profile is not None else []
    if missing:
        reasons.append("MISSING_GLYPHS")
    return LabelLayoutResult(
        lines=tuple(lines),
        line_widths=widths,
        font_size=font_size,
        applied_font_size=font_size,
        width=round(width, 6),
        height=round(height, 6),
        line_height=line_height,
        line_extent=round(line_extent, 6),
        baseline_offset=round(baseline_offset, 6),
        ascent=ascent,
        descent=descent,
        alignment=alignment,
        baseline=baseline,
        halo=halo,
        rotation_deg=rotation_deg,
        font_identity=font_profile.identity if font_profile is not None else {},
        missing_glyphs=missing,
        fallback_used=(font_profile.fallback_used or bool(missing)
                       if font_profile is not None else False),
        fallback_reasons=tuple(dict.fromkeys(reasons)),
        truncated=truncated,
        overflow=bool(truncated or (
            max_width is not None and any(w > max_width + 1e-6 for w in widths)
        )),
        omitted_text=omitted_text,
        truncated_graphemes=len(tuple(iter_graphemes(omitted_text))),
        source_text=source_text,
    )


def _validate_layout_options(
    *,
    max_width: float,
    font_size: float,
    min_font_size: Optional[float],
    shrink_step: float,
    line_height: float,
    halo: float,
    rotation_deg: float,
    alignment: str,
    baseline: str,
) -> None:
    if not math.isfinite(max_width) or max_width <= 0:
        raise ValueError("max_width must be finite and positive")
    if not math.isfinite(font_size) or font_size <= 0:
        raise ValueError("font_size must be finite and positive")
    if min_font_size is not None and (
        not math.isfinite(min_font_size) or min_font_size <= 0 or min_font_size > font_size
    ):
        raise ValueError("min_font_size must be positive and no greater than font_size")
    if not math.isfinite(shrink_step) or shrink_step <= 0:
        raise ValueError("shrink_step must be finite and positive")
    if min_font_size is not None and math.ceil((font_size - min_font_size) / shrink_step) > 4096:
        raise ValueError("shrink_step would require more than 4096 iterations")
    if not math.isfinite(line_height) or line_height <= 0:
        raise ValueError("line_height must be finite and positive")
    if not math.isfinite(halo) or halo < 0:
        raise ValueError("halo must be finite and non-negative")
    if not math.isfinite(rotation_deg):
        raise ValueError("rotation_deg must be finite")
    if alignment not in _ALIGNMENTS:
        raise ValueError(f"unsupported alignment: {alignment}")
    if baseline not in _BASELINES:
        raise ValueError(f"unsupported baseline: {baseline}")


def measure_label_layout(
    text: str,
    *,
    font_size: float = 12.0,
    font_profile: Optional[FontProfile] = None,
    letter_spacing: float = 0.0,
    line_height: float = 1.2,
    halo: float = 0.0,
    rotation_deg: float = 0.0,
    alignment: str = "start",
    baseline: str = "alphabetic",
) -> LabelLayoutResult:
    """Measure explicit newline-separated lines with full typography metadata."""
    _validate_label_text_bound(text)
    _validate_layout_options(
        max_width=1.0, font_size=font_size, min_font_size=None,
        shrink_step=1.0, line_height=line_height, halo=halo,
        rotation_deg=rotation_deg, alignment=alignment, baseline=baseline,
    )
    if not math.isfinite(letter_spacing):
        raise ValueError("letter_spacing must be finite")
    return _make_layout_result(
        text, re.split(r"\r\n|\r|\n", text), font_size=font_size, line_height=line_height,
        letter_spacing=letter_spacing, halo=halo, rotation_deg=rotation_deg,
        alignment=alignment, baseline=baseline, font_profile=font_profile,
    )


def _wrap_at_size(
    text: str,
    *,
    max_width: float,
    max_lines: int,
    font_size: float,
    font_profile: Optional[FontProfile],
    letter_spacing: float,
    ellipsis: str,
) -> LabelLayoutResult:
    def measure(value: str) -> float:
        return _line_width(
            value, font_size=font_size, font_profile=font_profile,
            letter_spacing=letter_spacing,
        )

    parts = re.split(r"(\r\n|\r|\n)", text)
    paragraphs: List[Tuple[str, int]] = []
    offset = 0
    for index in range(0, len(parts), 2):
        paragraph = parts[index]
        paragraphs.append((paragraph, offset))
        offset += len(paragraph)
        if index + 1 < len(parts):
            offset += len(parts[index + 1])

    packed: List[_PackedLine] = []
    for paragraph, base in paragraphs:
        tokens = _tokenize_paragraph(paragraph, base)
        if not tokens:
            packed.append(_PackedLine((), base, base + len(paragraph)))
        else:
            packed.extend(_pack_tokens(
                tokens, max_width=max_width, measure=measure, letter_spacing=letter_spacing,
            ))

    truncated = len(packed) > max_lines
    omitted_text = ""
    if truncated:
        kept = packed[:max_lines]
        tail = packed[max_lines - 1:]
        tail_tokens = tuple(token for line in tail for token in line.tokens)
        ellipsis_width = measure(ellipsis)
        spacing_after_prefix = letter_spacing if ellipsis and tail_tokens else 0.0
        budget = max(0.0, max_width - ellipsis_width - spacing_after_prefix)
        omitted_start, prefix = _fit_prefix_tokens(
            tail_tokens, budget=budget, measure=measure, letter_spacing=letter_spacing,
        )
        if not tail_tokens:
            omitted_start = tail[0].start
        omitted_text = text[omitted_start:]
        if tail_tokens and omitted_start >= tail_tokens[-1].end:
            # All semantic tokens fit in the final line, but blank/structural
            # lines exceeded max_lines. Disclose those omitted separators.
            omitted_text = (
                text[tail[0].start:tail_tokens[0].start]
                + text[tail_tokens[-1].end:]
            )
        lines = [line.text for line in kept[:-1]] + [prefix + ellipsis]
    else:
        lines = [line.text for line in packed]
    return _make_layout_result(
        text, lines, font_size=font_size, line_height=1.2,
        letter_spacing=letter_spacing, halo=0.0, rotation_deg=0.0,
        alignment="start", baseline="alphabetic", font_profile=font_profile,
        truncated=truncated, omitted_text=omitted_text, max_width=max_width,
    )


def wrap_label_text_layout(
    text: str,
    *,
    max_width: float,
    max_lines: int = 2,
    font_size: float = 12.0,
    font_profile: Optional[FontProfile] = None,
    min_font_size: Optional[float] = None,
    shrink_step: float = 1.0,
    letter_spacing: float = 0.0,
    line_height: float = 1.2,
    ellipsis: str = "…",
    wrap_mode: str = "auto",
    halo: float = 0.0,
    rotation_deg: float = 0.0,
    alignment: str = "start",
    baseline: str = "alphabetic",
) -> LabelLayoutResult:
    """Grapheme-safe multilingual wrapping with typed overflow/truncation.

    Latin words and number+unit runs stay coherent unless an overwide Latin
    word must be split. CJK closing punctuation cannot start a line and opening
    punctuation cannot end one. When ``min_font_size`` is supplied, deterministic
    stepped shrinking is attempted only to preserve semantic text; it never
    goes below that floor. Any residual omission is returned in ``omitted_text``.
    """
    _validate_label_text_bound(text)
    _validate_layout_options(
        max_width=max_width, font_size=font_size, min_font_size=min_font_size,
        shrink_step=shrink_step, line_height=line_height, halo=halo,
        rotation_deg=rotation_deg, alignment=alignment, baseline=baseline,
    )
    if not math.isfinite(letter_spacing):
        raise ValueError("letter_spacing must be finite")
    if not isinstance(ellipsis, str):
        raise ValueError("ellipsis must be a string")
    if max_lines < 1:
        raise ValueError("max_lines must be at least 1")
    if wrap_mode not in {"auto", "cjk_char", "latin_word"}:
        raise ValueError(f"unsupported wrap_mode: {wrap_mode}")

    result = _wrap_at_size(
        text, max_width=max_width, max_lines=max_lines, font_size=font_size,
        font_profile=font_profile, letter_spacing=letter_spacing, ellipsis=ellipsis,
    )
    if (result.truncated or result.overflow) and min_font_size is not None:
        size = font_size
        while size - shrink_step >= min_font_size - 1e-9:
            size = max(min_font_size, size - shrink_step)
            candidate = _wrap_at_size(
                text, max_width=max_width, max_lines=max_lines, font_size=size,
                font_profile=font_profile, letter_spacing=letter_spacing, ellipsis=ellipsis,
            )
            if not candidate.truncated and not candidate.overflow:
                result = candidate
                break
            result = candidate

    # Reapply non-wrapping geometry to the selected lines and font size.
    return _make_layout_result(
        text, result.lines, font_size=result.applied_font_size,
        line_height=line_height, letter_spacing=letter_spacing, halo=halo,
        rotation_deg=rotation_deg, alignment=alignment, baseline=baseline,
        font_profile=font_profile, truncated=result.truncated,
        omitted_text=result.omitted_text, max_width=max_width,
    )


def fit_label_text_layout(
    text: str,
    *,
    max_width: float,
    font_size: float = 12.0,
    font_profile: Optional[FontProfile] = None,
    letter_spacing: float = 0.0,
    ellipsis: str = "…",
    min_font_size: Optional[float] = None,
    shrink_step: float = 1.0,
) -> LabelLayoutResult:
    """Single-line measured fit; ``omitted_text`` discloses every omitted grapheme."""
    result = wrap_label_text_layout(
        text, max_width=max_width, max_lines=1, font_size=font_size,
        font_profile=font_profile, letter_spacing=letter_spacing,
        ellipsis=ellipsis, min_font_size=min_font_size,
        shrink_step=shrink_step, wrap_mode="latin_word",
    )
    return result


def polygon_label_point(ring: Sequence[Sequence[float]]) -> Tuple[float, float]:
    """面内标注点（W4.3）：最大内接圆圆心（visually stable），质心兜底。

    ``shapely.maximum_inscribed_circle``（2.1）：圆心对不规则面（狭长/
    L 形）显著优于质心（质心可能落在面外）；退化/无效环回退
    ``representative_point``（保证在面内）。确定性。
    """
    from shapely.geometry import Polygon

    try:
        poly = Polygon([(float(x), float(y)) for x, y in ring])
    except Exception:  # noqa: BLE001
        return (0.0, 0.0)
    if poly.is_empty or not poly.is_valid:
        try:
            pt = poly.representative_point()
            return (round(pt.x, 6), round(pt.y, 6))
        except Exception:  # noqa: BLE001
            return (0.0, 0.0)
    try:
        import shapely

        mic = shapely.maximum_inscribed_circle(poly, 0.01)
        # 2.x 返回两点 LineString：首点 = 内接圆圆心
        center = mic.coords[0]
        return (round(center[0], 6), round(center[1], 6))
    except Exception:  # noqa: BLE001 —— 几何退化时回退 representative_point
        try:
            pt = poly.representative_point()
            return (round(pt.x, 6), round(pt.y, 6))
        except Exception:  # noqa: BLE001
            return (0.0, 0.0)
