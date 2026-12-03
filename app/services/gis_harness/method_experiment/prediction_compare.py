"""Windowed comparison of two verified prediction products.

The comparison is strictly ``prediction A - prediction B`` on the intersection
of the two prediction rasters' own valid masks.  Companion valid-domain and
variance rasters are deliberately never read as prediction values.
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping, Optional, Tuple, Union

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pyproj import CRS
from rasterio.transform import Affine
from rasterio.windows import Window

from app.lib.artifacts import atomic_output
from app.lib.cancellation import OperationCancelled
from app.services.gis_harness.analysis_workflows.contracts import canonical_json
from app.services.gis_harness.method_experiment.prediction import (
    PredictionProduct,
    RasterProductArtifact,
    RasterStats,
)
from app.services.session_data import session_data_manager

logger = logging.getLogger(__name__)

PREDICTION_COMPARE_SCHEMA_VERSION = 1
COMPARE_NODATA = math.nan
COMPARE_WINDOW_SIDE = 256
COMPARE_MAX_REPORTED_WINDOWS = 256
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_UNKNOWN_UNITS = {"", "unknown", "value_unit"}


class PredictionCompareError(RuntimeError):
    """Typed fail-closed comparison error."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.detail} [{self.code}]" if self.detail else self.code)


PREDICTION_COMPARE_INVALID_INPUT = "PREDICTION_COMPARE_INVALID_INPUT"
PREDICTION_COMPARE_NOT_PREDICTION = "PREDICTION_COMPARE_NOT_PREDICTION"
PREDICTION_COMPARE_GRID_MISMATCH = "PREDICTION_COMPARE_GRID_MISMATCH"
PREDICTION_COMPARE_UNIT_MISMATCH = "PREDICTION_COMPARE_UNIT_MISMATCH"
PREDICTION_COMPARE_UNIT_UNAVAILABLE = "PREDICTION_COMPARE_UNIT_UNAVAILABLE"
PREDICTION_COMPARE_SOURCE_UNAVAILABLE = "PREDICTION_COMPARE_SOURCE_UNAVAILABLE"
PREDICTION_COMPARE_READ_FAILED = "PREDICTION_COMPARE_READ_FAILED"
PREDICTION_COMPARE_MATERIALIZATION_FAILED = "PREDICTION_COMPARE_MATERIALIZATION_FAILED"
PREDICTION_COMPARE_VERIFICATION_FAILED = "PREDICTION_COMPARE_VERIFICATION_FAILED"
PREDICTION_COMPARE_CANCELLED = "PREDICTION_COMPARE_CANCELLED"
PREDICTION_COMPARE_REF_FAILED = "PREDICTION_COMPARE_REF_FAILED"


class CompareGridIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    crs: str
    transform: Tuple[float, float, float, float, float, float]
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class CompareWindowSummary(BaseModel):
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    valid_overlap: int = Field(ge=0)
    nodata_count: int = Field(ge=0)
    sum_abs: float = Field(ge=0)
    sum_squared: float = Field(ge=0)
    max_abs: Optional[float] = Field(default=None, ge=0)
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    mean: Optional[float] = None


class ComparisonSummary(BaseModel):
    valid_overlap: int = Field(ge=0)
    nodata_count: int = Field(ge=0)
    nodata_a: int = Field(ge=0)
    nodata_b: int = Field(ge=0)
    nodata_either: int = Field(ge=0)
    mae: Optional[float] = Field(default=None, ge=0)
    rmse: Optional[float] = Field(default=None, ge=0)
    max_abs: Optional[float] = Field(default=None, ge=0)
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    mean: Optional[float] = None


class DifferenceRasterArtifact(BaseModel):
    role: Literal["difference"] = "difference"
    ref: str
    path: str
    sha256: str
    byte_size: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    crs: str
    transform: Tuple[float, float, float, float, float, float]
    dtype: str
    nodata: float
    band_count: Literal[1] = 1
    stats: RasterStats
    ledger_registered: bool = False
    band_description: str = ""


class PredictionComparison(BaseModel):
    """Bounded receipt for a materialized A-minus-B prediction comparison."""

    schema_version: int = PREDICTION_COMPARE_SCHEMA_VERSION
    input_a_ref: str
    input_b_ref: str
    input_a_fingerprint: str
    input_b_fingerprint: str
    input_a_method: str
    input_b_method: str
    value_unit: str
    unit_compatibility: str
    grid: CompareGridIdentity
    difference: DifferenceRasterArtifact
    summary: ComparisonSummary
    window_count: int = Field(ge=0)
    windows: Tuple[CompareWindowSummary, ...] = ()
    windows_truncated: bool = False
    valid_domain_applied: Tuple[bool, bool] = (False, False)
    note: str = "difference = method A minus method B; variance rasters are not compared as predictions"
    fingerprint: str = ""

    @model_validator(mode="after")
    def _bounded(self) -> "PredictionComparison":
        if len(self.windows) > COMPARE_MAX_REPORTED_WINDOWS:
            raise PredictionCompareError(
                PREDICTION_COMPARE_INVALID_INPUT, "too many reported comparison windows"
            )
        return self

    def model_post_init(self, __context: Any) -> None:
        if not self.fingerprint:
            payload = {
                "input_a_fingerprint": self.input_a_fingerprint,
                "input_b_fingerprint": self.input_b_fingerprint,
                "grid": self.grid.model_dump(mode="json"),
                "difference_sha256": self.difference.sha256,
                "summary": self.summary.model_dump(mode="json"),
                "value_unit": self.value_unit,
            }
            object.__setattr__(
                self,
                "fingerprint",
                hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest(),
            )


@dataclass
class _CompareInput:
    artifact: RasterProductArtifact
    product: Optional[PredictionProduct]
    value_unit: str
    fingerprint: str
    method: str
    valid_domain: Optional[RasterProductArtifact] = None


def _cancel_requested(cancel_token: Any) -> bool:
    if cancel_token is None:
        return False
    if isinstance(cancel_token, bool):
        return cancel_token
    cancelled = getattr(cancel_token, "cancelled", None)
    if isinstance(cancelled, bool):
        return cancelled
    is_set = getattr(cancel_token, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    if callable(cancel_token):
        return bool(cancel_token())
    return False


def _check_cancel(cancel_token: Any) -> None:
    if _cancel_requested(cancel_token):
        raise OperationCancelled(str(getattr(cancel_token, "reason", None) or "cancelled"))


def _coerce_input(value: Union[PredictionProduct, RasterProductArtifact]) -> _CompareInput:
    if isinstance(value, PredictionProduct):
        artifact = value.prediction
        if artifact.role != "prediction":
            raise PredictionCompareError(
                PREDICTION_COMPARE_NOT_PREDICTION,
                "PredictionProduct.prediction must have role='prediction'",
            )
        return _CompareInput(
            artifact=artifact,
            product=value,
            value_unit=str(value.plan.value_unit or "unknown"),
            fingerprint=str(value.fingerprint or ""),
            method=str(value.plan.method or "unknown"),
            valid_domain=value.valid_domain,
        )
    if isinstance(value, RasterProductArtifact):
        if value.role != "prediction":
            raise PredictionCompareError(
                PREDICTION_COMPARE_NOT_PREDICTION,
                f"artifact role {value.role!r} is not a prediction",
            )
        return _CompareInput(
            artifact=value,
            product=None,
            value_unit=str(getattr(value, "value_unit", "unknown") or "unknown"),
            fingerprint=str(value.sha256),
            method=str(getattr(value, "method", "unknown") or "unknown"),
        )
    raise PredictionCompareError(
        PREDICTION_COMPARE_INVALID_INPUT,
        "inputs must be PredictionProduct or prediction RasterProductArtifact objects",
    )


def _normalized_unit(unit: str) -> str:
    return str(unit or "").strip().lower()


def _compatible_units(a: _CompareInput, b: _CompareInput) -> tuple[str, str]:
    ua, ub = _normalized_unit(a.value_unit), _normalized_unit(b.value_unit)
    if ua not in _UNKNOWN_UNITS and ub not in _UNKNOWN_UNITS:
        if ua != ub:
            raise PredictionCompareError(
                PREDICTION_COMPARE_UNIT_MISMATCH,
                f"prediction value units differ: {a.value_unit!r} vs {b.value_unit!r}",
            )
        return ua, "declared_equal"
    if ua in _UNKNOWN_UNITS and ub in _UNKNOWN_UNITS:
        return "unknown", "undeclared_artifact_pair"
    raise PredictionCompareError(
        PREDICTION_COMPARE_UNIT_UNAVAILABLE,
        "cannot compare a declared value unit with an undeclared artifact unit",
    )


def _grid_identity(a: RasterProductArtifact, b: RasterProductArtifact) -> CompareGridIdentity:
    try:
        crs_a = CRS.from_user_input(a.crs).to_string()
        crs_b = CRS.from_user_input(b.crs).to_string()
    except Exception as exc:
        raise PredictionCompareError(PREDICTION_COMPARE_INVALID_INPUT, "invalid raster CRS") from exc
    transform_a = tuple(float(v) for v in a.transform)
    transform_b = tuple(float(v) for v in b.transform)
    if (
        crs_a != crs_b
        or transform_a != transform_b
        or int(a.width) != int(b.width)
        or int(a.height) != int(b.height)
    ):
        raise PredictionCompareError(
            PREDICTION_COMPARE_GRID_MISMATCH,
            "prediction rasters must have identical CRS, transform, width and height",
        )
    return CompareGridIdentity(
        crs=crs_a,
        transform=transform_a,  # type: ignore[arg-type]
        width=int(a.width),
        height=int(a.height),
    )


async def _verify_owned_ref(
    session_id: str,
    artifact: RasterProductArtifact,
    owner_token: Optional[str],
    trusted_dispatch: bool,
) -> None:
    if not artifact.ref:
        return
    if trusted_dispatch:
        payload = await session_data_manager.get(session_id, artifact.ref)
    else:
        result = await session_data_manager.get_ref_data(
            session_id, artifact.ref, owner_token
        )
        payload = result.data if result.success else None
    if not isinstance(payload, Mapping):
        raise PredictionCompareError(
            PREDICTION_COMPARE_SOURCE_UNAVAILABLE,
            f"prediction ref is unavailable: {artifact.ref}",
        )
    path = payload.get("file_path") or payload.get("path")
    if str(path or "") != str(artifact.path):
        raise PredictionCompareError(
            PREDICTION_COMPARE_SOURCE_UNAVAILABLE,
            "prediction ref does not resolve to the verified artifact path",
        )


async def _load_valid_domain(
    session_id: str,
    value: _CompareInput,
    owner_token: Optional[str],
    trusted_dispatch: bool,
) -> Optional[RasterProductArtifact]:
    if value.valid_domain is not None:
        await _verify_owned_ref(session_id, value.valid_domain, owner_token, trusted_dispatch)
        return value.valid_domain
    ref = value.artifact.valid_domain_ref
    if not ref:
        return None
    if trusted_dispatch:
        payload = await session_data_manager.get(session_id, ref)
    else:
        result = await session_data_manager.get_ref_data(session_id, ref, owner_token)
        payload = result.data if result.success else None
    if not isinstance(payload, Mapping) or payload.get("prediction_role") != "valid_domain":
        raise PredictionCompareError(
            PREDICTION_COMPARE_SOURCE_UNAVAILABLE,
            "prediction valid-domain companion is unavailable",
        )
    path = payload.get("file_path") or payload.get("path")
    artifact = RasterProductArtifact(
        role="valid_domain",
        ref=str(ref),
        path=str(path or ""),
        sha256=str(payload.get("revision") or ""),
        byte_size=int(payload.get("byte_size") or 0),
        width=int(payload.get("width") or value.artifact.width),
        height=int(payload.get("height") or value.artifact.height),
        crs=str(payload.get("crs") or value.artifact.crs),
        transform=tuple(float(v) for v in payload.get("transform") or value.artifact.transform),
        dtype=str(payload.get("dtype") or "uint8"),
        nodata=float(payload.get("nodata") or 0.0),
        stats=RasterStats(valid_count=0, nodata_count=0),
    )
    await _verify_owned_ref(session_id, artifact, owner_token, trusted_dispatch)
    return artifact


def _open_verified(path: Path, artifact: RasterProductArtifact) -> Any:
    import rasterio

    if not path.is_file():
        raise PredictionCompareError(
            PREDICTION_COMPARE_SOURCE_UNAVAILABLE, "prediction raster not found"
        )
    try:
        src = rasterio.open(path)
    except Exception as exc:
        raise PredictionCompareError(
            PREDICTION_COMPARE_READ_FAILED, f"{type(exc).__name__}: {exc}"
        ) from exc
    try:
        if src.count != 1 or src.width != int(artifact.width) or src.height != int(artifact.height):
            raise PredictionCompareError(PREDICTION_COMPARE_READ_FAILED, "raster shape mismatch")
        if src.crs is None or src.crs.to_string() != CRS.from_user_input(artifact.crs).to_string():
            raise PredictionCompareError(PREDICTION_COMPARE_READ_FAILED, "raster CRS mismatch")
        if src.transform != Affine(*artifact.transform):
            raise PredictionCompareError(PREDICTION_COMPARE_READ_FAILED, "raster transform mismatch")
        if src.nodata is None or float(src.nodata) != float(artifact.nodata):
            raise PredictionCompareError(PREDICTION_COMPARE_READ_FAILED, "raster nodata mismatch")
        if str(src.dtypes[0]) != str(artifact.dtype):
            raise PredictionCompareError(PREDICTION_COMPARE_READ_FAILED, "raster dtype mismatch")
    except Exception:
        src.close()
        raise
    return src


def _valid_domain_mask(src: Any, window: Window) -> np.ndarray:
    data = src.read(1, window=window, masked=True)
    raw = np.ma.getdata(data)
    return (~np.ma.getmaskarray(data)) & (raw == 1)


def _valid_prediction_mask(src: Any, window: Window) -> tuple[np.ndarray, np.ndarray]:
    data = src.read(1, window=window, masked=True)
    raw = np.ma.getdata(data)
    mask = np.ma.getmaskarray(data)
    valid = (~mask) & np.isfinite(raw)
    if src.nodata is not None:
        valid &= raw != float(src.nodata)
    return raw.astype(np.float64), valid


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _raster_dir(session_id: str) -> Path:
    if not _SESSION_RE.fullmatch(session_id):
        raise PredictionCompareError(PREDICTION_COMPARE_INVALID_INPUT, "invalid session_id")
    from app.core.config import settings

    return Path(str(settings.DATA_DIR)) / session_id / "raster"


def _verify_difference(
    path: Path,
    *,
    grid: CompareGridIdentity,
    expected_valid: int,
    cancel_token: Any,
) -> RasterStats:
    import rasterio

    _check_cancel(cancel_token)
    count = 0
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    total = 0.0
    total_sq = 0.0
    try:
        with rasterio.open(path) as src:
            if src.count != 1 or src.width != grid.width or src.height != grid.height:
                raise PredictionCompareError(
                    PREDICTION_COMPARE_VERIFICATION_FAILED, "difference shape mismatch"
                )
            if src.crs is None or src.crs.to_string() != grid.crs:
                raise PredictionCompareError(
                    PREDICTION_COMPARE_VERIFICATION_FAILED, "difference CRS mismatch"
                )
            if src.transform != Affine(*grid.transform):
                raise PredictionCompareError(
                    PREDICTION_COMPARE_VERIFICATION_FAILED, "difference transform mismatch"
                )
            if src.nodata is None or not math.isnan(float(src.nodata)):
                raise PredictionCompareError(
                    PREDICTION_COMPARE_VERIFICATION_FAILED, "difference nodata mismatch"
                )
            if str(src.dtypes[0]) != "float64":
                raise PredictionCompareError(
                    PREDICTION_COMPARE_VERIFICATION_FAILED, "difference dtype mismatch"
                )
            for row in range(0, grid.height, COMPARE_WINDOW_SIDE):
                for col in range(0, grid.width, COMPARE_WINDOW_SIDE):
                    _check_cancel(cancel_token)
                    win = Window(
                        col,
                        row,
                        min(COMPARE_WINDOW_SIDE, grid.width - col),
                        min(COMPARE_WINDOW_SIDE, grid.height - row),
                    )
                    raw, valid = _valid_prediction_mask(src, win)
                    values = raw[valid]
                    if values.size:
                        count += int(values.size)
                        minimum = float(values.min()) if minimum is None else min(minimum, float(values.min()))
                        maximum = float(values.max()) if maximum is None else max(maximum, float(values.max()))
                        total += float(values.sum())
                        total_sq += float(np.square(values).sum())
    except PredictionCompareError:
        raise
    except OperationCancelled:
        raise
    except Exception as exc:
        raise PredictionCompareError(
            PREDICTION_COMPARE_VERIFICATION_FAILED, f"{type(exc).__name__}: {exc}"
        ) from exc
    if count != expected_valid:
        raise PredictionCompareError(
            PREDICTION_COMPARE_VERIFICATION_FAILED,
            f"difference valid count {count} does not match overlap {expected_valid}",
        )
    return RasterStats(
        valid_count=count,
        nodata_count=grid.width * grid.height - count,
        minimum=minimum,
        maximum=maximum,
        mean=total / count if count else None,
        stddev=math.sqrt(max(total_sq / count - (total / count) ** 2, 0.0)) if count else None,
    )


async def _store_numeric_ref(
    session_id: str,
    artifact: DifferenceRasterArtifact,
    grid: CompareGridIdentity,
    fingerprint: str,
) -> str:
    payload = {
        "kind": "numeric_raster",
        "type": "numeric_raster",
        "file_path": artifact.path,
        "content_revision": artifact.sha256,
        "revision": artifact.sha256,
        "width": artifact.width,
        "height": artifact.height,
        "crs": artifact.crs,
        "transform": list(artifact.transform),
        "nodata": artifact.nodata,
        "band_count": 1,
        "dtype": artifact.dtype,
        "prediction_role": "difference",
        "comparison_fingerprint": fingerprint,
        "difference_convention": "method_a_minus_method_b",
    }
    try:
        return str(await session_data_manager.store(session_id, payload, prefix="raster"))
    except Exception as exc:
        raise PredictionCompareError(
            PREDICTION_COMPARE_REF_FAILED, f"{type(exc).__name__}: {exc}"
        ) from exc


async def _register_ledger(
    session_id: str,
    artifact: DifferenceRasterArtifact,
    *,
    input_a: _CompareInput,
    input_b: _CompareInput,
    fingerprint: str,
) -> bool:
    try:
        from app.services.artifact_registry import register_artifact

        record = await register_artifact(
            session_id,
            artifact_id=artifact.ref,
            artifact_type="raster_surface",
            producer_capability="spatial_interpolation.comparison",
            producer_tool="prediction_compare",
            inputs=[input_a.artifact.ref, input_b.artifact.ref],
            descriptor={
                "width": artifact.width,
                "height": artifact.height,
                "crs": artifact.crs,
                "transform": list(artifact.transform),
                "dtype": artifact.dtype,
                "nodata": artifact.nodata,
                "band_count": 1,
            },
            metadata={
                "prediction_role": "difference",
                "comparison_fingerprint": fingerprint,
                "content_sha256": artifact.sha256,
                "byte_size": artifact.byte_size,
                "valid_overlap": artifact.stats.valid_count,
                "difference_convention": "method_a_minus_method_b",
            },
        )
        return record is not None
    except Exception:
        logger.warning("prediction comparison ledger registration skipped", exc_info=True)
        return False


async def compare_prediction_products(
    session_id: str,
    product_a: Union[PredictionProduct, RasterProductArtifact],
    product_b: Union[PredictionProduct, RasterProductArtifact],
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
    cancel_token: Any = None,
) -> PredictionComparison:
    """Materialize ``prediction A - prediction B`` over valid prediction overlap."""
    cleanup_path: Optional[Path] = None
    try:
        _check_cancel(cancel_token)
        input_a = _coerce_input(product_a)
        input_b = _coerce_input(product_b)
        value_unit, unit_compatibility = _compatible_units(input_a, input_b)
        grid = _grid_identity(input_a.artifact, input_b.artifact)
        await _verify_owned_ref(
            session_id, input_a.artifact, owner_token, trusted_dispatch
        )
        await _verify_owned_ref(
            session_id, input_b.artifact, owner_token, trusted_dispatch
        )
        input_a.valid_domain = await _load_valid_domain(
            session_id, input_a, owner_token, trusted_dispatch
        )
        input_b.valid_domain = await _load_valid_domain(
            session_id, input_b, owner_token, trusted_dispatch
        )
        if input_a.valid_domain is not None:
            _grid_identity(input_a.artifact, input_a.valid_domain)
        if input_b.valid_domain is not None:
            _grid_identity(input_b.artifact, input_b.valid_domain)

        raster_dir = _raster_dir(session_id)
        raster_dir.mkdir(parents=True, exist_ok=True)
        stem = (
            f"prediction-diff-{input_a.fingerprint[:12]}-"
            f"{input_b.fingerprint[:12]}-{uuid.uuid4().hex[:8]}"
        )
        final_path = raster_dir / f"{stem}.tif"
        profile = {
            "driver": "GTiff",
            "width": grid.width,
            "height": grid.height,
            "count": 1,
            "dtype": "float64",
            "crs": grid.crs,
            "transform": Affine(*grid.transform),
            "nodata": COMPARE_NODATA,
            "tiled": True,
            "blockxsize": 256,
            "blockysize": 256,
            "compress": "deflate",
            "predictor": 2,
            "BIGTIFF": "IF_SAFER",
        }
        total_valid = 0
        nodata_a = 0
        nodata_b = 0
        nodata_either = 0
        sum_abs = 0.0
        sum_sq = 0.0
        sum_values = 0.0
        minimum: Optional[float] = None
        maximum: Optional[float] = None
        window_count = 0
        windows: list[CompareWindowSummary] = []
        windows_truncated = False
        try:
            import rasterio

            domain_a_ctx = (
                _open_verified(Path(input_a.valid_domain.path), input_a.valid_domain)
                if input_a.valid_domain is not None else nullcontext(None)
            )
            domain_b_ctx = (
                _open_verified(Path(input_b.valid_domain.path), input_b.valid_domain)
                if input_b.valid_domain is not None else nullcontext(None)
            )
            with _open_verified(Path(input_a.artifact.path), input_a.artifact) as src_a, \
                    _open_verified(Path(input_b.artifact.path), input_b.artifact) as src_b, \
                    domain_a_ctx as domain_a, domain_b_ctx as domain_b:
                with atomic_output(
                    str(final_path),
                    should_abort=lambda: _cancel_requested(cancel_token),
                    suffix=".tif",
                ) as tmp_path:
                    with rasterio.open(tmp_path, "w", **profile) as dst:
                        dst.set_band_description(1, "prediction difference (method A minus method B)")
                        dst.update_tags(
                            PREDICTION_COMPARE_CONVENTION="method_a_minus_method_b",
                            PREDICTION_COMPARE_INPUT_A=input_a.fingerprint,
                            PREDICTION_COMPARE_INPUT_B=input_b.fingerprint,
                            PREDICTION_COMPARE_VALUE_UNIT=value_unit,
                        )
                        for row in range(0, grid.height, COMPARE_WINDOW_SIDE):
                            for col in range(0, grid.width, COMPARE_WINDOW_SIDE):
                                _check_cancel(cancel_token)
                                win = Window(
                                    col,
                                    row,
                                    min(COMPARE_WINDOW_SIDE, grid.width - col),
                                    min(COMPARE_WINDOW_SIDE, grid.height - row),
                                )
                                raw_a, valid_a = _valid_prediction_mask(src_a, win)
                                raw_b, valid_b = _valid_prediction_mask(src_b, win)
                                if domain_a is not None:
                                    valid_a &= _valid_domain_mask(domain_a, win)
                                if domain_b is not None:
                                    valid_b &= _valid_domain_mask(domain_b, win)
                                overlap = valid_a & valid_b
                                either_nodata = ~(valid_a & valid_b)
                                diff = raw_a - raw_b
                                values = diff[overlap]
                                out = np.full(overlap.shape, COMPARE_NODATA, dtype=np.float64)
                                out[overlap] = values
                                dst.write(out, 1, window=win)

                                n_valid = int(values.size)
                                n_pixels = int(overlap.size)
                                n_a = int((~valid_a).sum())
                                n_b = int((~valid_b).sum())
                                total_valid += n_valid
                                nodata_a += n_a
                                nodata_b += n_b
                                nodata_either += int(either_nodata.sum())
                                w_abs = 0.0
                                w_sq = 0.0
                                w_max: Optional[float] = None
                                w_min: Optional[float] = None
                                w_max_abs: Optional[float] = None
                                if values.size:
                                    w_abs = float(np.abs(values).sum())
                                    w_sq = float(np.square(values).sum())
                                    w_min = float(values.min())
                                    w_max = float(values.max())
                                    w_max_abs = float(np.abs(values).max())
                                    sum_abs += w_abs
                                    sum_sq += w_sq
                                    sum_values += float(values.sum())
                                    minimum = w_min if minimum is None else min(minimum, w_min)
                                    maximum = w_max if maximum is None else max(maximum, w_max)
                                window_count += 1
                                if len(windows) < COMPARE_MAX_REPORTED_WINDOWS:
                                    windows.append(CompareWindowSummary(
                                        row=int(row),
                                        col=int(col),
                                        width=int(win.width),
                                        height=int(win.height),
                                        valid_overlap=n_valid,
                                        nodata_count=n_pixels - n_valid,
                                        sum_abs=w_abs,
                                        sum_squared=w_sq,
                                        max_abs=w_max_abs,
                                        minimum=w_min,
                                        maximum=w_max,
                                        mean=float(values.mean()) if values.size else None,
                                    ))
                                else:
                                    windows_truncated = True
        except OperationCancelled:
            raise
        except PredictionCompareError:
            raise
        except Exception as exc:
            if _cancel_requested(cancel_token):
                raise OperationCancelled(str(getattr(cancel_token, "reason", "") or "cancelled")) from exc
            raise PredictionCompareError(
                PREDICTION_COMPARE_MATERIALIZATION_FAILED,
                f"{type(exc).__name__}: {exc}",
            ) from exc

        cleanup_path = final_path
        _check_cancel(cancel_token)
        stats = _verify_difference(
            final_path,
            grid=grid,
            expected_valid=total_valid,
            cancel_token=cancel_token,
        )
        artifact = DifferenceRasterArtifact(
            ref="",
            path=str(final_path),
            sha256=_sha256_file(final_path),
            byte_size=int(final_path.stat().st_size),
            width=grid.width,
            height=grid.height,
            crs=grid.crs,
            transform=grid.transform,
            dtype="float64",
            nodata=COMPARE_NODATA,
            stats=stats,
            band_description="prediction difference (method A minus method B)",
        )
        fingerprint_payload = {
            "input_a": input_a.fingerprint,
            "input_b": input_b.fingerprint,
            "grid": grid.model_dump(mode="json"),
            "difference_sha256": artifact.sha256,
            "value_unit": value_unit,
        }
        fingerprint = hashlib.sha256(
            canonical_json(fingerprint_payload).encode("utf-8")
        ).hexdigest()
        created_ref = ""
        try:
            artifact.ref = await _store_numeric_ref(
                session_id, artifact, grid, fingerprint
            )
            created_ref = artifact.ref
            artifact.ledger_registered = await _register_ledger(
                session_id,
                artifact,
                input_a=input_a,
                input_b=input_b,
                fingerprint=fingerprint,
            )
            _check_cancel(cancel_token)
        except BaseException:
            final_path.unlink(missing_ok=True)
            if created_ref:
                try:
                    await session_data_manager.delete_ref(session_id, created_ref)
                except Exception:
                    logger.debug("prediction comparison ref cleanup failed", exc_info=True)
            raise

        total_pixels = grid.width * grid.height
        summary = ComparisonSummary(
            valid_overlap=total_valid,
            nodata_count=total_pixels - total_valid,
            nodata_a=nodata_a,
            nodata_b=nodata_b,
            nodata_either=nodata_either,
            mae=sum_abs / total_valid if total_valid else None,
            rmse=math.sqrt(sum_sq / total_valid) if total_valid else None,
            max_abs=max(abs(minimum), abs(maximum)) if total_valid and minimum is not None and maximum is not None else None,
            minimum=minimum,
            maximum=maximum,
            mean=sum_values / total_valid if total_valid else None,
        )
        return PredictionComparison(
            input_a_ref=input_a.artifact.ref,
            input_b_ref=input_b.artifact.ref,
            input_a_fingerprint=input_a.fingerprint,
            input_b_fingerprint=input_b.fingerprint,
            input_a_method=input_a.method,
            input_b_method=input_b.method,
            value_unit=value_unit,
            unit_compatibility=unit_compatibility,
            grid=grid,
            difference=artifact,
            summary=summary,
            window_count=window_count,
            windows=tuple(windows),
            windows_truncated=windows_truncated,
            valid_domain_applied=(
                input_a.valid_domain is not None,
                input_b.valid_domain is not None,
            ),
            fingerprint=fingerprint,
        )
    except PredictionCompareError:
        if cleanup_path is not None:
            cleanup_path.unlink(missing_ok=True)
        raise
    except OperationCancelled as exc:
        if cleanup_path is not None:
            cleanup_path.unlink(missing_ok=True)
        raise PredictionCompareError(PREDICTION_COMPARE_CANCELLED, str(exc)) from exc
    except Exception as exc:
        if cleanup_path is not None:
            cleanup_path.unlink(missing_ok=True)
        raise PredictionCompareError(
            PREDICTION_COMPARE_MATERIALIZATION_FAILED,
            f"{type(exc).__name__}: {exc}",
        ) from exc


__all__ = [
    "PredictionCompareError",
    "CompareGridIdentity",
    "CompareWindowSummary",
    "ComparisonSummary",
    "DifferenceRasterArtifact",
    "PredictionComparison",
    "compare_prediction_products",
]
