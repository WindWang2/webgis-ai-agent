"""Adopted interpolation experiment -> deterministic georeferenced prediction product.

This module is deliberately additive: it consumes the existing method-experiment
state/plan and the existing ``geo_analysis`` numerical kernels, then publishes
real tiled GeoTIFF artifacts through the session raster/ref/ledger seams.  It
does not register tools, mutate experiment state, or introduce a scheduler.

Grid contract
-------------
``PredictionGrid`` uses an upper-left transform origin and **pixel centres** at
``(col + 0.5, row + 0.5)``.  Resolution-sized grids cover the requested bbox by
rounding width/height up; dimension-sized grids fit the bbox exactly.  The
companion valid-domain raster is uint8 with ``1=valid/in-domain`` and
``0=nodata/out-of-domain``.  Predictions outside the sample bbox are retained
when the method defines them, but the companion mask marks them out-of-domain.
TIN has no prediction outside its convex hull, so those cells are nodata in both
the prediction and mask rasters.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Literal, Mapping, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pyproj import CRS, Transformer
from rasterio.transform import Affine, from_origin
from rasterio.windows import Window

from app.lib.artifacts import atomic_output
from app.lib.cancellation import OperationCancelled
from app.lib.geo_analysis.interpolation import _parse_point_values, _pick_metric_crs
from app.services.gis_harness.analysis_workflows.contracts import canonical_json
from app.services.gis_harness.method_experiment.plan import MethodExperimentPlan
from app.services.gis_harness.method_experiment.runner import trial_content_fingerprint
from app.services.gis_harness.method_experiment.state import ExperimentRunState
from app.services.session_data import session_data_manager

logger = logging.getLogger(__name__)

PREDICTION_SCHEMA_VERSION = 1
DEFAULT_MAX_CELLS = 1_000_000
HARD_MAX_CELLS = 10_000_000
DEFAULT_NODATA = -9999.0
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_METHODS = ("idw", "ordinary_kriging", "rbf", "tin", "trend")


class PredictionError(RuntimeError):
    """Typed fail-closed prediction error with a stable ``PREDICTION_*`` code."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.detail} [{self.code}]" if self.detail else self.code)


PREDICTION_INVALID_GRID = "PREDICTION_INVALID_GRID"
PREDICTION_GRID_BUDGET_EXCEEDED = "PREDICTION_GRID_BUDGET_EXCEEDED"
PREDICTION_EXPERIMENT_NOT_FOUND = "PREDICTION_EXPERIMENT_NOT_FOUND"
PREDICTION_STALE_PLAN = "PREDICTION_STALE_PLAN"
PREDICTION_TRIAL_NOT_FOUND = "PREDICTION_TRIAL_NOT_FOUND"
PREDICTION_TRIAL_NOT_COMPLETED = "PREDICTION_TRIAL_NOT_COMPLETED"
PREDICTION_STALE_TRIAL = "PREDICTION_STALE_TRIAL"
PREDICTION_ADOPTION_REQUIRED = "PREDICTION_ADOPTION_REQUIRED"
PREDICTION_ADOPTION_MISMATCH = "PREDICTION_ADOPTION_MISMATCH"
PREDICTION_UNSUPPORTED_METHOD = "PREDICTION_UNSUPPORTED_METHOD"
PREDICTION_SOURCE_UNAVAILABLE = "PREDICTION_SOURCE_UNAVAILABLE"
PREDICTION_STALE_SOURCE = "PREDICTION_STALE_SOURCE"
PREDICTION_INVALID_SOURCE = "PREDICTION_INVALID_SOURCE"
PREDICTION_SAMPLE_BUDGET_EXCEEDED = "PREDICTION_SAMPLE_BUDGET_EXCEEDED"
PREDICTION_COMPUTATION_FAILED = "PREDICTION_COMPUTATION_FAILED"
PREDICTION_CANCELLED = "PREDICTION_CANCELLED"
PREDICTION_MATERIALIZATION_FAILED = "PREDICTION_MATERIALIZATION_FAILED"
PREDICTION_VERIFICATION_FAILED = "PREDICTION_VERIFICATION_FAILED"
PREDICTION_REF_FAILED = "PREDICTION_REF_FAILED"
PREDICTION_VALIDATION_UNAVAILABLE = "PREDICTION_VALIDATION_UNAVAILABLE"
PREDICTION_VALIDATION_SCHEME_UNSUPPORTED = "PREDICTION_VALIDATION_SCHEME_UNSUPPORTED"
PREDICTION_VALIDATION_UNSUPPORTED = "PREDICTION_VALIDATION_UNSUPPORTED"
PREDICTION_VALIDATION_FAILED = "PREDICTION_VALIDATION_FAILED"
PREDICTION_RESIDUAL_STORE_FAILED = "PREDICTION_RESIDUAL_STORE_FAILED"


class PredictionGrid(BaseModel):
    """Bounded deterministic output grid.

    Supply either ``resolution_x`` + ``resolution_y`` or ``width`` + ``height``.
    The other pair is derived and written back, so the serialized grid is
    unambiguous.  ``bbox`` is ``(xmin, ymin, xmax, ymax)`` in ``crs``.
    """

    model_config = ConfigDict(frozen=True)

    schema_version: int = PREDICTION_SCHEMA_VERSION
    bbox: Tuple[float, float, float, float]
    crs: str = Field(min_length=1, max_length=128)
    resolution_x: Optional[float] = None
    resolution_y: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    max_cells: int = DEFAULT_MAX_CELLS
    pixel_center_convention: Literal["center"] = "center"
    nodata: float = DEFAULT_NODATA

    @model_validator(mode="before")
    @classmethod
    def _validate_shape(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            raise PredictionError(PREDICTION_INVALID_GRID, "grid must be an object")
        bbox = data.get("bbox")
        if bbox is not None and (
            not isinstance(bbox, (tuple, list)) or len(bbox) != 4
        ):
            raise PredictionError(PREDICTION_INVALID_GRID, "bbox must have four numbers")
        has_res = data.get("resolution_x") is not None or data.get("resolution_y") is not None
        has_dim = data.get("width") is not None or data.get("height") is not None
        if has_res and has_dim:
            # JSON round-trips include the derived pairs.  Accept them only
            # when they agree with the bbox/resolution derivation; conflicting
            # caller-supplied pairs remain a typed rejection.
            try:
                xmin, ymin, xmax, ymax = (float(v) for v in bbox)
                rx, ry = float(data.get("resolution_x")), float(data.get("resolution_y"))
                width, height = int(data.get("width")), int(data.get("height"))
                if not all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax, rx, ry)):
                    raise ValueError
                if rx <= 0 or ry <= 0 or width <= 0 or height <= 0:
                    raise ValueError
                expected_width = int(math.ceil((xmax - xmin) / rx))
                expected_height = int(math.ceil((ymax - ymin) / ry))
                width_ok = width == expected_width or math.isclose(
                    width * rx, xmax - xmin, rel_tol=1e-12, abs_tol=1e-12
                )
                height_ok = height == expected_height or math.isclose(
                    height * ry, ymax - ymin, rel_tol=1e-12, abs_tol=1e-12
                )
                if not (width_ok and height_ok):
                    raise ValueError
            except (TypeError, ValueError, OverflowError) as exc:
                raise PredictionError(
                    PREDICTION_INVALID_GRID,
                    "resolution and dimension pairs are inconsistent",
                ) from exc
        elif not has_res and not has_dim:
            raise PredictionError(
                PREDICTION_INVALID_GRID,
                "resolution_x/resolution_y or width/height is required",
            )
        if has_res and (data.get("resolution_x") is None or data.get("resolution_y") is None):
            raise PredictionError(PREDICTION_INVALID_GRID, "both resolution axes are required")
        if has_dim and (data.get("width") is None or data.get("height") is None):
            raise PredictionError(PREDICTION_INVALID_GRID, "both width and height are required")
        if data.get("pixel_center_convention", "center") != "center":
            raise PredictionError(
                PREDICTION_INVALID_GRID,
                "only pixel_center_convention='center' is supported",
            )
        return data

    @model_validator(mode="after")
    def _derive_and_validate(self) -> "PredictionGrid":
        try:
            bbox = tuple(float(v) for v in self.bbox)
        except (TypeError, ValueError) as exc:
            raise PredictionError(PREDICTION_INVALID_GRID, "bbox values must be numeric") from exc
        if not all(math.isfinite(v) for v in bbox):
            raise PredictionError(PREDICTION_INVALID_GRID, "bbox values must be finite")
        xmin, ymin, xmax, ymax = bbox
        if xmax <= xmin or ymax <= ymin:
            raise PredictionError(PREDICTION_INVALID_GRID, "bbox must have positive width/height")
        try:
            crs = CRS.from_user_input(self.crs).to_string()
        except Exception as exc:
            raise PredictionError(PREDICTION_INVALID_GRID, f"invalid CRS: {self.crs!r}") from exc
        object.__setattr__(self, "crs", crs)
        if not math.isfinite(float(self.nodata)):
            raise PredictionError(PREDICTION_INVALID_GRID, "nodata must be finite")
        if not (1 <= int(self.max_cells) <= HARD_MAX_CELLS):
            raise PredictionError(
                PREDICTION_INVALID_GRID,
                f"max_cells must be in [1, {HARD_MAX_CELLS}]",
            )

        if self.resolution_x is not None and self.resolution_y is not None:
            rx, ry = float(self.resolution_x), float(self.resolution_y)
            if not (math.isfinite(rx) and math.isfinite(ry) and rx > 0 and ry > 0):
                raise PredictionError(PREDICTION_INVALID_GRID, "resolutions must be positive and finite")
            width = int(math.ceil((xmax - xmin) / rx))
            height = int(math.ceil((ymax - ymin) / ry))
        else:
            if int(self.width or 0) <= 0 or int(self.height or 0) <= 0:
                raise PredictionError(PREDICTION_INVALID_GRID, "width and height must be positive")
            width, height = int(self.width), int(self.height)
            rx = (xmax - xmin) / width
            ry = (ymax - ymin) / height
        cells = width * height
        if cells > int(self.max_cells):
            raise PredictionError(
                PREDICTION_GRID_BUDGET_EXCEEDED,
                f"grid has {cells} cells, exceeding max_cells={self.max_cells}",
            )
        object.__setattr__(self, "resolution_x", rx)
        object.__setattr__(self, "resolution_y", ry)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        return self

    @property
    def transform(self) -> Affine:
        """Upper-left-origin affine transform for pixel-centre sampling."""
        xmin, _ymin, _xmax, ymax = (float(v) for v in self.bbox)
        return from_origin(xmin, ymax, float(self.resolution_x), float(self.resolution_y))

    @property
    def effective_bbox(self) -> Tuple[float, float, float, float]:
        xmin, _ymin, _xmax, ymax = (float(v) for v in self.bbox)
        return (
            xmin,
            ymax - float(self.resolution_y) * int(self.height),
            xmin + float(self.resolution_x) * int(self.width),
            ymax,
        )

    def pixel_centres_xy(self) -> np.ndarray:
        """Return ``(height, width, 2)`` output-CRS pixel centres."""
        cols, rows = np.meshgrid(
            np.arange(int(self.width), dtype=np.float64),
            np.arange(int(self.height), dtype=np.float64),
        )
        transform = self.transform
        xs = transform.c + (cols + 0.5) * transform.a
        ys = transform.f + (rows + 0.5) * transform.e
        return np.stack([xs, ys], axis=-1)


class PredictionPlan(BaseModel):
    """Immutable, bounded binding from an adopted trial to a prediction grid."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = PREDICTION_SCHEMA_VERSION
    session_id: str = Field(min_length=1, max_length=128)
    experiment_id: str = Field(min_length=1, max_length=128)
    trial_id: str = Field(min_length=1, max_length=64)
    source_ref: str = Field(min_length=1, max_length=128)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_revision: str = Field(default="", max_length=128)
    value_field: str = Field(min_length=1, max_length=128)
    value_unit: str = Field(default="value_unit", max_length=64)
    source_crs_hint: str = Field(default="", max_length=128)
    method: str = Field(min_length=1, max_length=64)
    method_id: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=128)
    params: Dict[str, Any] = Field(default_factory=dict)
    grid: PredictionGrid
    max_samples: int = Field(default=100_000, ge=1, le=100_000)
    experiment_plan_fingerprint: str = Field(min_length=1, max_length=128)
    state_plan_fingerprint: str = Field(min_length=1, max_length=128)
    trial_fingerprint: str = Field(min_length=1, max_length=128)
    protocol_digest: str = Field(min_length=1, max_length=128)
    validation_scheme: str = Field(default="spatial_block", min_length=1, max_length=64)
    validation_folds: int = Field(default=5, ge=2, le=10)
    validation_metrics: Dict[str, float] = Field(default_factory=dict)
    validation_basis: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    validation_diagnostics: Dict[str, Any] = Field(default_factory=dict)
    independent_holdout: str = Field(
        default="unavailable_same_samples_used_for_selection", max_length=80,
    )
    algorithm_version: str = Field(min_length=1, max_length=64)
    algorithm_contract_version: int = Field(ge=1)
    tool_version: str = Field(min_length=1, max_length=64)
    adoption_received_at: float = Field(ge=0)

    @model_validator(mode="after")
    def _validate(self) -> "PredictionPlan":
        if self.method not in _METHODS:
            raise PredictionError(PREDICTION_UNSUPPORTED_METHOD, f"unsupported method: {self.method}")
        if not _SESSION_RE.fullmatch(self.session_id):
            raise PredictionError(PREDICTION_INVALID_GRID, "invalid session_id")
        if len(self.params) > 32:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many prediction parameters")
        if len(self.validation_metrics) > 16 or len(self.validation_basis) > 16:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many validation evidence entries")
        if len(self.validation_diagnostics) > 24:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many validation diagnostics")
        try:
            canonical_json(self.params)
        except Exception as exc:
            raise PredictionError(PREDICTION_INVALID_GRID, "params must be JSON serializable") from exc
        return self

    def fingerprint(self) -> str:
        payload = self.model_dump(mode="json")
        return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class RasterStats(BaseModel):
    valid_count: int = Field(ge=0)
    nodata_count: int = Field(ge=0)
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    mean: Optional[float] = None
    stddev: Optional[float] = None


class RasterProductArtifact(BaseModel):
    """Verified GeoTIFF artifact receipt."""

    role: Literal["prediction", "valid_domain", "variance"]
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
    value_unit: str = "unknown"
    method: str = "unknown"
    valid_domain_ref: Optional[str] = None
    variance_ref: Optional[str] = None


class ResidualFoldSummary(BaseModel):
    fold: int = Field(ge=0)
    n_test: int = Field(ge=0)
    n_train: int = Field(ge=0)
    rmse: Optional[float] = None
    block_ids: Tuple[int, ...] = ()

    @model_validator(mode="after")
    def _bounded(self) -> "ResidualFoldSummary":
        if len(self.block_ids) > 16:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many block ids in residual fold")
        return self


class ResidualSummary(BaseModel):
    """Bounded OOF validation evidence; never an independent-holdout claim."""

    status: Literal["available", "unavailable"] = "unavailable"
    reason_code: str = Field(default=PREDICTION_VALIDATION_UNAVAILABLE, max_length=128)
    note: str = Field(default="", max_length=500)
    scheme: str = Field(default="spatial_block", max_length=64)
    folds: int = Field(default=0, ge=0, le=10)
    n_evaluated: int = Field(default=0, ge=0)
    fold_failures: int = Field(default=0, ge=0)
    rmse: Optional[float] = None
    mae: Optional[float] = None
    bias: Optional[float] = None
    histogram: Dict[str, int] = Field(default_factory=dict)
    per_fold: Tuple[ResidualFoldSummary, ...] = ()
    duplicate_crossfold_pairs: int = Field(default=0, ge=0)
    leakage_check: Dict[str, bool] = Field(default_factory=dict)
    content_sha256: str = ""

    @model_validator(mode="after")
    def _bounded(self) -> "ResidualSummary":
        if len(self.histogram) > 16 or len(self.per_fold) > 10 or len(self.leakage_check) > 10:
            raise PredictionError(PREDICTION_INVALID_GRID, "residual summary exceeds bounds")
        if self.status == "unavailable" and (
            self.rmse is not None or self.mae is not None or self.bias is not None
        ):
            raise PredictionError(PREDICTION_INVALID_GRID, "unavailable residuals cannot carry metrics")
        return self


class PredictionProduct(BaseModel):
    """Bounded receipt for a materialized prediction and its companions."""

    schema_version: int = PREDICTION_SCHEMA_VERSION
    plan: PredictionPlan
    prediction: RasterProductArtifact
    valid_domain: RasterProductArtifact
    variance: Optional[RasterProductArtifact] = None
    variance_units: Optional[str] = None
    stddev_derivation: Optional[str] = None
    residual_ref: Optional[str] = None
    residual_summary: ResidualSummary = Field(default_factory=ResidualSummary)
    source_sha256: str
    provenance: Dict[str, Any] = Field(default_factory=dict)
    limitations: Tuple[str, ...] = ()
    fingerprint: str = ""

    @model_validator(mode="after")
    def _bounded(self) -> "PredictionProduct":
        if len(self.provenance) > 64:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many provenance keys")
        if len(self.limitations) > 20:
            raise PredictionError(PREDICTION_INVALID_GRID, "too many limitations")
        try:
            canonical_json(self.provenance)
        except Exception as exc:
            raise PredictionError(PREDICTION_INVALID_GRID, "provenance must be JSON serializable") from exc
        return self

    def model_post_init(self, __context: Any) -> None:
        if not self.fingerprint:
            payload = {
                "plan": self.plan.fingerprint(),
                "source_sha256": self.source_sha256,
                "prediction_sha256": self.prediction.sha256,
                "valid_domain_sha256": self.valid_domain.sha256,
                "variance_sha256": self.variance.sha256 if self.variance else None,
                "residual_content_sha256": self.residual_summary.content_sha256 or None,
                "residual_status": self.residual_summary.status,
            }
            object.__setattr__(
                self,
                "fingerprint",
                hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest(),
            )


@dataclass
class PredictionExecution:
    """In-memory scientific result plus the materialized product receipt."""

    prediction: np.ndarray
    variance: Optional[np.ndarray]
    stddev: Optional[np.ndarray]
    valid_domain: np.ndarray
    extrapolated: np.ndarray
    working_crs: str
    product: PredictionProduct
    residual_fc: Optional[Dict[str, Any]] = None
    residual_summary: Optional[ResidualSummary] = None


_METHOD_BINDINGS: Dict[str, Dict[str, str]] = {
    "idw": {"method_id": "interpolation.idw", "tool_name": "idw_interpolation"},
    "ordinary_kriging": {
        "method_id": "interpolation.kriging",
        "tool_name": "kriging_interpolation",
    },
    "rbf": {"method_id": "interpolation.rbf", "tool_name": "rbf_interpolation"},
    "tin": {"method_id": "interpolation.tin", "tool_name": "tin_interpolation"},
    "trend": {"method_id": "interpolation.trend_surface", "tool_name": "trend_surface"},
}


def _method_for(candidate_id: str, params: Mapping[str, Any]) -> str:
    aliases = {
        "idw": "idw",
        "ordinary": "ordinary_kriging",
        "ordinary_kriging": "ordinary_kriging",
        "kriging": "ordinary_kriging",
        "rbf": "rbf",
        "tin": "tin",
        "trend": "trend",
        "trend_surface": "trend",
    }
    # Candidate identity is authoritative.  ``params['method']`` is often a
    # production-tool variant (e.g. TIN ``linear``), not the experiment method.
    method = aliases.get(str(candidate_id)) or aliases.get(str(params.get("method") or ""))
    if method is None:
        raw = str(params.get("method") or candidate_id)
        raise PredictionError(PREDICTION_UNSUPPORTED_METHOD, f"unsupported adopted method: {raw}")
    return method


def _algorithm_metadata(method_id: str, tool_name: str) -> tuple[str, int, str]:
    algorithm_version, contract_version = "1.0", 1
    try:
        from app.lib.gis.algorithm_registry import get_algorithm_registry

        descriptor = get_algorithm_registry().get(method_id)
        if descriptor is not None:
            algorithm_version = str(descriptor.version)
            contract_version = int(descriptor.contract_version)
    except Exception:  # metadata is additive; numerical execution remains authoritative
        logger.debug("prediction algorithm metadata unavailable", exc_info=True)
    tool_version = "1.0#cv1"
    try:
        from app.agent_pi_bridge import try_get_tool_registry

        registry = try_get_tool_registry()
        if registry is not None:
            tool_version = registry.tool_version(tool_name)
    except Exception:
        logger.debug("prediction tool metadata unavailable", exc_info=True)
    return algorithm_version, contract_version, tool_version


async def compile_prediction_plan(
    session_id: str,
    experiment_id: str,
    trial_id: str,
    grid: PredictionGrid,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
) -> PredictionPlan:
    """Bind an adopted, completed trial to ``grid`` without executing it.

    ``owner_token`` is used for the authorized source read that binds the
    source content digest.  State loading uses the existing experiment service.
    No prediction computation or materialization occurs here.
    """
    from app.services.gis_harness.method_experiment.service import load_state

    state: Optional[ExperimentRunState] = await load_state(session_id, experiment_id)
    if state is None or state.experiment_id != experiment_id:
        raise PredictionError(PREDICTION_EXPERIMENT_NOT_FOUND, experiment_id)
    try:
        experiment_plan = MethodExperimentPlan.model_validate(state.plan_snapshot)
    except Exception as exc:
        raise PredictionError(PREDICTION_STALE_PLAN, "experiment plan snapshot is invalid") from exc
    if experiment_plan.experiment_id != experiment_id:
        raise PredictionError(PREDICTION_STALE_PLAN, "experiment id does not match plan snapshot")
    full_plan_fingerprint = experiment_plan.fingerprint()
    if state.plan_fingerprint != full_plan_fingerprint[:16]:
        raise PredictionError(PREDICTION_STALE_PLAN, "state plan fingerprint is stale")

    plan_trial = next((t for t in experiment_plan.trials if t.trial_id == trial_id), None)
    state_trial = state.trials.get(trial_id)
    if plan_trial is None or state_trial is None:
        raise PredictionError(PREDICTION_TRIAL_NOT_FOUND, trial_id)
    if state_trial.state not in ("completed", "reused"):
        raise PredictionError(
            PREDICTION_TRIAL_NOT_COMPLETED,
            f"trial state is {state_trial.state!r}",
        )
    if dict(state_trial.params) != dict(plan_trial.params):
        raise PredictionError(PREDICTION_STALE_TRIAL, "trial params differ from plan snapshot")
    expected_trial_fingerprint = trial_content_fingerprint(
        experiment_plan,
        dict(plan_trial.params),
        int(plan_trial.seed),
        str(plan_trial.eval_tool),
    )
    if not state_trial.content_fingerprint or state_trial.content_fingerprint != expected_trial_fingerprint:
        raise PredictionError(PREDICTION_STALE_TRIAL, "trial content fingerprint is stale")

    adoption = state.adoption
    if adoption is None:
        raise PredictionError(PREDICTION_ADOPTION_REQUIRED, "trial has not been adopted")
    if (
        adoption.trial_id != trial_id
        or adoption.candidate_id != plan_trial.candidate_id
        or adoption.plan_fingerprint != state.plan_fingerprint
    ):
        raise PredictionError(PREDICTION_ADOPTION_MISMATCH, "adoption receipt does not match trial")

    method = _method_for(plan_trial.candidate_id, state_trial.params)
    binding = _METHOD_BINDINGS[method]
    candidate = next(
        (c for c in experiment_plan.candidates if c.candidate_id == plan_trial.candidate_id),
        None,
    )
    if candidate is not None and candidate.method_id != binding["method_id"]:
        raise PredictionError(
            PREDICTION_UNSUPPORTED_METHOD,
            f"candidate method_id {candidate.method_id!r} does not match {method}",
        )
    algorithm_version, contract_version, tool_version = _algorithm_metadata(
        binding["method_id"], binding["tool_name"]
    )
    max_samples = max(
        1,
        min(
            int(experiment_plan.protocol.max_samples),
            int(experiment_plan.budget.max_features),
            100_000,
        ),
    )
    source_ref = str(experiment_plan.input.ref)
    source = await _load_source(session_id, source_ref, owner_token, trusted_dispatch)
    if _feature_count(source) > max_samples:
        raise PredictionError(
            PREDICTION_SAMPLE_BUDGET_EXCEEDED,
            f"source has {_feature_count(source)} features, exceeding max_samples={max_samples}",
        )
    source_sha256 = _source_digest(source)
    return PredictionPlan(
        session_id=session_id,
        experiment_id=experiment_id,
        trial_id=trial_id,
        source_ref=source_ref,
        source_sha256=source_sha256,
        value_field=str(experiment_plan.input.value_field),
        value_unit=str(experiment_plan.input.unit_hint or "value_unit"),
        source_crs_hint=str(experiment_plan.input.crs_hint or ""),
        method=method,
        method_id=binding["method_id"],
        tool_name=binding["tool_name"],
        params=dict(state_trial.params),
        grid=grid,
        max_samples=max_samples,
        experiment_plan_fingerprint=full_plan_fingerprint,
        state_plan_fingerprint=state.plan_fingerprint,
        trial_fingerprint=state_trial.content_fingerprint,
        protocol_digest=experiment_plan.protocol.fingerprint(),
        validation_scheme=str(experiment_plan.protocol.scheme or "spatial_block"),
        validation_folds=int(experiment_plan.protocol.folds),
        validation_metrics=dict(state_trial.metrics),
        validation_basis={k: dict(v) for k, v in state_trial.metric_basis.items()},
        validation_diagnostics=dict(state_trial.diagnostics),
        independent_holdout="unavailable_same_samples_used_for_selection",
        algorithm_version=algorithm_version,
        algorithm_contract_version=contract_version,
        tool_version=tool_version,
        adoption_received_at=float(adoption.received_at),
    )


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
        reason = getattr(cancel_token, "reason", None) or "cancelled"
        raise OperationCancelled(str(reason))


async def _load_source(
    session_id: str,
    source_ref: str,
    owner_token: Optional[str],
    trusted_dispatch: bool,
) -> Any:
    if trusted_dispatch:
        data = await session_data_manager.get(session_id, source_ref)
        if data is None:
            raise PredictionError(PREDICTION_SOURCE_UNAVAILABLE, f"source ref not found: {source_ref}")
        return data
    result = await session_data_manager.get_ref_data(session_id, source_ref, owner_token)
    if not result.success or result.data is None:
        detail = str(getattr(result, "error", "") or "source ref unavailable")
        raise PredictionError(PREDICTION_SOURCE_UNAVAILABLE, detail)
    return result.data


def _source_digest(source: Any) -> str:
    if isinstance(source, str):
        try:
            source = json.loads(source)
        except Exception:
            pass
    return hashlib.sha256(canonical_json(source).encode("utf-8")).hexdigest()


def _feature_count(source: Any) -> int:
    if isinstance(source, str):
        try:
            source = json.loads(source)
        except Exception:
            return 0
    if not isinstance(source, dict):
        return 0
    features = source.get("features")
    return len(features) if isinstance(features, list) else 0


def _predict_idw(
    points_xy: np.ndarray,
    values: np.ndarray,
    targets_xy: np.ndarray,
    *,
    power: float,
) -> np.ndarray:
    """Production-parity IDW adapter for arbitrary targets (k=5, exact hit)."""
    from scipy.spatial import cKDTree

    from app.lib.geo_analysis.interpolation import _EXACT_HIT_M, _validate_power

    power = float(_validate_power(power))
    n_targets = len(targets_xy)
    if n_targets == 0:
        return np.empty(0, dtype=np.float64)
    k = min(5, len(values))
    dist, idx = cKDTree(points_xy).query(targets_xy, k=k)
    dist = np.asarray(dist).reshape(n_targets, k)
    idx = np.asarray(idx).reshape(n_targets, k)
    neighbour_values = values[idx]
    hit = dist < _EXACT_HIT_M
    has_exact = hit.any(axis=1)
    out = np.empty(n_targets, dtype=np.float64)
    if has_exact.any():
        first = np.argmax(hit, axis=1)
        rows = np.nonzero(has_exact)[0]
        out[rows] = neighbour_values[rows, first[rows]]
    non_exact = ~has_exact
    if non_exact.any():
        weights = 1.0 / np.maximum(dist[non_exact] ** power, 1e-30)
        out[non_exact] = (weights * neighbour_values[non_exact]).sum(axis=1) / weights.sum(axis=1)
    return out


def _unavailable_residuals(
    *,
    scheme: str,
    folds: int,
    reason_code: str,
    note: str,
) -> tuple[None, ResidualSummary]:
    return None, ResidualSummary(
        status="unavailable",
        reason_code=reason_code,
        note=note[:500],
        scheme=scheme,
        folds=int(folds),
    )


def _prediction_cv_adapter(
    plan: PredictionPlan,
    values: np.ndarray,
    coords_metric: np.ndarray,
) -> Optional[Tuple[Any, Any]]:
    """Return the existing CV callback pair for the adopted method/params."""
    if plan.method in ("idw", "tin", "trend"):
        from app.tools.science_eval_primitives import _cv_adapters

        return _cv_adapters(
            "trend_surface" if plan.method == "trend" else plan.method,
            power=float(plan.params.get("power", 2.0)),
            model=str(plan.params.get("model") or plan.params.get("variogram_model") or "auto"),
            kernel=str(plan.params.get("kernel", "thin_plate_spline")),
            values_all=values,
            coords=coords_metric,
            trend_order=int(plan.params.get("order", 1)) if plan.method == "trend" else None,
            tin_method=str(plan.params.get("tin_method", "linear")),
        )
    if plan.method == "rbf":
        from app.lib.geo_analysis.rbf_interpolation import rbf_predict

        kernel = str(plan.params.get("kernel", "thin_plate_spline"))
        smoothing = float(plan.params.get("smoothing", 0.0))
        neighbors = int(plan.params.get("neighbors", 32))

        def fit_rbf(train_mask: np.ndarray, train_values: np.ndarray) -> Dict[str, Any]:
            return {"xy": coords_metric[train_mask], "vals": train_values}

        def predict_rbf(
            fitted: Dict[str, Any], train_mask: np.ndarray, test_mask: np.ndarray,
        ) -> Tuple[np.ndarray, Optional[np.ndarray]]:
            pred = rbf_predict(
                fitted["xy"],
                fitted["vals"],
                coords_metric[test_mask],
                kernel=kernel,
                smoothing=smoothing,
                neighbors=neighbors,
            )
            return np.asarray(pred, dtype=float), None

        return fit_rbf, predict_rbf
    if plan.method == "ordinary_kriging":
        from app.lib.geo_analysis.kriging import fit_variogram, ordinary_kriging

        model = str(plan.params.get("model") or plan.params.get("variogram_model") or "auto")
        neighbors = int(plan.params.get("neighbors", 12))
        anisotropy_angle = float(plan.params.get("anisotropy_angle", 0.0))
        anisotropy_ratio = float(plan.params.get("anisotropy_ratio", 1.0))
        matern_smoothness = float(plan.params.get("matern_smoothness", 0.5))
        solve_backend = str(plan.params.get("solve_backend", "auto"))

        def fit_ok(train_mask: np.ndarray, train_values: np.ndarray) -> Dict[str, Any]:
            variogram = fit_variogram(
                coords_metric[train_mask],
                train_values,
                model=model,
                anisotropy_angle=anisotropy_angle,
                anisotropy_ratio=anisotropy_ratio,
                matern_smoothness=matern_smoothness,
            )
            return {
                "xy": coords_metric[train_mask],
                "vals": train_values,
                "variogram": variogram,
            }

        def predict_ok(
            fitted: Dict[str, Any], train_mask: np.ndarray, test_mask: np.ndarray,
        ) -> Tuple[np.ndarray, Optional[np.ndarray]]:
            result = ordinary_kriging(
                fitted["xy"],
                fitted["vals"],
                coords_metric[test_mask],
                fitted["variogram"],
                k=neighbors,
                anisotropy_angle=anisotropy_angle,
                anisotropy_ratio=anisotropy_ratio,
                solve_backend=solve_backend,
            )
            return np.asarray(result.predictions, dtype=float), np.asarray(result.variances, dtype=float)

        return fit_ok, predict_ok
    return None


def _compute_oof_residuals(
    plan: PredictionPlan,
    lonlat: np.ndarray,
    values: np.ndarray,
    points_metric: np.ndarray,
    cancel_token: Any,
) -> tuple[Optional[Dict[str, Any]], ResidualSummary]:
    """Compute genuine out-of-fold predictions with the existing CV splitter."""
    _check_cancel(cancel_token)
    if plan.validation_scheme != "spatial_block":
        return _unavailable_residuals(
            scheme=plan.validation_scheme,
            folds=plan.validation_folds,
            reason_code=PREDICTION_VALIDATION_SCHEME_UNSUPPORTED,
            note="Only the adopted spatial_block protocol is supported for OOF residuals.",
        )
    n = len(values)
    if n < 2:
        return _unavailable_residuals(
            scheme=plan.validation_scheme,
            folds=plan.validation_folds,
            reason_code=PREDICTION_VALIDATION_UNAVAILABLE,
            note="At least two finite unique samples are required for out-of-fold residuals.",
        )
    try:
        adapter = _prediction_cv_adapter(plan, values, points_metric)
        if adapter is None:
            return _unavailable_residuals(
                scheme=plan.validation_scheme,
                folds=plan.validation_folds,
                reason_code=PREDICTION_VALIDATION_UNSUPPORTED,
                note=f"No OOF adapter for method {plan.method}.",
            )
        fit_fn, base_predict_fn = adapter
        from app.lib.geo_analysis.cv import run_cross_validation, spatial_block_folds

        usable_folds = max(2, min(int(plan.validation_folds), n // 4))
        fold_id, block_id = spatial_block_folds(points_metric, usable_folds)
        oof_predictions = np.full(n, np.nan, dtype=np.float64)

        def recording_predict(
            model: Any, train_mask: np.ndarray, test_mask: np.ndarray,
        ) -> Tuple[np.ndarray, Optional[np.ndarray]]:
            pred, variance = base_predict_fn(model, train_mask, test_mask)
            pred = np.asarray(pred, dtype=float)
            oof_predictions[test_mask] = pred
            return pred, variance

        report = run_cross_validation(
            points_metric,
            values,
            fit_fn,
            recording_predict,
            scheme="spatial_block",
            folds=int(plan.validation_folds),
            min_samples=2,
            on_fold_error="skip",
        )
    except OperationCancelled:
        raise
    except Exception as exc:
        return _unavailable_residuals(
            scheme=plan.validation_scheme,
            folds=plan.validation_folds,
            reason_code=PREDICTION_VALIDATION_FAILED,
            note=f"{type(exc).__name__}: {exc}",
        )
    _check_cancel(cancel_token)

    finite = np.isfinite(oof_predictions)
    indices = np.nonzero(finite)[0]
    if indices.size == 0:
        return _unavailable_residuals(
            scheme=plan.validation_scheme,
            folds=int(getattr(report, "folds", usable_folds)),
            reason_code=PREDICTION_VALIDATION_FAILED,
            note=str(getattr(report, "note", "") or "No fold produced finite OOF predictions."),
        )

    residuals = oof_predictions[indices] - values[indices]
    features = []
    for offset, idx in enumerate(indices):
        props = {
            "sample_index": int(idx),
            "observed": float(values[idx]),
            "predicted": float(oof_predictions[idx]),
            "residual": float(residuals[offset]),
            "fold": int(fold_id[idx]),
        }
        if block_id is not None:
            props["block_id"] = int(block_id[idx])
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [float(lonlat[idx, 0]), float(lonlat[idx, 1])]},
            "properties": props,
        })
    fc = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": features,
        "validation_scheme": "spatial_block",
        "validation_folds": int(getattr(report, "folds", usable_folds)),
        "independent_holdout": "unavailable_same_samples_used_for_selection",
    }
    counts, edges = np.histogram(residuals, bins=8)
    histogram = {
        f"{float(edges[i]):.6g}..{float(edges[i + 1]):.6g}": int(counts[i])
        for i in range(len(counts))
    }
    per_fold = []
    for row in list(getattr(report, "per_fold", []) or [])[:10]:
        rmse = row.get("rmse")
        per_fold.append(ResidualFoldSummary(
            fold=int(row.get("fold", 0)),
            n_test=int(row.get("n_test", 0)),
            n_train=int(row.get("n_train", 0)),
            rmse=float(rmse) if isinstance(rmse, (int, float)) and math.isfinite(float(rmse)) else None,
            block_ids=tuple(int(v) for v in list(row.get("block_ids", []) or [])[:16]),
        ))
    summary = ResidualSummary(
        status="available",
        reason_code="",
        note=(
            f"OOF residuals cover {indices.size}/{n} finite unique samples; "
            "same samples were used for method selection, so this is not independent holdout."
        ),
        scheme="spatial_block",
        folds=int(getattr(report, "folds", usable_folds)),
        n_evaluated=int(indices.size),
        fold_failures=int(getattr(report, "fold_failures", 0) or 0),
        rmse=float(np.sqrt(np.mean(residuals ** 2))),
        mae=float(np.mean(np.abs(residuals))),
        bias=float(np.mean(residuals)),
        histogram=histogram,
        per_fold=tuple(per_fold),
        duplicate_crossfold_pairs=int(getattr(report, "duplicate_crossfold_pairs", 0) or 0),
        leakage_check={
            str(k): bool(v)
            for k, v in list((getattr(report, "leakage_check", None) or {}).items())[:10]
        },
        content_sha256=hashlib.sha256(canonical_json(fc).encode("utf-8")).hexdigest(),
    )
    return fc, summary


def _compute_prediction(
    plan: PredictionPlan,
    source: Any,
    cancel_token: Any,
) -> tuple[PredictionExecution, Dict[str, Any]]:
    _check_cancel(cancel_token)
    raw_count = _feature_count(source)
    if raw_count > plan.max_samples:
        raise PredictionError(
            PREDICTION_SAMPLE_BUDGET_EXCEEDED,
            f"source has {raw_count} features, exceeding max_samples={plan.max_samples}",
        )
    try:
        lonlat, values = _parse_point_values(source, plan.value_field)
    except PredictionError:
        raise
    except Exception as exc:
        raise PredictionError(PREDICTION_INVALID_SOURCE, str(exc)) from exc
    if len(values) == 0:
        raise PredictionError(PREDICTION_INVALID_SOURCE, "no finite point samples")
    if len(values) > plan.max_samples:
        raise PredictionError(
            PREDICTION_SAMPLE_BUDGET_EXCEEDED,
            f"usable samples exceed max_samples={plan.max_samples}",
        )

    working_crs = _pick_metric_crs(lonlat)
    sample_transform = Transformer.from_crs("EPSG:4326", working_crs, always_xy=True)
    xs, ys = sample_transform.transform(lonlat[:, 0], lonlat[:, 1])
    points_metric = np.column_stack([np.asarray(xs), np.asarray(ys)])
    target_centres = plan.grid.pixel_centres_xy()
    target_transform = Transformer.from_crs(plan.grid.crs, working_crs, always_xy=True)
    tx, ty = target_transform.transform(target_centres[..., 0], target_centres[..., 1])
    targets_metric = np.stack([np.asarray(tx), np.asarray(ty)], axis=-1)
    flat_targets = targets_metric.reshape(-1, 2)

    variance: Optional[np.ndarray] = None
    stddev: Optional[np.ndarray] = None
    method_provenance: Dict[str, Any] = {}
    try:
        if plan.method == "idw":
            power = float(plan.params.get("power", 2.0))
            prediction = _predict_idw(points_metric, values, flat_targets, power=power)
            method_provenance = {"power": power, "neighbors": min(5, len(values))}
        elif plan.method == "ordinary_kriging":
            from app.lib.geo_analysis.kriging import fit_variogram, ordinary_kriging

            model = str(plan.params.get("model") or plan.params.get("variogram_model") or "auto")
            neighbors = int(plan.params.get("neighbors", 12))
            anisotropy_angle = float(plan.params.get("anisotropy_angle", 0.0))
            anisotropy_ratio = float(plan.params.get("anisotropy_ratio", 1.0))
            solve_backend = str(plan.params.get("solve_backend", "auto"))
            variogram = fit_variogram(
                points_metric,
                values,
                model=model,
                anisotropy_angle=anisotropy_angle,
                anisotropy_ratio=anisotropy_ratio,
            )
            result = ordinary_kriging(
                points_metric,
                values,
                flat_targets,
                variogram,
                k=neighbors,
                anisotropy_angle=anisotropy_angle,
                anisotropy_ratio=anisotropy_ratio,
                solve_backend=solve_backend,
            )
            prediction = np.asarray(result.predictions, dtype=np.float64)
            variance = np.maximum(np.asarray(result.variances, dtype=np.float64), 0.0)
            stddev = np.sqrt(variance)
            method_provenance = {
                "variogram": variogram.params(),
                "neighbors": int(result.neighbors),
                "degraded_cells": int(result.degraded_cells),
                "solve_backend_used": result.solve_backend_used,
                "variance_scope": "ordinary kriging prediction variance",
            }
        elif plan.method == "rbf":
            from app.lib.geo_analysis.rbf_interpolation import rbf_predict

            kernel = str(plan.params.get("kernel", "thin_plate_spline"))
            smoothing = float(plan.params.get("smoothing", 0.0))
            neighbors = int(plan.params.get("neighbors", 32))
            prediction = rbf_predict(
                points_metric,
                values,
                flat_targets,
                kernel=kernel,
                smoothing=smoothing,
                neighbors=neighbors,
            )
            method_provenance = {
                "kernel": kernel,
                "smoothing": smoothing,
                "neighbors": min(neighbors, len(values)),
            }
        elif plan.method == "tin":
            from app.lib.geo_analysis.tin_interpolation import tin_predict

            tin_method = str(plan.params.get("tin_method", "linear"))
            prediction = tin_predict(points_metric, values, flat_targets, method=tin_method)
            method_provenance = {"tin_method": tin_method, "extrapolation": "none_outside_hull"}
        elif plan.method == "trend":
            from app.lib.geo_analysis.trend_surface import trend_predict

            order = int(plan.params.get("order", 1))
            result = trend_predict(points_metric, values, flat_targets, order=order)
            prediction = np.asarray(result["predictions"], dtype=np.float64)
            residuals = np.asarray(result["residuals"], dtype=np.float64)
            dof = max(len(values) - len(result["beta"]), 1)
            method_provenance = {
                "order": order,
                "coefficients": [float(v) for v in result["beta"]],
                "residual_variance": float(np.sum(residuals ** 2) / dof),
                "extrapolation": "global_polynomial",
            }
        else:  # guarded by PredictionPlan
            raise PredictionError(PREDICTION_UNSUPPORTED_METHOD, plan.method)
    except PredictionError:
        raise
    except OperationCancelled:
        raise
    except Exception as exc:
        raise PredictionError(PREDICTION_COMPUTATION_FAILED, f"{type(exc).__name__}: {exc}") from exc

    _check_cancel(cancel_token)
    prediction = np.asarray(prediction, dtype=np.float64).reshape(int(plan.grid.height), int(plan.grid.width))
    finite = np.isfinite(prediction)
    if variance is not None:
        variance = np.asarray(variance, dtype=np.float64).reshape(prediction.shape)
        variance[~np.isfinite(variance)] = np.nan
        stddev = np.sqrt(np.maximum(variance, 0.0))

    sample_xmin, sample_ymin = points_metric.min(axis=0)
    sample_xmax, sample_ymax = points_metric.max(axis=0)
    in_bbox = (
        (targets_metric[..., 0] >= sample_xmin)
        & (targets_metric[..., 0] <= sample_xmax)
        & (targets_metric[..., 1] >= sample_ymin)
        & (targets_metric[..., 1] <= sample_ymax)
    )
    valid_domain = finite & in_bbox
    if plan.method == "tin":
        valid_domain = finite
    extrapolated = ~valid_domain

    try:
        residual_fc, residual_summary = _compute_oof_residuals(
            plan, lonlat, values, points_metric, cancel_token
        )
    except OperationCancelled:
        raise
    except Exception as exc:
        residual_fc, residual_summary = _unavailable_residuals(
            scheme=plan.validation_scheme,
            folds=plan.validation_folds,
            reason_code=PREDICTION_VALIDATION_FAILED,
            note=f"{type(exc).__name__}: {exc}",
        )

    provenance: Dict[str, Any] = {
        "algorithm": plan.method_id,
        "algorithm_version": plan.algorithm_version,
        "algorithm_contract_version": plan.algorithm_contract_version,
        "adopted_tool": plan.tool_name,
        "adopted_tool_version": plan.tool_version,
        "execution_engine": "method_experiment.prediction",
        "experiment_id": plan.experiment_id,
        "trial_id": plan.trial_id,
        "protocol_digest": plan.protocol_digest,
        "validation_scheme": plan.validation_scheme,
        "validation_folds": plan.validation_folds,
        "independent_holdout": "unavailable_same_samples_used_for_selection",
        "trial_fingerprint": plan.trial_fingerprint,
        "input_feature_count": raw_count,
        "usable_unique_samples": int(len(values)),
        "dropped_or_aggregated_features": int(max(raw_count - len(values), 0)),
        "value_field": plan.value_field,
        "value_unit": plan.value_unit,
        "working_crs": working_crs,
        "output_crs": plan.grid.crs,
        "pixel_center_convention": "center",
        "requested_bbox": list(plan.grid.bbox),
        "effective_bbox": list(plan.grid.effective_bbox),
        "sample_bbox_working_crs": [
            float(sample_xmin), float(sample_ymin), float(sample_xmax), float(sample_ymax)
        ],
        "params_applied": dict(plan.params),
        "method_specific": method_provenance,
        "valid_domain_semantics": "1=finite and inside sample bbox; TIN uses convex hull",
    }
    execution = PredictionExecution(
        prediction=prediction,
        variance=variance,
        stddev=stddev,
        valid_domain=valid_domain,
        extrapolated=extrapolated,
        working_crs=working_crs,
        product=None,  # type: ignore[arg-type]
        residual_fc=residual_fc,
        residual_summary=residual_summary,
    )
    return execution, provenance


def _raster_dir(session_id: str) -> Path:
    if not _SESSION_RE.fullmatch(session_id):
        raise PredictionError(PREDICTION_INVALID_GRID, "invalid session_id")
    from app.core.config import settings

    return Path(str(settings.DATA_DIR)) / session_id / "raster"


def _array_for_raster(array: np.ndarray, nodata: float) -> np.ndarray:
    out = np.array(array, dtype=np.float64, copy=True)
    out[~np.isfinite(out)] = nodata
    return out


def _materialize_geotiff(
    path: Path,
    array: np.ndarray,
    *,
    grid: PredictionGrid,
    nodata: float,
    dtype: str,
    description: str,
    tags: Mapping[str, str],
    cancel_token: Any,
) -> RasterProductArtifact:
    _check_cancel(cancel_token)
    height, width = int(grid.height), int(grid.width)
    if array.shape != (height, width):
        raise PredictionError(PREDICTION_MATERIALIZATION_FAILED, "array shape does not match grid")
    out = _array_for_raster(array, nodata).astype(dtype)
    profile = {
        "driver": "GTiff",
        "width": width,
        "height": height,
        "count": 1,
        "dtype": dtype,
        "crs": grid.crs,
        "transform": grid.transform,
        "nodata": nodata,
        "tiled": True,
        "blockxsize": 256,
        "blockysize": 256,
        "compress": "deflate",
        "predictor": 1 if dtype == "uint8" else 2,
        "BIGTIFF": "IF_SAFER",
    }
    try:
        with atomic_output(
            str(path),
            should_abort=lambda: _cancel_requested(cancel_token),
            suffix=".tif",
        ) as tmp_path:
            import rasterio

            with rasterio.open(tmp_path, "w", **profile) as dst:
                dst.set_band_description(1, description)
                dst.update_tags(**{str(k): str(v) for k, v in tags.items()})
                for row in range(0, height, 256):
                    for col in range(0, width, 256):
                        _check_cancel(cancel_token)
                        win = Window(col, row, min(256, width - col), min(256, height - row))
                        dst.write(out[row:row + int(win.height), col:col + int(win.width)], 1, window=win)
    except OperationCancelled:
        raise
    except Exception as exc:
        if _cancel_requested(cancel_token):
            raise OperationCancelled(str(getattr(cancel_token, "reason", "") or "cancelled")) from exc
        raise PredictionError(PREDICTION_MATERIALIZATION_FAILED, f"{type(exc).__name__}: {exc}") from exc

    sha256 = _sha256_file(path)
    byte_size = int(path.stat().st_size)
    stats = _verify_geotiff(
        path,
        grid=grid,
        nodata=nodata,
        dtype=dtype,
        role="valid_domain" if dtype == "uint8" else "prediction",
    )
    return RasterProductArtifact(
        role="valid_domain" if dtype == "uint8" else "prediction",
        ref="",
        path=str(path),
        sha256=sha256,
        byte_size=byte_size,
        width=width,
        height=height,
        crs=grid.crs,
        transform=tuple(float(v) for v in grid.transform)[:6],
        dtype=dtype,
        nodata=float(nodata),
        stats=stats,
        band_description=description,
    )


def _verify_geotiff(
    path: Path,
    *,
    grid: PredictionGrid,
    nodata: float,
    dtype: str,
    role: str,
) -> RasterStats:
    try:
        import rasterio

        with rasterio.open(path) as src:
            if src.count != 1 or src.width != int(grid.width) or src.height != int(grid.height):
                raise PredictionError(PREDICTION_VERIFICATION_FAILED, "shape/band count mismatch")
            if src.crs is None or src.crs.to_string() != grid.crs:
                raise PredictionError(PREDICTION_VERIFICATION_FAILED, "CRS mismatch")
            if src.transform != grid.transform:
                raise PredictionError(PREDICTION_VERIFICATION_FAILED, "transform mismatch")
            if src.nodata is None or float(src.nodata) != float(nodata):
                raise PredictionError(PREDICTION_VERIFICATION_FAILED, "nodata mismatch")
            if str(src.dtypes[0]) != dtype:
                raise PredictionError(PREDICTION_VERIFICATION_FAILED, "dtype mismatch")
            data = src.read(1, masked=True)
            raw = np.ma.getdata(data)
            mask = np.ma.getmaskarray(data)
            if role == "valid_domain":
                valid = (~mask) & (raw == 1)
            else:
                valid = (~mask) & np.isfinite(raw) & (raw != nodata)
            values = raw[valid].astype(np.float64)
            return RasterStats(
                valid_count=int(valid.sum()),
                nodata_count=int(valid.size - valid.sum()),
                minimum=float(values.min()) if values.size else None,
                maximum=float(values.max()) if values.size else None,
                mean=float(values.mean()) if values.size else None,
                stddev=float(values.std()) if values.size else None,
            )
    except PredictionError:
        raise
    except Exception as exc:
        raise PredictionError(PREDICTION_VERIFICATION_FAILED, f"{type(exc).__name__}: {exc}") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _limitations(method: str) -> Tuple[str, ...]:
    method_id = _METHOD_BINDINGS[method]["method_id"]
    items: list[str] = []
    try:
        from app.lib.gis.algorithm_registry import get_algorithm_registry

        descriptor = get_algorithm_registry().get(method_id)
        if descriptor is not None:
            items.extend(str(v) for v in descriptor.limitations)
    except Exception:
        logger.debug("prediction limitations metadata unavailable", exc_info=True)
    defaults = {
        "idw": ("No theoretical variance; residual uncertainty is not materialized as a raster.",),
        "ordinary_kriging": ("Variance is model-based under the fitted variogram assumptions.",),
        "rbf": ("No theoretical variance; extrapolation may be unstable.",),
        "tin": ("No prediction outside the convex hull; no theoretical variance.",),
        "trend": ("Global polynomial trend only; out-of-bbox predictions are marked out-of-domain.",),
    }
    for item in defaults[method]:
        if item not in items:
            items.append(item)
    items.append("Valid-domain mask uses the sample bbox; TIN uses its convex hull.")
    return tuple(items[:20])


async def _register_numeric_ref(
    session_id: str,
    artifact: RasterProductArtifact,
    *,
    role: str,
    plan: PredictionPlan,
    source_sha256: str,
    valid_domain_ref: Optional[str] = None,
    variance_ref: Optional[str] = None,
) -> str:
    artifact.value_unit = plan.value_unit
    artifact.method = plan.method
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
        "prediction_role": role,
        "plan_fingerprint": plan.fingerprint(),
        "source_sha256": source_sha256,
        "value_unit": plan.value_unit,
        "method": plan.method,
        "method_id": plan.method_id,
        "tool_name": plan.tool_name,
        "valid_domain_ref": valid_domain_ref,
        "variance_ref": variance_ref,
    }
    try:
        ref = await session_data_manager.store(session_id, payload, prefix="raster")
    except Exception as exc:
        raise PredictionError(PREDICTION_REF_FAILED, f"{type(exc).__name__}: {exc}") from exc
    artifact.ref = str(ref)
    artifact.valid_domain_ref = valid_domain_ref
    artifact.variance_ref = variance_ref
    return str(ref)


async def _register_ledger(
    session_id: str,
    artifact: RasterProductArtifact,
    *,
    role: str,
    plan: PredictionPlan,
    source_sha256: str,
) -> bool:
    try:
        from app.services.artifact_registry import register_artifact

        record = await register_artifact(
            session_id,
            artifact_id=artifact.ref,
            artifact_type="raster_surface",
            producer_capability=f"spatial_interpolation.{role}",
            producer_tool=plan.tool_name,
            inputs=[plan.source_ref],
            descriptor={
                "width": artifact.width,
                "height": artifact.height,
                "crs": artifact.crs,
                "transform": list(artifact.transform),
                "dtype": artifact.dtype,
                "nodata": artifact.nodata,
                "band_count": 1,
                "bbox": list(plan.grid.effective_bbox),
            },
            metadata={
                "prediction_role": role,
                "plan_fingerprint": plan.fingerprint(),
                "trial_fingerprint": plan.trial_fingerprint,
                "source_sha256": source_sha256,
                "content_sha256": artifact.sha256,
                "byte_size": artifact.byte_size,
                "valid_count": artifact.stats.valid_count,
                "nodata_count": artifact.stats.nodata_count,
            },
        )
        return record is not None
    except Exception:
        logger.warning("prediction ledger registration skipped for %s", role, exc_info=True)
        return False


async def execute_prediction(
    session_id: str,
    plan: PredictionPlan,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
    cancel_token: Any = None,
) -> PredictionExecution:
    """Execute an adopted plan and atomically publish prediction + companions.

    The return value keeps the scientific arrays available to callers while
    ``product`` carries independently usable ``numeric_raster`` refs for the
    prediction, valid-domain mask, and (OK only) variance.
    """
    try:
        _check_cancel(cancel_token)
        source = await _load_source(session_id, plan.source_ref, owner_token, trusted_dispatch)
        source_sha256 = _source_digest(source)
        if source_sha256 != plan.source_sha256:
            raise PredictionError(
                PREDICTION_STALE_SOURCE,
                "source content no longer matches the compiled prediction plan",
            )
        execution, provenance = await _to_thread_compute(plan, source, cancel_token)
        provenance["source_sha256"] = source_sha256

        raster_dir = _raster_dir(session_id)
        raster_dir.mkdir(parents=True, exist_ok=True)
        stem = f"prediction-{plan.fingerprint()[:16]}-{source_sha256[:12]}"
        staging_dir = Path(tempfile.mkdtemp(prefix=".prediction-", dir=str(raster_dir)))
        published: list[Path] = []
        created_refs: list[str] = []
        try:
            prediction_path = staging_dir / f"{stem}-prediction.tif"
            mask_path = staging_dir / f"{stem}-valid-domain.tif"
            variance_path = staging_dir / f"{stem}-variance.tif"
            common_tags = {
                "PREDICTION_PLAN_FINGERPRINT": plan.fingerprint(),
                "PREDICTION_EXPERIMENT_ID": plan.experiment_id,
                "PREDICTION_TRIAL_ID": plan.trial_id,
                "PREDICTION_METHOD": plan.method,
                "PREDICTION_SOURCE_SHA256": source_sha256,
                "PREDICTION_PIXEL_CENTER": "center",
                "PREDICTION_VALUE_UNIT": plan.value_unit,
            }
            prediction_artifact = await _to_thread_materialize(
                prediction_path,
                execution.prediction,
                grid=plan.grid,
                nodata=float(plan.grid.nodata),
                dtype="float64",
                description=f"{plan.method} prediction ({plan.value_field})",
                tags={**common_tags, "PREDICTION_ROLE": "prediction"},
                cancel_token=cancel_token,
            )
            prediction_artifact.role = "prediction"
            mask_artifact = await _to_thread_materialize(
                mask_path,
                execution.valid_domain.astype(np.uint8),
                grid=plan.grid,
                nodata=0.0,
                dtype="uint8",
                description="valid domain (1=valid/in-domain, 0=nodata/out-of-domain)",
                tags={**common_tags, "PREDICTION_ROLE": "valid_domain"},
                cancel_token=cancel_token,
            )
            mask_artifact.role = "valid_domain"
            variance_artifact: Optional[RasterProductArtifact] = None
            if execution.variance is not None:
                variance_artifact = await _to_thread_materialize(
                    variance_path,
                    execution.variance,
                    grid=plan.grid,
                    nodata=float(plan.grid.nodata),
                    dtype="float64",
                    description=f"{plan.method} variance (squared {plan.value_unit})",
                    tags={
                        **common_tags,
                        "PREDICTION_ROLE": "variance",
                        "PREDICTION_VARIANCE_UNITS": f"({plan.value_unit})^2",
                    },
                    cancel_token=cancel_token,
                )
                variance_artifact.role = "variance"

            _check_cancel(cancel_token)
            artifacts = [prediction_artifact, mask_artifact]
            if variance_artifact is not None:
                artifacts.append(variance_artifact)
            for artifact in artifacts:
                final_path = raster_dir / Path(artifact.path).name
                os.replace(artifact.path, final_path)
                artifact.path = str(final_path)
                published.append(final_path)
            _check_cancel(cancel_token)

            # Verify the published bytes, not only the staging files.
            for artifact in artifacts:
                expected_nodata = 0.0 if artifact.role == "valid_domain" else float(plan.grid.nodata)
                _verify_geotiff(
                    Path(artifact.path),
                    grid=plan.grid,
                    nodata=expected_nodata,
                    dtype=artifact.dtype,
                    role=artifact.role,
                )

            mask_ref = await _register_numeric_ref(
                session_id, mask_artifact, role="valid_domain",
                plan=plan, source_sha256=source_sha256,
            )
            created_refs.append(mask_ref)
            variance_ref: Optional[str] = None
            if variance_artifact is not None:
                variance_ref = await _register_numeric_ref(
                    session_id, variance_artifact, role="variance",
                    plan=plan, source_sha256=source_sha256,
                )
                created_refs.append(variance_ref)
            prediction_ref = await _register_numeric_ref(
                session_id, prediction_artifact, role="prediction",
                plan=plan, source_sha256=source_sha256,
                valid_domain_ref=mask_ref, variance_ref=variance_ref,
            )
            created_refs.append(prediction_ref)
            for artifact in artifacts:
                artifact.ledger_registered = await _register_ledger(
                    session_id,
                    artifact,
                    role=artifact.role,
                    plan=plan,
                    source_sha256=source_sha256,
                )
            _check_cancel(cancel_token)

            residual_ref: Optional[str] = None
            residual_summary = execution.residual_summary or ResidualSummary(
                status="unavailable",
                reason_code=PREDICTION_VALIDATION_UNAVAILABLE,
                note="OOF residuals were not computed.",
                scheme=plan.validation_scheme,
                folds=plan.validation_folds,
            )
            if execution.residual_fc is not None:
                try:
                    residual_ref = str(await session_data_manager.store(
                        session_id,
                        execution.residual_fc,
                        prefix="prediction-residual",
                    ))
                    created_refs.append(residual_ref)
                except Exception as exc:
                    residual_summary = ResidualSummary(
                        status="unavailable",
                        reason_code=PREDICTION_RESIDUAL_STORE_FAILED,
                        note=f"{type(exc).__name__}: {exc}"[:500],
                        scheme=plan.validation_scheme,
                        folds=plan.validation_folds,
                    )
            _check_cancel(cancel_token)

            variance_units = f"({plan.value_unit})^2" if variance_artifact is not None else None
            product = PredictionProduct(
                plan=plan,
                prediction=prediction_artifact,
                valid_domain=mask_artifact,
                variance=variance_artifact,
                variance_units=variance_units,
                stddev_derivation="sqrt(variance)" if variance_artifact is not None else None,
                residual_ref=residual_ref,
                residual_summary=residual_summary,
                source_sha256=source_sha256,
                provenance=provenance,
                limitations=_limitations(plan.method),
            )
            execution.product = product
            return execution
        except BaseException:
            for path in published:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            for ref in created_refs:
                try:
                    await session_data_manager.delete_ref(session_id, ref)
                except Exception:
                    logger.debug("prediction ref cleanup failed for %s", ref, exc_info=True)
            raise
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
    except PredictionError:
        raise
    except OperationCancelled as exc:
        raise PredictionError(PREDICTION_CANCELLED, str(exc)) from exc
    except Exception as exc:
        raise PredictionError(PREDICTION_MATERIALIZATION_FAILED, f"{type(exc).__name__}: {exc}") from exc


async def _to_thread_compute(
    plan: PredictionPlan, source: Any, cancel_token: Any,
) -> Tuple[PredictionExecution, Dict[str, Any]]:
    import asyncio

    return await asyncio.to_thread(_compute_prediction, plan, source, cancel_token)


async def _to_thread_materialize(
    path: Path, array: np.ndarray, **kwargs: Any,
) -> RasterProductArtifact:
    import asyncio

    return await asyncio.to_thread(_materialize_geotiff, path, array, **kwargs)


__all__ = [
    "PredictionError",
    "PredictionGrid",
    "PredictionPlan",
    "PredictionProduct",
    "PredictionExecution",
    "RasterProductArtifact",
    "RasterStats",
    "ResidualFoldSummary",
    "ResidualSummary",
    "compile_prediction_plan",
    "execute_prediction",
]
