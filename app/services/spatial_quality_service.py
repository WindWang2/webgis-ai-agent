"""
Spatial Data Quality Engine: Audits GeoJSON datasets across 5 dimensions:
1. Geometry (invalid, self-intersection, empty, duplicate, ring/sliver check)
2. Topology (overlap, gap, duplicate features, near-duplicate vertices, dangling endpoints)
3. CRS (missing CRS, suspicious CRS, geo-vs-projected measurement warning)
4. Attributes (schema, null ratio, duplicate primary IDs, type inconsistencies, numeric outliers > 3 std dev)
5. Spatial sanity (invalid bbox, Null Island (0,0), impossible lat/lon (>90/180), extreme coordinates)

Emits structured SpatialQualityReport with explicit severity levels (info, warning, error, blocking).
"""

import math
import json
import logging
from typing import List, Dict, Any, Optional, Set, Tuple
from pydantic import BaseModel, Field
import numpy as np

from shapely.geometry import (
    shape,
    Polygon,
    MultiPolygon,
    LineString,
    MultiLineString,
    Point,
)
from shapely.validation import explain_validity
from shapely.strtree import STRtree

logger = logging.getLogger(__name__)


def _crs_is_geographic(crs: str) -> bool:
    """Issue #597: geographic-vs-projected must come from the CRS database,
    not a name whitelist. A whitelist like {EPSG:4326, WGS84, CRS84, EPSG:4490}
    silently treats EPSG:4269 and other geographic CRSs as projected, so their
    degree-based distances hit meter thresholds (kilometer-scale false
    positives). pyproj is imported lazily (an undeclared optional dependency
    in this codebase, see app/services/network); when it is unavailable, fall
    back to the legacy whitelist.
    """
    if not crs:
        return False
    raw = str(crs).strip()
    alias = {"CRS84": "OGC:CRS84", "CRS:84": "OGC:CRS84"}.get(raw.upper())
    try:
        import pyproj
    except ImportError:
        return raw.upper() in {"EPSG:4326", "WGS84", "CRS84", "EPSG:4490"}
    for candidate in (raw, alias):
        if not candidate:
            continue
        try:
            return bool(pyproj.CRS.from_user_input(candidate).is_geographic)
        except Exception:  # noqa: BLE001 unknown/shorthand CRS strings
            continue
    # Unrecognized CRS: preserve legacy behavior (treated as projected).
    return False


class QualityIssue(BaseModel):
    dimension: str      # "geometry", "topology", "crs", "attributes", "spatial_sanity"
    code: str           # Issue identification code
    level: str          # "info", "warning", "error", "blocking"
    message: str
    feature_index: Optional[int] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    # ── Wave-4 additive convergence (audit 08 §4.1/§6.2.3) ────────────────
    # This engine's QualityIssue previously had NO repair linkage — a second,
    # divergent taxonomy from app/lib/data/quality.py. Every audit issue now
    # states whether a deterministic repair op exists and which REMEDIATION_OPS
    # entry would back it (resolved through data_ingest.repair_planning's W3
    # mapping — NOT a second repair vocabulary). Existing codes/severity
    # semantics are unchanged (additive fields only, honest False/None when no
    # backing op exists).
    repairable: bool = False
    remediation_op: Optional[str] = None


# Audit code → app/lib/data/quality.py diagnostic code (alias layer between
# the two taxonomies; the code→OP mapping itself stays single-sourced in
# data_ingest.repair_planning). Absent = no deterministic repair op — honest
# (repairable=False, remediation_op=None), never force-fitted.
_AUDIT_CODE_TO_QUALITY_CODE: Dict[str, str] = {
    "MISSING_CRS": "crs_missing",
    "SUSPICIOUS_CRS": "crs_suspicious",
    "IMPOSSIBLE_LAT_LON": "impossible_coordinates",
    "NULL_ISLAND": "zero_coordinates",
    "EMPTY_GEOMETRY": "empty_geometry",
    "INVALID_GEOMETRY": "invalid_geometry",
    # Unclosed/short rings are malformed polygons; make_valid is the canonical
    # deterministic fix attempt (may legitimately fail → repair re-audits).
    "RING_CHECK_FAILED": "invalid_geometry",
    "SELF_INTERSECTION": "self_intersection",
    "DUPLICATE_GEOMETRY": "duplicate_geometries",
    "DUPLICATE_FEATURE": "duplicate_geometries",
    "DUPLICATE_PRIMARY_KEY": "duplicate_rows",
    "HIGH_NULL_RATIO": "null_heavy_field",
}


def repair_linkage_for_code(code: str) -> Tuple[bool, Optional[str]]:
    """audit code → (repairable, remediation_op|None) via the W3 mapping.

    repairable = a REMEDIATION_OPS-backed proposal exists (mirrors
    app/lib/data/quality.py where e.g. crs_missing is repairable even though
    it needs a user-declared CRS — auto_applicability is a separate dimension
    carried by the proposal/plan, not by this flag).
    """
    from app.services.data_ingest.repair_planning import (
        propose_repairs_for_issue_codes,
    )

    lib_code = _AUDIT_CODE_TO_QUALITY_CODE.get(str(code))
    if not lib_code:
        return False, None
    proposals = propose_repairs_for_issue_codes([lib_code])
    if not proposals:
        return False, None
    return True, proposals[0].operation


class SpatialQualityReport(BaseModel):
    dataset_id: str = "dataset"
    total_features: int = 0
    issue_summary: Dict[str, int] = Field(
        default_factory=lambda: {"info": 0, "warning": 0, "error": 0, "blocking": 0}
    )
    issues: List[QualityIssue] = Field(default_factory=list)
    overall_status: str = "passed"  # "passed", "warning", "blocking"
    # Issue #539: the topology (pairwise) dimension is bounded; when a budget
    # binds, the report says so explicitly instead of silently skipping checks.
    # Consumers asserting "all issues" must honor `truncated`/`truncated_count`.
    truncated: bool = False
    truncated_count: int = 0
    truncation_details: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


class SpatialQualityEngine:
    # Issue #539: bounds for the O(P²)-degenerate pairwise topology audit.
    # Class attributes so tests/reviewers can tune. When a budget binds the
    # returned report carries `truncated=True` + truncation_details; results
    # are NEVER silently dropped.
    MAX_CANDIDATES_PER_FEATURE = 300   # candidate pairs (j>i) examined per feature
    MAX_TOPOLOGY_ISSUES = 5000         # global topology-dimension issue budget
    MAX_ISSUES_PER_CODE = 200
    MAX_TOTAL_ISSUES = 2000
    MAX_DANGLING_CANDIDATES = 200      # endpoints scanned per dangling check

    @classmethod
    def audit_dataset(
        cls,
        geojson_data: Dict[str, Any],
        crs: str | None = None,
        dataset_id: Optional[str] = None,
    ) -> SpatialQualityReport:
        """
        Audits a GeoJSON dataset across all 5 spatial quality dimensions.
        """
        if dataset_id is None:
            dataset_id = geojson_data.get("name") or geojson_data.get("id") or "dataset"

        features = geojson_data.get("features")
        if geojson_data.get("type") == "Feature":
            features = [geojson_data]
        elif not isinstance(features, list):
            features = []

        total_features = len(features)
        issues: List[QualityIssue] = []
        counts_by_code: Dict[str, int] = {}
        counts_by_level: Dict[str, int] = {}
        omitted_issues: Dict[str, int] = {}
        omitted_levels: Dict[str, str] = {}

        def emit_issue(**values: Any) -> None:
            code = str(values.get("code", "unknown"))
            level = str(values.get("level", "info"))
            counts_by_code[code] = counts_by_code.get(code, 0) + 1
            counts_by_level[level] = counts_by_level.get(level, 0) + 1
            if counts_by_code[code] > cls.MAX_ISSUES_PER_CODE or len(issues) >= cls.MAX_TOTAL_ISSUES:
                omitted_issues[code] = omitted_issues.get(code, 0) + 1
                severity = {"info": 0, "warning": 1, "error": 2, "blocking": 3}
                if severity.get(level, 0) >= severity.get(omitted_levels.get(code, "info"), 0):
                    omitted_levels[code] = level
                return
            issues.append(QualityIssue(**values))

        # ----------------------------------------------------
        # Dimension 3: CRS Checks
        # ----------------------------------------------------
        geojson_crs = geojson_data.get("crs")
        # GIS-15: if the caller passed crs=None but the GeoJSON carries a `crs`
        # member, fall back to that before any .upper() call. The GeoJSON spec
        # default when no crs is declared anywhere is EPSG:4326.
        if not crs:
            if isinstance(geojson_crs, dict):
                props = geojson_crs.get("properties") or {}
                crs = props.get("name") or props.get("code")
            if not crs:
                from app.services.spatial_quality_gate import infer_crs
                inference = infer_crs(geojson_data)
                inferred = inference.get("crs") if inference.get("confidence") in {"high", "medium"} else None
                crs = inferred or "EPSG:4326"
                if features and (inferred != "EPSG:4326" or inference.get("confidence") != "high"):
                    emit_issue(dimension="crs", code="MISSING_CRS", level="warning",
                               message="Dataset CRS is undeclared; confirm the inferred CRS before publishing.",
                               details={"inferred_crs": inferred, "confidence": inference.get("confidence")})
        if not geojson_crs and crs.upper() in ["UNKNOWN", "MISSING"]:
            emit_issue(
                    dimension="crs",
                    code="MISSING_CRS",
                    level="info",
                    message="Dataset is missing explicit CRS definition. Defaulting to EPSG:4326.",
                )
            crs = "EPSG:4326"

        is_geographic = _crs_is_geographic(crs)
        if is_geographic:
            emit_issue(
                    dimension="crs",
                    code="GEO_VS_PROJECTED_MEASUREMENT_WARNING",
                    level="info",
                    message="Geographic CRS (EPSG:4326) detected. Spatial area/distance operations will produce degree-based values rather than metric measurements.",
                )

        # ----------------------------------------------------
        # Dimension 5: Spatial Sanity - Header BBOX Check
        # ----------------------------------------------------
        declared_bbox = geojson_data.get("bbox")
        if declared_bbox:
            if not isinstance(declared_bbox, (list, tuple)) or len(declared_bbox) < 4:
                emit_issue(
                        dimension="spatial_sanity",
                        code="INVALID_BBOX",
                        level="warning",
                        message="Top-level GeoJSON bbox format is invalid.",
                        details={"bbox": declared_bbox},
                    )
            else:
                minx, miny, maxx, maxy = declared_bbox[:4]
                if minx > maxx or miny > maxy:
                    emit_issue(
                            dimension="spatial_sanity",
                            code="INVALID_BBOX",
                            level="warning",
                            message=f"Top-level GeoJSON bbox bounds are inverted: [{minx}, {miny}, {maxx}, {maxy}].",
                            details={"bbox": declared_bbox},
                        )

        parsed_geometries: List[Tuple[int, Any, Dict[str, Any]]] = []

        # ----------------------------------------------------
        # Dimension 1 & 5: Feature Geometry & Spatial Sanity
        # ----------------------------------------------------
        for idx, feat in enumerate(features):
            if not isinstance(feat, dict):
                emit_issue(
                        dimension="geometry",
                        code="INVALID_FEATURE_FORMAT",
                        level="blocking",
                        message=f"Feature {idx} is not a valid JSON dictionary.",
                        feature_index=idx,
                    )
                continue

            geom_raw = feat.get("geometry")

            # Geometry: Empty / Null Check
            if geom_raw is None:
                emit_issue(
                        dimension="geometry",
                        code="EMPTY_GEOMETRY",
                        level="blocking",
                        message=f"Feature {idx} has null or missing geometry.",
                        feature_index=idx,
                    )
                continue

            # Validate serialized rings before Shapely silently closes them.
            if isinstance(geom_raw, dict) and geom_raw.get("type") in ("Polygon", "MultiPolygon"):
                polygons = [geom_raw.get("coordinates", [])] if geom_raw.get("type") == "Polygon" else geom_raw.get("coordinates", [])
                if isinstance(polygons, list):
                    for polygon in polygons:
                        if not isinstance(polygon, list):
                            continue
                        for ring in polygon:
                            if isinstance(ring, list) and ring and (len(ring) < 4 or ring[0] != ring[-1]):
                                emit_issue(dimension="geometry", code="RING_CHECK_FAILED", level="error", message=f"Feature {idx} serialized polygon ring is short or unclosed.", feature_index=idx)
            try:
                geom = shape(geom_raw)
            except Exception as e:
                emit_issue(
                        dimension="geometry",
                        code="INVALID_GEOMETRY_SYNTAX",
                        level="blocking",
                        message=f"Feature {idx} geometry cannot be parsed: {e}",
                        feature_index=idx,
                    )
                continue

            if geom.is_empty:
                emit_issue(
                        dimension="geometry",
                        code="EMPTY_GEOMETRY",
                        level="error",
                        message=f"Feature {idx} has an empty geometry.",
                        feature_index=idx,
                    )
                continue

            props = feat.get("properties") or {}
            parsed_geometries.append((idx, geom, props))

            # 1a. Invalid geometry & self-intersection
            if not geom.is_valid:
                reason = explain_validity(geom)
                is_self_intersect = "Self-intersection" in reason or "self-intersection" in reason
                emit_issue(
                        dimension="geometry",
                        code="SELF_INTERSECTION" if is_self_intersect else "INVALID_GEOMETRY",
                        level="blocking" if is_self_intersect or "Nested shells" in reason else "error",
                        message=f"Feature {idx} has invalid geometry: {reason}",
                        feature_index=idx,
                        details={"reason": reason},
                    )
            elif isinstance(geom, (LineString, MultiLineString)) and not geom.is_simple:
                emit_issue(
                        dimension="geometry",
                        code="SELF_INTERSECTION",
                        level="error",
                        message=f"Feature {idx} LineString contains self-intersections.",
                        feature_index=idx,
                    )

            # 1c. Sliver Check
            if isinstance(geom, (Polygon, MultiPolygon)):
                components = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
                sliver_part = max(components, key=lambda part: part.length ** 2 / max(part.area, 1e-300))
                area = sliver_part.area
                perimeter = sliver_part.length
                if area > 0 and perimeter > 0:
                    iso_ratio = (perimeter ** 2) / area
                    if iso_ratio > 1000.0:
                        emit_issue(
                                dimension="geometry",
                                code="SLIVER_POLYGON",
                                level="warning",
                                message=f"Feature {idx} is a sliver polygon with high perimeter-to-area ratio ({iso_ratio:.1f}).",
                                feature_index=idx,
                                details={"area": area, "perimeter": perimeter, "isoperimetric_ratio": iso_ratio},
                            )

            # 5a. Extreme coordinates / Impossible Lat/Lon / Null Island
            bounds = geom.bounds  # (minx, miny, maxx, maxy)
            minx, miny, maxx, maxy = bounds

            if any(math.isnan(c) or math.isinf(c) for c in bounds) or max(abs(minx), abs(miny), abs(maxx), abs(maxy)) > 1e10:
                emit_issue(
                        dimension="spatial_sanity",
                        code="EXTREME_COORDINATES",
                        level="blocking",
                        message=f"Feature {idx} contains extreme or NaN/Inf coordinates.",
                        feature_index=idx,
                        details={"bounds": bounds},
                    )

            if is_geographic:
                if abs(minx) > 180 or abs(maxx) > 180 or abs(miny) > 90 or abs(maxy) > 90:
                    emit_issue(
                            dimension="spatial_sanity",
                            code="IMPOSSIBLE_LAT_LON",
                            level="blocking",
                            message=f"Feature {idx} has coordinates exceeding WGS84 latitude/longitude bounds [-180, 180], [-90, 90].",
                            feature_index=idx,
                            details={"bounds": bounds},
                        )
                    emit_issue(
                            dimension="crs",
                            code="SUSPICIOUS_CRS",
                            level="warning",
                            message=f"Feature {idx} coordinates exceed 180 degrees in EPSG:4326; dataset may be in a projected CRS.",
                            feature_index=idx,
                            details={"bounds": bounds},
                        )

            # Null Island check (0,0)
            centroid = geom.centroid
            if max(abs(value) for value in geom.bounds) < 1e-7:
                emit_issue(
                        dimension="spatial_sanity",
                        code="NULL_ISLAND",
                        level="warning",
                        message=f"Feature {idx} is located at or very near Null Island (0, 0).",
                        feature_index=idx,
                        details={"centroid": (centroid.x, centroid.y)},
                    )

        # Check declared bbox vs calculated bounds
        if declared_bbox and len(declared_bbox) >= 4 and parsed_geometries:
            d_minx, d_miny, d_maxx, d_maxy = declared_bbox[:4]
            c_minx = min(g.bounds[0] for _, g, _ in parsed_geometries)
            c_miny = min(g.bounds[1] for _, g, _ in parsed_geometries)
            c_maxx = max(g.bounds[2] for _, g, _ in parsed_geometries)
            c_maxy = max(g.bounds[3] for _, g, _ in parsed_geometries)

            if abs(d_minx - c_minx) > 1e-4 or abs(d_miny - c_miny) > 1e-4 or abs(d_maxx - c_maxx) > 1e-4 or abs(d_maxy - c_maxy) > 1e-4:
                emit_issue(
                        dimension="spatial_sanity",
                        code="INVALID_BBOX",
                        level="warning",
                        message="Declared GeoJSON bbox does not match actual calculated dataset bounding box.",
                        details={
                            "declared_bbox": [d_minx, d_miny, d_maxx, d_maxy],
                            "calculated_bbox": [c_minx, c_miny, c_maxx, c_maxy],
                        },
                    )

        # ----------------------------------------------------
        # Dimension 1 (cont): Duplicate Geometries
        # ----------------------------------------------------
        seen_wkb: Dict[bytes, int] = {}
        for idx, geom, _ in parsed_geometries:
            wkb = geom.wkb
            if wkb in seen_wkb:
                orig_idx = seen_wkb[wkb]
                emit_issue(
                        dimension="geometry",
                        code="DUPLICATE_GEOMETRY",
                        level="warning",
                        message=f"Feature {idx} has duplicate geometry identical to feature {orig_idx}.",
                        feature_index=idx,
                        details={"duplicate_of": orig_idx},
                    )
            else:
                seen_wkb[wkb] = idx

        # ----------------------------------------------------
        # Dimension 2: Topology Checks
        # ----------------------------------------------------
        # PERF (#539): candidates come from a bbox-only STRtree, so bbox-nested
        # data (concentric rings / nested buffers) degenerates to an all-pairs
        # scan with up to 5 GEOS predicates per pair and up to 3 issues per
        # pair — O(P²) with no bound (measured 33 s @ 800 rings; ~quadratic).
        # The work is bounded by class-level budgets (see class docstring);
        # when a budget binds, truncation facts are recorded and reported below
        # (report.truncated / truncated_count / truncation_details).
        truncation_reasons: List[str] = []
        topology_issues_reported = 0
        topology_pairs_examined = 0
        candidates_skipped = 0
        dangling_undetermined = 0

        if parsed_geometries:
            valid_shapes = [g for _, g, _ in parsed_geometries]
            idx_map = [idx for idx, _, _ in parsed_geometries]
            props_map = [props for _, _, props in parsed_geometries]

            tree = STRtree(valid_shapes)
            line_endpoints: List[Tuple[Point, int]] = []

            # GIS-16 (deep-audit round 4): the gap thresholds were absolute
            # DEGREES (1e-5 ≈ 1.1 m at the equator), which became a no-op for
            # projected CRS (1e-5 m = 10 microns never matches). Scale by CRS:
            # geographic keeps degree thresholds (~1.1 m gap / ~0.11 m
            # near-duplicate); a projected CRS uses the equivalent METER
            # thresholds. Computed once here — the pair loop and the candidate
            # query below both need them.
            gap_threshold = 1e-5 if is_geographic else 1.0  # ~1.1 m at equator
            dup_threshold = 1e-6 if is_geographic else 0.1  # ~0.11 m at equator
            # Issue #597: the overlap-area filter must also be an absolute
            # value in the CRS's native units. The old 1e-7 was unit-blind:
            # 1e-7 deg² ≈ 1239 m² at the equator silently skipped nested
            # polygons under ~0.1 ha, while 1e-7 m² is effectively zero (any
            # numeric-noise sliver reported). Express the threshold in m² and
            # convert per CRS (1° ≈ 111320 m at the equator — same
            # approximation the gap thresholds use).
            overlap_area_threshold = 1.0 / (111320.0 ** 2) if is_geographic else 1.0

            # Endpoint inventory must be complete even when pairwise diagnostics hit a cap.
            for f_idx_i, geom_i, _props_i in parsed_geometries:
                # Collect line endpoints for dangling endpoint checks
                if isinstance(geom_i, LineString):
                    coords = list(geom_i.coords)
                    if coords:
                        line_endpoints.append((Point(coords[0]), f_idx_i))
                        line_endpoints.append((Point(coords[-1]), f_idx_i))
                elif isinstance(geom_i, MultiLineString):
                    for ls in geom_i.geoms:
                        coords = list(ls.coords)
                        if coords:
                            line_endpoints.append((Point(coords[0]), f_idx_i))
                            line_endpoints.append((Point(coords[-1]), f_idx_i))

            issue_cap_hit = False
            for i, (f_idx_i, geom_i, props_i) in enumerate(parsed_geometries):
                # Issue #597: query with the geometry buffered by the gap
                # threshold, not the bare geometry. STRtree.query() is a
                # bbox-only filter (it compares bounding boxes), so "parallel
                # adjacent" geometries — bboxes separated by a small gap with
                # no overlap — were never candidates and the TOPOLOGY_GAP /
                # NEAR_DUPLICATE checks were dead code for exactly the common
                # adjacent-parcel case (the #538 sibling fix applied the same
                # buffered-query principle to dangling endpoints). The precise
                # distance re-check below stays the final filter.
                candidates = tree.query(geom_i.buffer(gap_threshold))
                examined_for_i = 0
                for cand_pos in candidates:
                    j = int(cand_pos)
                    if j <= i:
                        continue
                    if issue_cap_hit:
                        break
                    # Per-feature pair budget: after this feature's allotment
                    # is spent, the rest of its candidates are skipped (and
                    # counted — never silently).
                    if examined_for_i >= cls.MAX_CANDIDATES_PER_FEATURE:
                        candidates_skipped += 1
                        continue
                    examined_for_i += 1
                    topology_pairs_examined += 1
                    f_idx_j = idx_map[j]
                    geom_j = valid_shapes[j]
                    props_j = props_map[j]

                    # Topology: Duplicate Feature
                    if geom_i.equals(geom_j):
                        if props_i == props_j:
                            emit_issue(
                                    dimension="topology",
                                    code="DUPLICATE_FEATURE",
                                    level="warning",
                                    message=f"Feature {f_idx_j} is a duplicate feature (identical geometry and attributes to feature {f_idx_i}).",
                                    feature_index=f_idx_j,
                                    details={"duplicate_of": f_idx_i},
                                )
                            topology_issues_reported += 1
                            if topology_issues_reported >= cls.MAX_TOPOLOGY_ISSUES:
                                issue_cap_hit = True
                                break

                    # Topology: Overlap check for Polygons
                    if isinstance(geom_i, (Polygon, MultiPolygon)) and isinstance(geom_j, (Polygon, MultiPolygon)):
                        if geom_i.overlaps(geom_j) or (geom_i.intersects(geom_j) and geom_i.intersection(geom_j).area > overlap_area_threshold):
                            emit_issue(
                                    dimension="topology",
                                    code="TOPOLOGY_OVERLAP",
                                    level="error",
                                    message=f"Feature {f_idx_i} overlaps with feature {f_idx_j}.",
                                    feature_index=f_idx_i,
                                    details={"overlaps_with": f_idx_j},
                                )
                            topology_issues_reported += 1
                            if topology_issues_reported >= cls.MAX_TOPOLOGY_ISSUES:
                                issue_cap_hit = True
                                break

                    # Topology: Gap check (adjacent polygons with tiny gap)
                    # GIS-16: thresholds are precomputed per CRS (see above).
                    dist = geom_i.distance(geom_j)
                    if 0 < dist < gap_threshold:
                        emit_issue(
                                dimension="topology",
                                code="TOPOLOGY_GAP",
                                level="warning",
                                message=f"Small gap ({dist:.6f}) detected between feature {f_idx_i} and feature {f_idx_j}.",
                                feature_index=f_idx_i,
                                details={"gap_distance": dist, "adjacent_feature": f_idx_j},
                            )
                        topology_issues_reported += 1
                        if topology_issues_reported >= cls.MAX_TOPOLOGY_ISSUES:
                            issue_cap_hit = True
                            break

                    # Topology: Near-duplicate vertices between features
                    # Already reported as TOPOLOGY_GAP for this pair; skip duplicate.
                    gap_reported = 0 < dist < gap_threshold
                    if 0 < dist < dup_threshold and not gap_reported:
                        emit_issue(
                                dimension="topology",
                                code="NEAR_DUPLICATE_VERTICES",
                                level="warning",
                                message=f"Near-duplicate vertices detected between feature {f_idx_i} and feature {f_idx_j} (distance {dist:.8f}).",
                                feature_index=f_idx_i,
                                details={"distance": dist, "other_feature": f_idx_j},
                            )
                        topology_issues_reported += 1
                        if topology_issues_reported >= cls.MAX_TOPOLOGY_ISSUES:
                            issue_cap_hit = True
                            break
                if issue_cap_hit:
                    break

            if topology_pairs_examined > 0 and candidates_skipped > 0:
                truncation_reasons.append("candidates_budget")
            if issue_cap_hit:
                truncation_reasons.append("max_issues")

            # Dangling endpoints check
            if line_endpoints:
                pt_geoms = [pt for pt, _ in line_endpoints]
                pt_tree = STRtree(pt_geoms)
                # dup_threshold: the CRS-aware value hoisted above (same one
                # the pair loop and the buffered candidate query use).
                for pt_idx, (pt, f_idx) in enumerate(line_endpoints):
                    # Issue #538: querying with the bare Point made the
                    # tolerance dead code — a point's bounding box is
                    # degenerate (zero area), so bbox-only STRtree.query()
                    # only ever returned bit-identical endpoints and
                    # near-but-not-identical shared endpoints were falsely
                    # reported dangling. A buffered query geometry expands the
                    # bbox to "everything within dup_threshold"; the precise
                    # distance re-check below stays the final filter.
                    near_pts = pt_tree.query(pt.buffer(dup_threshold))
                    connected = False
                    inspected = 0
                    budget_exhausted = False
                    for candidate_idx in near_pts:
                        cand_idx_int = int(candidate_idx)
                        if cand_idx_int == pt_idx:
                            continue
                        # PERF (#539): when many endpoints coincide (hub-and-
                        # spoke data), a point's candidate set is O(L) and the
                        # distance recheck is O(L²) overall — bounded scan. If
                        # the budget is spent WITHOUT a verdict, do NOT guess:
                        # the endpoint stays unflagged and is counted as
                        # undetermined (a false "dangling" would be worse).
                        if inspected >= cls.MAX_DANGLING_CANDIDATES:
                            dangling_undetermined += 1
                            budget_exhausted = True
                            break
                        inspected += 1
                        if pt.distance(pt_geoms[cand_idx_int]) < dup_threshold:
                            connected = True
                            break
                    # `inspected == MAX_DANGLING_CANDIDATES` does NOT by itself
                    # mean the verdict is unknown: if the candidate list ran out
                    # at exactly the budget boundary, every candidate was scanned
                    # and the endpoint IS dangling. Only a scan the budget cut
                    # short (budget_exhausted) stays unflagged/undetermined —
                    # the old `inspected < MAX` test silently dropped that
                    # boundary case (no issue, no undetermined count, no
                    # truncation reason).
                    if not connected and not budget_exhausted:
                        emit_issue(
                                dimension="topology",
                                code="DANGLING_ENDPOINT",
                                level="warning",
                                message=f"Feature {f_idx} has a dangling line endpoint at ({pt.x}, {pt.y}).",
                                feature_index=f_idx,
                                details={"endpoint": (pt.x, pt.y)},
                            )
                if dangling_undetermined > 0:
                    truncation_reasons.append("dangling_budget")

        # ----------------------------------------------------
        # Dimension 4: Attributes Checks
        # ----------------------------------------------------
        if features:
            feature_prop_keys = [
                set(f.get("properties", {}).keys())
                for f in features
                if isinstance(f, dict) and isinstance(f.get("properties"), dict)
            ]
            if feature_prop_keys:
                all_keys = set().union(*feature_prop_keys)
                common_keys = set.intersection(*feature_prop_keys) if feature_prop_keys else set()

                if len(common_keys) < len(all_keys):
                    emit_issue(
                            dimension="attributes",
                            code="INCONSISTENT_SCHEMA",
                            level="info",
                            message="Dataset features have inconsistent property schemas across records.",
                            details={"all_keys": list(all_keys), "missing_keys": list(all_keys - common_keys)},
                        )

                null_counts = {k: 0 for k in all_keys}
                type_map: Dict[str, Set[type]] = {k: set() for k in all_keys}
                numeric_values: Dict[str, List[Tuple[int, float]]] = {k: [] for k in all_keys}
                id_values: Dict[str, List[Tuple[int, Any]]] = {}

                primary_id_fields = {"id", "ID", "fid", "gid", "uuid", "key", "pk"}

                for idx, feat in enumerate(features):
                    if not isinstance(feat, dict):
                        continue
                    props = feat.get("properties") or {}

                    if "id" in feat:
                        id_values.setdefault("top_level_id", []).append((idx, feat["id"]))

                    for k in all_keys:
                        val = props.get(k)
                        if val is None or val == "" or (isinstance(val, float) and math.isnan(val)):
                            null_counts[k] += 1
                        else:
                            type_map[k].add(type(val))
                            if isinstance(val, (int, float)) and not isinstance(val, bool):
                                # F284：任意精度大整数（如 10**400）转 float 会抛
                                # OverflowError 逃逸为 500；非有限值也不参与
                                # 数值离群统计（否则 mean/std 变 nan 无意义）。
                                try:
                                    numeric_val = float(val)
                                except (OverflowError, ValueError):
                                    numeric_val = None
                                if numeric_val is not None and math.isfinite(numeric_val):
                                    numeric_values[k].append((idx, numeric_val))
                            if k.lower() in primary_id_fields:
                                id_values.setdefault(k, []).append((idx, val))

                # Null ratio check (> 50%)
                for k, count in null_counts.items():
                    null_ratio = count / total_features
                    if null_ratio > 0.5:
                        emit_issue(
                                dimension="attributes",
                                code="HIGH_NULL_RATIO",
                                level="warning",
                                message=f"Attribute '{k}' has a high null ratio ({null_ratio:.1%}).",
                                details={"attribute": k, "null_ratio": null_ratio, "null_count": count},
                            )

                # Duplicated primary IDs
                for id_field, val_list in id_values.items():
                    seen_ids: Dict[Any, int] = {}
                    for idx, val in val_list:
                        key = json.dumps(val, sort_keys=True, ensure_ascii=False, default=str)
                        if key in seen_ids:
                            orig_idx = seen_ids[key]
                            emit_issue(
                                    dimension="attributes",
                                    code="DUPLICATE_PRIMARY_KEY",
                                    level="error",
                                    message=f"Duplicate primary ID '{val}' found in field '{id_field}' at feature {idx} (first seen at feature {orig_idx}).",
                                    feature_index=idx,
                                    details={"field": id_field, "duplicate_value": val, "original_index": orig_idx},
                                )
                        else:
                            seen_ids[key] = idx

                # Type inconsistencies
                for k, types in type_map.items():
                    non_numeric_types = {t for t in types if t not in (int, float)}
                    if len(types) > 1 and (len(non_numeric_types) > 1 or (non_numeric_types and (int in types or float in types))):
                        type_names = [t.__name__ for t in types]
                        emit_issue(
                                dimension="attributes",
                                code="TYPE_INCONSISTENCY",
                                level="warning",
                                message=f"Attribute '{k}' has inconsistent data types across features: {type_names}.",
                                details={"attribute": k, "types": type_names},
                            )

                # Numeric outliers (> 3 std dev)
                for k, vals in numeric_values.items():
                    if len(vals) >= 3:
                        num_array = np.array([v for _, v in vals])
                        mean = float(np.mean(num_array))
                        std = float(np.std(num_array))
                        if std > 1e-8:
                            for idx, val in vals:
                                z_score = abs(val - mean) / std
                                if z_score > 3.0:
                                    emit_issue(
                                            dimension="attributes",
                                            code="NUMERIC_OUTLIER",
                                            level="warning",
                                            message=f"Attribute '{k}' value {val} at feature {idx} is a numeric outlier ({z_score:.2f} std dev from mean).",
                                            feature_index=idx,
                                            details={"attribute": k, "value": val, "z_score": z_score, "mean": mean, "std": std},
                                        )

        # ----------------------------------------------------
        # Summary & Status
        # ----------------------------------------------------
        summary = {"blocking": 0, "error": 0, "warning": 0, "info": 0, **counts_by_level}
        if omitted_issues:
            truncation_reasons.append("issue_budget")
        if summary["blocking"] > 0 or summary["error"] > 0:
            overall_status = "blocking"
        elif summary["warning"] > 0:
            overall_status = "warning"
        else:
            overall_status = "passed"

        truncated = bool(truncation_reasons)
        truncation_details = None
        if truncated:
            truncation_details = {
                "reasons": truncation_reasons,
                "issues_omitted_by_code": omitted_issues,
                "omitted_issue_levels": omitted_levels,
                "topology_pairs_examined": topology_pairs_examined,
                "topology_issues_reported": topology_issues_reported,
                "topology_issues_emitted": sum(issue.dimension == "topology" for issue in issues),
                "candidates_skipped_by_budget": candidates_skipped,
                "dangling_endpoints_undetermined": dangling_undetermined,
            }

        # ----------------------------------------------------
        # Wave-4 repair linkage (additive): annotate every emitted issue with
        # repairable/remediation_op resolved through the W3 mapping — a
        # single bounded pass keyed by code (never per-issue re-resolution).
        # ----------------------------------------------------
        linkages = {
            code: repair_linkage_for_code(code) for code in {issue.code for issue in issues}
        }
        for issue in issues:
            issue.repairable, issue.remediation_op = linkages[issue.code]

        return SpatialQualityReport(
            dataset_id=dataset_id,
            total_features=total_features,
            overall_status=overall_status,
            issue_summary=summary,
            issues=issues,
            truncated=truncated,
            truncated_count=candidates_skipped + dangling_undetermined + sum(omitted_issues.values()),
            truncation_details=truncation_details,
        )
