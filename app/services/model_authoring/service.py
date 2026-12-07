"""模型作者域服务门面（REST 与 Pi 工具的唯一入口）。

组合既有权威（零重写）：
- 草稿：ModelDraftStore（CAS）；
- 语义：validate_document / compile_document（纯函数）；
- 发布：PackageRegistry（draft→published→deprecated，owner/org 隔离）；
- 实例化：WorkflowRuntimeService.instantiate + ModelInstanceBinder +
  run_instance(node_params=...)（既有 driver/绑定门/复用/重算）。

模型只保存声明/版本/ref：发布不复制包内容（指针），实例化不复制文档
（包已指纹化），运行态全部读既有实例投影。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.schemas.model_authoring_schema import ModelDocument, ModelParamSpec
from app.services.model_authoring import contracts as MA
from app.services.model_authoring.store import (
    ModelDraftStore,
    ModelStoreError,
)

logger = logging.getLogger(__name__)

#: 实例化/运行参数值的有界约束（与 BoundedValue 纪律一致）。
_MAX_PARAM_VALUES = 16


class ModelAuthoringError(Exception):
    """模型域 typed 错误（code 稳定词表；HTTP/Pi 面直接映射）。"""

    def __init__(self, code: str, detail: str = "", extra: Optional[dict[str, object]] = None):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def _require_document(draft: dict[str, object]) -> ModelDocument:
    try:
        return ModelDocument.model_validate(draft.get("document") or {})
    except Exception as e:  # noqa: BLE001 — 行内文档损坏按 typed 错误面
        raise ModelAuthoringError(
            "DOCUMENT_CORRUPT", str(e)[:300]) from e


def validate_param_values(
    params: List[ModelParamSpec], values: dict[str, object],
) -> dict[str, object]:
    """参数值裁决（user 提供值 ∪ default；required 缺失 typed 拒绝）。

    返回 name → resolved value。纪律与 runtime 参数解析同形（user >
    default），非法值**拒绝而非静默回落**（作者面不同于规划面 hint）。
    """
    if len(values) > _MAX_PARAM_VALUES:
        raise ModelAuthoringError(
            "TOO_MANY_PARAMS", f"{len(values)} exceeds {_MAX_PARAM_VALUES}")
    known = {p.name: p for p in params}
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise ModelAuthoringError(
            "UNKNOWN_PARAM", ",".join(unknown[:8]))
    resolved: dict[str, object] = {}
    missing: List[str] = []
    for p in params:
        raw = values.get(p.name, p.default.value if p.default else None)
        if raw is None:
            if p.required:
                missing.append(p.name)
            continue
        resolved[p.name] = _check_value(p, raw)
    if missing:
        raise ModelAuthoringError(
            "REQUIRED_PARAM_MISSING", ",".join(missing[:8]))
    return resolved


def _check_value(p: ModelParamSpec, raw: Any) -> Any:
    if p.kind == "number":
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH", f"{p.name} expects number")
        v = float(raw)
        if p.minimum is not None and v < p.minimum:
            raise ModelAuthoringError(
                "PARAM_OUT_OF_RANGE", f"{p.name} < minimum {p.minimum}")
        if p.maximum is not None and v > p.maximum:
            raise ModelAuthoringError(
                "PARAM_OUT_OF_RANGE", f"{p.name} > maximum {p.maximum}")
        return v
    if p.kind == "integer":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH", f"{p.name} expects integer")
        if p.minimum is not None and raw < p.minimum:
            raise ModelAuthoringError(
                "PARAM_OUT_OF_RANGE", f"{p.name} < minimum {p.minimum}")
        if p.maximum is not None and raw > p.maximum:
            raise ModelAuthoringError(
                "PARAM_OUT_OF_RANGE", f"{p.name} > maximum {p.maximum}")
        return raw
    if p.kind == "boolean":
        if not isinstance(raw, bool):
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH", f"{p.name} expects boolean")
        return raw
    if p.kind == "enum":
        if raw not in p.choices:
            raise ModelAuthoringError(
                "PARAM_NOT_IN_CHOICES", f"{p.name} not in choices")
        return str(raw)
    if p.kind == "time_window":
        import re

        s = str(raw)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}", s):
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH",
                f"{p.name} expects ISO interval 'YYYY-MM-DD/YYYY-MM-DD'")
        return s
    if p.kind == "field":
        s = str(raw)
        if not s or len(s) > 64:
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH", f"{p.name} expects field name ≤64")
        return s
    if p.kind == "unit":
        s = str(raw)
        if len(s) > 24:
            raise ModelAuthoringError(
                "PARAM_TYPE_MISMATCH", f"{p.name} expects unit ≤24 chars")
        return s
    # string
    s = str(raw)
    if len(s) > 256:
        raise ModelAuthoringError(
            "PARAM_TYPE_MISMATCH", f"{p.name} exceeds 256 chars")
    return s


def resolve_node_params(
    doc: ModelDocument, values: dict[str, object],
) -> Dict[str, dict[str, object]]:
    """文档节点参数 + `$param:` 引用 → {wire node_id: effective params}。

    语义与 driver 的合并方向一致（node.params ∪ 运行时覆盖）：键是
    **wire node_id**（transform 节点 = ``transform:<op>:<slug>``，与
    compile 的 wire 命名同规则）—— driver 以 wire id 查 ``node_params``。
    """
    resolved = validate_param_values(doc.params, values)
    out: Dict[str, dict[str, object]] = {}
    for node in doc.nodes:
        effective: dict[str, object] = {}
        for key, bv in node.params.values.items():
            v = bv.value
            if isinstance(v, str) and v.startswith("$param:"):
                pname = v[len("$param:"):]
                if pname in resolved:
                    effective[key] = resolved[pname]
                # 未解析（可选参数无值）→ 键省略（诚实缺省）
            else:
                effective[key] = v
        if effective:
            out[wire_node_id(node)] = effective
    return out


def wire_node_id(node: Any) -> str:
    """作者节点 → 运行时 wire node_id（与 compile._wire_node_id 同规则）。"""
    if getattr(node, "kind", "") == "transform":
        op = str(getattr(node, "transform_op", "") or "")
        return f"transform:{op}:{node.node_id}"[:64]
    return node.node_id[:64]


class ModelAuthoringService:
    """门面：REST 路由与 Pi 工具共享（同一服务同链路）。"""

    def __init__(
        self,
        *,
        store: Optional[ModelDraftStore] = None,
        runtime: Optional[Any] = None,
        registry: Optional[Any] = None,
        tool_registry: Optional[Any] = None,
    ):
        self._store = store
        self._runtime = runtime
        self._registry = registry
        self._tool_registry = tool_registry

    # ── 惰性依赖（与 workflow_runtime.service 同纪律）────────────────

    @property
    def store(self) -> ModelDraftStore:
        if self._store is None:
            self._store = ModelDraftStore()
        return self._store

    @property
    def runtime(self) -> Any:
        if self._runtime is None:
            from app.services.workflow_runtime.service import (
                WorkflowRuntimeService,
            )

            self._runtime = WorkflowRuntimeService()
        return self._runtime

    @property
    def registry(self) -> Any:
        if self._registry is None:
            self._registry = self.runtime.registry
        return self._registry

    # ── 草稿面 ────────────────────────────────────────────────────────

    async def create_draft(
        self, *, project_id: str, document: ModelDocument, model_slug: str,
        created_by: str = "", evidence_json: Optional[dict[str, object]] = None,
    ) -> dict[str, object]:
        if len(document.nodes) == 0:
            raise ModelAuthoringError(
                "MODEL_EMPTY", "draft must contain at least one node")
        dump = document.model_dump(mode="json")
        # 草稿允许携带 error 级 finding（草稿=未完成）；发布/实例化才拒绝。
        return await asyncio.to_thread(
            self.store.create_draft,
            project_id=project_id,
            model_slug=model_slug,
            document=dump,
            document_fingerprint=document.document_fingerprint(),
            name=document.name,
            description=document.description,
            source_kind=document.source.kind,
            source_ref=document.source.ref,
            template_id=document.template_id,
            created_by=created_by,
            evidence_json=evidence_json,
        )

    async def get_draft(self, project_id: str, model_slug: str, *,
                        include_evidence: bool = False) -> Optional[dict[str, object]]:
        return await asyncio.to_thread(
            self.store.get_draft, project_id, model_slug,
            include_evidence=include_evidence)

    async def list_drafts(
        self, project_id: str, *, limit: int = 50, offset: int = 0,
    ) -> List[dict[str, object]]:
        return await asyncio.to_thread(
            self.store.list_drafts, project_id, limit=limit, offset=offset)

    async def update_document(
        self, *, project_id: str, model_slug: str, document: ModelDocument,
        expected_revision: int, name: Optional[str] = None,
        description: Optional[str] = None,
        evidence_json: Optional[dict[str, object]] = None,
    ) -> dict[str, object]:
        existing = await self.get_draft(project_id, model_slug)
        if existing is not None and existing.get("source_kind") == "successful_trace":
            if document.source.kind != "successful_trace" \
                    or document.source.ref != str(existing.get("source_ref") or ""):
                raise ModelAuthoringError(
                    "SOURCE_IMMUTABLE",
                    "successful-trace provenance cannot be changed after draft creation")
        dump = document.model_dump(mode="json")
        return await asyncio.to_thread(
            self.store.update_document,
            project_id=project_id,
            model_slug=model_slug,
            document=dump,
            document_fingerprint=document.document_fingerprint(),
            name=name if name is not None else _draft_name(document),
            description=description,
            expected_revision=expected_revision,
            evidence_json=evidence_json,
        )

    async def delete_draft(
        self, *, project_id: str, model_slug: str, expected_revision: int,
    ) -> bool:
        return await asyncio.to_thread(
            self.store.delete_draft,
            project_id=project_id, model_slug=model_slug,
            expected_revision=expected_revision)

    async def validate_model(
        self, project_id: str, model_slug: str,
    ) -> dict[str, object]:
        draft = await self.get_draft(project_id, model_slug)
        if draft is None:
            raise ModelAuthoringError("DRAFT_NOT_FOUND", model_slug)
        doc = _require_document(draft)
        findings = await asyncio.to_thread(_run_validate, doc)
        errors = [f for f in findings if f.severity == MA.SEVERITY_ERROR]
        return {
            "model_slug": model_slug,
            "valid": not errors,
            "document_fingerprint": draft["document_fingerprint"],
            "revision_no": draft["revision_no"],
            "findings": [f.to_bounded() for f in findings],
        }

    # ── 成功轨迹提炼（只读 preview → 幂等 CAS 草稿）──────────────────

    async def _trace_context(
        self, *, project_id: str, session_id: str, turn_id: str,
        owner_scope: str, user_id: str, allow_reuse: bool,
    ):
        from app.lib.harness.replay.recorder import read_trace
        from app.lib.harness.replay.schema import ReplayTrace
        from app.services.artifact_registry import list_artifacts, probe_ref
        from app.services.model_authoring.trace_promotion import (
            TracePromotionAuthorization,
            TracePromotionEvidence,
        )

        payload = await asyncio.to_thread(read_trace, session_id, turn_id)
        if payload is None:
            raise ModelAuthoringError(
                "TRACE_NOT_FOUND", "no recorded trace for this session/turn")
        try:
            trace = ReplayTrace.from_dict(payload)
        except Exception as e:  # noqa: BLE001 — malformed recording is typed
            raise ModelAuthoringError("TRACE_INVALID", str(e)[:300]) from e
        artifacts = await list_artifacts(session_id)
        refs = {a.artifact_id for a in artifacts}
        for artifact in artifacts:
            refs.update(artifact.inputs or [])
        descriptors: Dict[str, dict[str, object]] = {}
        for ref in sorted(refs):
            descriptor = await probe_ref(session_id, ref)
            if isinstance(descriptor, dict):
                descriptors[ref] = descriptor
        registry = self._tool_registry
        if registry is None:
            try:
                from app.agent_pi_bridge import try_get_tool_registry

                registry = try_get_tool_registry()
            except Exception:  # noqa: BLE001
                registry = None
        if registry is None:
            raise ModelAuthoringError(
                "TOOL_REGISTRY_UNAVAILABLE", "cannot prove executable capability mapping")
        authorization = TracePromotionAuthorization(
            owner_scope=owner_scope, project_id=project_id,
            session_id=session_id, turn_id=turn_id,
            approved_by=user_id, allow_reuse=allow_reuse,
        )
        evidence = TracePromotionEvidence(
            trace=trace, artifacts=artifacts, descriptors=descriptors,
            registry_fingerprint=str(registry.registry_fingerprint() or ""),
        )
        return evidence, authorization, registry

    async def _trace_preview(
        self, *, project_id: str, session_id: str, turn_id: str,
        owner_scope: str, user_id: str, name: str, allow_reuse: bool,
    ):
        from app.services.model_authoring.trace_promotion import (
            preview_trace_promotion as build_preview,
        )

        evidence, authorization, registry = await self._trace_context(
            project_id=project_id, session_id=session_id, turn_id=turn_id,
            owner_scope=owner_scope, user_id=user_id, allow_reuse=allow_reuse,
        )
        return await asyncio.to_thread(
            build_preview, evidence, authorization,
            registry=registry, name=name or "成功 GIS 任务模型",
        )

    async def preview_trace_promotion(
        self, *, project_id: str, session_id: str, turn_id: str,
        owner_scope: str, user_id: str, name: str = "",
    ) -> dict[str, object]:
        """Read-only candidate preview; performs no draft/package/instance write."""
        preview = await self._trace_preview(
            project_id=project_id, session_id=session_id, turn_id=turn_id,
            owner_scope=owner_scope, user_id=user_id, name=name,
            allow_reuse=True,
        )
        return preview.model_dump(mode="json")

    async def create_draft_from_trace(
        self, *, project_id: str, session_id: str, turn_id: str,
        owner_scope: str, user_id: str, model_slug: str = "",
        name: str = "", confirm_reuse: bool = False,
        preview_digest: str = "",
    ) -> dict[str, object]:
        """Create a CAS draft only after explicit reuse confirmation."""
        from app.services.model_authoring.trace_promotion import (
            _result_ref,
            build_artifact_anchors,
            exact_content_identity,
            expected_input_bindings,
            observed_parameter_values,
            preview_trace_promotion as build_preview,
        )

        evidence, authorization, registry = await self._trace_context(
            project_id=project_id, session_id=session_id, turn_id=turn_id,
            owner_scope=owner_scope, user_id=user_id, allow_reuse=confirm_reuse,
        )
        preview = await asyncio.to_thread(
            build_preview, evidence, authorization,
            registry=registry, name=name or "成功 GIS 任务模型",
        )
        if not preview.eligible or preview.document is None:
            raise ModelAuthoringError(
                "TRACE_PROMOTION_BLOCKED",
                "trace is not eligible for a reusable model",
                {"findings": [f.to_dict() for f in preview.findings[:16]]})
        if not preview_digest:
            raise ModelAuthoringError(
                "PREVIEW_DIGEST_REQUIRED", "a reviewed preview digest is required")
        expected_preview_digest = (
            f"{preview.trace_digest}:{preview.document.document_fingerprint()}"
        )
        if preview_digest != expected_preview_digest:
            raise ModelAuthoringError(
                "PREVIEW_STALE", "reviewed preview no longer matches the current trace/name")
        digest = preview.trace_digest
        slug = model_slug or f"trace_{digest[:12]}"
        existing = await self.get_draft(project_id, slug)
        if existing is not None:
            same = (
                existing.get("document_fingerprint")
                == preview.document.document_fingerprint()
                and existing.get("source_ref") == digest
            )
            if same:
                return {"draft": existing, "preview": preview.model_dump(mode="json"),
                        "idempotent_reuse": True}
            raise ModelAuthoringError(
                "DRAFT_EXISTS", f"model_slug {slug!r} already exists with different content")
        current_output_refs = {
            _result_ref(call) for call in evidence.trace.tool_calls
            if isinstance(call, dict) and _result_ref(call)
        }
        source_refs = {a.artifact_id for a in evidence.artifacts
                       if a.artifact_id in current_output_refs}
        for artifact in evidence.artifacts:
            if artifact.artifact_id in source_refs:
                source_refs.update(artifact.inputs or [])
        try:
            source_anchors = build_artifact_anchors(
                evidence.artifacts, evidence.descriptors, refs=source_refs)
            source_bindings = expected_input_bindings(preview.document, evidence)
            source_identities = {
                role: exact_content_identity(ref, evidence.descriptors[ref])
                for role, ref in source_bindings.items()
            }
            observed_parameters = observed_parameter_values(preview.document, evidence)
        except ValueError as exc:
            raise ModelAuthoringError("EVIDENCE_UNVERIFIABLE", str(exc)[:300]) from exc
        evidence_json = {
            "schema": "trace_promotion_evidence.v1",
            "source": {
                "session_id": session_id,
                "turn_id": turn_id,
                "trace_digest": digest,
                "registry_digest": evidence.registry_fingerprint,
                "capability_registry_digest": str(
                    (evidence.trace.env or {}).get("registry_digest") or ""),
                "artifact_anchors": source_anchors,
                "input_bindings": source_bindings,
                "input_identities": source_identities,
                "observed_parameters": observed_parameters,
                "document_anchors": preview.evidence.model_dump(
                    mode="json",
                    exclude={"model_fingerprint", "validation_level", "validation_receipt"},
                ),
            },
            "validation": None,
        }
        try:
            draft = await self.create_draft(
                project_id=project_id, document=preview.document,
                model_slug=slug, created_by=user_id, evidence_json=evidence_json,
            )
        except ModelStoreError as exc:
            if exc.code != "DRAFT_EXISTS":
                raise
            existing = await self.get_draft(project_id, slug)
            if existing is not None and existing.get("document_fingerprint") \
                    == preview.document.document_fingerprint() \
                    and existing.get("source_ref") == digest:
                return {"draft": existing, "preview": preview.model_dump(mode="json"),
                        "idempotent_reuse": True}
            raise ModelAuthoringError(
                "DRAFT_EXISTS", f"model_slug {slug!r} already exists with different content") from exc
        return {"draft": draft, "preview": preview.model_dump(mode="json"),
                "idempotent_reuse": False}

    async def _artifact_anchors_for_session(
        self, session_id: str, *, refs: Optional[List[str]] = None,
    ) -> List[Dict[str, str]]:
        from app.services.artifact_registry import list_artifacts, probe_ref
        from app.services.model_authoring.trace_promotion import build_artifact_anchors

        artifacts = await list_artifacts(session_id)
        wanted = set(refs or [])
        if refs is None:
            wanted.update(a.artifact_id for a in artifacts)
            for artifact in artifacts:
                wanted.update(artifact.inputs or [])
        descriptors: Dict[str, dict[str, object]] = {}
        for ref in sorted(wanted):
            descriptor = await probe_ref(session_id, ref)
            if isinstance(descriptor, dict):
                descriptors[ref] = descriptor
        try:
            return build_artifact_anchors(artifacts, descriptors, refs=wanted)
        except ValueError as exc:
            raise ModelAuthoringError("EVIDENCE_UNVERIFIABLE", str(exc)[:300]) from exc

    async def _content_identities_for_session(
        self, session_id: str, refs: List[str],
    ) -> Dict[str, Dict[str, str]]:
        from app.services.artifact_registry import probe_ref
        from app.services.model_authoring.trace_promotion import exact_content_identity

        identities: Dict[str, Dict[str, str]] = {}
        for ref in sorted(set(refs)):
            descriptor = await probe_ref(session_id, ref)
            if not isinstance(descriptor, dict):
                raise ModelAuthoringError(
                    "EVIDENCE_UNVERIFIABLE", f"unreadable artifact descriptor: {ref}")
            try:
                identities[ref] = exact_content_identity(ref, descriptor)
            except ValueError as exc:
                raise ModelAuthoringError("EVIDENCE_UNVERIFIABLE", str(exc)[:300]) from exc
        return identities

    def _live_tool_registry(self) -> Any:
        registry = self._tool_registry
        if registry is None:
            try:
                from app.agent_pi_bridge import try_get_tool_registry

                registry = try_get_tool_registry()
            except Exception:  # noqa: BLE001
                registry = None
        return registry

    async def _verify_source_evidence(
        self, draft: dict[str, object], doc: ModelDocument,
    ) -> None:
        if draft.get("source_kind") != "successful_trace" \
                and doc.source.kind != "successful_trace":
            return
        if draft.get("source_kind") != "successful_trace" \
                or doc.source.kind != "successful_trace" \
                or str(draft.get("source_ref") or "") != doc.source.ref:
            raise ModelAuthoringError(
                "EVIDENCE_STALE", "trace provenance row and document disagree")
        envelope = draft.get("evidence_json")
        source = envelope.get("source") if isinstance(envelope, dict) else None
        if not isinstance(envelope, dict) \
                or envelope.get("schema") != "trace_promotion_evidence.v1" \
                or not isinstance(source, dict):
            raise ModelAuthoringError("EVIDENCE_MISSING", "private source evidence binding is absent")
        if doc.evidence is None:
            raise ModelAuthoringError("EVIDENCE_MISSING", "document evidence is absent")
        document_anchors = source.get("document_anchors")
        current_document_anchors = doc.evidence.model_dump(
            mode="json",
            exclude={"model_fingerprint", "validation_level", "validation_receipt"},
        )
        if not isinstance(document_anchors, dict) \
                or current_document_anchors != document_anchors:
            raise ModelAuthoringError(
                "EVIDENCE_STALE", "document evidence anchors were altered")
        from app.lib.harness.replay.determinism import behavior_digest
        from app.lib.harness.replay.recorder import read_trace
        from app.lib.harness.replay.schema import ReplayTrace

        session_id = str(source.get("session_id") or "")
        turn_id = str(source.get("turn_id") or "")
        if not session_id or not turn_id:
            raise ModelAuthoringError("EVIDENCE_MISSING", "source identity is absent")
        payload = await asyncio.to_thread(read_trace, session_id, turn_id)
        if payload is None:
            raise ModelAuthoringError("EVIDENCE_STALE", "source trace is no longer readable")
        try:
            trace = ReplayTrace.from_dict(payload)
        except Exception as exc:  # noqa: BLE001
            raise ModelAuthoringError("EVIDENCE_STALE", "source trace is invalid") from exc
        current_digest = behavior_digest(trace.to_dict())
        if not trace.behavior_digest or trace.behavior_digest != current_digest \
                or source.get("trace_digest") != current_digest:
            raise ModelAuthoringError("EVIDENCE_STALE", "source trace digest changed")
        expected_anchors = source.get("artifact_anchors")
        if not isinstance(expected_anchors, list):
            raise ModelAuthoringError("EVIDENCE_MISSING", "source artifact anchors are absent")
        refs = [str(a.get("ref") or "") for a in expected_anchors if isinstance(a, dict)]
        try:
            current_anchors = await self._artifact_anchors_for_session(session_id, refs=refs)
        except ModelAuthoringError as exc:
            if exc.code == "EVIDENCE_UNVERIFIABLE":
                raise ModelAuthoringError(
                    "EVIDENCE_STALE", "source artifact is no longer readable") from exc
            raise
        if current_anchors != expected_anchors:
            raise ModelAuthoringError("EVIDENCE_STALE", "source artifact content or revision changed")
        registry = self._live_tool_registry()
        if registry is None:
            raise ModelAuthoringError("EVIDENCE_UNVERIFIABLE", "tool registry is unavailable")
        if str(registry.registry_fingerprint() or "") != str(source.get("registry_digest") or ""):
            raise ModelAuthoringError("EVIDENCE_STALE", "tool registry fingerprint changed")
        from app.lib.harness.replay.drift import capability_registry_digest

        if capability_registry_digest() != str(source.get("capability_registry_digest") or ""):
            raise ModelAuthoringError("EVIDENCE_STALE", "capability registry fingerprint changed")

    async def _verify_validation_evidence(
        self, draft: dict[str, object], doc: ModelDocument,
    ) -> None:
        envelope = draft.get("evidence_json")
        validation = envelope.get("validation") if isinstance(envelope, dict) else None
        if not isinstance(validation, dict):
            raise ModelAuthoringError("VERIFICATION_REQUIRED", "validation evidence is absent")
        if doc.evidence is None or validation.get("receipt") != doc.evidence.validation_receipt:
            raise ModelAuthoringError("EVIDENCE_STALE", "validation receipt does not match the document")
        if validation.get("level") != doc.evidence.validation_level:
            raise ModelAuthoringError("EVIDENCE_STALE", "validation level does not match the receipt")
        if validation.get("model_fingerprint") != doc.document_fingerprint():
            raise ModelAuthoringError("EVIDENCE_STALE", "receipt was issued for a different document")
        from app.services.model_authoring.compile import compile_document

        compiled, findings = await asyncio.to_thread(
            compile_document, doc, model_slug=draft["model_slug"], version="0.0.0")
        expected_package_id = _validation_package_id(
            draft["model_slug"], doc.document_fingerprint())
        if compiled is None or any(f.severity == MA.SEVERITY_ERROR for f in findings) \
                or validation.get("package_id") != expected_package_id \
                or validation.get("package_fingerprint") != compiled.package.fingerprint:
            raise ModelAuthoringError("EVIDENCE_STALE", "validation package fingerprint changed")
        refs = [
            str(a.get("ref") or "")
            for key in ("input_anchors", "output_anchors")
            for a in (validation.get(key) or []) if isinstance(a, dict)
        ]
        try:
            current = await self._artifact_anchors_for_session(
                str(validation.get("session_id") or ""), refs=refs)
        except ModelAuthoringError as exc:
            if exc.code == "EVIDENCE_UNVERIFIABLE":
                raise ModelAuthoringError(
                    "EVIDENCE_STALE", "validation artifact is no longer readable") from exc
            raise
        expected = sorted(
            [*list(validation.get("input_anchors") or []),
             *list(validation.get("output_anchors") or [])],
            key=lambda anchor: str(anchor.get("ref") or ""),
        )
        if current != expected:
            raise ModelAuthoringError("EVIDENCE_STALE", "validation input/output content changed")

    async def _tombstone_validation_instance(
        self, instance_id: str, *, owner_scope: str,
    ) -> None:
        """ terminally cancel a validation instance without a live driver. """
        from datetime import datetime, timezone
        from app.services.workflow_runtime import contracts as C

        for _ in range(3):
            inst = await asyncio.to_thread(
                self.runtime.store.get_instance, instance_id, owner_scope)
            if inst is None or inst.get("status") in C.INSTANCE_TERMINAL_STATUSES:
                return
            updated = await asyncio.to_thread(
                self.runtime.store.update_instance, instance_id,
                owner_scope=owner_scope,
                expected_revision=inst.get("revision"),
                fields={
                    "status": C.InstanceStatus.CANCELLED,
                    "terminal_at": datetime.now(timezone.utc),
                    "cancel_requested": False,
                    "error_code": "VALIDATION_FAILED",
                    "error_detail": "validation did not produce a successful receipt",
                },
            )
            if updated is not None:
                await asyncio.to_thread(
                    self.runtime.store.append_event, instance_id,
                    kind=C.EventKind.RECOVERY_FINALIZE,
                    reason="VALIDATION_FAILED", actor="model-authoring")
                return

    async def validate_draft_execution(
        self, *, project_id: str, model_slug: str, owner_scope: str,
        session_id: str, org_id: Optional[str] = None,
        param_values: Optional[dict[str, object]] = None,
        input_bindings: Optional[Dict[str, str]] = None,
        level: str = "original_replay", deadline_s: float = 60.0,
    ) -> dict[str, object]:
        """Run a draft through the existing runtime without publishing it.

        The validation package uses a deterministic ``umodel_validation_*`` id,
        so it is invisible to ordinary model catalog resolution. Execution,
        binding, cancellation, and receipts remain owned by WorkflowRuntimeService.
        """
        if level not in ("original_replay", "transfer"):
            raise ModelAuthoringError(
                "INVALID_VALIDATION_LEVEL", "level must be original_replay or transfer")
        draft = await self.get_draft(project_id, model_slug, include_evidence=True)
        if draft is None:
            raise ModelAuthoringError("DRAFT_NOT_FOUND", model_slug)
        doc = _require_document(draft)
        await self._verify_source_evidence(draft, doc)
        if doc.evidence is None:
            raise ModelAuthoringError(
                "EVIDENCE_MISSING", "only evidence-bound drafts can be dynamically verified")
        from app.services.model_authoring.compile import compile_document

        compiled, findings = await asyncio.to_thread(
            compile_document, doc, model_slug=model_slug, version="0.0.0")
        errors = [f for f in findings if f.severity == MA.SEVERITY_ERROR]
        if compiled is None or errors:
            raise ModelAuthoringError(
                "MODEL_INVALID", "draft cannot be executed",
                {"findings": [f.to_bounded() for f in errors[:16]]})
        resolved = await asyncio.to_thread(
            validate_param_values, doc.params, param_values or {})
        node_params = await asyncio.to_thread(resolve_node_params, doc, resolved)
        envelope = draft.get("evidence_json") if isinstance(draft.get("evidence_json"), dict) else {}
        source = envelope.get("source") if isinstance(envelope.get("source"), dict) else {}
        expected_bindings = source.get("input_bindings")
        expected_identities = source.get("input_identities")
        observed_parameters = source.get("observed_parameters")
        if not isinstance(expected_bindings, dict) \
                or not isinstance(expected_identities, dict) \
                or not isinstance(observed_parameters, dict):
            raise ModelAuthoringError(
                "EVIDENCE_MISSING", "source input/parameter anchors are absent")
        provided_bindings = dict(input_bindings or {})
        if set(provided_bindings) != set(expected_bindings):
            raise ModelAuthoringError(
                "MODEL_INPUT_ROLE_MISMATCH", "validation bindings do not match source data roles")
        if any(len(str(ref or "")) > 96 for ref in provided_bindings.values()):
            raise ModelAuthoringError("REF_TOO_LONG", "validation binding ref exceeds 96 chars")
        actual_identities = await self._content_identities_for_session(
            session_id, list(provided_bindings.values()))
        actual_by_role = {
            role: actual_identities.get(ref) for role, ref in provided_bindings.items()
        }
        if level == "original_replay":
            if resolved != observed_parameters or actual_by_role != expected_identities:
                raise ModelAuthoringError(
                    "ORIGINAL_REPLAY_MISMATCH",
                    "original replay must match source parameters and content identities")
        elif resolved == observed_parameters and actual_by_role == expected_identities:
            raise ModelAuthoringError(
                "TRANSFER_NOT_DIFFERENT",
                "transfer validation must use different data or parameters")
        package_id = _validation_package_id(model_slug, doc.document_fingerprint())
        validation_package = compiled.package.model_copy(
            update={"package_id": package_id})
        row = await asyncio.to_thread(
            self.registry.register, validation_package,
            owner_scope=owner_scope, project_id=project_id,
            org_id=org_id, allow_validation=True)
        # Validation packages are drafts by construction; never call publish().
        instance = await asyncio.to_thread(
            self.runtime.instantiate, package_id,
            owner_scope=owner_scope, session_id=session_id,
            version="0.0.0", project_id=project_id, org_id=org_id,
            allow_validation=True)
        instance_id = instance["instance_id"]
        bindings: Dict[str, dict[str, object]] = {}
        try:
            if input_bindings:
                from app.services.model_authoring.bindings import BindingError, ModelInstanceBinder

                try:
                    bindings = await ModelInstanceBinder(self.runtime).bind_inputs(
                        instance_id, owner_scope=owner_scope, session_id=session_id,
                        bindings=dict(input_bindings))
                except BindingError as exc:
                    raise ModelAuthoringError(
                        exc.code, str(exc)[:300],
                        {"instance_id": instance_id}) from exc
            result = await self.runtime.run_instance(
                instance_id, owner_scope=owner_scope,
                deadline_s=max(1.0, min(float(deadline_s), 300.0)),
                node_params=node_params or None, allow_validation=True)
        except Exception as exc:
            # A failed validation must not leave a resumable RUNNING instance.
            # Keep the terminal row as an audit tombstone; the package remains
            # private and deterministic so a later retry can reuse it.
            try:
                await self._tombstone_validation_instance(
                    instance_id, owner_scope=owner_scope)
            except Exception:  # noqa: BLE001 — preserve the original failure
                logger.warning("[model-authoring] validation cleanup failed",
                               exc_info=True)
            if isinstance(exc, ModelAuthoringError) and "instance_id" not in exc.extra:
                exc.extra["instance_id"] = instance_id
            raise
        run = result.get("run") or {}
        nodes = await asyncio.to_thread(self.runtime.store.get_nodes, instance_id)
        ok = run.get("status") == "succeeded"
        if not ok:
            current = await asyncio.to_thread(
                self.runtime.store.get_instance, instance_id, owner_scope)
            if current is not None and current.get("status") not in {
                "succeeded", "failed", "cancelled", "superseded",
            }:
                try:
                    await self._tombstone_validation_instance(
                        instance_id, owner_scope=owner_scope)
                except Exception:  # noqa: BLE001 — failed run is already a tombstone
                    logger.warning("[model-authoring] validation terminal cleanup failed",
                                   exc_info=True)
        receipt = ""
        if ok:
            import hashlib
            material = "|".join([
                package_id, row["fingerprint"], instance_id,
                *[f"{n['node_id']}:{n.get('output_fingerprint') or n.get('output_ref') or ''}"
                  for n in nodes],
            ])
            receipt = hashlib.sha256(
                material.encode("utf-8"), usedforsecurity=False).hexdigest()
            if doc.evidence is None:
                raise ModelAuthoringError(
                    "EVIDENCE_MISSING", "only evidence-bound drafts can be dynamically verified")
            updated_evidence = doc.evidence.model_copy(update={
                "model_fingerprint": doc.document_fingerprint(),
                "validation_level": level,
                "validation_receipt": receipt,
            })
            updated_doc = doc.model_copy(update={"evidence": updated_evidence})
            input_refs = sorted(set(str(v) for v in (input_bindings or {}).values() if v))
            output_refs = sorted({
                str(n.get("output_ref") or "") for n in nodes
                if n.get("output_ref") and str(n.get("output_ref")) not in input_refs
            })
            input_anchors = await self._artifact_anchors_for_session(
                session_id, refs=input_refs)
            output_anchors = await self._artifact_anchors_for_session(
                session_id, refs=output_refs)
            envelope = dict(draft.get("evidence_json") or {})
            envelope["validation"] = {
                "session_id": session_id,
                "level": level,
                "receipt": receipt,
                "model_fingerprint": doc.document_fingerprint(),
                "package_id": package_id,
                "package_fingerprint": row["fingerprint"],
                "input_anchors": input_anchors,
                "output_anchors": output_anchors,
            }
            try:
                await self.update_document(
                    project_id=project_id, model_slug=model_slug,
                    document=updated_doc, expected_revision=int(draft["revision_no"]),
                    evidence_json=envelope)
            except ModelStoreError as exc:
                raise ModelAuthoringError(exc.code, exc.detail) from exc
        return {
            "ok": ok,
            "level": level if ok else "not_evaluated",
            "validation_receipt": receipt,
            "package_id": package_id,
            "package_fingerprint": row["fingerprint"],
            "instance_id": instance_id,
            "run": run,
            "bindings": bindings,
            "nodes": [{k: n.get(k) for k in (
                "node_id", "state", "error_code", "bound_ref", "output_ref",
                "output_fingerprint")} for n in nodes[:64]],
        }

    # ── 发布面（既有 PackageRegistry；模型=受限声明式项目 scope）──────

    async def publish_model(
        self, *, project_id: str, model_slug: str, owner_scope: str,
        org_id: Optional[str] = None, change: str = "minor",
    ) -> dict[str, object]:
        draft = await self.get_draft(project_id, model_slug, include_evidence=True)
        if draft is None:
            raise ModelAuthoringError("DRAFT_NOT_FOUND", model_slug)
        doc = _require_document(draft)
        if draft.get("source_kind") == "successful_trace" \
                or doc.source.kind == "successful_trace":
            await self._verify_source_evidence(draft, doc)
            await self._verify_validation_evidence(draft, doc)
            evidence = doc.evidence
            if evidence is None or evidence.model_fingerprint != doc.document_fingerprint():
                raise ModelAuthoringError(
                    "EVIDENCE_STALE",
                    "scientific document changed after trace validation; revalidate before publish")
            if evidence.validation_level not in ("original_replay", "transfer") \
                    or not evidence.validation_receipt:
                raise ModelAuthoringError(
                    "VERIFICATION_REQUIRED",
                    "successful-trace models require an original replay or transfer receipt")
        # 版本先于编译裁决（包是编译输入：同文档不同版本 → 不同包行）
        pkg_id = f"umodel_{model_slug}"[:64]
        versions = await asyncio.to_thread(
            self.registry.list_versions, pkg_id, owner_scope=owner_scope,
            project_id=project_id)
        published = [v for v in versions if v.get("status") == "published"]
        from app.services.gis_harness.workflow_v4.package import next_version

        prev = published[-1]["version"] if published else None
        try:
            version = next_version(prev, change=change)
        except ValueError as e:
            raise ModelAuthoringError("INVALID_VERSION_CHANGE", str(e)) from e
        from app.services.model_authoring.compile import compile_document

        compiled, findings = await asyncio.to_thread(
            compile_document, doc, model_slug=model_slug, version=version)
        errors = [f for f in findings if f.severity == MA.SEVERITY_ERROR]
        if compiled is None or errors:
            raise ModelAuthoringError(
                "MODEL_INVALID",
                "validation errors block publish",
                {"findings": [f.to_bounded() for f in findings[:16]]})
        try:
            row = await asyncio.to_thread(
                self.registry.register, compiled.package,
                owner_scope=owner_scope, project_id=project_id,
                org_id=org_id)
        except Exception as e:  # noqa: BLE001 — PackageConflict 等归一 typed
            raise ModelAuthoringError(
                "PACKAGE_CONFLICT", str(e)[:200]) from e
        pub = await asyncio.to_thread(
            self.registry.publish, row["package_id"], row["version"],
            owner_scope=owner_scope, project_id=project_id)
        if pub is None:
            raise ModelAuthoringError(
                "PUBLISH_FAILED",
                f"package {row['package_id']}@{row['version']} not found")
        # 指针写入是**幂等收尾**而非成败裁决：包已发布（不可变事实），
        # CAS 冲突（并发编辑推进了 revision）只影响指针新鲜度 —— 读回
        # 最新 revision 重试一次；仍冲突则成功返回并诚实标注
        # pointer_stale（P2-2：不产生"已发布但报失败"的误导态）。
        pointer_stale = False
        try:
            updated = await asyncio.to_thread(
                self.store.record_publication,
                project_id=project_id, model_slug=model_slug,
                package_id=row["package_id"], version=row["version"],
                expected_revision=int(draft["revision_no"]))
        except ModelStoreError as e:
            if e.code != "REVISION_CONFLICT":
                raise
            latest = await self.get_draft(project_id, model_slug)
            if latest is None:
                # 竞态窗口：重读前草稿被 CAS 删除（R2-3）—— 包已发布
                # 是既成事实，指针无法写 → stale 回执，不 500。
                pointer_stale = True
                updated = draft
            elif (latest.get("latest_published_package_id") == row["package_id"]
                  and latest.get("latest_published_version") == row["version"]):
                updated = latest
            else:
                try:
                    updated = await asyncio.to_thread(
                        self.store.record_publication,
                        project_id=project_id, model_slug=model_slug,
                        package_id=row["package_id"], version=row["version"],
                        expected_revision=int(latest["revision_no"]))
                except ModelStoreError:
                    pointer_stale = True
                    updated = latest or draft
        return {
            "model_slug": model_slug,
            "package_id": row["package_id"],
            "version": row["version"],
            "fingerprint": row["fingerprint"],
            "next_draft_revision": updated["revision_no"],
            "pointer_stale": pointer_stale,
            "findings": [f.to_bounded() for f in findings],
        }

    async def deprecate_model(
        self, *, model_slug: str, version: str, owner_scope: str,
        project_id: str = "",
    ) -> dict[str, object]:
        """弃用已发布版本（D6，GOAL-20261130-01）：published → deprecated。

        PackageRegistry 的 PKG_DEPRECATED 词表 #2277 起就绪、无服务入口 ——
        本方法是该词表的最小消费面（与 publish 同授权边界；无草稿/指针耦合
        —— 弃用是包层事实）。语义：

        - 不存在/未发布/owner 不符 → typed MODEL_NOT_PUBLISHED（按实拒绝）；
        - 已 deprecated → 幂等成功（already_deprecated=True 如实标注）；
        - 不可逆：无 undeprecate；同 id 新版本 publish 即可绕行（semver）。
        """
        pkg_id = f"umodel_{model_slug}"[:64]
        row = await asyncio.to_thread(
            self.registry.resolve, pkg_id, owner_scope=owner_scope,
            version=version, project_id=project_id)
        if row is None:
            raise ModelAuthoringError(
                "MODEL_NOT_PUBLISHED",
                f"{model_slug}@{version} not found")
        if row.get("status") == "deprecated":
            # 幂等：重复弃用如实标注（不做第二次状态翻转）。
            return {
                "model_slug": model_slug,
                "package_id": row["package_id"],
                "version": row["version"],
                "status": "deprecated",
                "already_deprecated": True,
            }
        if row.get("status") != "published":
            raise ModelAuthoringError(
                "MODEL_NOT_PUBLISHED",
                f"{model_slug}@{version} is not published (status="
                f"{row.get('status')!r}); only published versions can be "
                "deprecated")
        deprecated = await asyncio.to_thread(
            self.registry.deprecate, pkg_id, row["version"],
            owner_scope=owner_scope, project_id=project_id)
        if deprecated is None:
            raise ModelAuthoringError(
                "DEPRECATE_FAILED",
                f"{model_slug}@{version} not deprecable in current state")
        # F7（R1-B）：前置检查已见 published；registry.deprecate 现在对
        # "并发先手已翻转"回读返回行而非 None —— 本调用无论自身 UPDATE
        # 还是并发先手完成翻转，都如实返回成功（语义等价，不再 typed
        # DEPRECATE_FAILED 误报）。already_deprecated=True 仅出自上方
        # 的 pre-check 早退路径（调用前即已弃用）。
        return {
            "model_slug": model_slug,
            "package_id": deprecated["package_id"],
            "version": deprecated["version"],
            "status": deprecated.get("status", "deprecated"),
            "already_deprecated": False,
        }

    # ── 实例化 / 运行（既有 runtime adapter）──────────────────────────

    async def instantiate_model(
        self, *, project_id: str, model_slug: str, owner_scope: str,
        session_id: str, org_id: Optional[str] = None, version: str = "",
        param_values: Optional[dict[str, object]] = None,
        input_bindings: Optional[Dict[str, str]] = None,
        batch_job_id: str = "", batch_child_key: str = "",
    ) -> dict[str, object]:
        draft = await self.get_draft(project_id, model_slug)
        # P3-7：已发布包是不可变事实，草稿删除不废其可实例化性 —— 无草稿
        # 且调用方未要求参数覆盖时按包默认继续（wire params 已烘焙默认值；
        # 需要参数覆盖而文档缺席 → typed 拒绝，指引恢复草稿）。
        doc: Optional[ModelDocument] = None
        if draft is not None:
            doc = _require_document(draft)
        elif param_values:
            raise ModelAuthoringError(
                "PARAMS_UNRESOLVABLE",
                f"draft {model_slug!r} missing; cannot resolve param_values")
        if doc is not None:
            pkg_id = (draft.get("latest_published_package_id")
                      or f"umodel_{model_slug}")[:64] \
                if not version else f"umodel_{model_slug}"[:64]
        else:
            pkg_id = f"umodel_{model_slug}"[:64]
        pointer_version = str(
            draft.get("latest_published_version") or ""
        ) if draft is not None else ""
        # 发布存在性（require_published；未发布 → typed 拒绝）
        row = await asyncio.to_thread(
            self.registry.resolve, pkg_id, owner_scope=owner_scope,
            version=version or pointer_version, require_published=True,
            project_id=project_id)
        if row is None:
            raise ModelAuthoringError(
                "MODEL_NOT_PUBLISHED",
                f"model {model_slug} has no published version"
                + (f" {version}" if version else
                   f" {draft.get('latest_published_version') or ''}"))
        if draft is not None and not version:
            pointer_version = str(draft.get("latest_published_version") or "")
            if pointer_version and row.get("version") != pointer_version:
                raise ModelAuthoringError(
                    "MODEL_VERSION_MISMATCH",
                    "resolved package does not match the draft publication pointer")
        param_values = param_values or {}
        if doc is not None:
            resolved = await asyncio.to_thread(
                validate_param_values, doc.params, param_values)
            node_params = await asyncio.to_thread(
                resolve_node_params, doc, resolved)
        else:
            resolved, node_params = {}, {}
        from app.services.workflow_runtime.registry import PackageConflict  # noqa: F401

        inst = await asyncio.to_thread(
            self.runtime.instantiate, row["package_id"],
            owner_scope=owner_scope, session_id=session_id,
            version=row["version"], project_id=project_id, org_id=org_id,
            batch_job_id=str(batch_job_id or ""),
            batch_child_key=str(batch_child_key or ""))
        inst_id = inst["instance_id"]
        bindings: Dict[str, dict[str, object]] = {}
        if input_bindings:
            from app.services.model_authoring.bindings import (
                ModelInstanceBinder,
            )

            binder = ModelInstanceBinder(self.runtime)
            bindings = await binder.bind_inputs(
                inst_id, owner_scope=owner_scope, session_id=session_id,
                bindings=dict(input_bindings))
        nodes = await asyncio.to_thread(self.runtime.store.get_nodes, inst_id)
        from app.services.workflow_runtime import projection as PR

        projection = await asyncio.to_thread(
            PR.instance_projection, inst, nodes)
        return {
            "model_slug": model_slug,
            "package": {"package_id": row["package_id"],
                        "version": row["version"],
                        "fingerprint": row["fingerprint"]},
            "params_resolved": resolved,
            "node_params": node_params,
            "bindings": bindings,
            "instance": projection,
        }

    async def run_model_instance(
        self, *, instance_id: str, owner_scope: str,
        param_values: Optional[dict[str, object]] = None,
        project_id: str = "", deadline_s: float = 60.0,
    ) -> dict[str, object]:
        """运行已实例化的模型（参数覆盖经 node_params 注入既有 driver）。

        草稿查找一律以**实例行存储的 project_id** 为准（P1-1：不信任
        调用方转述的项目 —— 跨项目同 slug 草稿不可经此处读出）。
        """
        inst = await asyncio.to_thread(
            self.runtime.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise ModelAuthoringError("INSTANCE_NOT_FOUND", instance_id)
        # 有项目上下文就**总是**解析 node_params（param_values 缺省 = {} →
        # 文档声明 default）：runtime `_node_params` 对非模型包形态的参数
        # 行读 `p.get("value")`（模型包写 default 键），缺省注入 None 会
        # 洗掉 wire 参数的 $param 默认——显式逐节点注入面恒胜出。
        node_params: Dict[str, dict[str, object]] = {}
        values = param_values if param_values is not None else {}
        # 实例归属项目是唯一权威（实例化时写入）；调用方 project_id 仅作
        # 为空缺省的回退且不得覆盖实例归属。
        inst_project = str(inst.get("project_id") or "") or project_id
        if inst_project:
            draft_pkg_id = str(inst.get("package_id") or "")
            slug = draft_pkg_id[len("umodel_"):] if draft_pkg_id.startswith("umodel_") else ""
            if slug:
                draft = await self.get_draft(inst_project, slug)
                if draft is not None:
                    doc = _require_document(draft)
                    node_params = await asyncio.to_thread(
                        resolve_node_params, doc, values)
                elif values:
                    # 用户显式给了参数但文档不可解析 —— typed 拒绝而非
                    # 静默按包默认执行（诚实失败，指引恢复草稿）。
                    raise ModelAuthoringError(
                        "PARAMS_UNRESOLVABLE",
                        f"draft {slug!r} missing in project {inst_project!r}; "
                        "cannot resolve provided param_values")
        result = await self.runtime.run_instance(
            instance_id, owner_scope=owner_scope,
            deadline_s=max(1.0, min(float(deadline_s), 300.0)),
            node_params=node_params or None)
        # runtime.run_instance 返回 RunResult{"run": RunSummary, "instance"}；
        # 解包为扁平 summary（避免双层嵌套——调用方读 run["run"]["status"]）。
        summary = result.get("run") if isinstance(result, dict) else None
        return {"run": summary if isinstance(summary, dict) else {},
                "instance": result.get("instance") if isinstance(result, dict) else None,
                "node_params": node_params}

    # ── 目录 / 版本（受限 scope 检索：本项目 + 本 owner）──────────────

    async def list_model_catalog(
        self, *, project_id: str, owner_scope: str, limit: int = 50,
    ) -> List[dict[str, object]]:
        drafts = await asyncio.to_thread(
            self.store.list_drafts, project_id, limit=limit)
        out: List[dict[str, object]] = []
        for d in drafts:
            pkg_id = d.get("latest_published_package_id") or ""
            doc = _require_document(d)
            evidence = doc.evidence
            verified = bool(
                (d.get("source_kind") == "successful_trace"
                 or doc.source.kind == "successful_trace")
                and evidence is not None
                and evidence.model_fingerprint == d["document_fingerprint"]
                and evidence.validation_level in ("original_replay", "transfer")
                and evidence.validation_receipt
            )
            if verified:
                try:
                    full_draft = await self.get_draft(
                        project_id, d["model_slug"], include_evidence=True)
                    if full_draft is None:
                        verified = False
                    else:
                        await self._verify_source_evidence(full_draft, doc)
                        await self._verify_validation_evidence(full_draft, doc)
                except ModelAuthoringError:
                    verified = False
            published_row = None
            if pkg_id:
                published_row = await asyncio.to_thread(
                    self.registry.resolve, pkg_id, owner_scope=owner_scope,
                    version=str(d.get("latest_published_version") or ""),
                    require_published=True, project_id=project_id)
            published = published_row is not None
            if verified and published_row is not None:
                from app.services.model_authoring.compile import compile_document

                compiled, findings = await asyncio.to_thread(
                    compile_document, doc, model_slug=d["model_slug"],
                    version=published_row["version"])
                if compiled is None or any(f.severity == MA.SEVERITY_ERROR for f in findings) \
                        or compiled.package.fingerprint != published_row["fingerprint"]:
                    verified = False
            entry: dict[str, object] = {
                "model_slug": d["model_slug"],
                "name": d["name"],
                "description": d.get("description") or "",
                "document_fingerprint": d["document_fingerprint"],
                "source_kind": doc.source.kind,
                "published": published,
                "latest_published_version": published_row["version"] if published_row else "",
                "template_id": d.get("template_id") or "",
                "updated_at": d.get("updated_at") or "",
                "verified": verified,
                "validation_level": evidence.validation_level if evidence else "not_evaluated",
                "reusable_scope": evidence.reusable_scope if evidence else "full_task",
                "required_roles": sorted({n.role for n in doc.nodes if n.kind == "data_input"}),
                "parameters": [
                    {"name": p.name, "kind": p.kind, "required": p.required}
                    for p in doc.params[:16]
                ],
                "output_count": len(doc.output_node_ids),
            }
            if pkg_id:
                versions = await asyncio.to_thread(
                    self.registry.list_versions, pkg_id, owner_scope=owner_scope,
                    project_id=project_id)
                entry["versions"] = [
                    {"version": v["version"], "status": v.get("status") or "",
                     "fingerprint": v.get("fingerprint") or ""}
                    for v in versions[:8]
                ]
            out.append(entry)
        return out

    async def find_reusable_models(
        self, *, project_id: str, owner_scope: str, query: str = "",
        required_roles: Optional[List[str]] = None, limit: int = 20,
    ) -> dict[str, object]:
        """Bounded governed matching over already-published model cards."""
        entries = await self.list_model_catalog(
            project_id=project_id, owner_scope=owner_scope, limit=50)
        q = (query or "").strip().lower()
        roles = {str(r) for r in (required_roles or []) if r}
        matches: List[dict[str, object]] = []
        rejected: List[Dict[str, str]] = []
        for entry in entries:
            if not entry.get("published"):
                rejected.append({"model_slug": entry["model_slug"],
                                 "reason": "not_published"})
                continue
            if not entry.get("verified"):
                rejected.append({"model_slug": entry["model_slug"],
                                 "reason": "verification_missing_or_stale"})
                continue
            missing = roles - set(entry.get("required_roles") or [])
            if missing:
                rejected.append({"model_slug": entry["model_slug"],
                                 "reason": "required_roles_missing:" + ",".join(sorted(missing))})
                continue
            corpus = " ".join((entry.get("name") or "", entry.get("description") or "",
                               entry.get("model_slug") or "")).lower()
            if q and q not in corpus:
                rejected.append({"model_slug": entry["model_slug"],
                                 "reason": "intent_not_matched"})
                continue
            matches.append({
                "model_slug": entry["model_slug"],
                "name": entry["name"],
                "description": entry["description"],
                "version": entry["latest_published_version"],
                "validation_level": entry["validation_level"],
                "reusable_scope": entry["reusable_scope"],
                "required_roles": entry["required_roles"],
                "parameters": entry["parameters"],
                "output_count": entry["output_count"],
            })
        matches.sort(key=lambda item: item["model_slug"])
        return {
            "matches": matches[:max(1, min(int(limit), 50))],
            "rejected": rejected[:32],
            "ambiguous": len(matches) > 1,
            "reason": "multiple_candidates" if len(matches) > 1 else (
                "matched" if matches else "no_verified_match"),
        }

    # ── 导入 / 导出（小型模型文档；导入只建草稿，绝不自动执行）────────

    async def export_model(
        self, project_id: str, model_slug: str,
    ) -> dict[str, object]:
        draft = await self.get_draft(project_id, model_slug)
        if draft is None:
            raise ModelAuthoringError("DRAFT_NOT_FOUND", model_slug)
        doc = _require_document(draft)
        from app.services.model_authoring.export import export_document

        return await asyncio.to_thread(export_document, doc)

    async def import_model(
        self, *, project_id: str, payload: dict[str, object],
        model_slug: str, created_by: str = "",
    ) -> dict[str, object]:
        from app.services.model_authoring.export import parse_import_document

        doc = await asyncio.to_thread(parse_import_document, payload)
        if doc.source.kind == "successful_trace":
            doc = doc.model_copy(update={
                "source": doc.source.model_copy(update={"kind": "manual", "ref": "import"}),
                "evidence": None,
            })
        dump = doc.model_dump(mode="json")
        return await asyncio.to_thread(
            self.store.create_draft,
            project_id=project_id,
            model_slug=model_slug,
            document=dump,
            document_fingerprint=doc.document_fingerprint(),
            name=doc.name,
            description=doc.description,
            source_kind="manual",
            source_ref="import",
            template_id=doc.template_id,
            created_by=created_by,
        )


def _validation_package_id(model_slug: str, document_fingerprint: str) -> str:
    import hashlib

    digest = hashlib.sha256(
        f"{model_slug}|{document_fingerprint}".encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()[:32]
    return f"umodel_validation__validation__{digest}"


def _draft_name(document: ModelDocument) -> str:
    return document.name


def _run_validate(doc: ModelDocument):
    from app.services.model_authoring.validate import validate_document

    return validate_document(doc)


__all__ = [
    "ModelAuthoringService",
    "ModelAuthoringError",
    "validate_param_values",
    "resolve_node_params",
    "get_service",
    "reset_service",
]

# ── 进程单例（与 workflow_runtime.service 同纪律；测试可 reset 注入）──

_service: Optional[ModelAuthoringService] = None


def get_service() -> ModelAuthoringService:
    global _service
    if _service is None:
        _service = ModelAuthoringService()
    return _service


def reset_service() -> None:
    global _service
    _service = None
