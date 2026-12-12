"""Agent 要素编辑工具面（/goal 03）：preview / commit / history。

信任边界：
- preview 不修改数据，但会暂存带 UUID/时钟的 plan（state_mutation）；
- commit 是 state_mutation（session_state）——仅当 plan.safe 且会话策略
  allow_safe_attribute 才自动执行；几何变更/校验 findings/confirm_all 一律
  CONFIRMATION_REQUIRED（用户在提案卡上显式 approve 后经 REST 执行）；
- history 纯读。tier ≤2（Pi native 面可见；绝不标 destructive）。
"""

from typing import Any, Dict, List, Optional

from app.services.feature_edit import executor as fe_executor
from app.services.feature_edit import service as fe_service
from app.services.session_data import session_data_manager
from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    DictListArg,
    OptDictListArg,
    OptStrListArg,
)
from app.tools.registry import ToolRegistry, tool

_MAX_OPS = 8


def register_feature_edit_tools(registry: ToolRegistry) -> None:
    """注册要素编辑工具族。"""

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="vector_feature_edit_preview",
        # build_and_store_plan persists a fresh UUID/time-based plan, not a pure read.
        side_effect="state_mutation",
        data_mutations=["session_state"],
        network=False,
        deterministic=False,
        tags=["要素编辑", "feature edit", "编辑预览", "批量字段", "geometry fix"],
        latency_class="medium",
        memory_class="medium",
        description=(
            "数据集要素编辑预览（不改原数据，暂存计划）：类型/枚举/单位校验 + before/after diff + "
            "plan_id（TTL 10min）。词表 set_fields/rename_field/repair_geometry/"
            "move_by(米制)/snap_to_ref + 结构性 create_features(新要素，服务端分稳定id)/"
            "delete_features/replace_geometry(顶点编辑后的整几何)/split_feature(分割线)/"
            "merge_features(字段继承策略)。违规即拒；结构性操作恒需用户确认。"
        ),
        param_descriptions={
            "ops": (
                "编辑操作（≤8），如 [{\"op\":\"set_fields\",\"fields\":{\"type\":\"小学\"}}] 或 "
                "[{\"op\":\"create_features\",\"features\":[{\"geometry\":{...},\"properties\":{...}}]}] "
                "或 [{\"op\":\"split_feature\",\"wfid\":\"wf1-…\",\"line\":{\"type\":\"LineString\",\"coordinates\":[[…]]}}]"
            ),
            "ref_id": "目标 ref（ref:…）；缺省取当前选中",
            "feature_ids": "目标要素 id（delete/replace/merge 用；缺省取选中集）",
        },
        capabilities=['vector_feature_editing'],
    )
    async def webgis_vector_feature_edit_preview(
        ops: DictListArg,
        ref_id: Optional[str] = None,
        feature_ids: OptStrListArg = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        if not isinstance(ops, list) or not ops or len(ops) > _MAX_OPS:
            return {"success": False, "code": "INVALID_ARGS",
                    "message": f"ops must be a non-empty list of at most {_MAX_OPS} edit ops"}
        plan, findings = await fe_service.build_and_store_plan(
            session_id, ref_id=ref_id, feature_ids=feature_ids, ops=ops
        )
        summary = fe_service.summarize(plan, findings)
        if not plan:
            first = findings[0] if findings else {}
            return {
                "success": False,
                "code": str(first.get("code") or "invalid_op").upper(),
                "message": str(first.get("message") or "preview could not be built"),
                "findings": findings[:8],
                "correction_hint": "检查 ref/目标要素与操作词表；枚举/类型/单位违规会给出 allowed 词表。",
            }
        if findings or not plan.get("committable"):
            first = findings[0] if findings else {"code": "invalid_op", "message": "plan not committable"}
            return {
                "success": False,
                "code": str(first.get("code") or "invalid_op").upper(),
                "message": str(first.get("message") or "validation findings present"),
                "findings": findings[:8],
                "correction_hint": "按 findings 修正值/单位/目标后重新 preview；词表外的值会被拒绝而不会静默写入。",
                "plan_summary": summary,
            }
        return {"success": True, **summary}

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="vector_feature_edit_commit",
        side_effect="state_mutation",
        network=False,
        data_mutations=["session_state"],
        tags=["要素编辑", "feature edit", "提交", "数据修改"],
        latency_class="medium",
        memory_class="medium",
        deterministic=False,
        description=(
            "提交一个已预览的编辑 plan（plan_id 来自 vector_feature_edit_preview）。"
            "执行链：会话锁 + 数据版本 CAS（过期即 STALE_REVISION 带冲突 diff）→"
            "应用变更（不触碰原始上传文件；journal 全程留痕 before/after）→ 数据"
            "content_revision 递增 → MapSpec 数据源新鲜度盖章 → 地图增量刷新。"
            "幂等：同 plan_id 重复提交返回同一 receipt，绝不写两版。"
            "**自动执行条件**（其余一律 CONFIRMATION_REQUIRED，等用户在提案卡 approve）："
            "纯属性编辑 + 校验零 findings + ≤50 要素 + 会话策略 allow_safe_attribute。"
            "几何位移/吸附/修复永远需要用户显式确认。undo 走 "
            "webgis_vector_feature_edit_history 查看后由用户在界面执行。"
        ),
        param_descriptions={
            "plan_id": "webgis_vector_feature_edit_preview 返回的 plan_id",
            "session_id": "会话 id（运行时注入，无需传）",
        },
        capabilities=['vector_feature_editing'],
    )
    async def webgis_vector_feature_edit_commit(
        plan_id: str,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        if not isinstance(plan_id, str) or not plan_id.startswith("fep-"):
            return {"success": False, "code": "INVALID_ARGS",
                    "message": "plan_id must come from webgis_vector_feature_edit_preview"}
        result = await fe_service.agent_commit(session_id, plan_id)
        if result.get("success"):
            receipt = result.get("receipt") or {}
            return {
                "success": True,
                "plan_id": plan_id,
                "ref_id": receipt.get("ref_id"),
                "entry_seq": receipt.get("entry_seq"),
                "content_revision_after": receipt.get("content_revision_after"),
                "changed_wfids": receipt.get("changed_wfids"),
                "stamp_status": receipt.get("stamp_status"),
                "mapspec_revision": receipt.get("mapspec_revision"),
                "message": "edit committed; dataset revision bumped and map refresh dispatched",
            }
        return result

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="vector_feature_edit_history",
        side_effect="cacheable_read",
        network=False,
        deterministic=False,  # Reads the current mutable journal, not a pinned revision.
        tags=["要素编辑", "edit history", "撤销", "审计"],
        latency_class="fast",
        memory_class="light",
        description=(
            "读数据集（ref:…）的要素编辑历史（有界 journal：seq/kind/actor/"
            "变更要素数/数据版本 + dropped 披露）。undo/redo 由用户在界面执行。"
        ),
        param_descriptions={"ref_id": "数据集 ref（ref:…）", "limit": "条数（≤50）"},
        capabilities=['vector_feature_editing'],
    )
    async def webgis_vector_feature_edit_history(
        ref_id: str,
        limit: int = 20,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        payload = await session_data_manager.get(session_id, ref_id)
        if payload is None:
            return {"success": False, "code": "DATASET_NOT_FOUND",
                    "message": f"ref not resolvable in this session: {str(ref_id)[:48]}"}
        journals = await fe_executor._load_journals(session_id)
        journal = journals.get(ref_id) or {}
        entries = list(reversed(journal.get("entries") or []))[: max(1, min(int(limit), 50))]
        return {
            "success": True,
            "ref_id": ref_id,
            "head_seq": journal.get("head_seq") or 0,
            "dropped": journal.get("dropped") or 0,
            "entries": [
                {
                    "seq": e.get("seq"),
                    "kind": e.get("kind"),
                    "actor": e.get("actor"),
                    "origin": e.get("origin"),
                    "changed": len({d.get("wfid") for d in e.get("deltas") or [] if isinstance(d, dict)}),
                    "schema_ops": e.get("schema_ops") or [],
                    "content_revision_after": e.get("content_revision_after"),
                }
                for e in entries
            ],
        }

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="vector_dataset_provision",
        side_effect="state_mutation",
        network=False,
        data_mutations=["session_state"],
        tags=["要素编辑", "数据集", "空图层", "草图升格"],
        latency_class="medium",
        memory_class="medium",
        deterministic=False,
        description=(
            "为要素编辑提供目标数据集：创建空 typed 矢量图层（geometry_type="
            "Point/LineString/Polygon，可声明拓扑规则）或把一组内联要素升格为持久"
            "数据集（origin=sketch）。返回真实 ref/descriptor/挂层 id —— "
            "list_datasets/分析与制图立即可见。只读源请走 editable-copy 语义"
            "（REST）或在响应里按 dataset_read_only_source 指引处理。"
        ),
        param_descriptions={
            "name": "数据集显示名",
            "geometry_type": "期望几何基类型（空图层必填）",
            "features": "升格要素 [{geometry, properties}]（与 geometry_type 二选一）",
            "topology_rules": "声明拓扑规则（如 ['no_overlap']）",
        },
        capabilities=['vector_feature_editing'],
    )
    async def webgis_vector_dataset_provision(
        name: str,
        geometry_type: Optional[str] = None,
        features: OptDictListArg = None,
        topology_rules: OptStrListArg = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        from app.services.feature_edit import datasets as fe_datasets

        topology = {"rules": topology_rules} if topology_rules else None
        if features:
            result = await fe_datasets.promote_sketch(
                session_id, features=features, name=name, topology=topology
            )
        else:
            if not geometry_type:
                return {"success": False, "code": "INVALID_ARGS",
                        "message": "geometry_type is required when creating an empty dataset"}
            result = await fe_datasets.create_empty_dataset(
                session_id, name=name, geometry_type=geometry_type, topology=topology
            )
        if not result.get("ok"):
            return {"success": False, "code": result.get("error_code"),
                    "message": result.get("error")}
        return {
            "success": True,
            "ref_id": result["ref_id"],
            "layer_id": result.get("layer_id"),
            "name": result.get("name"),
            "geometry_type": result.get("geometry_type"),
            "feature_count": result.get("feature_count"),
            "content_revision": result.get("content_revision"),
            "message": (
                "dataset provisioned and mounted; use vector_feature_edit_preview "
                "with ref_id to add/edit features"
            ),
        }

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="vector_feature_lineage",
        side_effect="cacheable_read",
        network=False,
        deterministic=False,
        tags=["要素编辑", "lineage", "血缘", "分割", "合并"],
        latency_class="fast",
        memory_class="light",
        description=(
            "查询数据集（ref:…）的分割/合并血缘事件（parent→children / parents→child，"
            "绑定 journal seq 与数据版本）。旧引用（标注/选择/分析）持有已退役 wfid 时，"
            "按 lineage 事件显式失效或迁移，绝不按数组位置猜对象。"
        ),
        param_descriptions={"ref_id": "数据集 ref（ref:…）", "wfid": "可选：只看与该身份相关的事件"},
        capabilities=['vector_feature_editing'],
    )
    async def webgis_vector_feature_lineage(
        ref_id: str,
        wfid: Optional[str] = None,
        limit: int = 20,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        payload = await session_data_manager.get(session_id, ref_id)
        if payload is None:
            return {"success": False, "code": "DATASET_NOT_FOUND",
                    "message": f"ref not resolvable in this session: {str(ref_id)[:48]}"}
        journals = await fe_executor._load_journals(session_id)
        journal = journals.get(ref_id) or {}
        events: List[Dict[str, Any]] = []
        for entry in reversed(journal.get("entries") or []):
            for event in entry.get("lineage") or []:
                if wfid and wfid not in (event.get("parent_wfids") or []) and wfid not in (event.get("child_wfids") or []):
                    continue
                events.append(
                    {
                        "seq": entry.get("seq"),
                        "kind": event.get("kind"),
                        "parent_wfids": event.get("parent_wfids") or [],
                        "child_wfids": event.get("child_wfids") or [],
                        "content_revision_after": entry.get("content_revision_after"),
                    }
                )
            if len(events) >= max(1, min(int(limit), 50)):
                break
        return {"success": True, "ref_id": ref_id, "events": events[: max(1, min(int(limit), 50))]}

    # ── 共享拓扑约束面（goal-gis-topology-authoring / ADR-0304；全部纯读） ──

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="inspect_edit_constraints",
        side_effect="cacheable_read",
        network=False,
        deterministic=False,
        tags=["共享拓扑", "约束", "拓扑规则", "共边", "线网"],
        latency_class="fast",
        memory_class="medium",
        description=(
            "检查数据集（ref:…）的编辑约束面（只读）：声明的拓扑规则（no_overlap 等）、"
            "共享结构摘要（共享边数/多面交汇节点/线网悬挂端点）、基线违规、目标要素的邻接关系。"
            "共享编辑（move_shared_vertex 等五个共享 op）前先调用本工具了解可编辑性与 "
            "匹配规则（exact/容差/层级守卫）。只读，不改数据。"
        ),
        param_descriptions={
            "ref_id": "数据集 ref（ref:…）",
            "tolerance_m": "可选：容差匹配（米，≤100）；缺省 exact",
            "level_field": "可选：层级守卫字段名（桥/隧/匝道分层）",
            "wfids": "可选：要查看邻接关系的目标要素（≤8）",
        },
        capabilities=['topology_workbench'],
    )
    async def webgis_inspect_edit_constraints(
        ref_id: str,
        tolerance_m: Optional[float] = None,
        level_field: Optional[str] = None,
        wfids: OptStrListArg = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        capped = [w for w in (wfids or []) if isinstance(w, str)][:8]
        result = await fe_service.inspect_edit_constraints(
            session_id, ref_id, tolerance_m=tolerance_m, level_field=level_field, neighbor_wfids=capped
        )
        if not result.get("success"):
            return {
                "success": False,
                "code": str(result.get("code") or "INSPECT_FAILED").upper(),
                "message": str(result.get("message") or "constraint inspection failed"),
                "correction_hint": "确认 ref 可解析且为 ref-backed geojson 数据集。",
            }
        return result

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="get_impact",
        side_effect="cacheable_read",
        network=False,
        deterministic=False,
        tags=["共享拓扑", "影响预览", "邻接", "面积变化", "违规"],
        latency_class="medium",
        memory_class="medium",
        description=(
            "候选共享编辑 op 的有界影响投影（只读，不生成 plan）：受影响邻接对象"
            "（shares_edge/incident_node）、逐要素测地面积/长度变化、声明规则的新增违规"
            "（阻断）与基线存量违规（披露）、原子性范围（dataset 域；跨数据集不支持）。"
            "用于提交前向用户解释『这次编辑会影响谁』。"
        ),
        param_descriptions={
            "ref_id": "数据集 ref（ref:…）",
            "ops": "候选编辑操作（≤8；共享 op 如 {\"op\":\"move_shared_vertex\",\"at\":[lon,lat],\"dx_m\":5,\"dy_m\":0}）",
            "feature_ids": "可选：plan 目标要素（共享 op 自带定位时建议传被编辑要素）",
            "tolerance_m": "可选：容差匹配（米）；缺省 exact",
            "level_field": "可选：层级守卫字段名",
        },
        capabilities=['vector_feature_editing'],
    )
    async def webgis_get_impact(
        ref_id: str,
        ops: DictListArg,
        feature_ids: OptStrListArg = None,
        tolerance_m: Optional[float] = None,
        level_field: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        if not isinstance(ops, list) or not ops or len(ops) > _MAX_OPS:
            return {"success": False, "code": "INVALID_ARGS",
                    "message": f"ops must be a non-empty list of at most {_MAX_OPS} edit ops"}
        result = await fe_service.impact_preview(
            session_id, ref_id, ops,
            feature_ids=feature_ids, tolerance_m=tolerance_m, level_field=level_field,
        )
        if not result.get("success"):
            return {
                "success": False,
                "code": str(result.get("code") or "IMPACT_FAILED").upper(),
                "message": str(result.get("message") or "impact projection failed"),
            }
        return result

    @tool(
        registry,
        tier=2,
        domains=["dataset"],
        name="revalidate",
        side_effect="cacheable_read",
        network=False,
        deterministic=False,
        tags=["共享拓扑", "复检", "质量闭环", "拓扑规则"],
        latency_class="fast",
        memory_class="medium",
        description=(
            "对数据集当前修订版重跑声明的拓扑规则检查（只读复检）：编辑提交后确认"
            "『两面无重叠/无缺口』或列出剩余违规。未声明规则的数据集明确说明无规则"
            "（declared-rules-only 纪律，绝不套用隐式规则）。"
        ),
        param_descriptions={"ref_id": "数据集 ref（ref:…）"},
        capabilities=['topology_workbench'],
    )
    async def webgis_revalidate(ref_id: str, session_id: Optional[str] = None) -> Dict[str, Any]:
        if not session_id:
            return {"success": False, "code": "MISSING_SESSION", "message": "Missing session_id"}
        result = await fe_service.revalidate_edit_constraints(session_id, ref_id)
        if not result.get("success"):
            return {
                "success": False,
                "code": str(result.get("code") or "REVALIDATE_FAILED").upper(),
                "message": str(result.get("message") or "revalidate failed"),
            }
        return result
