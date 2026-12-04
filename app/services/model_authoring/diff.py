"""Bounded, deterministic ModelDocument diff for author review."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from app.schemas.model_authoring_schema import ModelDocument


def _canon(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def diff_model_documents(before: ModelDocument, after: ModelDocument) -> Dict[str, Any]:
    changes: List[Dict[str, Any]] = []

    def add(kind: str, subject: str, old: Any, new: Any, *, scientific: bool) -> None:
        if _canon(old) == _canon(new):
            return
        changes.append({
            "kind": kind,
            "subject": subject[:96],
            "before": _canon(old)[:1000],
            "after": _canon(new)[:1000],
            "scientific": scientific,
        })

    old_nodes = {n.node_id: n for n in before.nodes}
    new_nodes = {n.node_id: n for n in after.nodes}
    for node_id in sorted(set(old_nodes) | set(new_nodes)):
        old = old_nodes.get(node_id)
        new = new_nodes.get(node_id)
        if old is None:
            add("node_added", node_id, None, new.model_dump(mode="json"), scientific=True)
        elif new is None:
            add("node_removed", node_id, old.model_dump(mode="json"), None, scientific=True)
        else:
            for field_name in ("kind", "role", "capability", "transform_op",
                               "input_artifact_type", "params", "optional",
                               "title", "description"):
                add("node_changed", f"{node_id}.{field_name}",
                    getattr(old, field_name), getattr(new, field_name), scientific=True)

    old_edges = {_canon(e.model_dump(mode="json")) for e in before.edges}
    new_edges = {_canon(e.model_dump(mode="json")) for e in after.edges}
    for edge in sorted(old_edges - new_edges):
        add("edge_removed", edge, edge, None, scientific=True)
    for edge in sorted(new_edges - old_edges):
        add("edge_added", edge, None, edge, scientific=True)

    old_params = {p.name: p for p in before.params}
    new_params = {p.name: p for p in after.params}
    for name in sorted(set(old_params) | set(new_params)):
        old = old_params.get(name)
        new = new_params.get(name)
        add("param_changed", name,
            old.model_dump(mode="json") if old else None,
            new.model_dump(mode="json") if new else None, scientific=True)

    add("outputs_changed", "output_node_ids", before.output_node_ids,
        after.output_node_ids, scientific=True)
    add("schema_changed", "schema_version", before.schema_version,
        after.schema_version, scientific=True)
    if [n.node_id for n in before.nodes] != [n.node_id for n in after.nodes]:
        add("node_order_changed", "nodes", [n.node_id for n in before.nodes],
            [n.node_id for n in after.nodes], scientific=True)
    if [p.name for p in before.params] != [p.name for p in after.params]:
        add("param_order_changed", "params", [p.name for p in before.params],
            [p.name for p in after.params], scientific=True)
    old_edge_order = [_canon(e.model_dump(mode="json")) for e in before.edges]
    new_edge_order = [_canon(e.model_dump(mode="json")) for e in after.edges]
    if old_edge_order != new_edge_order:
        add("edge_order_changed", "edges", old_edge_order, new_edge_order,
            scientific=True)
    add("provenance_changed", "source", before.source, after.source, scientific=True)
    add("provenance_changed", "template_id", before.template_id,
        after.template_id, scientific=True)
    add("metadata_changed", "name", before.name, after.name, scientific=True)
    add("metadata_changed", "description", before.description, after.description,
        scientific=True)
    layout_changed = _canon(before.layout) != _canon(after.layout)
    scientific_changed = before.canonical_json() != after.canonical_json()
    if scientific_changed and not any(change["scientific"] for change in changes):
        add("document_changed", "canonical", before.canonical_json(),
            after.canonical_json(), scientific=True)
    return {
        "changes": changes[:128],
        "scientific_changed": scientific_changed,
        "evidence_invalidated": scientific_changed,
        "provenance_changed": before.source != after.source
        or before.template_id != after.template_id,
        "metadata_changed": before.name != after.name
        or before.description != after.description,
        "layout_only": layout_changed and not scientific_changed,
        "before_fingerprint": before.document_fingerprint(),
        "after_fingerprint": after.document_fingerprint(),
    }


__all__ = ["diff_model_documents"]
