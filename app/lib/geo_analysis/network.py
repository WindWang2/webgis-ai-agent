import heapq
import logging
import networkx as nx
import geopandas as gpd
import numpy as np
from shapely import STRtree
from shapely.geometry import Point, LineString, MultiLineString, mapping
from shapely.ops import unary_union, substring
from app.lib.geo_processor.core import GeoAnalysisResult
from app.lib.geo_processor.core import to_utm_gdf
# ADR-0052: 协作式取消检查点。cancellable() 在 chunk 边界读一次 contextvar，
# 未绑定 token 时开销为零；用户取消后长循环立即抛 OperationCancelled 退出，
# 真正释放 CPU 而不是只改 UI 状态。
from app.lib.cancellation import cancellable

logger = logging.getLogger(__name__)

# Mode -> cruise speed in metres/minute, consistent with the V2
# TravelProfile speed table. Replaces the binary 80/400 m/min model that
# silently treated every non-walking mode as driving (audit N-F04).
_MODE_SPEED_M_PER_MIN = {
    "walking": 80.0,    # 4.8 km/h
    "cycling": 250.0,   # 15 km/h
    "driving": 667.0,   # ~40 km/h
    "transit": 417.0,   # 25 km/h
}


def _speed_m_per_min(mode: str) -> float:
    return _MODE_SPEED_M_PER_MIN.get(mode, _MODE_SPEED_M_PER_MIN["driving"])

def calculate_isochrones(network_geojson: dict | str, facility_points: dict | str, travel_time_min: float, mode: str = 'walking') -> GeoAnalysisResult:
    """
    Build a true network graph and generate service areas (polygons) based on travel time.
    """
    try:
        # Use geo_processor for pre-processing
        res_net = to_utm_gdf(network_geojson)
        res_fac = to_utm_gdf(facility_points)

        # GIS-13: to_utm_gdf returns (None, None) on failure. A non-empty tuple
        # is always truthy, so `if not res_net` never fires — unpacking then
        # crashed on the next .iterrows()/.geometry access. Match density.py /
        # geometry_ops.py's `if result is None` pattern.
        if res_net is None or res_net[0] is None or res_fac is None or res_fac[0] is None:
            return GeoAnalysisResult(False, None, "Invalid input GeoJSON")
            
        gdf_network, utm_crs = res_net
        gdf_facilities, fac_crs = res_fac
        
        if utm_crs != fac_crs:
            gdf_facilities = gdf_facilities.to_crs(utm_crs)
        
        # Build NetworkX graph (MultiGraph to preserve parallel edges).
        # #443: iterate the geometry GeoSeries directly — the previous
        # ``iterrows()`` materialized a pandas (Geo)Series per feature, which
        # dominated the call on 20k+ feature networks (only .geometry is used).
        G = nx.MultiGraph()

        # Unary union nodes both crossings and shared interior vertices.
        lines = []
        for geom in gdf_network.geometry:
            if isinstance(geom, MultiLineString):
                lines.extend(geom.geoms)
            elif isinstance(geom, LineString):
                lines.append(geom)
        noded = unary_union(lines)
        parts = [noded] if isinstance(noded, LineString) else getattr(noded, "geoms", [])
        for part in parts:
            coords = list(part.coords)
            # Adjacent pairs intentionally omit the unmatched final endpoint.
            for start_node, end_node in zip(coords, coords[1:], strict=False):
                segment = LineString([start_node, end_node])
                G.add_edge(start_node, end_node, weight=float(segment.length), geometry=segment)

        isochrone_features = []
        max_dist = float(travel_time_min) * _speed_m_per_min(mode)
        total_clip_failures = 0

        nodes = list(G.nodes())
        if not nodes:
            return GeoAnalysisResult(False, None, "Network graph is empty")

        # Edge list for the facility→edge projection (#930 replaced the
        # vertex-only snap that displaced isochrones on long segments). Keep
        # (u, v, key, geometry) tuples: projection picks the host edge, then
        # Dijkstra seeds from its two endpoints.
        edge_list: list[tuple] = []
        for u, v, key, data in G.edges(keys=True, data=True):
            eg = data.get("geometry")
            if eg is not None and not eg.is_empty:
                edge_list.append((u, v, key, eg))
        if not edge_list:
            return GeoAnalysisResult(False, None, "Network graph is empty")

        # #991: ONE STRtree over the edge linestrings, built before the
        # facility loop. The previous per-facility scan called GEOS distance on
        # every edge — O(F×E), ~75ms per facility on a 20k-edge network, seconds
        # for a multi-facility task. tree.nearest returns the exact nearest
        # edge, so results match the brute-force scan.
        edge_tree = STRtree([eg for _u, _v, _k, eg in edge_list])

        # Road-width buffer for the network-constrained polygonization. The
        # previous ``MultiPoint(reachable_nodes).convex_hull`` enclosed rivers,
        # parks and any road-network hole in the convex envelope of reachable
        # nodes, and collapsed to a LineString for collinear roads (N-F01).
        # Buffering the union of reachable EDGE geometry yields a polygon that
        # follows the actual road network.
        _buffer_m = 30.0 if mode == "walking" else 20.0

        for idx, facility in cancellable(gdf_facilities.iterrows()):
            fac_geom = facility.geometry
            # GIS-P3-3: a Polygon/LineString facility has no .x/.y — that
            # AttributeError used to fail the WHOLE analysis for one bad
            # feature. Degrade to its representative point instead (mirrors
            # the nearest-neighbor path's Point filter).
            if fac_geom is None or fac_geom.is_empty:
                continue
            if fac_geom.geom_type != "Point":
                fac_geom = fac_geom.representative_point()
            start_point = np.array([fac_geom.x, fac_geom.y])
            fac_pt = Point(fac_geom.x, fac_geom.y)

            # Project facility onto nearest edge (replaces vertex snap #930).
            # STRtree.nearest gives the host edge index; GEOS nearest is exact,
            # so the projection equals the previous full edge scan.
            nearest_idx = edge_tree.nearest(fac_pt)
            if nearest_idx is None:
                continue
            u_host, v_host, key_host, geom_host = edge_list[int(nearest_idx)]
            try:
                proj = float(geom_host.project(fac_pt))
            except Exception:
                proj = 0.0
            w_host = float(geom_host.length) if geom_host.length else 0.0
            d_a = proj
            d_b = w_host - proj
            if d_a < 0:
                d_a = 0.0
            if d_b < 0:
                d_b = 0.0

            # Multi-source Dijkstra seeded with projection offsets
            lengths: dict = {}
            heap: list[tuple[float, tuple]] = []
            # Seed both endpoints - handle identical endpoints (loop)
            if u_host == v_host:
                init = min(d_a, d_b)
                if init <= max_dist:
                    lengths[u_host] = init
                    heapq.heappush(heap, (init, u_host))
            else:
                if d_a <= max_dist:
                    lengths[u_host] = d_a
                    heapq.heappush(heap, (d_a, u_host))
                if d_b <= max_dist:
                    # keep the smaller if both map to same node (unlikely)
                    if v_host not in lengths or d_b < lengths[v_host]:
                        lengths[v_host] = d_b
                        heapq.heappush(heap, (d_b, v_host))
            while heap:
                d_cur, u_cur = heapq.heappop(heap)
                if d_cur != lengths.get(u_cur):
                    continue
                if d_cur > max_dist:
                    continue
                for v_nbr, keys in G[u_cur].items():
                    for _ek, edata in keys.items():
                        wgt = edata.get("weight")
                        if wgt is None or wgt <= 0:
                            try:
                                wgt = float(edata.get("geometry").length) if edata.get("geometry") else 1.0
                            except Exception:
                                wgt = 1.0
                            if wgt <= 0:
                                wgt = 1.0
                        nd = d_cur + float(wgt)
                        if nd <= max_dist and nd < lengths.get(v_nbr, float("inf")):
                            lengths[v_nbr] = nd
                            heapq.heappush(heap, (nd, v_nbr))

            # Collect reachable EDGE geometry (network-constrained), not the
            # convex hull of reachable point samples. Partially-reachable
            # edges (one endpoint beyond the cutoff) are clipped at the
            # travel-budget fraction so the polygon does not over-extend past
            # the last reachable point (review C).
            #
            # Issue #443: this used to scan ALL E graph edges per facility
            # (O(F x E) Python-level iteration plus per-edge shapely substring
            # clipping on boundary edges; measured 7.2 s for a tiny-budget
            # query over a 19.8k-edge grid with F=2, dominated by that scan
            # plus the iterrows() graph build). An edge is reachable iff at
            # least one endpoint is in the cutoff-bounded Dijkstra set, so
            # the scan walks the adjacency of the reachable nodes only — in
            # G.nodes order with undirected-(u, v, key) dedup, reproducing
            # networkx's EdgeView traversal exactly, so the reachable-edge
            # sets, clipping and polygons are IDENTICAL to the full scan.
            # Per-facility Dijkstra trees are kept deliberately: the output
            # is one polygon per facility, which a merged multi-source tree
            # cannot produce.
            # (#681) for auditing _clip_failures is counted in `summary`.
            _clip_failures = 0
            reachable_edges = []
            seen_edge = set()
            # Host edge reachable interval (projection-centered)
            try:
                if w_host > 0:
                    lo = max(0.0, proj - max_dist)
                    hi = min(w_host, proj + max_dist)
                    if hi > lo:
                        seg_host = substring(geom_host, lo / w_host, hi / w_host, normalized=True)
                        if not seg_host.is_empty:
                            reachable_edges.append(seg_host)
                else:
                    # degenerate edge
                    if max_dist >= 0:
                        reachable_edges.append(geom_host)
            except Exception as exc:
                _clip_failures += 1
                logger.warning("isochrone host clip failed %r-%r: %s", u_host, v_host, exc)
            seen_edge.add((u_host, v_host, key_host))
            seen_edge.add((v_host, u_host, key_host))
            reachable_nodes_ordered = [n for n in G.nodes if n in lengths]
            for u0 in cancellable(reachable_nodes_ordered, every=1024):
                for v0, keys in G[u0].items():
                    for key, edata in keys.items():
                        if (u0, v0, key) in seen_edge:
                            continue
                        seen_edge.add((u0, v0, key))
                        seen_edge.add((v0, u0, key))
                        eg = edata.get("geometry")
                        if eg is None:
                            continue
                        du = lengths.get(u0)
                        dv = lengths.get(v0)
                        if du is None and dv is None:
                            continue
                        du_ok = du is not None and du <= max_dist
                        dv_ok = dv is not None and dv <= max_dist
                        if du_ok and dv_ok:
                            reachable_edges.append(eg)  # fully within budget
                            continue
                        # Partially reachable: clip at the budget fraction(s).
                        # (#681): clip side is anchored to the REACHABLE endpoint,
                        # NOT to node insertion order. eg's coordinate direction is
                        # the source GeoJSON writing direction (start_node=coords[0]),
                        # which may be opposite to node_order — anchoring to
                        # node_order clips the unreachable tail instead. Aligns with
                        # V2 service_area.py which clips from the reachable node
                        # outward along the directed edge geometry.
                        try:
                            w = edata.get("weight") or eg.length
                            if w <= 0:
                                w = eg.length or 1.0
                            # Geometry-anchored orientation: does eg start at u0
                            # or at v0? Compare eg.coords[0] to the endpoint
                            # coordinates (cheap) rather than O(n) reprojection.
                            c0 = eg.coords[0]
                            # u0/v0 are the actual endpoint tuples used as graph
                            # nodes (hashable float pairs); exact tuple equality
                            # holds because add_edge stores those same objects.
                            eg_starts_at_u0 = (c0[0] == u0[0] and c0[1] == u0[1])
                            if not eg_starts_at_u0:
                                # Verify against v0 to handle floating noise from
                                # UTM round-trips on degenerate edges; fall back
                                # to project distance if neither matches exactly.
                                if not (c0[0] == v0[0] and c0[1] == v0[1]):
                                    try:
                                        d_u0 = eg.project(Point(u0))
                                        d_v0 = eg.project(Point(v0))
                                        eg_starts_at_u0 = d_u0 < d_v0
                                    except Exception:
                                        eg_starts_at_u0 = True
                            if du_ok:
                                frac = min(1.0, max(0.0, (max_dist - du) / w))
                                if frac > 0:
                                    if eg_starts_at_u0:
                                        seg = substring(eg, 0.0, frac, normalized=True)
                                    else:
                                        seg = substring(eg, 1.0 - frac, 1.0, normalized=True)
                                    if not seg.is_empty:
                                        reachable_edges.append(seg)
                            if dv_ok:
                                frac = min(1.0, max(0.0, (max_dist - dv) / w))
                                if frac > 0:
                                    if eg_starts_at_u0:
                                        seg = substring(eg, 1.0 - frac, 1.0, normalized=True)
                                    else:
                                        seg = substring(eg, 0.0, frac, normalized=True)
                                    if not seg.is_empty:
                                        reachable_edges.append(seg)
                        except Exception as exc:
                            _clip_failures += 1
                            logger.warning(
                                "isochrone clip failed for edge %r-%r: %s — skipping edge",
                                u0, v0, exc,
                            )

            total_clip_failures += _clip_failures
            reachable = True
            if reachable_edges:
                poly = unary_union(reachable_edges).buffer(_buffer_m)
                if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
                    # Collinear/degenerate edge union can collapse back to a
                    # line/point — fall back to the node-hull buffered so the
                    # output is always 2D, but flag lower confidence.
                    pts = [Point(n) for n in lengths.keys()]
                    poly = (unary_union(pts).convex_hull if len(pts) >= 3
                            else Point(start_point).buffer(_buffer_m))
            else:
                # Genuinely unreachable: disconnected network, or facility
                # isolated from any road. Report honestly with a small
                # visibility marker instead of fabricating a 10 m disc
                # labelled as the real isochrone (N-F08).
                poly = Point(start_point).buffer(5.0)
                reachable = False

            # Convert back to WGS84
            poly_wgs84 = gpd.GeoSeries([poly], crs=utm_crs).to_crs("EPSG:4326").iloc[0]

            isochrone_features.append({
                "type": "Feature",
                "geometry": mapping(poly_wgs84),
                "properties": {
                    "facility_id": (facility.get("id", idx).item() if isinstance(facility.get("id", idx), np.generic) else facility.get("id", idx)),
                    "travel_time": travel_time_min,
                    "max_dist_m": max_dist,
                    "mode": mode,
                    "reachable": reachable,
                    "reachable_nodes_count": len(lengths),
                    "reachable_edges_count": len(reachable_edges),
                }
            })

        result_geojson = {
            "type": "FeatureCollection",
            "features": isochrone_features,
        }

        summary = (
            f"Generated {len(isochrone_features)} isochrones for "
            f"{travel_time_min} minutes ({mode})."
        )
        if total_clip_failures:
            logger.warning("isochrone clipping failed for %d edge(s)", total_clip_failures)
            summary += f" ({total_clip_failures} edge(s) skipped: clip failure)"
        n_unreachable = sum(1 for f in isochrone_features if not f["properties"]["reachable"])
        if n_unreachable:
            summary += (
                f" {n_unreachable} facility(ies) unreachable "
                "(disconnected from the road network)."
            )

        return GeoAnalysisResult(
            success=True,
            data=result_geojson,
            summary=summary,
        )
        
    except Exception as e:
        return GeoAnalysisResult(
            success=False,
            data=None,
            summary=f"Failed to calculate isochrones: {str(e)}",
            error_type="ProcessingError"
        )

def nearest_neighbor_features(source_points: dict | str, target_points: dict | str) -> GeoAnalysisResult:
    """
    For each source point, find the closest target point (O(n log n) via cKDTree).
    """
    try:
        from scipy.spatial import cKDTree
        from app.lib.geo_processor.core import to_utm_gdf

        res_src = to_utm_gdf(source_points)
        res_tgt = to_utm_gdf(target_points)

        # GIS-13 / N-F09: to_utm_gdf returns (None, None) on failure but a
        # non-empty tuple is always truthy, so `if not res_src` never fired.
        if res_src is None or res_src[0] is None or res_tgt is None or res_tgt[0] is None:
            return GeoAnalysisResult(
                False, None, "无效或空的输入点要素",
                error_type="ValueError",
                correction_hint="提供有效的 Point 要素 GeoJSON",
            )

        gdf_src, utm_crs = res_src
        gdf_tgt, tgt_crs = res_tgt

        # Contract (N-F09): this is Point<->Point Euclidean nearest-neighbour.
        # Filter to Point geometries and validate, instead of crashing on
        # `.geometry.x` for Polygon/LineString input.
        gdf_src = gdf_src[gdf_src.geometry.geom_type == "Point"]
        gdf_tgt = gdf_tgt[gdf_tgt.geometry.geom_type == "Point"]
        if len(gdf_src) == 0:
            return GeoAnalysisResult(
                False, None, "源要素中无 Point 几何（nearest_neighbor 仅支持点）",
                error_type="UnsupportedGeometry",
                correction_hint="提供 Point 要素，或先用 representative_point/centroid。",
            )
        if len(gdf_tgt) == 0:
            return GeoAnalysisResult(
                True,
                {"type": "FeatureCollection", "features": []},
                "目标点集为空，无最近邻结果。",
            )
        
        if utm_crs != tgt_crs:
            gdf_tgt = gdf_tgt.to_crs(utm_crs)
            
        src_coords = np.column_stack((gdf_src.geometry.x.values, gdf_src.geometry.y.values))
        tgt_coords = np.column_stack((gdf_tgt.geometry.x.values, gdf_tgt.geometry.y.values))
        
        # cKDTree: O(n log n) time, O(n) memory (audit S40: was O(n²) distance_matrix)
        tree = cKDTree(tgt_coords)
        min_distances, min_indices = tree.query(src_coords, k=1)
        
        # Pre-compute properties and geometries outside loop (audit S40).
        # Reproject back to WGS84 — gdf_src is still in UTM after the KDTree.
        # Isochrones in this file already do this; leaving metres here made
        # the result FeatureCollection plot as easting/northing-as-lon/lat.
        from app.lib.geo_analysis.statistics import _feature_props
        props = [_feature_props(row) for _, row in gdf_src.iterrows()]
        geom_maps = [mapping(g) for g in gdf_src.to_crs("EPSG:4326").geometry]

        # #1002: the target RangeIndex row number is not a feature identity —
        # downstream joins against the target attribute table silently
        # mismatch. Prefer an id/name/fid attribute value when present;
        # otherwise report the honest key name nearest_target_index.
        tgt_id_col = next(
            (c for c in ("id", "name", "fid") if c in gdf_tgt.columns), None
        )
        if tgt_id_col is not None:
            id_key = "nearest_target_id"
            # numpy scalars would crash the JSON layer (see statistics.
            # _feature_props); convert to plain Python values.
            tgt_ids = [
                v.item() if isinstance(v, np.generic) else v
                for v in gdf_tgt[tgt_id_col]
            ]
            id_note = ""
        else:
            id_key = "nearest_target_index"
            tgt_ids = list(gdf_tgt.index)
            id_note = (
                " Targets identified by 0-based row index "
                "(target set has no id/name/fid attribute column)."
            )

        out_features = [
            {
                "type": "Feature",
                "geometry": geom_maps[i],
                "properties": {
                    **props[i],
                    id_key: tgt_ids[int(min_indices[i])],
                    "distance_m": float(min_distances[i]),
                    "distance_method": "euclidean",
                }
            }
            for i in range(len(src_coords))
        ]

        avg_dist = float(min_distances.mean())

        return GeoAnalysisResult(
            success=True,
            data={"type": "FeatureCollection", "features": out_features},
            summary=(
                f"Calculated Euclidean nearest neighbors for {len(gdf_src)} points. "
                f"distance_method=euclidean (straight-line metres, not road-network distance). "
                f"Average distance: {avg_dist:.1f}m.{id_note}"
            )
        )
    except Exception as e:
        return GeoAnalysisResult(False, None, f"Nearest neighbor analysis failed: {str(e)}")


def degree_centrality(routes) -> dict:
    """无向度中心性 —— qa-cases-v2（Case-18 航空枢纽）。

    routes: 可迭代 (a, b) 节点对。每条边对两端各计 1 度（无向契约——
    航线双向可达）。自环计 1（避免虚高）。返回 {node: degree}。
    """
    deg: dict = {}
    for pair in routes:
        a, b = pair
        deg[a] = deg.get(a, 0) + 1
        if b != a:
            deg[b] = deg.get(b, 0) + 1
    return deg
