"""批次汇总投影 —— child receipts → 有界汇总（诚实可比性，WP3）。

语义纪律（任务书红线）：
- 按 (labels, child_key) 稳定排序；同一指标检查单位/分母/时相/覆盖，
  不可比 = typed 原因，**不填 0、不计入成功分母**；
- 跨 child 求和仅在 ``region_disjoint=True`` 且全部成功 child 度量齐全
  时给出（重叠区域计数直接相加 = 冒充全域总数，明令禁止）；
- 度量提取只做**有界读取**（payload ≤ 1MB；FeatureCollection 行数、
  单对象标量、单 feature 属性三种形态），其余形态 = ``output_not_scalar``
  —— 不在汇总层做隐式聚合（那是各模型 analysis 节点职责）。

执行模型：``build_summary`` 是 async（逐 child 有界读 session ref）；
同步调用方（child_retry 合并后重算）经 run_sync 桥。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: 汇总量化字段（内建伪字段；不与模型属性名冲突的保留字面）。
ROW_COUNT_FIELD = "row_count"

#: 度量读取的 payload 字节上限（有界读取；超限 = output_unreadable）。
_MAX_PAYLOAD_BYTES = 1_000_000


async def extract_metric(
    field: str, output_refs: Dict[str, str],
    input_map: Dict[str, str], child_session: str,
) -> Tuple[Optional[float], str]:
    """从 child 输出（优先）或绑定输入回退提取标量度量。

    返回 ``(value|None, reason)``；value 非 None 时 reason 为空。形态语义：

    - ``row_count``：FeatureCollection → len(features)；list → 长度；
    - 标量 dict：``payload[field]`` 数值直读；
    - 单 feature FC：``properties[field]`` 数值直读；
    - 多 feature FC 的具名字段：不可标量化 → ``output_not_scalar``。
    """
    if not field:
        return None, "field_not_declared"
    ref = _resolve_ref(field, output_refs, input_map)
    if not ref:
        return None, "output_unreadable"
    from app.services.session_data import session_data_manager

    try:
        payload = await session_data_manager.get(child_session, ref)
    except Exception:  # noqa: BLE001 — 读取失败 = 证据化，不炸汇总
        payload = None
    if payload is None:
        return None, "output_unreadable"
    try:
        if len(str(payload)) > _MAX_PAYLOAD_BYTES:
            return None, "output_unreadable"
    except TypeError:
        pass
    return _scalar_from_payload(field, payload)


def _resolve_ref(field: str, output_refs: Dict[str, str],
                 input_map: Dict[str, str]) -> str:
    """field → ref：具名节点输出优先，否则首个输出，再退首个输入。"""
    for source in (output_refs, input_map):
        if field in source:
            return str(source[field])
        vals = [v for v in source.values() if v]
        if vals:
            return str(vals[0])
    return ""


def _scalar_from_payload(field: str, payload: Any) -> Tuple[Optional[float],
                                                           str]:
    if field == ROW_COUNT_FIELD:
        feats = payload.get("features") if isinstance(payload, dict) else None
        if isinstance(feats, list):
            return float(len(feats)), ""
        if isinstance(payload, list):
            return float(len(payload)), ""
        return None, "output_not_scalar"
    if isinstance(payload, dict):
        feats = payload.get("features")
        if isinstance(feats, list):
            if len(feats) == 1 and isinstance(feats[0], dict):
                raw = (feats[0].get("properties") or {}).get(field)
                return _num(raw)
            return None, "output_not_scalar"
        raw = payload.get(field)
        return _num(raw)
    if isinstance(payload, list):
        if len(payload) == 1 and isinstance(payload[0], dict):
            return _num(payload[0].get(field))
        return None, "output_not_scalar"
    return None, "output_not_scalar"


def _num(raw: Any) -> Tuple[Optional[float], str]:
    if isinstance(raw, bool) or raw is None:
        return None, "output_not_scalar"
    if isinstance(raw, (int, float)):
        return float(raw), ""
    return None, "output_not_scalar"


async def build_summary(manifest: Dict[str, Any],
                        receipts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """receipts → 汇总投影（行 + 计数 + 可比性裁决；仅 session ref 读）。"""
    fields = [f for f in (manifest.get("summary_fields") or [])
              if isinstance(f, dict)]
    sorted_receipts = sorted(
        receipts,
        key=lambda r: (str(r.get("labels") or {}),
                       str(r.get("child_key") or "")))
    rows: List[Dict[str, Any]] = []
    for r in sorted_receipts:
        status = str(r.get("status") or "unknown")
        metrics: Dict[str, Dict[str, Any]] = {}
        if status == "succeeded" and fields:
            for f in fields:
                name = str(f.get("field") or "")
                if not name:
                    continue
                value, reason = await extract_metric(
                    name, dict(r.get("output_refs") or {}),
                    dict(r.get("input_map") or {}),
                    str(r.get("child_session") or ""))
                metrics[name] = {
                    "value": value,
                    "unit": str(f.get("unit") or ""),
                    "reason": reason,
                }
        rows.append({
            "child_key": str(r.get("child_key") or ""),
            "labels": dict(r.get("labels") or {}),
            "status": status,
            "metrics": metrics,
            "error_code": str(r.get("error_code") or "")[:64] or None,
            "instance_id": str(r.get("instance_id") or "")[:64] or None,
            "output_refs": {
                str(k)[:64]: str(v)[:96]
                for k, v in list((r.get("output_refs") or {}).items())[:4]},
        })

    counts: Dict[str, int] = {
        "succeeded": 0, "failed": 0, "cancelled": 0, "skipped": 0,
        "unknown": 0}
    for r in receipts:
        s = str(r.get("status") or "unknown")
        counts[s if s in counts else "unknown"] += 1

    totals: Dict[str, Any] = {}
    totals_reason = ""
    if fields:
        if not manifest.get("region_disjoint", False):
            totals_reason = "region_disjoint_false"
        elif counts["succeeded"] != len(receipts) or not receipts:
            totals_reason = "children_not_all_measured"
        else:
            totals = _sum_rows(fields, rows)
            if not totals:
                totals_reason = "children_not_all_measured"
    return {
        "rows": rows,
        "counts": counts,
        "denominator_note": "成功分母只计真实 succeeded；失败/取消/跳过"
                            "不折算、不填 0。",
        "totals": totals,
        "totals_reason": totals_reason,
    }


def _sum_rows(fields: List[Dict[str, Any]],
              rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    totals: Dict[str, Any] = {}
    for f in fields:
        name = str(f.get("field") or "")
        if not name:
            continue
        values = [(r["labels"], r["metrics"].get(name, {}))
                  for r in rows if r["status"] == "succeeded"]
        measured = [(l, m) for l, m in values
                    if m.get("value") is not None]
        if len(measured) != len(values) or not measured:
            return {}  # 任一成功 child 缺度量 → 全体不可求和（诚实阻断）
        units = {str(m.get("unit") or "") for _, m in measured}
        if len(units) != 1:
            return {}
        totals[name] = {
            "sum": float(sum(m["value"] for _, m in measured)),
            "unit": units.pop(),
            "children_counted": len(measured),
            "by_child": {str((l or {}).get("region") or i): m["value"]
                         for i, (l, m) in enumerate(measured)},
        }
    return totals


__all__ = ["build_summary", "extract_metric", "ROW_COUNT_FIELD"]
