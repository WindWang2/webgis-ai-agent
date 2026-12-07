"""节点算子注册表（ADR-0096 D2）：NodeCategory → 真实执行体。

原则：
- 算子是**薄适配**，全部委托既有能力（data-fabric 查询运行时、
  geo_processor、geo_analysis、raster runtime、session store、artifact
  registry），绝不重写第二套算法实现；
- 没有接线执行器的类别 → :class:`UnsupportedOperationError`（诚实失败）；
- 大输出必须 MATERIALIZE/ARTIFACT_REGISTER 显式落存，执行器同时有预算
  上界兜底（绝无静默巨型载荷）；
- 远端查询走 Data Fabric 管理器（断路器 + 资源守卫 + 计划/证据附着）。

查询入口是可注入的（``query_catalog_fn`` / ``describe_catalog_fn``），
生产默认走 DB-backed ``DataFabricManager``；测试注入 fake 以保持离线。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.lib.cancellation import CancellationToken, checkpoint
from app.services.geocompute.errors import (
    AuthorizationError,
    BudgetExceededError,
    NodeExecutionError,
    UnsupportedOperationError,
    wrap_unexpected,
)
from app.lib.geo_analysis.raster_mosaic import RasterioUnavailableError
from app.services.geocompute.plan import ExecutionNode, NodeCategory, ResourceBudget

logger = logging.getLogger(__name__)

#: 单节点内存载荷的行数硬上界（预算之外的最后一道防线；不静默截断，直接报错）。
HARD_NODE_ROW_CAP = 500_000
#: 节点内联参数字节上界（防巨型内联 payload 走 parameters 通道）。
_MAX_PARAMS_BYTES = 8 * 1024 * 1024


@dataclass
class OperatorContext:
    """传给算子的执行上下文（有界、无聊天语义）。

    ``caller``：发起执行的认证身份（auth 依赖返回的 user dict）或 ``None``
    （匿名 / 进程内无身份调用）。目录类算子（QUERY / SOURCE_SCAN）用它做
    目录项准入 —— 与 data_fabric 路由同一租户谓词，fail closed。
    """

    run_id: str
    node_id: str
    session_id: Optional[str] = None
    caller: Optional[dict[str, object]] = None
    budget: Optional[ResourceBudget] = None
    deadline_ts: Optional[float] = None  # time.monotonic() 绝对时刻
    cancel_token: Optional[CancellationToken] = None
    metadata: dict[str, object] = field(default_factory=dict)

    def remaining_seconds(self) -> Optional[float]:
        if self.deadline_ts is None:
            return None
        return max(0.0, self.deadline_ts - time.monotonic())

    def enforce_deadline(self) -> None:
        remaining = self.remaining_seconds()
        if remaining is not None and remaining <= 0:
            from app.services.geocompute.errors import DeadlineExceededError

            raise DeadlineExceededError(
                f"node '{self.node_id}' exceeded its deadline",
                details={"node_id": self.node_id},
            )

    def checkpoint(self) -> None:
        checkpoint()
        self.enforce_deadline()


#: 节点载荷：features（GeoJSON feature dict 列表）/ rows（属性行）/ ref_id /
#: raster_path / metadata。只承载有界数据；大输出走 ref。
NodePayload = dict[str, object]

#: 可注入的目录查询入口：(db, item_id, query_spec_dict) -> QueryResult-like
QueryCatalogFn = Callable[[Any, str, dict[str, object]], Any]


def _default_query_catalog_fn(db: Any, item_id: str, query_spec: dict[str, object]) -> Any:
    from app.services.data_fabric.manager import DataFabricManager
    from app.schemas.data_fabric_schema import QuerySpec

    return DataFabricManager.query_catalog_item(db, item_id, QuerySpec(**query_spec))


#: 模块级注入点（测试用 monkeypatch 替换；生产保持默认）。
query_catalog_fn: QueryCatalogFn = _default_query_catalog_fn

#: 可注入的目录项解析入口：(db, item_id) -> CatalogItemModel | None。
#: 生产默认就是 DB 精确查找；注入仅用于测试桩（authz 谓词与查询入口
#: 不变 —— 准入仍对解析出的 item 执行，绝不因注入而绕过）。
CatalogItemResolver = Callable[[Any, str], Any]


def _default_catalog_item_resolver(db: Any, item_id: str) -> Any:
    from app.models.data_fabric import CatalogItemModel

    return db.query(CatalogItemModel).filter(CatalogItemModel.id == str(item_id)).first()


catalog_item_resolver: CatalogItemResolver = _default_catalog_item_resolver

# ── 目录项准入（SEC 评审 CRITICAL：数据平面内的 catalog authz）──────────────
#
# QUERY / SOURCE_SCAN 之前必须先确认目录项对调用者可见 —— 与
# app/api/routes/data_fabric.py::_authorize_catalog_item（→
# _require_tenant_owned）同一租户谓词。路由层把 deny 映射为 HTTPException
# 404；数据平面无法 import 路由模块（边界契约），因此把谓词提取为
# 「逐行镜像」的本地实现，差异仅在 404/bool 的表达形式。谓词变化必须
# 双向同步（两处都有 docstring 交叉引用）。


#: 与 data_fabric 路由同一语义的匿名哨兵（app/core/auth._ANONYMOUS_USER_IDS
#: 的本地副本；auth 模块不在 data-plane 边界内被禁止，但哨兵集合按值镜像
#: 以保持判定自包含）。
_ANONYMOUS_USER_IDS = frozenset({"anonymous", "anon"})


def _caller_identity(caller: Optional[dict[str, object]]) -> tuple[Optional[str], Optional[Any]]:
    """auth user dict → (user_id, org_id)；匿名哨兵折叠为 None。

    与 app/core/auth.actor_ids / data_fabric._real_user_id 同一判定：
    接受 user_id / id / sub，"anonymous"/"anon" 视为未认证。
    """
    if not caller:
        return None, None
    uid = caller.get("user_id") or caller.get("id") or caller.get("sub")
    if uid is None or str(uid) in _ANONYMOUS_USER_IDS:
        return None, caller.get("org_id")
    return str(uid), caller.get("org_id")


#: 可注入的目录授权谓词：(db, item, caller) -> bool。
#: ``item`` 是已解析的 CatalogItemModel 行；deny 一律 False（fail closed）。
CatalogAuthorizeFn = Callable[[Any, Any, Optional[dict[str, object]]], bool]


def _default_catalog_authorize_fn(db: Any, item: Any, caller: Optional[dict[str, object]]) -> bool:
    """镜像 ``data_fabric._require_tenant_owned`` 的租户谓词（bool 形式）。

    * 数据源行缺失 → False（路由层同一输入会 404）；
    * 匿名 / 无真实 user_id → 仅 org_id 与 owner_id 都为 NULL 的真·全局行
      可见（fail closed：caller=None 时一切有属主的条目一律拒绝）；
    * 有 org claim → org 匹配 或 本人 owner；
    * 无 org claim（当前 JWT 不携带 org_id）→ 本人 owner 或 真·全局行。
    """
    from app.models.data_fabric import DataSourceModel

    src = db.query(DataSourceModel).filter(DataSourceModel.id == item.source_id).first()
    if src is None:
        return False
    user_id, org_id = _caller_identity(caller)
    if user_id is None:
        return src.org_id is None and src.owner_id is None
    if org_id is not None:
        return src.org_id == org_id or src.owner_id == user_id
    return src.owner_id == user_id or (src.org_id is None and src.owner_id is None)


#: 模块级注入点（测试用 monkeypatch 替换；生产保持默认镜像谓词）。
catalog_authorize_fn: CatalogAuthorizeFn = _default_catalog_authorize_fn


def _authorize_catalog_for_ctx(
    ctx: OperatorContext, db: Any, item: Any, dataset_id: str
) -> None:
    """QUERY / SOURCE_SCAN 共用的目录准入：deny → 类型化 AuthorizationError。

    必须在任何适配器/数据传输执行之前调用（authz 先于副作用与出网）。
    """
    if not catalog_authorize_fn(db, item, ctx.caller):
        raise AuthorizationError(
            f"catalog item '{dataset_id}' is not visible to this caller",
            details={"node_id": ctx.node_id, "dataset_id": str(dataset_id)},
        )


def _features_from_input(payloads: dict[str, NodePayload], node: ExecutionNode) -> list[dict]:
    """取第一个含 features 的输入；无输入时允许参数内联 FC。"""
    for src in node.inputs:
        feats = payloads.get(src, {}).get("features")
        if feats:
            return feats
    inline = node.parameters.get("features")
    if isinstance(inline, list):
        return inline
    raise NodeExecutionError(
        f"node '{node.node_id}' requires a features input",
        node_id=node.node_id,
    )


def _input_fc(payloads: dict[str, NodePayload], node: ExecutionNode) -> dict[str, object]:
    """features → FC（GOAL 01 G2 修复：上游声明的 CRS 随载荷过管）。

    旧实现重建 FC 时丢掉 crs member —— 已投影（3857/UTM）载荷进入
    buffer_smart 后被当 EPSG:4326 度处理（度/米混淆现行通路）。CRS 事实
    由 ``_payload_from_feature_collection`` 记入 metadata，在此重新挂回。
    """
    feats = _features_from_input(payloads, node)
    fc: dict[str, object] = {"type": "FeatureCollection", "features": feats}
    # 只信 inputs 载荷的 metadata.crs（数据带来的声明）。不读
    # node.parameters["crs"]（R1 P2：parameters 是工作流作者自由 dict，
    # "crs" 不是已接线 op 的标准参数 —— 从那里取会发明数据没有的声明）。
    for src in node.inputs:
        meta = payloads.get(src, {}).get("metadata")
        if isinstance(meta, dict) and meta.get("crs"):
            fc["crs"] = meta["crs"]
            break
    return fc


def _props_of(item: Any) -> dict:
    """feature / 裸属性行 → 谓词与聚合作用的属性行。

    GeoJSON feature 取 ``properties``；裸属性行（durable 交接中被包装进
    features 的 rows 载荷）本体即行 —— 与 federation 的
    ``r.get("properties") or r`` 同一口径（深评 2026-10-08）。
    """
    if not isinstance(item, dict):
        return {}
    props = item.get("properties")
    return props if isinstance(props, dict) else item


def _rows_channel(pl: NodePayload) -> Optional[list[dict]]:
    """payload 的 rows 通道（仅真 rows 形状，features 列表不算）。

    覆盖两处来源：``rows`` 键（_payload_from_stored 归位后的 worker 交接）
    与 ``features`` 键内的 ``{"rows": [...]}`` 信封（durable.py await 通道
    对落存载荷的盲包）。
    """
    rows = pl.get("rows")
    if isinstance(rows, list):
        return rows
    feats = pl.get("features")
    if isinstance(feats, dict) and isinstance(feats.get("rows"), list):
        return feats["rows"]
    return None


def _rows_from_input(payloads: dict[str, NodePayload], node: ExecutionNode) -> list[dict]:
    """取属性行：优先 rows 通道，否则取 features 的属性行（裸行本体即行）。"""
    for src in node.inputs:
        pl = payloads.get(src, {})
        rows = _rows_channel(pl)
        if rows is not None:
            return rows
        if pl.get("features"):
            return [_props_of(f) for f in pl["features"]]
    raise NodeExecutionError(
        f"node '{node.node_id}' requires a rows/features input",
        node_id=node.node_id,
    )


def _payload_from_feature_collection(fc: dict[str, object], **extra: Any) -> NodePayload:
    feats = fc.get("features", fc if isinstance(fc, list) else [])
    meta: dict[str, object] = {"feature_count": len(feats), **extra}
    # GOAL 01 G2：声明 CRS 随载荷传递（_input_fc 在下游重建 FC 时挂回）。
    if isinstance(fc, dict) and fc.get("crs"):
        meta["crs"] = fc["crs"]
    return {"features": list(feats), "metadata": meta}


def _check_row_budget(rows: list[Any], ctx: OperatorContext, node: ExecutionNode) -> None:
    n = len(rows)
    if n > HARD_NODE_ROW_CAP:
        raise BudgetExceededError(
            f"node '{node.node_id}' produced {n} rows, exceeding the hard node cap "
            f"{HARD_NODE_ROW_CAP}; materialize in-source or narrow the query",
            suggestions=["push down filters/aggregation to the source",
                         "use MATERIALIZE with source-side bounds",
                         "raise budget explicitly for approved heavy paths"],
            details={"node_id": node.node_id, "rows": n},
        )
    budget = ctx.budget
    if budget is not None and n > budget.max_rows:
        raise BudgetExceededError(
            f"node '{node.node_id}' produced {n} rows, exceeding plan budget "
            f"{budget.max_rows}",
            suggestions=["narrow the query extent", "aggregate before transfer"],
            details={"node_id": node.node_id, "rows": n, "budget_max_rows": budget.max_rows},
        )


# ---------------------------------------------------------------- operators


def _op_query(ctx: OperatorContext, node: OperationNodeAny, payloads: dict[str, NodePayload]) -> NodePayload:
    """QUERY：走 Data Fabric 目录查询（断路器/守卫/计划证据由管理器保证）。

    SEC：目录项准入（与 data_fabric 路由同一租户谓词）先于适配器执行 ——
    任何调用路径（含注入的 query_catalog_fn）都不得绕过 authz。
    """
    dataset_id = node.parameters.get("dataset_id")
    if not dataset_id:
        raise NodeExecutionError("QUERY node requires parameters.dataset_id", node_id=node.node_id)
    query_spec = dict(node.parameters.get("query") or {})
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        item = catalog_item_resolver(db, str(dataset_id))
        if item is None:
            raise NodeExecutionError(
                f"catalog item '{dataset_id}' not found", node_id=node.node_id
            )
        _authorize_catalog_for_ctx(ctx, db, item, str(dataset_id))
        result = query_catalog_fn(db, str(dataset_id), query_spec)
    finally:
        db.close()
    features = list(getattr(result, "features", None) or [])
    _check_row_budget(features, ctx, node)
    _record_planner_feedback(node, result, len(features))
    metadata: dict[str, object] = {}
    for attr, key in (("query_plan", "query_plan"), ("query_evidence", "query_evidence")):
        val = getattr(result, "metadata", None)
        if isinstance(val, dict) and val.get(attr) is not None:
            metadata[key] = val[attr]
    metadata["feature_count"] = len(features)
    metadata["total_matching"] = getattr(result, "total_matching", None)
    return {"features": features, "metadata": metadata}


def _record_planner_feedback(node: "ExecutionNode", result: Any, actual_rows: int) -> None:
    """执行后向 planner 反馈环回写「估计 vs 实际」（ADR-0101 D6）。

    有界、可解释、fail-open：只对成功路径记录（这里只在 _op_query 成功
    尾部被调）；store 侧只从 outcome=ok 的观测学习。绝不抛出。
    """
    try:
        from app.services.data_fabric.query.feedback import feedback_store

        meta = getattr(result, "metadata", None)
        plan_meta = meta.get("query_plan") if isinstance(meta, dict) else None
        if not isinstance(plan_meta, dict):
            return
        ds_fp = plan_meta.get("dataset_fingerprint") or plan_meta.get("dataset_id")
        est = plan_meta.get("estimated_rows")
        if not ds_fp or est is None:
            return
        feedback_store.record(
            dataset_fingerprint=str(ds_fp),
            operator_class="query",
            estimated_rows=int(est),
            actual_rows=int(actual_rows),
            outcome="ok",
        )
    except Exception:  # noqa: BLE001 - 反馈绝不影响查询路径
        pass


def _op_filter(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """FILTER：类型化谓词 AST 本地求值（SQL 三值逻辑对齐）。

    rows 型输入（AGGREGATE/SPATIAL_JOIN/ATTRIBUTE_JOIN 输出，经 durable
    ref 交接）按属性行求谓词、保持 rows 形状输出 —— 此前 rows 载荷被
    包装成 features 后对空 properties 求值，全部行被静默滤光且节点显示
    成功（深评 2026-10-08）。
    """
    from app.services.data_fabric.query.predicates import predicate_from_dict, evaluate_predicate

    pred_dict = node.parameters.get("predicate")
    if not pred_dict:
        raise NodeExecutionError("FILTER node requires parameters.predicate", node_id=node.node_id)
    predicate = predicate_from_dict(pred_dict)
    rows: Optional[list[dict]] = None
    for src in node.inputs:
        rows = _rows_channel(payloads.get(src, {}))
        if rows is not None:
            break
    if rows is not None:
        out_rows: list[dict] = []
        for r in rows:
            ctx.checkpoint()
            if isinstance(r, dict) and evaluate_predicate(predicate, r):
                out_rows.append(r)
        _check_row_budget(out_rows, ctx, node)
        return {"rows": out_rows, "metadata": {
            "filtered_from": len(rows), "rows_kept": len(out_rows),
            "predicate": str(pred_dict.get("op", "predicate")),
        }}
    feats = _features_from_input(payloads, node)
    out: list[dict[str, object]] = []
    for f in feats:
        ctx.checkpoint()
        if evaluate_predicate(predicate, _props_of(f)):
            out.append(f)
    _check_row_budget(out, ctx, node)
    return _payload_from_feature_collection(
        {"features": out}, filtered_from=len(feats), predicate=str(pred_dict.get("op", "predicate"))
    )


def _op_aggregate(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """AGGREGATE：复用 V2 本地聚合器（NULL 语义与 SQL 对齐）。"""
    from app.services.data_fabric.query.execution import compute_aggregates
    from app.services.data_fabric.query.models import AggSpec

    aggs_raw = node.parameters.get("aggregates") or []
    group_by = list(node.parameters.get("group_by") or [])
    if not aggs_raw:
        raise NodeExecutionError("AGGREGATE node requires parameters.aggregates", node_id=node.node_id)
    aggs = [AggSpec(**a) if isinstance(a, dict) else a for a in aggs_raw]
    rows = _rows_from_input(payloads, node)
    out_rows = compute_aggregates(rows, aggs, group_by or None)
    _check_row_budget(out_rows, ctx, node)
    return {"rows": out_rows, "metadata": {"groups": len(out_rows), "group_by": group_by}}


def _op_spatial_join(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """SPATIAL_JOIN：STRtree 候选 + 精确判定的本地 join（绝不全扫）。"""
    from app.services.data_fabric.query.execution import StreamingBudget
    from app.services.data_fabric.query.federation import spatial_join_local

    if len([s for s in node.inputs if payloads.get(s, {}).get("features")]) < 2:
        raise NodeExecutionError(
            "SPATIAL_JOIN node requires two feature inputs (left, right)", node_id=node.node_id
        )
    left_fc = _payloads_fc(payloads, node, 0)
    right_fc = _payloads_fc(payloads, node, 1)
    left = left_fc["features"]
    right = right_fc["features"]
    # A-1（review-fix-rereview-20261108）：任一侧声明 CRS 时先把两侧归一到
    # 共享工作框架（gdf_from_features：声明的投影 CRS → WGS84，gcj02/bd09
    # → 真 WGS84；同 GIS-599/gdf_from_features 的既有纪律）。此前 join 把
    # 米坐标直接送进度空间谓词 —— 左 WGS84 × 右 EPSG:3857 静默 0 行
    # "成功"（GOAL 01 G2 只覆盖了 buffer/clip/overlay，join 路径漏掉）。
    # 双侧都未声明时零开销走原路径（不可发明数据没有的声明）。
    from app.lib.geo_processor.core import extract_declared_crs, gdf_from_features

    left_crs = extract_declared_crs(left_fc)
    right_crs = extract_declared_crs(right_fc)
    if left_crs or right_crs:
        import json as _json

        left_gdf = gdf_from_features(left_fc, "geocompute spatial_join left")
        right_gdf = gdf_from_features(right_fc, "geocompute spatial_join right")
        if right_gdf.crs != left_gdf.crs:
            right_gdf = right_gdf.to_crs(left_gdf.crs)
        left = _json.loads(left_gdf.to_json())["features"]
        right = _json.loads(right_gdf.to_json())["features"]
    budget = StreamingBudget(
        max_rows=ctx.budget.max_rows if ctx.budget else HARD_NODE_ROW_CAP,
        max_bytes=ctx.budget.max_bytes if ctx.budget else 256 * 1024 * 1024,
        max_vertices=50_000_000,
    )
    rows = spatial_join_local(
        left, right,
        spatial_op=str(node.parameters.get("spatial_op", "within")),
        join_field_right=node.parameters.get("join_field_right"),
        budget=budget,
        max_output=ctx.budget.max_rows if ctx.budget else None,
    )
    _check_row_budget(rows, ctx, node)
    return {"rows": rows, "metadata": {"join_pairs": len(rows), "left": len(left), "right": len(right)}}


def _op_attribute_join(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    from app.services.data_fabric.query.execution import StreamingBudget
    from app.services.data_fabric.query.federation import attribute_join_local

    join_field_left = node.parameters.get("join_field_left")
    join_field_right = node.parameters.get("join_field_right") or join_field_left
    if not join_field_left:
        raise NodeExecutionError(
            "ATTRIBUTE_JOIN node requires parameters.join_field_left", node_id=node.node_id
        )
    if len(node.inputs) < 2:
        # 与 SPATIAL_JOIN 同一诚实边界：缺右输入在 plan 校验期不可达时
        # 也必须类型化失败，而不是裸 IndexError 收编成 NODE_FAILED。
        raise NodeExecutionError(
            "ATTRIBUTE_JOIN node requires two inputs (left, right)",
            node_id=node.node_id,
        )
    left_in = payloads.get(node.inputs[0], {}) if node.inputs else {}
    left_rows = _rows_channel(left_in)
    if left_rows is None and not left_in.get("features"):
        left_rows = _rows_from_input(payloads, node)
    if left_rows is None:
        # 裸属性行（rows 载荷被包装进 features）本体即行（_props_of）
        left_rows = [_props_of(f) for f in left_in["features"]]
    right_in = payloads.get(node.inputs[1], {})
    right_rows = _rows_channel(right_in) or [_props_of(f) for f in right_in.get("features", [])]
    budget = StreamingBudget(
        max_rows=ctx.budget.max_rows if ctx.budget else HARD_NODE_ROW_CAP,
        max_bytes=ctx.budget.max_bytes if ctx.budget else 256 * 1024 * 1024,
        max_vertices=50_000_000,
    )
    rows = attribute_join_local(
        left_rows, right_rows,
        join_field_left=str(join_field_left),
        join_field_right=str(join_field_right),
        budget=budget,
        max_output=ctx.budget.max_rows if ctx.budget else None,
    )
    _check_row_budget(rows, ctx, node)
    return {"rows": rows, "metadata": {"joined": len(rows)}}


def _op_vector_operation(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """VECTOR_OPERATION：委托 geo_processor 几何/叠加能力。"""
    from app.lib.geo_processor.geometry import buffer_smart, clip_smart, dissolve_smart
    from app.lib.geo_processor.overlay import overlay_smart

    op = node.operation or node.parameters.get("op")
    fc = _input_fc(payloads, node)
    params = node.parameters
    if op == "buffer":
        result = buffer_smart(
            fc, float(params.get("distance", 0.0)),
            unit=str(params.get("unit", "m")),
            dissolve=bool(params.get("dissolve", False)),
        )
    elif op == "clip":
        mask_fc = params.get("mask") or _payloads_fc(payloads, node, 1)
        result = clip_smart(fc, mask_fc)
    elif op == "dissolve":
        result = dissolve_smart(fc, params.get("field"))
    elif op == "overlay":
        other_fc = params.get("other") or _payloads_fc(payloads, node, 1)
        result = overlay_smart(fc, other_fc, how=str(params.get("how", "intersection")))
    else:
        raise UnsupportedOperationError(
            f"vector_operation '{op}' is not wired; wired: buffer|clip|dissolve|overlay",
            details={"node_id": node.node_id, "operation": str(op)},
        )
    if not getattr(result, "success", False):
        raise NodeExecutionError(
            str(getattr(result, "summary", "vector operation failed")), node_id=node.node_id
        )
    data = getattr(result, "data", None)
    out_feats = data.get("features", []) if isinstance(data, dict) else list(data or [])
    _check_row_budget(out_feats, ctx, node)
    return _payload_from_feature_collection({"features": out_feats}, vector_op=str(op))


def _payloads_fc(payloads: dict[str, NodePayload], node: "ExecutionNode", idx: int) -> dict[str, object]:
    src = node.inputs[idx] if idx < len(node.inputs) else None
    meta = (payloads.get(src or "", {}) or {}).get("metadata")
    feats = (payloads.get(src or "", {}) or {}).get("features")
    if not feats:
        raise NodeExecutionError(f"node '{node.node_id}' missing secondary feature input", node_id=node.node_id)
    fc: dict[str, object] = {"type": "FeatureCollection", "features": feats}
    if isinstance(meta, dict) and meta.get("crs"):
        fc["crs"] = meta["crs"]
    return fc


def _op_raster_window_operation(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """RASTER_WINDOW_OPERATION：委托 V3/V4 窗口化栅格运行时（有界内存）。"""
    op = node.operation or node.parameters.get("op")
    raster_path = node.parameters.get("raster_path") or _raster_from_inputs(payloads, node)
    if not raster_path:
        raise NodeExecutionError(
            "RASTER_WINDOW_OPERATION requires parameters.raster_path or a raster input",
            node_id=node.node_id,
        )
    params = node.parameters
    from app.services.scoped_raster_paths import resolve_scoped_raster_path, scoped_raster_roots

    roots = scoped_raster_roots(session_id=ctx.session_id)
    raster_path = resolve_scoped_raster_path(str(raster_path), roots=roots)
    if params.get("out_path"):
        resolve_scoped_raster_path(str(params["out_path"]), roots=roots)
    if op == "raster_calculator":
        from app.lib.geo_analysis.raster_math import raster_calculator

        expression = params.get("expression")
        if not expression:
            raise NodeExecutionError("raster_calculator requires parameters.expression", node_id=node.node_id)
        second = params.get("raster_path_b") or _raster_from_inputs(payloads, node, index=1)
        if second:
            second = resolve_scoped_raster_path(str(second), roots=roots)
        result = raster_calculator(
            raster_a=str(raster_path),
            raster_b=str(second) if second else None,
            expression=str(expression),
            constant=params.get("constant"),
        )
        out_path = str(result["output_path"])
    elif op == "resample":
        from app.lib.geo_analysis.raster_math import resample_raster

        result = resample_raster(
            str(raster_path),
            float(params.get("target_resolution", params.get("resolution", 0))),
            target_crs=params.get("target_crs"),
            resampling=str(params.get("resampling", "bilinear")),
        )
        out_path = str(result["output_path"])
    elif op == "windowed_band_index":
        # ADR-0101 D9（§20）：光谱指数窗口化执行进入 Data Plane 算子层
        # （科学公式 truth 仍在 rs/band_math；这里只接线执行底座）。
        from app.lib.geo_analysis.raster_windowed import windowed_band_index

        index_type = str(params.get("index_type", ""))
        band_map = params.get("band_map") or {}
        if not index_type or not band_map:
            raise NodeExecutionError(
                "windowed_band_index requires parameters.index_type and band_map",
                node_id=node.node_id,
            )
        result = windowed_band_index(
            str(raster_path), index_type,
            band_map={str(k): int(v) for k, v in band_map.items()},
            out_path=params.get("out_path"),
        )
        out_path = str(result.get("output_path"))
    else:
        raise UnsupportedOperationError(
            f"raster_window_operation '{op}' is not wired; wired: "
            "raster_calculator|resample|windowed_band_index",
            details={"node_id": node.node_id, "operation": str(op)},
        )
    import os as _os

    return {"raster_path": out_path, "metadata": {"raster_op": str(op), "source": _os.path.basename(str(raster_path))}}


def _raster_from_inputs(payloads: dict[str, NodePayload], node: "ExecutionNode", index: int = 0) -> Optional[str]:
    found = 0
    for src in node.inputs:
        rp = payloads.get(src, {}).get("raster_path")
        if rp:
            if found == index:
                return rp
            found += 1
    return None


def _op_interpolation(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """INTERPOLATION：IDW（H3 网格，资源守卫内置）或普通克里金（含不确定度）。"""
    method = str(node.operation or node.parameters.get("method", "idw")).lower()
    fc = _input_fc(payloads, node)
    value_field = node.parameters.get("value_field")
    if not value_field:
        raise NodeExecutionError("INTERPOLATION requires parameters.value_field", node_id=node.node_id)
    if method == "idw":
        from app.lib.geo_analysis.interpolation import idw_interpolation

        cells = idw_interpolation(
            fc, str(value_field),
            resolution=int(node.parameters.get("resolution", 8)),
            power=float(node.parameters.get("power", 2.0)),
        )
        _check_row_budget(cells, ctx, node)
        return {"rows": cells, "metadata": {"method": "idw", "cells": len(cells)}}
    if method == "kriging":
        from app.lib.geo_analysis.kriging import kriging_interpolation

        driver = kriging_interpolation(
            fc, str(value_field),
            resolution=int(node.parameters.get("resolution", 8)),
        )
        records = list(driver.get("records") or [])
        _check_row_budget(records, ctx, node)
        return {"rows": records, "metadata": {"method": "kriging", **{
            k: driver.get(k) for k in ("metadata",) if driver.get(k) is not None
        }}}
    raise UnsupportedOperationError(
        f"interpolation method '{method}' is not wired; wired: idw|kriging",
        details={"node_id": node.node_id},
    )


def _op_materialize(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """MATERIALIZE：显式落存为 session ref（大载荷离开执行图的唯一正门）。"""
    if not ctx.session_id:
        raise NodeExecutionError(
            "MATERIALIZE requires a session context", node_id=node.node_id
        )
    source = payloads.get(node.inputs[0]) if node.inputs else None
    feats = (source or {}).get("features")
    rows = (source or {}).get("rows")
    # 空列表是合法载荷（0 行结果集）—— 不能用 or 把它当成缺失。
    data = feats if feats is not None else rows
    if data is None:
        data = node.parameters.get("data")
    if data is None:
        raise NodeExecutionError("MATERIALIZE has no data input", node_id=node.node_id)
    _check_row_budget(list(data), ctx, node)
    prefix = str(node.parameters.get("prefix", "geocompute"))
    from app.services.session_data import session_data_manager

    from app.services.geocompute._async_bridge import run_coro_sync

    ref_id = run_coro_sync(
        session_data_manager.store(ctx.session_id, data, prefix=prefix)
    )
    from app.services.geocompute import tracing

    tracing.emit("materialized", run_id=ctx.run_id, node_id=ctx.node_id,
                 rows=len(list(data)), scope=str(prefix)[:64])
    return {
        "ref_id": ref_id,
        "metadata": {"materialized_rows": len(list(data)), "prefix": prefix},
    }


def _op_artifact_register(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """ARTIFACT_REGISTER：经由既有 ArtifactRegistry（增值记录，绝不阻断）。"""
    source = payloads.get(node.inputs[0]) if node.inputs else None
    ref_id = (source or {}).get("ref_id") or node.parameters.get("ref_id")
    if not ref_id or not ctx.session_id:
        raise NodeExecutionError(
            "ARTIFACT_REGISTER requires an input ref_id and session context",
            node_id=node.node_id,
        )
    from app.services.artifact_registry import register_artifact

    from app.services.geocompute._async_bridge import run_coro_sync

    record = run_coro_sync(
        register_artifact(
            ctx.session_id,
            artifact_id=str(ref_id),
            artifact_type=str(node.parameters.get("artifact_type", "geocompute")),
            producer_capability=str(node.operation or "geocompute.node"),
            producer_tool="geocompute_executor",
            producer_node=node.node_id,
            inputs=[s for s in node.inputs],
            descriptor=node.parameters.get("descriptor"),
        )
    )
    # H08：分析产物语义身份 + 转换谱系（additive evidence，绝不阻断）。
    # 输出 descriptor 从 session ref descriptor 元数据零扫描投影（与
    # ingest/mapspec 同一身份体系）；转换记录 = 输入 descriptor 指纹 +
    # 算法/参数 digest —— MapSpec layer → artifact → source 可追查。
    payload_meta: dict[str, object] = {
        "artifact_state": getattr(record, "state", None) and str(getattr(record, "state")),
        "registered": record is not None,
    }
    try:
        from app.services.dataset_semantics import lineage_provenance_mint

        # 谱系输入 = 本节点全部上游载荷携带的 ref（payloads 是经
        # _resolve_inputs 解析的本节点直接输入；产物自身 ref 由
        # lineage_provenance_mint 过滤自环）。
        minted = run_coro_sync(lineage_provenance_mint(
            ctx.session_id, str(ref_id),
            inputs=[(p or {}).get("ref_id") for p in payloads.values()],
            algorithm=str(node.operation or node.node_id),
            parameters=node.parameters,
            producer="geocompute_executor",
        ))
        if minted:
            payload_meta["descriptor_fingerprint"] = minted
    except Exception:  # noqa: BLE001 - 证据面不阻断执行
        logger.warning("[geocompute] artifact provenance mint skipped",
                       exc_info=True)
    return {
        "ref_id": str(ref_id),
        "metadata": payload_meta,
    }


def _op_source_scan(ctx: OperatorContext, node: "ExecutionNode", payloads: dict[str, NodePayload]) -> NodePayload:
    """SOURCE_SCAN：目录项描述（有界元数据；不做数据传输）。

    SEC：与 QUERY 同一目录项准入 —— 描述本身也是元数据泄漏面。
    """
    dataset_id = node.parameters.get("dataset_id")
    if not dataset_id:
        raise NodeExecutionError("SOURCE_SCAN requires parameters.dataset_id", node_id=node.node_id)
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        item = catalog_item_resolver(db, str(dataset_id))
        if item is not None:
            _authorize_catalog_for_ctx(ctx, db, item, str(dataset_id))
    finally:
        db.close()
    if item is None:
        raise NodeExecutionError(f"catalog item '{dataset_id}' not found", node_id=node.node_id)
    descriptor = item.descriptor_json or {}
    summary = {
        "id": descriptor.get("id", getattr(item, "name", None)),
        "source_type": descriptor.get("source_type") or getattr(item, "source_type", None),
        "feature_count": descriptor.get("feature_count"),
        "bbox": descriptor.get("bbox") or getattr(item, "bbox_json", None),
        "crs": descriptor.get("crs") or descriptor.get("srs") or getattr(item, "crs", None),
        "geometry_type": descriptor.get("geometry_type"),
        "fields": [
            {"name": f.get("name"), "type": f.get("type")}
            for f in (descriptor.get("fields") or [])[:64]
            if isinstance(f, dict)
        ],
    }
    return {"rows": [summary], "metadata": {"scan": "descriptor_only"}}


#: 类别 → 执行体。新类别必须连同一个离线测试一起接线（「声明即契约」）。
REGISTRY: dict[NodeCategory, Callable[..., NodePayload]] = {
    NodeCategory.SOURCE_SCAN: _op_source_scan,
    NodeCategory.QUERY: _op_query,
    NodeCategory.FILTER: _op_filter,
    NodeCategory.AGGREGATE: _op_aggregate,
    NodeCategory.SPATIAL_JOIN: _op_spatial_join,
    NodeCategory.ATTRIBUTE_JOIN: _op_attribute_join,
    NodeCategory.VECTOR_OPERATION: _op_vector_operation,
    NodeCategory.RASTER_WINDOW_OPERATION: _op_raster_window_operation,
    NodeCategory.INTERPOLATION: _op_interpolation,
    NodeCategory.MATERIALIZE: _op_materialize,
    NodeCategory.ARTIFACT_REGISTER: _op_artifact_register,
}


def has_operator(category: NodeCategory) -> bool:
    return category in REGISTRY


def wired_categories() -> list[str]:
    return sorted(c.value for c in REGISTRY)


def execute_node(ctx: OperatorContext, node: ExecutionNode, payloads: dict[str, NodePayload]) -> NodePayload:
    """执行单个节点：注册表分发 + 未接线类别的诚实失败。"""
    handler = REGISTRY.get(node.category)
    if handler is None:
        raise UnsupportedOperationError(
            f"node category '{node.category.value}' has no wired executor "
            f"(wired: {', '.join(wired_categories())})",
            details={"node_id": node.node_id, "category": node.category.value},
        )
    # 内联参数字节上界（评审 S-M5）：parameters 不是无限输入通道；
    # 大数据必须走 session ref / MATERIALIZE，而不是内联 JSON。
    import json as _json

    if len(_json.dumps(node.parameters, default=str)) > _MAX_PARAMS_BYTES:
        raise BudgetExceededError(
            f"node '{node.node_id}' inline parameters exceed {_MAX_PARAMS_BYTES} bytes",
            suggestions=["materialize the data as a session ref and pass the ref",
                         "query the source with filters instead of inlining features"],
            details={"node_id": node.node_id},
        )
    try:
        ctx.checkpoint()
        part = node.parameters.get("_partition")
        if part:
            if part.get("window"):
                # raster tile：源路径经 node.parameters 注入（coordinator
                # 在 fan-out 时把上游 raster_path 写进 tile 参数 —— 路径
                # 字符串是既有的 raster 载荷通货），worker 侧裁剪 halo 窗口。
                node = _prepare_raster_tile_node(node, part, payloads, session_id=ctx.session_id or "")
            payloads, tile_empty = _apply_partition_slice(payloads, part, node)
            if tile_empty:
                # 空格网 cell 是合法分区（该 cell 无数据）—— 跳过算子直接
                # 返回空输出（filter/vector_operation 语义：空入 → 空出），
                # 绝不让「空」伪装成「缺失输入」而打挂 tile job。
                meta_p = dict(part)
                empty_meta: dict[str, object] = {"partition": {
                    k: meta_p[k]
                    for k in ("index", "count", "scheme")
                    if k in meta_p
                }, "partition_empty": True}
                for pl in payloads.values():
                    sl = (pl.get("metadata") or {}).get("partition_slice")
                    if isinstance(sl, dict):
                        empty_meta["partition_slice"] = sl
                        break
                return {"features": [], "metadata": empty_meta}
            payload = handler(ctx, node, payloads)
            meta = payload.get("metadata")
            meta = dict(meta) if isinstance(meta, dict) else {}
            meta["partition"] = {
                k: part[k] for k in ("index", "count", "scheme") if k in part
            }
            # GOAL-20261128-05：切片证据透传（merge 侧聚合 dropped_nonowner；
            # _apply_partition_slice 把 partition_slice 写在切片后的主输入
            # 载荷上，这里随 tile 输出 metadata 一并携带）。
            for pl in payloads.values():
                sl = (pl.get("metadata") or {}).get("partition_slice")
                if isinstance(sl, dict):
                    meta["partition_slice"] = sl
                    break
            payload["metadata"] = meta
            return payload
        return handler(ctx, node, payloads)
    except RasterioUnavailableError as exc:
        raise NodeExecutionError(
            str(exc), retry_safe=False, node_id=node.node_id,
            details={"node_id": node.node_id, "reason": "rasterio_unavailable"},
        ) from exc
    except Exception as exc:
        raise wrap_unexpected(exc, node_id=node.node_id) from exc


def _prepare_raster_tile_node(
    node: ExecutionNode,
    part: dict[str, object],
    payloads: dict[str, NodePayload],
    *, session_id: Optional[str] = None,
) -> ExecutionNode:
    """raster tile 的源路径 → 裁剪后 tile 路径（返回参数重写后的节点副本）。

    源解析优先级与算子一致：payloads 的 raster_path（in-process 上游）→
    ``node.parameters["raster_path"]``（coordinator 注入，durable tile）。
    裁剪发生在 worker 进程内（数据本地执行）；裁剪失败 = 类型化失败。
    """
    src_path = None
    for payload in payloads.values():
        rp = payload.get("raster_path")
        if rp:
            src_path = str(rp)
            break
    if not src_path:
        src_path = node.parameters.get("raster_path")
    if not src_path:
        raise NodeExecutionError(
            f"raster tile '{node.node_id}' has no resolvable source raster",
            retry_safe=False, node_id=node.node_id,
            details={"reason": "PARTITION_INPUT_UNRESOLVABLE"},
        )
    from app.services.geocompute.partitioning import crop_raster_window

    # tile 路径保持合法扩展名（``<base>.tile<i>.tif``）—— 下游算子的
    # 输出命名基于 stem（``<stem>_calc.tif``），非法扩展名会让多个 tile
    # 的输出**互相覆盖**（同名 stem）。
    import os as _os

    base, ext = _os.path.splitext(str(src_path))
    tile_path = "{}.tile{}{}".format(base, int(part.get("index", 0)),
                                     ext or ".tif")
    if session_id is not None:
        from app.services.scoped_raster_paths import resolve_scoped_raster_path, scoped_raster_roots

        roots = scoped_raster_roots(session_id=session_id)
        src_path = resolve_scoped_raster_path(str(src_path), roots=roots)
        tile_path = resolve_scoped_raster_path(tile_path, roots=roots)
    result = crop_raster_window(src_path, dict(part["window"]), tile_path)
    # GOAL-20261128-05（A 线审查 F2，已复现）：``out_path`` 也必须剥离 ——
    # 显式输出路径会让**所有 tile 写同一个文件**（互相覆盖），合并读到的
    # 是最后一个 tile 的内容 = 静默错误结果。tile 输出路径由裁剪 stem 规
    # 则唯一确定；显式 out_path 是全量（非分区）执行的参数。
    params = {k: v for k, v in node.parameters.items()
              if k not in ("raster_path", "raster_path_b", "out_path")}
    params["raster_path"] = result["output_path"]
    # GOAL-20261128-05（P0 正确性修复）：双输入 raster_calculator 的 B
    # 栅格此前被直接丢弃 —— tile 输出 = 仅 A 表达式，静默错误结果。B 与
    # A 同窗裁剪（对齐校验在 planner 侧硬门；此处按同一 window 裁剪）。
    raster_path_b = node.parameters.get("raster_path_b")
    if raster_path_b:
        src_b = str(raster_path_b)
        base_b, ext_b = _os.path.splitext(src_b)
        tile_b_path = "{}.tile{}{}".format(base_b, int(part.get("index", 0)),
                                           ext_b or ".tif")
        if session_id is not None:
            src_b = resolve_scoped_raster_path(src_b, roots=roots)
            tile_b_path = resolve_scoped_raster_path(tile_b_path, roots=roots)
        result_b = crop_raster_window(src_b, dict(part["window"]), tile_b_path)
        params["raster_path_b"] = result_b["output_path"]
    return node.model_copy(update={"parameters": params})


def _apply_partition_slice(
    payloads: dict[str, NodePayload],
    part: dict[str, object],
    node: ExecutionNode,
) -> "tuple[dict[str, NodePayload], bool]":
    """分区 job 的输入切片（V8 Phase D；GOAL-20261128-05 WP2 精确化）。

    ``_partition``（executor fan-out 时写入 node.parameters）：
    - ``vector``：{index, count, scheme, owner_bbox, halo_bbox, last_x,
      last_y, partition_class} → **主输入**（首个 features 载荷）按半开
      owner cell 唯一切片（owner 判定局部、确定）；其余 features 载荷按
      契约角色处理：GLOBAL_SECONDARY（clip mask / overlay other）**整域
      传入**（对第二输入做切片会用残缺 mask 切割跨界要素 ≠ 全量 ——
      P0 正确性修复）；NEIGHBORHOOD 按闭合 halo bbox 邻域复制；
      ELEMENTWISE 无第二 features 输入，透传即可。
    - ``raster``：window 裁剪由 ``_prepare_raster_tile_node`` 在进入本
      函数前完成（参数重写为 tile 路径，含双输入 B 的同窗裁剪）；这里只
      处理 vector 切片。

    切片失败方向 = 类型化失败（诚实），绝不静默全量执行 —— 那会让
    「分布式 tile」悄悄变成重复全量计算。

    返回 ``(payloads, tile_empty)``：``tile_empty=True`` 表示本 tile 的
    vector 主输入被切片后全空（合法状态，调用方短路为空输出）。
    """
    pc = part.get("partition_class")
    partition_class = str(pc) if pc else ""
    owner_bbox = part.get("owner_bbox")
    halo = part.get("halo_bbox")
    is_vector_slice = (
        isinstance(halo, (list, tuple)) and len(halo) == 4
        and all(isinstance(v, (int, float)) for v in halo)
    )
    # 主/次输入按**节点声明**判定（worker 的 payloads dict 是按 src 排序
    # 构建的，dict 顺序 ≠ inputs 顺序 —— clip mask 可能排在前面）。主输入
    # = inputs 顺序中首个携带 features 的载荷（与 coordinator 侧
    # _build_partition_plan 的 primary 选择规则逐字一致 —— 两端必须对同
    # 一个载荷做 owner 切片，否则切片/指纹规则漂移 → 等价性失真）。
    primary_src = next(
        (s for s in node.inputs
         if isinstance(payloads.get(s, {}).get("features"), list)),
        node.inputs[0] if node.inputs else None,
    )
    sliced: dict[str, NodePayload] = {}
    had_features = False
    any_features_left = False
    primary_dropped = 0
    primary_meta_attached = False
    for src, payload in payloads.items():
        feats = payload.get("features")
        if isinstance(feats, list) and is_vector_slice and owner_bbox:
            from app.services.geocompute.partitioning import (
                in_bbox,
                in_owner_bbox,
                representative_point,
            )

            had_features = True
            if src == primary_src and not primary_meta_attached:
                # 主输入：owner 唯一切片（每要素恰属一格）。
                kept, primary_dropped = _slice_primary_owner(
                    feats, part, in_owner_bbox, representative_point)
                if kept:
                    any_features_left = True
                sliced[src] = {**payload, "features": kept}
                primary_meta_attached = True
                continue
            if partition_class == "global_secondary":
                # 第二输入（mask/other）是全局参照：整域传入 —— 残缺化
                # 是正确性缺陷（对它切片会让跨界要素对错误 mask 求值）。
                sliced[src] = payload
                continue
            if partition_class == "elementwise":
                # C 轮 F9：ELEMENTWISE 契约不消费第二 features 载荷 ——
                # 静默落进邻域复制分支是 fail-open（错误形状切片）。
                raise NodeExecutionError(
                    f"elementwise partition got unexpected second features "
                    f"input '{src}' (contract violation)",
                    retry_safe=False, node_id=part.get("node_id", ""),
                    details={"reason": "PARTITION_UNSUPPORTED"},
                )
            # NEIGHBORHOOD（未接线，保守保留路径）：闭合 halo 邻域复制。
            bbox = tuple(part["halo_bbox"])
            kept = [
                f for f in feats
                if (pt := representative_point(f)) is None
                or in_bbox(pt, bbox)
            ]
            if kept:
                any_features_left = True
            sliced[src] = {**payload, "features": kept}
        else:
            sliced[src] = payload
    if primary_meta_attached:
        payload = sliced[primary_src]
        meta = payload.get("metadata")
        meta = dict(meta) if isinstance(meta, dict) else {}
        meta["partition_slice"] = {
            "index": int(part.get("index", 0)),
            "dropped_nonowner": primary_dropped,
        }
        payload["metadata"] = meta
    return sliced, (had_features and not any_features_left)


def _slice_primary_owner(
    feats: list[Any],
    part: dict[str, object],
    in_owner_bbox,
    representative_point,
) -> "tuple[list[Any], int]":
    """主输入 owner 切片（半开 cell 局部判定 + partition-0 兜底）。"""
    try:
        owner_bbox = tuple(float(v) for v in part["owner_bbox"])
    except (KeyError, TypeError, ValueError) as exc:
        raise NodeExecutionError(
            f"partition tile '{part.get('index')}' lacks owner_bbox meta "
            "(exact owner slicing requires the planner's owner cell)",
            retry_safe=False, node_id=part.get("node_id", ""),
            details={"reason": "PARTITION_INPUT_UNRESOLVABLE"},
        ) from exc
    last_x = bool(part.get("last_x", True))
    last_y = bool(part.get("last_y", True))
    index = int(part.get("index", 0))
    kept: list[Any] = []
    dropped = 0
    for f in feats:
        pt = representative_point(f)
        if in_owner_bbox(pt, owner_bbox, last_x=last_x, last_y=last_y):
            kept.append(f)
        elif pt is None and index == 0:
            # 不可判定 → owner 兜底格（与 assign_features 同一规则）。
            kept.append(f)
        else:
            dropped += 1
    return kept, dropped


#: 类型别名仅用于注解可读性。
OperationNodeAny = ExecutionNode
