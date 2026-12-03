"""Authorized successful trace → editable ModelDocument promotion.

This module is a projection over existing authorities:

- ReplayTrace + the strict induction analyzer provide admission evidence;
- ArtifactRecord/ref descriptors provide producer→consumer lineage and versions;
- ToolRegistry/CapabilityRegistry provide executable node vocabulary;
- ModelDocument/validate/compile remain the only authoring and packaging format.

Execution order is never used as a data edge. Missing lineage, unknown tools,
unreadable artifacts, private refs, and unapproved reuse fail closed.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.lib.harness.replay.determinism import behavior_digest
from app.lib.harness.replay.schema import ReplayTrace
from app.schemas.model_authoring_schema import (
    BoundedValue,
    ModelDocument,
    ModelEdge,
    ModelLayoutPos,
    ModelNode,
    ModelNodeParams,
    ModelParamSpec,
    ModelParameterProvenance,
    ModelPromotionEvidence,
    ModelSource,
)
from app.services.artifact_registry import ArtifactRecord
from app.services.gis_skills.induction.trace_analyzer import analyze_trace
from app.services.model_authoring.compile import compile_document
from app.services.model_authoring.validate import validate_document
from app.services.workflow_runtime.adapters_science import science_executable
from app.services.workflow_runtime.fingerprints import (
    FP_LEVEL_CONTENT,
    FP_LEVEL_PROFILE_DIGEST,
    input_content_identity,
)

_MAX_NODES = 32
_MAX_EDGES = 64
_MAX_PARAMS = 16
_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{0,28}$")
_SESSION_KEYS = frozenset({
    "session_id", "turn_id", "run_id", "request_id", "owner_token", "project_id",
    "bound_ref", "status", "resolved_tool", "resolved_algorithm",
})
_DATA_KEYS = frozenset({
    "geojson", "data", "source", "source_ref", "input_ref", "layer_ref",
    "points", "polygons", "boundary", "features", "raster", "raster_path",
})
_TRANSFORM_TOOLS = {
    "buffer_analysis": ("proximity_buffer", "buffer"),
    "clip_layer": ("geometry_clip", "clip"),
    "overlay_analysis": ("geometry_overlay", "overlay"),
    "attribute_filter": ("data_source_pipeline", "filter"),
}


class TracePromotionAuthorization(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_scope: str = Field(min_length=1, max_length=40)
    project_id: str = Field(min_length=1, max_length=255)
    session_id: str = Field(min_length=1, max_length=255)
    turn_id: str = Field(min_length=1, max_length=128)
    approved_by: str = Field(min_length=1, max_length=255)
    allow_reuse: bool = False


@dataclass
class TracePromotionEvidence:
    trace: ReplayTrace
    artifacts: List[ArtifactRecord] = field(default_factory=list)
    descriptors: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    registry_fingerprint: str = ""


class PromotionFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    severity: str = "error"
    call_id: str = ""
    node_id: str = ""
    param: str = Field(default="", max_length=64)
    detail: str = ""

    def to_dict(self) -> Dict[str, str]:
        return self.model_dump()


class SkillAssociationPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supported: bool
    reason: str = ""
    skill_id: str = ""
    version: str = ""
    digest: str = ""
    step_count: int = 0


class TracePromotionPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligible: bool
    document: Optional[ModelDocument] = None
    findings: List[PromotionFinding] = Field(default_factory=list)
    trace_digest: str = ""
    evidence: Optional[ModelPromotionEvidence] = None
    idempotency_key: str = ""
    reusable_scope: str = "full_task"
    omitted_call_ids: List[str] = Field(default_factory=list)
    skill_association: Optional[SkillAssociationPreview] = None


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8"), usedforsecurity=False).hexdigest()


def _slug(value: str, *, fallback: str = "node") -> str:
    value = re.sub(r"[^a-z0-9_]+", "_", (value or "").lower()).strip("_")
    if not value:
        value = fallback
    if not value[0].isalpha():
        value = "n_" + value
    if len(value) <= 29:
        return value
    return value[:20] + "_" + _sha(value)[:8]


def _unique(base: str, used: set[str]) -> str:
    candidate = _slug(base)
    if candidate not in used:
        used.add(candidate)
        return candidate
    index = 2
    while f"{candidate[:25]}_{index}" in used:
        index += 1
    out = f"{candidate[:25]}_{index}"
    used.add(out)
    return out


def _result_ref(call: Mapping[str, Any]) -> str:
    raw = call.get("result_ref")
    if isinstance(raw, dict):
        raw = raw.get("geojson_ref") or raw.get("ref") or raw.get("result_ref")
    if not raw:
        raw = call.get("geojson_ref") or call.get("ref")
    return raw if isinstance(raw, str) and raw.startswith("ref:") else ""


def _status_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "").lower()


def _artifact_digest(record: ArtifactRecord, descriptor: Mapping[str, Any]) -> str:
    identity = input_content_identity(dict(descriptor))
    material = "|".join((
        record.artifact_id, str(record.revision), record.artifact_type,
        identity.get("level", ""), identity.get("fp", ""),
        identity.get("content_revision", ""),
    ))
    return _sha(material)


def exact_content_identity(ref: str, descriptor: Mapping[str, Any]) -> Dict[str, str]:
    identity = input_content_identity(dict(descriptor))
    if identity.get("level") not in {FP_LEVEL_CONTENT, FP_LEVEL_PROFILE_DIGEST} \
            or not identity.get("fp") or not identity.get("content_revision"):
        raise ValueError(f"artifact lacks exact content identity: {ref}")
    return identity


def build_artifact_anchors(
    artifacts: Iterable[ArtifactRecord],
    descriptors: Mapping[str, Dict[str, Any]],
    *,
    refs: Optional[Iterable[str]] = None,
) -> List[Dict[str, str]]:
    """Private, exact ref/content anchors for draft-local freshness checks."""
    records = {str(a.artifact_id): a for a in artifacts}
    wanted = set(refs) if refs is not None else set(records) | set(descriptors)
    anchors: List[Dict[str, str]] = []
    for ref in sorted(wanted):
        descriptor = descriptors.get(ref)
        if not isinstance(descriptor, dict) or not descriptor:
            raise ValueError(f"unreadable artifact descriptor: {ref}")
        identity = exact_content_identity(ref, descriptor)
        record = records.get(ref)
        material = "|".join((
            ref,
            record.artifact_id if record else "",
            str(record.revision) if record else "",
            record.artifact_type if record else "",
            identity.get("level", ""), identity.get("fp", ""),
            identity.get("content_revision", ""),
        ))
        anchors.append({"ref": ref, "digest": _sha(material)})
        if len(anchors) > 128:
            raise ValueError("artifact anchor count exceeds 128")
    return anchors


def expected_input_bindings(
    document: ModelDocument, evidence: TracePromotionEvidence,
) -> Dict[str, str]:
    """Map reusable data roles to the source trace's external input refs."""
    output_refs = {_result_ref(call) for call in evidence.trace.tool_calls
                   if isinstance(call, dict) and _result_ref(call)}
    call_by_output = {
        _result_ref(call): call for call in evidence.trace.tool_calls
        if isinstance(call, dict) and _result_ref(call)
    }
    bindings: Dict[str, str] = {}
    for artifact in evidence.artifacts:
        call = call_by_output.get(str(artifact.artifact_id))
        if not isinstance(call, dict):
            continue
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        for input_ref in artifact.inputs or []:
            if input_ref in output_refs:
                continue
            key = next((str(k) for k, v in arguments.items() if v == input_ref), "")
            descriptor = evidence.descriptors.get(input_ref) or {}
            role = _role_for(input_ref, key, descriptor)
            if role in bindings and bindings[role] != input_ref:
                raise ValueError(f"multiple source refs for data role {role}")
            bindings[role] = input_ref
    document_roles = {n.role: n.node_id for n in document.nodes if n.kind == "data_input"}
    if set(bindings) != set(document_roles):
        raise ValueError("source input roles do not match the reusable document")
    return {document_roles[role]: ref for role, ref in bindings.items()}


def observed_parameter_values(
    document: ModelDocument, evidence: TracePromotionEvidence,
) -> Dict[str, Any]:
    if document.evidence is None:
        raise ValueError("document evidence is absent")
    calls = {
        str(call.get("tool_call_id") or ""): call
        for call in evidence.trace.tool_calls if isinstance(call, dict)
    }
    observed: Dict[str, Any] = {}
    for provenance in document.evidence.parameter_provenance:
        call = calls.get(provenance.call_id)
        arguments = call.get("arguments") if isinstance(call, dict) else None
        if not isinstance(arguments, dict) or provenance.source_key not in arguments:
            raise ValueError(f"observed parameter is absent: {provenance.name}")
        observed[provenance.name] = arguments[provenance.source_key]
    return observed


def _capabilities(descriptor: Any) -> Tuple[str, ...]:
    return tuple(str(c) for c in (getattr(descriptor, "capabilities", ()) or ()))


def _native_capability(descriptor: Any) -> str:
    from app.lib.gis.capability_registry import get_capability_registry

    reg = get_capability_registry()
    for capability in _capabilities(descriptor):
        desc = reg.get(capability)
        if desc is not None and _status_value(desc.status) == "native":
            return capability
    return ""


def _node_kind(tool_name: str, capability: str) -> Tuple[str, str]:
    """tool + native capability → (ModelNode.kind, capability|transform_op)."""
    if tool_name in _TRANSFORM_TOOLS:
        expected, op = _TRANSFORM_TOOLS[tool_name]
        if capability == expected:
            return "transform", op
    if capability == "thematic_cartography":
        return "cartography", ""
    if science_executable(capability):
        return "analysis", capability
    return "", ""


def _schema_for(registry: Any, tool_name: str) -> Dict[str, Any]:
    try:
        model = registry.args_model(tool_name)
        if model is None:
            return {}
        return dict((model.model_json_schema() or {}).get("properties") or {})
    except Exception:  # noqa: BLE001 — schema absence is disclosed by validation later
        return {}


def _is_data_arg(key: str, value: Any) -> bool:
    lowered = key.lower()
    return isinstance(value, str) and value.startswith("ref:") or lowered in _DATA_KEYS


def _param_kind(key: str, value: Any, schema: Mapping[str, Any]) -> str:
    lowered = key.lower()
    if schema.get("enum"):
        return "enum"
    if "field" in lowered or lowered in {"admin_field", "group_by", "category_field"}:
        return "field"
    if schema.get("type") == "integer":
        return "integer"
    if schema.get("type") == "number":
        return "number"
    if schema.get("type") == "boolean" or isinstance(value, bool):
        return "boolean"
    return "string"


def _safe_static(key: str, value: Any) -> bool:
    if key in _SESSION_KEYS or _is_data_arg(key, value):
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value == value and abs(value) != float("inf")
    return isinstance(value, str) and len(value) <= 256 and "\n" not in value


def _role_for(ref: str, key: str, descriptor: Mapping[str, Any]) -> str:
    lowered = key.lower()
    if any(token in lowered for token in ("boundary", "polygon", "admin")):
        return "boundary"
    if "population" in lowered:
        return "population"
    if descriptor.get("row_count") is not None and descriptor.get("feature_count") is None:
        return "measure"
    return "subject"


def _execution_findings(trace: ReplayTrace, calls: List[Mapping[str, Any]]) -> List[PromotionFinding]:
    """Promotion-only admission checks over authoritative dispatch statuses."""
    out: List[PromotionFinding] = []
    if trace.truncated:
        out.append(PromotionFinding(
            code="TRACE_TRUNCATED", detail="trace payload was truncated"))
    recording = trace.recording if isinstance(trace.recording, dict) else {}
    if recording.get("degraded") or recording.get("budget_degraded"):
        out.append(PromotionFinding(
            code="TRACE_DEGRADED", detail="recording is degraded"))
    chain = trace.chain if isinstance(trace.chain, dict) else {}
    completeness = chain.get("completeness")
    if isinstance(completeness, bool) or not isinstance(completeness, (int, float)) \
            or not 0 < float(completeness) <= 1:
        out.append(PromotionFinding(
            code="TRACE_CHAIN_INCOMPLETE",
            detail="evidence chain coverage must be a finite fraction in (0, 1]"))
    outcome = trace.outcome if isinstance(trace.outcome, dict) else {}
    outcome_status = str(outcome.get("status") or outcome.get("outcome") or "").lower()
    if outcome_status and outcome_status not in {"ok", "success", "succeeded", "complete", "completed"}:
        out.append(PromotionFinding(
            code="TRACE_OUTCOME_NOT_SUCCESSFUL", detail=f"outcome status={outcome_status}"))
    for index, call in enumerate(calls):
        call_id = str(call.get("tool_call_id") or f"call-{index + 1}")
        status = str(call.get("status") or "").lower()
        if status != "ok" or call.get("is_error") or call.get("error_msg") \
                or call.get("error_code"):
            out.append(PromotionFinding(
                code="TRACE_CALL_NOT_SUCCESSFUL", call_id=call_id,
                detail=f"authoritative call status={status or 'missing'}"))
    required_stages = {"USER_INTENT", "PARSED_INTENT", "TOOL_CALLS",
                       "TOOL_RESULTS", "FINAL_VERDICT"}
    covered = {str(rec.get("stage") or "") for rec in chain.get("stages") or []
               if isinstance(rec, dict)}
    if not required_stages <= covered:
        out.append(PromotionFinding(
            code="TRACE_REQUIRED_STAGE_MISSING",
            detail="mandatory intent/call/result/verdict stages are incomplete"))
    if len(covered) < 5:
        out.append(PromotionFinding(
            code="TRACE_CHAIN_INCOMPLETE",
            detail="evidence chain covers too few mandatory stages"))
    result_ids = {str(rec.get("call_id") or "") for rec in chain.get("stages") or []
                  if isinstance(rec, dict) and rec.get("stage") == "TOOL_RESULTS"}
    if any(str(call.get("tool_call_id") or "") not in result_ids for call in calls):
        out.append(PromotionFinding(
            code="TRACE_RESULT_MISSING", detail="one or more calls have no result stage"))
    for warning in trace.warnings or []:
        code = str(warning.get("code") or "").lower() if isinstance(warning, dict) else ""
        if any(token in code for token in ("truncat", "overflow", "degraded")):
            out.append(PromotionFinding(
                code="TRACE_DEGRADED", detail=f"recording warning={code}"))
    return out


def _completion_findings(trace: ReplayTrace) -> List[PromotionFinding]:
    """Require the existing completion, intent, verification, and freshness faces."""
    product = (trace.verdict or {}).get("map_product")
    if not isinstance(product, dict):
        return [PromotionFinding(
            code="COMPLETION_EVIDENCE_MISSING", detail="map product is absent")]
    out: List[PromotionFinding] = []
    if product.get("task_complete") is not True:
        out.append(PromotionFinding(
            code="TASK_NOT_COMPLETE", detail="task_complete is not true"))
    acceptance = product.get("intent_acceptance")
    if not isinstance(acceptance, dict) or acceptance.get("accepted") is not True \
            or acceptance.get("intent_verified") is not True:
        out.append(PromotionFinding(
            code="INTENT_NOT_VERIFIED", detail="intent acceptance is not verified"))
    verification = product.get("goal_verification")
    if not isinstance(verification, dict) or verification.get("overall") != "pass" \
            or verification.get("contradictions"):
        out.append(PromotionFinding(
            code="GOAL_VERIFICATION_NOT_PASSED", detail="goal verification is not a clean pass"))
    checked_revision = product.get("checked_revision")
    render_seq = product.get("render_seq")
    rows_fingerprint = str(product.get("rows_fingerprint") or "")
    product_state_fingerprint = str(product.get("product_state_fingerprint") or "")
    if isinstance(checked_revision, bool) or not isinstance(checked_revision, int) \
            or checked_revision <= 0 or isinstance(render_seq, bool) \
            or not isinstance(render_seq, int) or render_seq <= 0 \
            or not rows_fingerprint or not product_state_fingerprint:
        out.append(PromotionFinding(
            code="EVIDENCE_FRESHNESS_MISSING",
            detail="completion freshness keys are missing or stale"))
    return out


def _admission_findings(analysis: Any) -> List[PromotionFinding]:
    codes = set(analysis.rejection_codes or [])
    out: List[PromotionFinding] = []
    mapping = {
        "IND_EMPTY_STEPS": "TRACE_EMPTY",
        "IND_TOO_FEW_STEPS": "TRACE_TOO_FEW_STEPS",
        "IND_TOO_MANY_STEPS": "TRACE_TOO_MANY_STEPS",
        "IND_TRACE_TRUNCATED": "TRACE_TRUNCATED",
        "IND_TOOL_ERROR": "TRACE_TOOL_ERROR",
        "IND_DIGEST_ONLY_ARGS": "TRACE_DIGEST_ONLY",
        "IND_NO_SATISFACTION_FACE": "TRACE_NO_SATISFACTION",
        "IND_VERDICT_NOT_SATISFIED": "TRACE_NOT_SATISFIED",
        "IND_SATISFACTION_BELOW_THRESHOLD": "TRACE_LOW_SATISFACTION",
    }
    for code in sorted(codes):
        out.append(PromotionFinding(code=mapping.get(code, "TRACE_INELIGIBLE"),
                                    detail=code))
    return out


def _skill_association(
    analysis: Any, nodes: List[ModelNode], edges: List[ModelEdge],
) -> SkillAssociationPreview:
    """Preview the existing SkillContract path only for a faithful linear chain."""
    compute = [n for n in nodes if n.kind != "data_input"]
    data_inputs = [n for n in nodes if n.kind == "data_input"]
    incoming = {n.node_id: 0 for n in compute}
    outgoing = {n.node_id: 0 for n in compute}
    for edge in edges:
        if edge.to_node in incoming:
            incoming[edge.to_node] += 1
        if edge.from_node in outgoing:
            outgoing[edge.from_node] += 1
    if len(data_inputs) != 1 or any(v != 1 for v in incoming.values()) \
            or any(v > 1 for v in outgoing.values()) \
            or sum(v == 0 for v in outgoing.values()) != 1:
        return SkillAssociationPreview(
            supported=False,
            reason="SkillProcedure is linear; fan-out/fan-in/multi-input graphs stay model-only",
        )
    try:
        from app.lib.gis.capability_registry import CapabilityRegistry
        from app.services.gis_skills.induction.parameter_generalizer import (
            generalize_parameters,
        )
        from app.services.gis_skills.induction.procedure_compiler import compile_skill
        from app.services.gis_skills.induction.sandbox_validator import validate_compiled

        registry = CapabilityRegistry()
        registry.load_builtins()
        generalization = generalize_parameters(analysis)
        compiled = compile_skill(
            analysis, generalization, registry=registry, domain="general")
        report = validate_compiled(compiled, analysis, variant_scenarios=[])
        if not report.accepted:
            return SkillAssociationPreview(
                supported=False,
                reason="skill sandbox rejected: " + ",".join(report.reasons[:4]),
            )
        return SkillAssociationPreview(
            supported=True,
            skill_id=compiled.contract.id,
            version=compiled.contract.version,
            digest=compiled.contract.fingerprint(),
            step_count=len(compiled.contract.procedure.steps),
        )
    except Exception as exc:  # noqa: BLE001 — unsupported skill shape is typed
        return SkillAssociationPreview(
            supported=False, reason=f"skill compilation unavailable: {type(exc).__name__}")


def preview_trace_promotion(
    evidence: TracePromotionEvidence,
    authorization: TracePromotionAuthorization,
    *,
    registry: Any,
    name: str,
) -> TracePromotionPreview:
    """Build a read-only promotion preview; never writes or executes."""
    findings: List[PromotionFinding] = []
    trace = evidence.trace

    if not authorization.allow_reuse or not authorization.approved_by:
        findings.append(PromotionFinding(
            code="TRACE_REUSE_NOT_AUTHORIZED",
            detail="explicit owner approval is required before reuse"))
        return TracePromotionPreview(eligible=False, findings=findings)
    if (authorization.session_id != trace.session_id
            or authorization.turn_id != trace.turn_id):
        findings.append(PromotionFinding(
            code="TRACE_IDENTITY_MISMATCH",
            detail="authorization does not match the recorded turn"))
        return TracePromotionPreview(eligible=False, findings=findings)

    digest = behavior_digest(trace.to_dict())
    if not trace.behavior_digest or trace.behavior_digest != digest:
        findings.append(PromotionFinding(
            code="TRACE_DIGEST_MISMATCH",
            detail="recorded behavior digest does not match trace content"))
    if (trace.recording or {}).get("degraded"):
        findings.append(PromotionFinding(
            code="TRACE_DEGRADED",
            detail="recording is degraded and cannot prove a complete task"))
    recorded_capability = str((trace.env or {}).get("registry_digest") or "")
    recorded_tool_registry = str((trace.env or {}).get("tool_registry_digest") or "")
    from app.lib.harness.replay.drift import capability_registry_digest

    live_capability = capability_registry_digest()
    if not recorded_capability or recorded_capability != live_capability:
        findings.append(PromotionFinding(
            code="CAPABILITY_REGISTRY_EVIDENCE_MISMATCH",
            detail="trace and live capability registry fingerprints do not match"))
    if not recorded_tool_registry \
            or recorded_tool_registry != str(evidence.registry_fingerprint or ""):
        findings.append(PromotionFinding(
            code="REGISTRY_EVIDENCE_MISMATCH",
            detail="trace and live tool registry fingerprints do not match"))

    calls = [c for c in (trace.tool_calls or [])
             if isinstance(c, dict) and c.get("tool_name")]
    findings.extend(_execution_findings(trace, calls))
    findings.extend(_completion_findings(trace))
    analysis = analyze_trace(trace)
    if not analysis.accepted:
        findings.extend(_admission_findings(analysis))
    if not analysis.accepted or any(f.severity == "error" for f in findings):
        return TracePromotionPreview(
            eligible=False, findings=findings, trace_digest=digest)

    if len(calls) > _MAX_NODES:
        findings.append(PromotionFinding(
            code="TRACE_GRAPH_TOO_LARGE",
            detail=f"{len(calls)} calls exceeds {_MAX_NODES}"))
        return TracePromotionPreview(
            eligible=False, findings=findings, trace_digest=digest)

    artifacts = {str(a.artifact_id): a for a in evidence.artifacts}
    nodes: List[ModelNode] = []
    edges: List[ModelEdge] = []
    params: List[ModelParamSpec] = []
    provenance: List[ModelParameterProvenance] = []
    used_nodes: set[str] = set()
    used_params: set[str] = set()
    call_nodes: Dict[str, str] = {}
    produced_by: Dict[str, str] = {}
    call_inputs: Dict[str, List[Tuple[str, str]]] = {}
    artifact_digests: List[str] = []
    capability_versions: List[str] = []
    seen_calls: Dict[str, str] = {}

    for index, call in enumerate(calls):
        call_id = str(call.get("tool_call_id") or f"call-{index + 1}")
        signature = f"{call.get('tool_name')}|{_result_ref(call)}"
        if call_id in seen_calls:
            if seen_calls[call_id] != signature:
                findings.append(PromotionFinding(
                    code="TRACE_CALL_ID_CONFLICT", call_id=call_id,
                    detail="same tool_call_id has conflicting executions"))
            continue
        seen_calls[call_id] = signature
        if call.get("parent_tool_call_id"):
            findings.append(PromotionFinding(
                code="NESTED_CALL_UNSUPPORTED", call_id=call_id,
                detail="nested tool calls require an explicit outer-execution adapter"))
            continue

        tool_name = str(call.get("tool_name") or "")
        ref = _result_ref(call)
        record = artifacts.get(ref)
        descriptor = evidence.descriptors.get(ref)
        if not ref or record is None:
            findings.append(PromotionFinding(
                code="ARTIFACT_MISSING", call_id=call_id,
                detail="successful call has no registered output artifact"))
            continue
        try:
            tool_descriptor = registry.descriptor(tool_name)
        except Exception:  # noqa: BLE001 — unknown tool is a typed rejection
            findings.append(PromotionFinding(
                code="TOOL_UNKNOWN", call_id=call_id, detail=tool_name))
            continue
        if record.producer_tool != tool_name:
            findings.append(PromotionFinding(
                code="ARTIFACT_PRODUCER_MISMATCH", call_id=call_id,
                detail="artifact producer does not match the recorded tool"))
            continue
        if record.status != "valid":
            findings.append(PromotionFinding(
                code="ARTIFACT_NOT_VALID", call_id=call_id,
                detail=f"artifact status={record.status}"))
            continue
        sibling_outputs = [
            a.artifact_id for a in evidence.artifacts
            if a.artifact_id != ref
            and str((a.metadata or {}).get("tool_call_id") or "") == call_id
        ]
        if sibling_outputs:
            findings.append(PromotionFinding(
                code="MULTI_OUTPUT_UNSUPPORTED", call_id=call_id,
                detail="one call produced multiple artifacts; typed multi-output is not representable"))
            continue
        if not isinstance(descriptor, dict) or not descriptor:
            findings.append(PromotionFinding(
                code="ARTIFACT_UNREADABLE", call_id=call_id,
                detail="output ref has no readable descriptor"))
            continue
        try:
            exact_content_identity(ref, descriptor)
        except ValueError:
            findings.append(PromotionFinding(
                code="ARTIFACT_IDENTITY_INSUFFICIENT", call_id=call_id,
                detail="output descriptor lacks exact content/profile identity and revision"))
            continue
        capability = _native_capability(tool_descriptor)
        kind, vocabulary = _node_kind(tool_name, capability)
        if not kind:
            findings.append(PromotionFinding(
                code="CAPABILITY_UNSUPPORTED", call_id=call_id,
                detail=f"{tool_name}/{capability or 'no-native-capability'}"))
            continue

        node_id = _unique(_slug(tool_name), used_nodes)
        node_values: Dict[str, BoundedValue] = {}
        schema = _schema_for(registry, tool_name)
        from app.services.gis_skills.induction.parameter_generalizer import (
            SENSITIVE_KEY_PATTERN,
        )

        input_keys: List[Tuple[str, str]] = []
        for raw_key, value in (call.get("arguments") or {}).items():
            key = str(raw_key)
            lowered = key.lower()
            if isinstance(value, str) and value.startswith("ref:"):
                input_keys.append((value, key))
            if SENSITIVE_KEY_PATTERN.search(lowered):
                findings.append(PromotionFinding(
                    code="PARAM_SENSITIVE", severity="warning", call_id=call_id,
                    detail=f"{key} was excluded from the reusable document"))
                continue
            if key in _SESSION_KEYS or _is_data_arg(key, value):
                continue
            if lowered in {"title", "label", "name", "description"}:
                findings.append(PromotionFinding(
                    code="PARAM_FREE_TEXT", severity="warning", call_id=call_id,
                    detail=f"{key} was not promoted to a reusable parameter"))
                continue
            if not _safe_static(key, value):
                findings.append(PromotionFinding(
                    code="PARAM_UNSUPPORTED", call_id=call_id,
                    detail=f"{key} is not a bounded scalar"))
                continue
            if key not in schema:
                findings.append(PromotionFinding(
                    code="PARAM_UNKNOWN", call_id=call_id,
                    detail=f"{key} is absent from the live tool schema"))
                continue
            if len(params) >= _MAX_PARAMS:
                findings.append(PromotionFinding(
                    code="PARAM_LIMIT", call_id=call_id,
                    detail=f"parameter count exceeds {_MAX_PARAMS}"))
                continue
            pname = _unique(f"{node_id}_{key}", used_params)
            param_schema = schema.get(key) if isinstance(schema.get(key), dict) else {}
            kind_param = _param_kind(key, value, param_schema)
            choices = tuple(str(v) for v in (param_schema.get("enum") or [])[:16])
            minimum = param_schema.get("minimum")
            maximum = param_schema.get("maximum")
            spec = ModelParamSpec(
                name=pname, kind=kind_param, label=key,
                required=True,
                # field 的最终宿主在数据输入节点建成后回填；此处先给合法
                # slug 占位，ModelDocument 构造前会替换为真实 data_input。
                input_node=node_id if kind_param == "field" else "",
                minimum=minimum if kind_param in {"number", "integer"} else None,
                maximum=maximum if kind_param in {"number", "integer"} else None,
                choices=choices if kind_param == "enum" else (),
                description="Required reusable slot; no default inferred from the source task.",
            )
            params.append(spec)
            provenance.append(ModelParameterProvenance(
                name=pname, node_id=node_id, call_id=call_id,
                source_key=key, basis="user_explicit",
                reason="Observed argument became a required slot; no unsafe default was copied.",
            ))
            node_values[key] = BoundedValue(value=f"$param:{pname}")

        node = ModelNode(
            node_id=node_id, kind=kind, title=tool_name,
            capability=vocabulary if kind == "analysis" else "",
            transform_op=vocabulary if kind == "transform" else "",
            params=ModelNodeParams(values=node_values),
        )
        nodes.append(node)
        call_nodes[call_id] = node_id
        produced_by[ref] = node_id
        call_inputs[call_id] = input_keys
        artifact_digests.append(_artifact_digest(record, descriptor))
        capability_versions.append(
            f"{capability}@{getattr(tool_descriptor, 'version', '') or '1.0'}")

    if not nodes:
        findings.append(PromotionFinding(
            code="NO_CONVERTIBLE_STEPS",
            detail="no successful tool call maps to an executable model node"))
        return TracePromotionPreview(
            eligible=False, findings=findings, trace_digest=digest)

    data_nodes: Dict[str, str] = {}
    for call_id, node_id in call_nodes.items():
        record = artifacts.get(_result_ref(next(c for c in calls if str(c.get("tool_call_id") or "") == call_id)))
        if record is None:
            continue
        if not record.inputs:
            findings.append(PromotionFinding(
                code="ARTIFACT_LINEAGE_MISSING", call_id=call_id,
                detail="artifact registry has no authoritative input refs"))
            continue
        for input_ref in record.inputs:
            source = produced_by.get(input_ref)
            if source is None:
                key = next((k for r, k in call_inputs.get(call_id, []) if r == input_ref), "")
                desc = evidence.descriptors.get(input_ref)
                if not isinstance(desc, dict) or not desc:
                    findings.append(PromotionFinding(
                        code="DEPENDENCY_UNRESOLVED", call_id=call_id,
                        detail="input ref has no producer or readable descriptor"))
                    continue
                try:
                    exact_content_identity(input_ref, desc)
                except ValueError:
                    findings.append(PromotionFinding(
                        code="DEPENDENCY_IDENTITY_INSUFFICIENT", call_id=call_id,
                        detail="input descriptor lacks exact content/profile identity and revision"))
                    continue
                role = _role_for(input_ref, key, desc)
                if input_ref in data_nodes:
                    source = data_nodes[input_ref]
                    existing = next(n for n in nodes if n.node_id == source)
                    if existing.role != role:
                        findings.append(PromotionFinding(
                            code="INPUT_ROLE_CONFLICT", call_id=call_id,
                            detail="same input ref is required in different data roles"))
                        continue
                else:
                    source = _unique(f"data_{role}", used_nodes)
                    data_nodes[input_ref] = source
                    nodes.append(ModelNode(node_id=source, kind="data_input", role=role))
            edges.append(ModelEdge(
                from_node=source, from_port=(next(n.role for n in nodes if n.node_id == source)
                                              if source in data_nodes.values() else "out"),
                to_node=node_id, to_port="in"))

    incoming_counts: Dict[str, int] = {}
    for edge in edges:
        incoming_counts[edge.to_node] = incoming_counts.get(edge.to_node, 0) + 1
    for node in nodes:
        if node.kind != "data_input" and incoming_counts.get(node.node_id, 0) > 1:
            findings.append(PromotionFinding(
                code="FAN_IN_UNSUPPORTED", node_id=node.node_id,
                detail="ModelDocument executable nodes expose one input port; typed fan-in is not representable"))

    incoming_edges: Dict[str, List[str]] = {}
    for edge in edges:
        incoming_edges.setdefault(edge.to_node, []).append(edge.from_node)
    data_input_ids = {n.node_id for n in nodes if n.kind == "data_input"}
    for spec in params:
        if spec.kind != "field":
            continue
        pending = [spec.input_node]
        visited: set[str] = set()
        ancestors: set[str] = set()
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            if current in data_input_ids:
                ancestors.add(current)
            pending.extend(incoming_edges.get(current, []))
        if len(ancestors) != 1:
            findings.append(PromotionFinding(
                code="FIELD_INPUT_AMBIGUOUS", param=spec.name,
                detail="field parameter must have exactly one upstream data input"))
        else:
            spec.input_node = next(iter(ancestors))

    outgoing = {e.from_node for e in edges}
    output_ids: List[str] = []
    for node in [n for n in nodes if n.kind != "data_input"]:
        if node.node_id in outgoing:
            continue
        output_id = _unique(f"output_{node.node_id}", used_nodes)
        nodes.append(ModelNode(node_id=output_id, kind="output", title=f"{node.title} output"))
        edges.append(ModelEdge(from_node=node.node_id, from_port="out",
                               to_node=output_id, to_port="in"))
        output_ids.append(output_id)
    if not output_ids:
        findings.append(PromotionFinding(
            code="OUTPUT_OBLIGATION_MISSING",
            detail="no terminal artifact could become an output obligation"))
    if len(output_ids) > 8:
        findings.append(PromotionFinding(
            code="OUTPUT_LIMIT",
            detail=f"{len(output_ids)} terminal artifacts exceeds the 8-output authoring cap"))
        return TracePromotionPreview(
            eligible=False, findings=findings, trace_digest=digest)

    if len(nodes) > _MAX_NODES or len(edges) > _MAX_EDGES:
        findings.append(PromotionFinding(
            code="TRACE_GRAPH_TOO_LARGE",
            detail="converted graph exceeds authoring hard caps"))
        return TracePromotionPreview(
            eligible=False, findings=findings, trace_digest=digest)

    document = ModelDocument(
        name=name[:120],
        description="Promoted from an authorized successful GIS trace; validation is pending.",
        source=ModelSource(kind="successful_trace", ref=digest),
        params=params, nodes=nodes, edges=edges, output_node_ids=output_ids,
        layout={n.node_id: ModelLayoutPos(x=40 + (i % 4) * 200, y=40 + (i // 4) * 100)
                for i, n in enumerate(nodes)},
    )
    for finding in validate_document(document):
        if finding.severity == "error":
            findings.append(PromotionFinding(
                code="MODEL_INVALID", node_id=finding.node_id,
                detail=f"{finding.code}: {finding.detail}"[:300]))
    compiled, compile_findings = compile_document(
        document, model_slug="trace_preview", version="0.0.0")
    if compiled is None:
        for finding in compile_findings:
            if finding.severity == "error" and not any(
                    f.code == "MODEL_INVALID" and f.node_id == finding.node_id
                    for f in findings):
                findings.append(PromotionFinding(
                    code="MODEL_INVALID", node_id=finding.node_id,
                    detail=f"{finding.code}: {finding.detail}"[:300]))

    model_fingerprint = document.document_fingerprint()
    product = (trace.verdict or {}).get("map_product") or {}
    promotion_evidence = ModelPromotionEvidence(
        trace_digest=digest,
        model_fingerprint=model_fingerprint,
        registry_digest=str(evidence.registry_fingerprint or "")[:64],
        capability_registry_digest=str((trace.env or {}).get("registry_digest") or "")[:64],
        artifact_digests=tuple(artifact_digests),
        capability_versions=tuple(sorted(set(capability_versions))),
        parameter_provenance=tuple(provenance),
        checked_revision=int(product.get("checked_revision") or 0),
        render_seq=int(product.get("render_seq") or 0),
        rows_fingerprint=str(product.get("rows_fingerprint") or "")[:2048],
        product_state_fingerprint=str(product.get("product_state_fingerprint") or "")[:2048],
    )
    document.evidence = promotion_evidence
    if not any(f.severity == "error" for f in findings):
        try:
            expected_input_bindings(document, evidence)
            observed_parameter_values(document, evidence)
        except ValueError as exc:
            findings.append(PromotionFinding(
                code="SOURCE_EVIDENCE_MISMATCH", detail=str(exc)[:300]))
    eligible = not any(f.severity == "error" for f in findings)
    idempotency = _sha("|".join((
        authorization.owner_scope, authorization.project_id,
        digest, document.document_fingerprint(),
    )))
    return TracePromotionPreview(
        eligible=eligible,
        document=document if eligible else None,
        findings=findings,
        trace_digest=digest,
        evidence=promotion_evidence if eligible else None,
        idempotency_key=f"tp_{idempotency[:40]}",
        skill_association=_skill_association(analysis, nodes, edges),
    )


__all__ = [
    "TracePromotionAuthorization",
    "TracePromotionEvidence",
    "PromotionFinding",
    "SkillAssociationPreview",
    "TracePromotionPreview",
    "build_artifact_anchors",
    "exact_content_identity",
    "expected_input_bindings",
    "observed_parameter_values",
    "preview_trace_promotion",
]
