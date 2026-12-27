"""批次计划器 —— BatchRunRequest → 有界 BatchPlan（**零写**）。

职责边界（WP1）：
- 只读解析：发布包存在性（registry.resolve require_published）+ 草稿参数
  声明（与 instantiate_model 同门：无草稿但带参数 → typed 拒绝）；
- 展开：children 显式清单 或 axes（cartesian/zip），组合数先算后展开；
- 校验：逐 child 参数经既有 ``validate_param_values``（model_authoring
  权威裁决，拒绝而非静默回落）；输入 ref 在 source session 可读性
  （session_data 权威，miss 不泄露存在性）；
- 数据需求态：#2286 DEMAND_STATES 词汇（satisfied / not_searched /
  not_available / unknown）—— 数据未搜 ≠ 不存在；不在计划期跑供给；
- 指纹：``batch_plan_fingerprint``（合同层纯函数）驱动提交幂等；
- **绝不**创建实例/文件/MapSpec —— 写面只存在于 submit 之后的 executor。

汇总语义（诚实）：
- ``region_disjoint=False``（默认）→ 不允许跨 child 求和；
- 相同参数组合的重复 child → warning（复用索引会折叠实际计算）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.schemas.batch_production_schema import (
    PREVIEW_DETAIL_LIMIT,
    BatchRunRequest,
    batch_plan_fingerprint,
    expand_children,
)

logger = logging.getLogger(__name__)

#: planner 默认实例上限（请求 schema 已有静态 100；此处为服务级二次门，
#: env 可降不可超 schema 静态上限 —— 不随意抬升旧门禁）。
MAX_PLAN_CHILDREN_DEFAULT = 100


class BatchPlanError(Exception):
    """计划期 typed 错误（code 稳定；REST/工具面直接映射 HTTP 400）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


#: 预览确认绑定不一致的 typed 码（REST 面映射 409：状态冲突，重新预览即可恢复；
#: 其余 BatchPlanError 仍是 400）。见 verify_plan_binding（F358）。
PLAN_BINDING_CODES = ("PACKAGE_VERSION_CHANGED", "PLAN_FINGERPRINT_MISMATCH")


def verify_plan_binding(request: BatchRunRequest, plan: Dict[str, Any]) -> None:
    """F358：预览确认绑定 —— 请求携带的证据必须与**重算**的计划一致。

    ``/plan`` 返回 fingerprint 与 package.version，用户确认的是那一份计划；
    ``/submit``（面板与工具面同款）会重新 build_plan —— 预览到提交之间模型包
    可能发布新版本、同名输入内容可能被替换，此前重算结果直接执行（confirm A
    execute B）。请求携带 ``package_version`` / ``plan_fingerprint`` 时逐一比对：

    - 版本先行：它给出可行动的原因（「包出了新版」而非笼统的「计划变了」）；
    - 指纹兜底：版本相同但 children / 输入绑定 / 预算任一漂移同样拒绝；
    - 不携带 → 直接提交语义（API 客户端不经预览），沿用旧行为。

    绑定字段本身不进指纹（batch_plan_fingerprint 只取计划成分），所以携带与否
    不改变计划身份 —— 幂等重提（同指纹）仍回同一 job。
    """
    package = plan.get("package") or {}
    expected_version = str(getattr(request, "package_version", "") or "").strip()
    if expected_version:
        resolved_version = str(package.get("version") or "")
        if expected_version != resolved_version:
            raise BatchPlanError(
                "PACKAGE_VERSION_CHANGED",
                f"model package version changed since preview (confirmed "
                f"{expected_version}, now {resolved_version or 'unknown'}); "
                "re-run plan and confirm the new plan before submitting")
    expected_fp = str(getattr(request, "plan_fingerprint", "") or "").strip()
    if expected_fp and expected_fp != str(plan.get("fingerprint") or ""):
        raise BatchPlanError(
            "PLAN_FINGERPRINT_MISMATCH",
            "plan changed since preview (package, inputs or parameters); "
            "re-run plan and confirm the new plan before submitting")


class BatchPlanner:
    """模型作者域 + runtime 之上的只读计划面（组合，不继承）。"""

    def __init__(self, *, authoring: Any, runtime: Any,
                 max_children: int = MAX_PLAN_CHILDREN_DEFAULT):
        self._authoring = authoring
        self._runtime = runtime
        self._max_children = max_children

    async def build_plan(
        self, request: BatchRunRequest, *, owner_scope: str,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """构建只读计划（零写）。typed 拒绝见 BatchPlanError。"""
        # 1) 发布包解析（与 instantiate_model 同门）
        pkg_id = f"umodel_{request.model_slug}"[:64]
        row = await asyncio.to_thread(
            self._runtime.registry.resolve, pkg_id, owner_scope=owner_scope,
            version=request.version, require_published=True)
        if row is None:
            raise BatchPlanError(
                "MODEL_NOT_PUBLISHED",
                f"{request.model_slug} has no published version"
                + (f" {request.version}" if request.version else ""))

        # 2) 参数声明（草稿；缺草稿但带参数 → PARAMS_UNRESOLVABLE 同门）
        doc = await self._load_doc(request.project_id, request.model_slug)
        param_values_expected = any(
            c.param_values for c in
            (request.children or [])) or bool(request.axes)
        if doc is None and param_values_expected:
            raise BatchPlanError(
                "PARAMS_UNRESOLVABLE",
                f"draft {request.model_slug!r} missing; cannot resolve "
                "param_values (restore the draft or drop explicit params)")

        # 3) 展开（合同层纯函数；组合数先算后展开）
        try:
            children = expand_children(
                request, max_children=self._max_children)
        except Exception as exc:  # BatchExpansionError / ValidationError
            from app.schemas.batch_production_schema import BatchExpansionError
            if isinstance(exc, BatchExpansionError):
                raise BatchPlanError(exc.code, exc.detail) from exc
            raise BatchPlanError(
                "EXPANSION_INVALID", str(exc)[:200]) from exc
        if len(children) > self._max_children:
            raise BatchPlanError(
                "TOO_MANY_CHILDREN",
                f"{len(children)} exceeds planner cap {self._max_children}")

        # 4) 逐 child 参数裁决（model_authoring 权威 validate）
        from app.services.model_authoring.service import (
            ModelAuthoringError,
            validate_param_values,
        )

        params_declared = list(doc.params) if doc is not None else []
        child_rows: List[Dict[str, Any]] = []
        for child in children:
            row_errors: List[str] = []
            if doc is not None:
                # 空参数值也必须过裁决：required 声明缺 default 时这里
                # 给出 REQUIRED_PARAM_MISSING（拒绝而非静默回落默认）。
                try:
                    await asyncio.to_thread(
                        validate_param_values, params_declared,
                        dict(child.param_values))
                except ModelAuthoringError as exc:
                    row_errors.append(f"{exc.code}: {exc.args[0][:120]}")
            child_rows.append({
                "key": child.key,
                "param_values": child.param_values,
                "labels": child.labels,
                "input_bindings": dict(child.input_bindings),
                "param_errors": row_errors,
                "status": "planned" if not row_errors else "invalid",
            })
        invalid = [r for r in child_rows if r["param_errors"]]
        if invalid:
            first = invalid[0]
            raise BatchPlanError(
                "PARAM_INVALID",
                f"child {first['key']!r}: "
                + "; ".join(first["param_errors"][:2]))

        # 5) 输入 ref 可读性（source session 权威；聚合去重读）
        from app.services.session_data import session_data_manager

        distinct_refs = sorted({
            ref for c in children for ref in c.input_bindings.values()})
        ref_ok: Dict[str, bool] = {}
        for ref in distinct_refs:
            payload = await session_data_manager.get(
                request.source_session_id, ref)
            ref_ok[ref] = payload is not None

        # 6) 数据需求态（#2286 DEMAND_STATES 词汇；按 data_input 角色聚合）
        role_nodes = self._data_input_roles(doc)
        demand_rows: List[Dict[str, Any]] = []
        for role in role_nodes:
            bound_required = role.get("required_binding", True)
            per_child: List[str] = []
            for child in children:
                ref = child.input_bindings.get(role["node_id"], "")
                if ref and ref_ok.get(ref):
                    per_child.append("satisfied")
                elif ref:
                    per_child.append("not_available")
                else:
                    per_child.append(
                        "not_searched" if bound_required else "display_only")
            states = set(per_child)
            if "not_available" in states:
                agg = "not_available"
            elif "not_searched" in states:
                agg = "not_searched"
            elif states <= {"satisfied"}:
                agg = "satisfied"
            elif states == {"display_only"}:
                agg = "display_only"
            else:
                agg = "unknown"
            demand_rows.append({
                "role": role["role"] or "",
                "node_id": role["node_id"],
                "state": agg,
                "satisfied_children": per_child.count("satisfied"),
                "not_available_children": per_child.count("not_available"),
                "not_searched_children": per_child.count("not_searched"),
                "children_total": len(per_child),
            })
        missing_refs = [ref for ref, ok in ref_ok.items() if not ok]
        if missing_refs:
            raise BatchPlanError(
                "REF_NOT_AVAILABLE",
                f"{len(missing_refs)} input ref(s) not readable in source "
                f"session (first: {missing_refs[0][:96]})")

        # 7) 指纹（合同层纯函数）
        fingerprint = batch_plan_fingerprint(
            request, package_id=pkg_id, version=row["version"],
            package_fingerprint=row["fingerprint"])

        # 8) warnings（诚实披露）
        warnings: List[str] = []
        combo_seen: Dict[str, str] = {}
        identical_pairs = 0
        for child in children:
            token = repr(sorted(child.param_values.items()))
            first_key = combo_seen.get(token)
            if first_key is not None:
                identical_pairs += 1
                if identical_pairs == 1:
                    warnings.append(
                        f"children {first_key!r}/{child.key!r} carry identical "
                        "param combinations; the reuse index will collapse "
                        "the duplicate computation")
            else:
                combo_seen[token] = child.key
        if not request.region_disjoint:
            warnings.append(
                "region_disjoint=false: cross-child sums are disabled "
                "(overlapping geographies must not be added up)")
        if request.version == "":
            warnings.append(
                f"version pin absent: plan resolves latest published "
                f"{row['version']}; submit re-resolves unless pinned — bind this "
                f"plan's fingerprint on submit to make a version swap a 409 "
                f"instead of a silent re-resolve")

        preview = child_rows[:PREVIEW_DETAIL_LIMIT]
        return {
            "fingerprint": fingerprint,
            "package": {
                "package_id": pkg_id,
                "version": row["version"],
                "fingerprint": row["fingerprint"],
                "published": True,
            },
            "counts": {
                "children": len(children),
                "preview_truncated": len(children) > len(preview),
            },
            "budget": {
                "max_concurrency": request.max_concurrency,
                "deadline_per_child_s": request.deadline_per_child_s,
                "failure_policy": request.failure_policy,
            },
            "data_demand": demand_rows,
            "children_preview": preview,
            "warnings": warnings,
            "summary_plan": {
                "fields": [f.model_dump(mode="json")
                           for f in request.summary_fields],
                "region_disjoint": request.region_disjoint,
                "cross_child_sum_allowed": bool(request.region_disjoint),
            },
        }

    # ── 内部 ────────────────────────────────────────────────────────

    async def _load_doc(self, project_id: str, model_slug: str):
        draft = await self._authoring.get_draft(project_id, model_slug)
        if draft is None:
            return None
        document = draft.get("document")
        if not isinstance(document, dict):
            return None
        from app.schemas.model_authoring_schema import ModelDocument

        return ModelDocument.model_validate(document)

    @staticmethod
    def _data_input_roles(doc) -> List[Dict[str, Any]]:
        """data_input 节点 → 角色需求行（纯投影；无 IO）。"""
        if doc is None:
            return []
        out: List[Dict[str, Any]] = []
        for node in doc.nodes:
            if node.kind != "data_input":
                continue
            out.append({
                "node_id": node.node_id,
                "role": getattr(node, "role", "") or "",
                "required_binding": True,  # 模型 data_input 必绑（driver 阻断）
            })
        return out


__all__ = ["BatchPlanner", "BatchPlanError", "MAX_PLAN_CHILDREN_DEFAULT",
           "PLAN_BINDING_CODES", "verify_plan_binding"]
