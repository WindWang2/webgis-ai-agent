"""Bounded, deterministic metrics for the repository-controlled bundled font.

This module deliberately has no dependency on ``app.services`` (ADR-0216). It
loads only :data:`BUNDLED_FONT_PATH`; callers cannot supply a path or URL. The
bundled OFL font is the sole measured face. Missing glyphs use a disclosed
East-Asian-width estimate, never a claim that a fallback font was measured.

Measurement is horizontal advance only: no network, shaping, kerning, locale,
or system-font discovery. Grapheme clusters receive inter-cluster letter
spacing, so combining marks and ZWJ sequences remain intact.
"""
from __future__ import annotations

import hashlib
import math
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

BUNDLED_FONT_PATH = (
    Path(__file__).resolve().parent / "fonts" / "NotoSansSC-Regular-subset.ttf"
)
EXPECTED_FONT_SHA256 = "e663ffa46b7db86f2be8eb6a88f111c19307d6f4a72e71b64bf137fa4eb1fcc7"
BUNDLED_FONT_ID = "noto-sans-sc-embedded"
BUNDLED_FONT_FAMILY = "Noto Sans SC"
MAX_MISSING_GLYPHS = 32
MAX_CACHED_TEXT_GRAPHEMES = 4096
MAX_CACHED_TEXT_CODE_POINTS = 16384
MAX_MEASURE_CODE_POINTS = 16384
MAX_FONT_BYTES = 4 * 1024 * 1024


class FontResourceError(RuntimeError):
    """The code-controlled font is absent, corrupt, or differs from its pin."""


def _is_ignorable(ch: str) -> bool:
    return unicodedata.category(ch) in {"Mn", "Me", "Cf", "Cc"}


def _requires_emoji_fallback(grapheme: str) -> bool:
    """Combining keycap requests a glyph absent from this text-only face."""
    return "\u20e3" in grapheme


def iter_graphemes(text: str) -> Iterator[str]:
    """Iterate extended grapheme clusters using the standard library only.

    Covers combining marks, variation selectors (including supplementary),
    emoji modifiers, tag characters, prepend characters, CRLF, regional-indicator
    pairs, and ZWJ joins. This is intentionally a small deterministic UAX-X29
    subset suitable for map labels, not a locale-dependent full segmenter.
    """
    cluster = ""
    regional_count = 0
    previous = ""
    previous_tag = False
    for ch in text:
        category = unicodedata.category(ch)
        codepoint = ord(ch)
        is_regional = 0x1F1E6 <= codepoint <= 0x1F1FF
        is_variation = (
            0xFE00 <= codepoint <= 0xFE0F
            or 0xE0100 <= codepoint <= 0xE01EF
        )
        is_modifier = 0x1F3FB <= codepoint <= 0x1F3FF
        is_tag = 0xE0020 <= codepoint <= 0xE007F
        join = False
        if cluster:
            if ch == "\r" and previous == "\r" and cluster == "\r":
                join = True
            elif ch == "\n" and previous == "\r" and cluster == "\r":
                join = True
            elif previous == "\u200d":
                join = True
            elif category in {"Mn", "Me", "Mc"} or is_variation or is_modifier or is_tag:
                join = True
            elif previous_tag:
                join = True
            elif is_regional and regional_count == 1:
                join = True
            elif category == "Cf" and ch == "\u200d":
                join = True
        if cluster and not join:
            yield cluster
            cluster = ""
            regional_count = 0
        cluster += ch
        regional_count = regional_count + 1 if is_regional else 0
        previous = ch
        previous_tag = is_tag
    if cluster:
        yield cluster


def _validate_text_bound(text: str) -> None:
    if len(text) > MAX_MEASURE_CODE_POINTS:
        raise ValueError(f"text exceeds {MAX_MEASURE_CODE_POINTS} code points")


def _unique_missing(cmap: dict[int, str], text: str, limit: int) -> tuple[str, ...]:
    missing: list[str] = []
    seen: set[str] = set()
    for grapheme in iter_graphemes(text):
        if _requires_emoji_fallback(grapheme):
            if grapheme not in seen:
                seen.add(grapheme)
                missing.append(grapheme)
                if len(missing) >= limit:
                    break
            continue
        for ch in grapheme:
            if ch.isspace() or _is_ignorable(ch) or ord(ch) in cmap or ch in seen:
                continue
            seen.add(ch)
            missing.append(ch)
            if len(missing) >= limit:
                return tuple(missing)
    return tuple(missing)


@dataclass(frozen=True)
class TextMeasurement:
    """Measured advance plus explicit missing-glyph/fallback disclosure."""

    width: float
    font_size: float
    letter_spacing: float
    missing_glyphs: tuple[str, ...] = ()
    fallback_used: bool = False
    fallback_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class FontProfile:
    """Immutable identity and measurement API for the bundled regular face."""

    font_id: str
    family: str
    weight: str
    style: str
    sha256: str
    upem: int
    ascent: float
    descent: float
    embedded: bool
    requested_weight: str = "normal"
    requested_style: str = "normal"
    fallback_used: bool = False
    fallback_reasons: tuple[str, ...] = ()
    _authority: FontMetricsAuthority = field(repr=False, compare=False, kw_only=True)

    @property
    def identity(self) -> dict[str, object]:
        return {
            "font_id": self.font_id,
            "family": self.family,
            "weight": self.weight,
            "style": self.style,
            "sha256": self.sha256,
            "upem": self.upem,
            "ascent": self.ascent,
            "descent": self.descent,
            "embedded": self.embedded,
        }

    def has_glyph(self, text: str) -> bool:
        """Whether every semantic code point in ``text`` has a cmap entry."""
        _validate_text_bound(text)
        cmap = self._authority._cmap
        return not any(_requires_emoji_fallback(grapheme) for grapheme in iter_graphemes(text)) and all(
            ch.isspace() or _is_ignorable(ch) or ord(ch) in cmap for ch in text
        )

    def missing_glyphs(self, text: str, *, limit: int = MAX_MISSING_GLYPHS) -> tuple[str, ...]:
        """Unique missing code points, in encounter order, bounded by ``limit``."""
        if limit < 0:
            raise ValueError("limit must be non-negative")
        _validate_text_bound(text)
        return _unique_missing(self._authority._cmap, text, limit)

    def measure(
        self,
        text: str,
        *,
        font_size: float = 12.0,
        letter_spacing: float = 0.0,
    ) -> TextMeasurement:
        return self._authority._measure(self, text, font_size, letter_spacing)


class FontMetricsAuthority:
    """Load the pinned face once and keep profile/advance/text LRUs bounded.

    Cache bounds are constructor arguments for operational isolation; no cache
    is keyed by caller-controlled paths. Text longer than
    :data:`MAX_CACHED_TEXT_GRAPHEMES` is still measured, but never cached.
    """

    def __init__(
        self,
        *,
        max_profile_entries: int = 2,
        max_measure_entries: int = 256,
        max_grapheme_entries: int = 2048,
    ) -> None:
        for name, value in (
            ("max_profile_entries", max_profile_entries),
            ("max_measure_entries", max_measure_entries),
            ("max_grapheme_entries", max_grapheme_entries),
        ):
            if value < 1:
                raise ValueError(f"{name} must be at least 1")
        self.max_profile_entries = max_profile_entries
        self.max_measure_entries = max_measure_entries
        self.max_grapheme_entries = max_grapheme_entries
        self._profiles: OrderedDict[tuple[str, str], FontProfile] = OrderedDict()
        self._measurements: OrderedDict[tuple[str, float, float], TextMeasurement] = OrderedDict()
        self._graphemes: OrderedDict[str, float] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._lock = threading.RLock()
        self._font = None
        self._cmap: dict[int, str] = {}
        self._hmtx = None
        self._upem = 1000
        self._identity: dict[str, object] = {}

    def _ensure_font(self) -> None:
        if self._font is not None:
            return
        try:
            if BUNDLED_FONT_PATH.stat().st_size > MAX_FONT_BYTES:
                raise FontResourceError("bundled font exceeds byte budget")
            raw = BUNDLED_FONT_PATH.read_bytes()
        except FontResourceError:
            raise
        except OSError as exc:
            raise FontResourceError("bundled font is unavailable") from exc
        if hashlib.sha256(raw).hexdigest() != EXPECTED_FONT_SHA256:
            raise FontResourceError("bundled font does not match its pinned sha256")
        try:
            from fontTools.ttLib import TTFont

            # A BytesIO-backed reader keeps the verified bytes and parsed font
            # together; lazy=True avoids decoding every glyph up front.
            from io import BytesIO

            font = TTFont(BytesIO(raw), lazy=True)
            cmap = font.getBestCmap() or {}
            hmtx = font["hmtx"]
            upem = int(font["head"].unitsPerEm)
            family = BUNDLED_FONT_FAMILY
            identity = {
                "font_id": BUNDLED_FONT_ID,
                "family": family,
                "weight": "normal",
                "style": "normal",
                "sha256": EXPECTED_FONT_SHA256,
                "upem": upem,
                "ascent": float(font["hhea"].ascent),
                "descent": float(font["hhea"].descent),
                "embedded": True,
            }
        except FontResourceError:
            raise
        except Exception as exc:  # noqa: BLE001 - corrupt resources need a typed failure
            raise FontResourceError(f"bundled font cannot be parsed: {type(exc).__name__}") from exc
        self._font = font
        self._cmap = cmap
        self._hmtx = hmtx
        self._upem = upem
        self._identity = identity

    @staticmethod
    def _cache_get(cache: OrderedDict, key):
        value = cache.get(key)
        if value is None:
            return None
        cache.move_to_end(key)
        return value

    @staticmethod
    def _cache_put(cache: OrderedDict, key, value, bound: int) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > bound:
            cache.popitem(last=False)

    def profile(self, *, weight: str = "normal", style: str = "normal") -> FontProfile:
        """Return the pinned regular face, disclosing unavailable variants."""
        key = (weight, style)
        with self._lock:
            cached = self._cache_get(self._profiles, key)
            if cached is not None:
                self._hits += 1
                return cached
            self._misses += 1
            self._ensure_font()
            reasons: list[str] = []
            if weight != "normal":
                reasons.append("WEIGHT_UNAVAILABLE")
            if style != "normal":
                reasons.append("STYLE_UNAVAILABLE")
            profile = FontProfile(
                **self._identity,
                requested_weight=weight,
                requested_style=style,
                fallback_used=bool(reasons),
                fallback_reasons=tuple(reasons),
                _authority=self,
            )
            self._cache_put(self._profiles, key, profile, self.max_profile_entries)
            return profile

    def _advance_em(self, grapheme: str) -> float:
        if _requires_emoji_fallback(grapheme):
            return 1.0
        with self._lock:
            cached = self._cache_get(self._graphemes, grapheme)
            if cached is not None:
                self._hits += 1
                return cached
            self._misses += 1
            width = 0.0
            has_missing = False
            for ch in grapheme:
                if _is_ignorable(ch):
                    continue
                glyph = self._cmap.get(ord(ch))
                if glyph is None:
                    has_missing = True
                    width += 1.0 if unicodedata.east_asian_width(ch) in {"W", "F"} else 0.6
                else:
                    try:
                        width += float(self._hmtx[glyph][0]) / self._upem
                    except (KeyError, IndexError, TypeError):
                        width += 1.0
            if has_missing and len(grapheme) > 1:
                # An unsupported emoji/RI/modifier cluster is one fallback
                # glyph, not one fallback advance per component code point.
                width = 1.0
            if len(grapheme) > 256:
                return width
            self._cache_put(self._graphemes, grapheme, width, self.max_grapheme_entries)
            return width

    def _measure(
        self,
        profile: FontProfile,
        text: str,
        font_size: float,
        letter_spacing: float,
    ) -> TextMeasurement:
        if not math.isfinite(font_size) or font_size <= 0:
            raise ValueError("font_size must be finite and positive")
        if not math.isfinite(letter_spacing):
            raise ValueError("letter_spacing must be finite")
        _validate_text_bound(text)
        clusters = tuple(iter_graphemes(text))
        cacheable = (
            len(clusters) <= MAX_CACHED_TEXT_GRAPHEMES
            and len(text) <= MAX_CACHED_TEXT_CODE_POINTS
        )
        key = (text, font_size, letter_spacing)
        with self._lock:
            if cacheable:
                cached = self._cache_get(self._measurements, key)
                if cached is not None:
                    self._hits += 1
                    result = cached
                else:
                    self._misses += 1
                    result = None
            else:
                result = None
            if result is None:
                width = sum(self._advance_em(g) for g in clusters) * font_size
                width += max(0, len(clusters) - 1) * letter_spacing
                if not math.isfinite(width) or width < 0:
                    raise ValueError("measured width must be finite and non-negative")
                result = TextMeasurement(
                    width=round(width, 6),
                    font_size=font_size,
                    letter_spacing=letter_spacing,
                )
                if cacheable:
                    self._cache_put(self._measurements, key, result, self.max_measure_entries)
        missing = profile.missing_glyphs(text)
        reasons = list(profile.fallback_reasons)
        if missing:
            reasons.append("MISSING_GLYPHS")
        return TextMeasurement(
            width=result.width,
            font_size=font_size,
            letter_spacing=letter_spacing,
            missing_glyphs=missing,
            fallback_used=profile.fallback_used or bool(missing),
            fallback_reasons=tuple(reasons),
        )

    def clear_cache(self) -> None:
        with self._lock:
            self._profiles.clear()
            self._measurements.clear()
            self._graphemes.clear()
            self._hits = 0
            self._misses = 0

    def cache_info(self) -> dict[str, int]:
        with self._lock:
            return {
                "profiles": len(self._profiles),
                "profile_limit": self.max_profile_entries,
                "measurements": len(self._measurements),
                "measurement_limit": self.max_measure_entries,
                "graphemes": len(self._graphemes),
                "grapheme_limit": self.max_grapheme_entries,
                "hits": self._hits,
                "misses": self._misses,
            }


_DEFAULT_AUTHORITY = FontMetricsAuthority()


def get_bundled_font_profile(
    *, weight: str = "normal", style: str = "normal",
) -> FontProfile:
    """Process-wide pinned profile with fixed LRU bounds and no path input."""
    return _DEFAULT_AUTHORITY.profile(weight=weight, style=style)


__all__ = [
    "BUNDLED_FONT_ID",
    "BUNDLED_FONT_FAMILY",
    "BUNDLED_FONT_PATH",
    "EXPECTED_FONT_SHA256",
    "MAX_CACHED_TEXT_GRAPHEMES",
    "MAX_CACHED_TEXT_CODE_POINTS",
    "MAX_FONT_BYTES",
    "MAX_MEASURE_CODE_POINTS",
    "MAX_MISSING_GLYPHS",
    "FontMetricsAuthority",
    "FontProfile",
    "FontResourceError",
    "TextMeasurement",
    "get_bundled_font_profile",
    "iter_graphemes",
]
