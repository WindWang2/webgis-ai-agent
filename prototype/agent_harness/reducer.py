"""Pure event projection for the prototype Agent Harness."""
from __future__ import annotations

from typing import Any

from .models import AgentEvent


def project_session(events: list[AgentEvent]) -> dict[str, Any]:
    """Replay events into the state a workbench/CLI needs to render."""
    messages: list[dict[str, Any]] = []
    assistant_by_turn: dict[str, dict[str, Any]] = {}
    plan: dict[str, Any] = {"steps": [], "updated_at": None}
    todos: list[dict[str, Any]] = []
    tools: dict[str, dict[str, Any]] = {}
    tool_order: list[str] = []
    permissions: dict[str, dict[str, Any]] = {}
    permission_order: list[str] = []
    subagents: dict[str, dict[str, Any]] = {}
    subagent_order: list[str] = []
    artifacts: list[dict[str, Any]] = []
    checkpoints: list[dict[str, Any]] = []
    map_layers: dict[str, dict[str, Any]] = {}
    map_layer_order: list[str] = []
    usage: dict[str, Any] = {}
    context: dict[str, Any] = {}
    summary: dict[str, Any] | None = None
    turn_status: dict[str, str] = {}

    for event in events:
        p = event.payload or {}
        etype = event.type
        if etype == "user.message":
            messages.append({
                "id": f"msg_user_{event.seq}",
                "role": "user",
                "turn_id": event.turn_id,
                "text": str(p.get("text") or ""),
                "reasoning": "",
                "created_at": event.created_at,
            })
        elif etype == "assistant.delta":
            turn_id = event.turn_id or ""
            entry = assistant_by_turn.get(turn_id)
            if entry is None:
                entry = {
                    "id": f"msg_assistant_{turn_id}",
                    "role": "assistant",
                    "turn_id": turn_id,
                    "text": "",
                    "reasoning": "",
                    "created_at": event.created_at,
                }
                assistant_by_turn[turn_id] = entry
                messages.append(entry)
            channel = str(p.get("channel") or "text")
            chunk = str(p.get("text") or "")
            if channel == "reasoning":
                entry["reasoning"] += chunk
            else:
                entry["text"] += chunk
        elif etype == "plan.updated":
            plan = {
                "steps": list(p.get("steps") or []),
                "updated_at": event.created_at,
            }
        elif etype == "todo.updated":
            todos = list(p.get("items") or [])
        elif etype == "tool.call":
            tid = str(p.get("id") or f"tool_{event.seq}")
            tools[tid] = {
                "id": tid,
                "name": str(p.get("name") or "tool"),
                "args": p.get("args") or {},
                "risk": str(p.get("risk") or "low"),
                "status": "running",
                "summary": "",
                "data": None,
                "error": None,
                "turn_id": event.turn_id,
                "called_at": event.created_at,
            }
            tool_order.append(tid)
        elif etype == "tool.result":
            tid = str(p.get("id") or "")
            entry = tools.get(tid)
            if entry is None:
                entry = {
                    "id": tid or f"tool_{event.seq}",
                    "name": str(p.get("name") or "tool"),
                    "args": {},
                    "risk": "low",
                    "status": "completed",
                    "summary": "",
                    "data": None,
                    "error": None,
                    "turn_id": event.turn_id,
                    "called_at": event.created_at,
                }
                tools[entry["id"]] = entry
                tool_order.append(entry["id"])
            entry["status"] = str(p.get("status") or "completed")
            entry["summary"] = str(p.get("summary") or "")
            entry["data"] = p.get("data")
            entry["error"] = p.get("error")
            entry["result_at"] = event.created_at
        elif etype == "permission.requested":
            pid = str(p.get("id") or f"perm_{event.seq}")
            permissions[pid] = {
                "id": pid,
                "tool": str(p.get("tool") or ""),
                "args": p.get("args") or {},
                "risk": str(p.get("risk") or "medium"),
                "reason": str(p.get("reason") or ""),
                "status": "pending",
                "decision": None,
                "turn_id": event.turn_id,
                "created_at": event.created_at,
            }
            permission_order.append(pid)
        elif etype == "permission.decided":
            pid = str(p.get("id") or "")
            entry = permissions.get(pid)
            if entry is not None:
                entry["status"] = str(p.get("decision") or "decided")
                entry["decision"] = str(p.get("decision") or "")
                entry["decided_at"] = event.created_at
        elif etype == "subagent.started":
            sid = str(p.get("id") or f"sub_{event.seq}")
            subagents[sid] = {
                "id": sid,
                "role": str(p.get("role") or "subagent"),
                "task": str(p.get("task") or ""),
                "child_session_id": p.get("child_session_id"),
                "status": "running",
                "summary": "",
                "started_at": event.created_at,
            }
            subagent_order.append(sid)
        elif etype == "subagent.completed":
            sid = str(p.get("id") or "")
            entry = subagents.get(sid)
            if entry is None:
                entry = {
                    "id": sid or f"sub_{event.seq}",
                    "role": str(p.get("role") or "subagent"),
                    "task": str(p.get("task") or ""),
                    "child_session_id": p.get("child_session_id"),
                    "status": "completed",
                    "summary": "",
                    "started_at": event.created_at,
                }
                subagents[entry["id"]] = entry
                subagent_order.append(entry["id"])
            entry["status"] = str(p.get("status") or "completed")
            entry["summary"] = str(p.get("summary") or "")
            entry["completed_at"] = event.created_at
        elif etype == "artifact.created":
            artifacts.append({
                "id": str(p.get("id") or f"art_{event.seq}"),
                "name": str(p.get("name") or "artifact"),
                "kind": str(p.get("kind") or "file"),
                "ref": str(p.get("ref") or ""),
                "size": p.get("size"),
                "description": str(p.get("description") or ""),
                "turn_id": event.turn_id,
                "created_at": event.created_at,
            })
        elif etype == "checkpoint.created":
            checkpoints.append({
                "id": str(p.get("id") or f"ckpt_{event.seq}"),
                "label": str(p.get("label") or ""),
                "seq": p.get("seq", event.seq),
                "created_at": event.created_at,
            })
        elif etype == "map.layer.updated":
            lid = str(p.get("id") or f"layer_{event.seq}")
            entry = {
                **p,
                "id": lid,
                "name": str(p.get("name") or lid),
                "kind": str(p.get("kind") or "points"),
                "visible": p.get("visible", True) is not False,
                "updated_at": event.created_at,
            }
            if lid not in map_layers:
                map_layer_order.append(lid)
            map_layers[lid] = entry
        elif etype == "usage.updated":
            usage = dict(p)
        elif etype == "context.updated":
            context = dict(p)
        elif etype == "session.compacted":
            summary = {
                "summary": str(p.get("summary") or ""),
                "event_count": p.get("event_count"),
                "until_seq": p.get("until_seq"),
                "created_at": event.created_at,
            }
        elif etype == "turn.started":
            turn_status[str(event.turn_id or "")] = "running"
        elif etype in ("turn.completed", "turn.failed", "turn.cancelled"):
            turn_status[str(event.turn_id or "")] = etype.split(".", 1)[1]

    return {
        "messages": messages,
        "plan": plan,
        "todos": todos,
        "tools": [tools[tid] for tid in tool_order if tid in tools],
        "permissions": [permissions[pid] for pid in permission_order if pid in permissions],
        "subagents": [subagents[sid] for sid in subagent_order if sid in subagents],
        "artifacts": artifacts,
        "checkpoints": checkpoints,
        "map_layers": [map_layers[lid] for lid in map_layer_order if lid in map_layers],
        "usage": usage,
        "context": context,
        "summary": summary,
        "turn_status": turn_status,
    }


def export_markdown(session: Any, events: list[AgentEvent], projection: dict[str, Any]) -> str:
    lines = [f"# {session.title}", "", f"- Session: `{session.id}`", f"- Model: `{session.model}`", ""]
    if projection.get("summary"):
        lines += ["> **Compacted summary**", f"> {projection['summary'].get('summary', '')}", ""]
    for msg in projection.get("messages", []):
        if msg["role"] == "user":
            lines += ["## User", "", msg["text"], ""]
        else:
            lines += ["## Assistant", ""]
            if msg.get("reasoning"):
                lines += ["<details><summary>Reasoning</summary>", "", msg["reasoning"], "", "</details>", ""]
            lines += [msg.get("text") or "_(no text)_", ""]
            turn_id = msg.get("turn_id")
            for tool in [t for t in projection.get("tools", []) if t.get("turn_id") == turn_id]:
                lines += [f"- Tool `{tool['name']}` — {tool['status']}: {tool.get('summary') or ''}"]
            for sub in [s for s in projection.get("subagents", []) if s.get("started_at")]:
                # subagents are not turn-keyed in the prototype projection; list once below
                pass
            lines.append("")
    if projection.get("plan", {}).get("steps"):
        lines += ["## Plan", ""]
        for step in projection["plan"]["steps"]:
            lines.append(f"- [{step.get('status')}] {step.get('title')}")
        lines.append("")
    if projection.get("artifacts"):
        lines += ["## Artifacts", ""]
        for art in projection["artifacts"]:
            lines.append(f"- `{art['name']}` ({art['kind']}): `{art['ref']}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
