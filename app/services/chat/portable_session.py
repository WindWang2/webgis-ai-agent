"""Portable session bundle（会话导出 / 导入，GOAL-20261209-P5 WP4，ADR-0337）。

把一个会话的**可携带面**打进一个有界、脱敏、自描述的 JSON 包：

- 续作 Checkpoint（ADR-0308 投影 payload，原样携带——import 后 revalidate
  按 target 世界状态裁决，漂移 → ``requires_replan``，不伪造恢复）；
- 用量摘要（ADR-0329 台账的会话聚合子集：totals / cost / coverage）；
- 决策日志摘要（ADR-0318 JSONL 按 session 过滤的分页全量扫描——ADR-0339
  WP5：总数与日志一致，内容分页携带，自由文本不出包）；
- 元数据与版本号（format / version / exported_at / bundle_fingerprint）。

脱敏纪律（导出面构造即封闭 + 出包前主动净化）：
- **用户标识**：``user_id`` / ``owner_token`` / ``creator_id`` / email /
  username 键一律不入包（checkpoint payload 构造即无——
  ``FORBIDDEN_PROJECTION_KEYS`` 同纪律；用量/决策摘要投影显式白名单）；
- **token/秘密**：秘密形态键值 → ``[REDACTED]``（``_SECRET_KEY_MARKERS``
  同款词表 + ``sanitize_error_msg``）；**内网地址**：绝对路径 → ``<path>``
  （``redact_paths``）+ 私网 host/DSN → ``<intranet>``（``_INTRANET_RE``）。
- bundle 级有界：checkpoint 受检查点构造纪律约束（goal≤480 / steps≤16 /
  refs≤16 / receipts≤16 / jobs≤8），决策摘要分页全量（≤4096 条截断如实披露）、自由文本零携带。

往返指纹：``bundle_fingerprint`` = checkpoint payload（去挥发键）的内容
指纹（``content_fingerprint`` 单一来源）—— export → import → 再 export
指纹逐字节一致（payload 经 save/load 原样往返 + 净化幂等）。

冲突策略（``import_session``）：``skip``（已存在即不动，如实 skipped）/
``rename``（新 id ``portable-<uuid12>``，**立即落当前 caller 的
Conversation 行**——resume_anchor 同款，杜绝「首个发言者认领」所有权
窗口）/ ``overwrite``（目标须属 caller——``verify_session_owner``；只
覆写续作检查点 alias，不触碰消息/图层数据）。
"""
from __future__ import annotations

from contextlib import suppress
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: 包格式标识与版本（import 校验闸；未来演进 +1 并保留旧读面）。
BUNDLE_FORMAT = "webgis.portable_session"
BUNDLE_VERSION = 1

#: 决策摘要分页边界（ADR-0339 WP5：摘要从尾窗改为**分页全量**——扫描恒
#: 全量（总数与日志一致），内容按页携带；页面上界如实披露 truncated，
#: 绝不让超长日志把导出包撑爆 2 MiB import 闸）。
DECISION_SUMMARY_PAGE_SIZE = 256
DECISION_SUMMARY_MAX_PAGES = 16

#: 既有尾窗兼容面（bundle v1 读面保留：recent = 最后 ≤16 条）。
DECISION_SUMMARY_WINDOW = 16

#: 用户标识键（导出面零携带；值出现即剔除）。
_IDENTITY_KEYS = (
    "user_id", "owner_token", "creator_id", "email", "username", "user",
)

#: 秘密形态键片段（值 → [REDACTED]；与 sanitize_error_msg / S44 词表对齐）。
_SECRET_KEY_MARKERS = (
    "api_key", "apikey", "token", "secret", "password", "credential",
    "authorization", "private_key",
)

#: 内网地址形态：私网 host:port、DSN、localhost（字符串叶子净化用）。
_INTRANET_RE = re.compile(
    r"(?:https?|redis|postgresql|postgres|mysql|amqp)://[^\s'\"]+"
    r"|\b(?:localhost|127\.0\.0\.1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})"
    r"(?::\d+)?"
)

_REDACTED = "[REDACTED]"
_INTRANET_MARK = "<intranet>"


# ── 净化（确定性、幂等——往返指纹的稳定性前提） ────────────────────────────


def _sanitize_text(value: str) -> str:
    """自由文本叶子：内网地址 → <intranet>，绝对路径 → <path>，秘密打码。"""
    from app.utils.security import redact_paths, sanitize_error_msg

    out = _INTRANET_RE.sub(_INTRANET_MARK, str(value))
    out = redact_paths(out)
    return sanitize_error_msg(out)


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(m in lowered for m in _SECRET_KEY_MARKERS)


def _sanitize_node(value: Any, key: str = "") -> Any:
    """递归净化（确定性）：身份键剔除、秘密键打码、文本叶子净化。"""
    if isinstance(value, dict):
        out: Dict[str, object] = {}
        for k, v in value.items():
            ks = str(k)
            if ks.lower() in _IDENTITY_KEYS:
                continue  # 用户标识零携带
            out[ks] = _REDACTED if _is_secret_key(ks) and v not in (None, "", [], {}) \
                else _sanitize_node(v, ks)
        return out
    if isinstance(value, list):
        return [_sanitize_node(v, key) for v in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    return value


def sanitize_bundle_node(value: Any) -> Any:
    """公开净化入口（导出与测试共用；幂等——重复应用结果不变）。"""
    return _sanitize_node(value)


# ── 指纹（往返一致性的唯一度量；content_fingerprint 单一来源） ───────────────


def bundle_fingerprint(bundle: Dict[str, object]) -> str:
    """包指纹 = checkpoint payload（去挥发键）内容指纹；缺席 → 空串。"""
    from app.services.chat.continuation_checkpoint import (
        _VOLATILE_KEYS,
        content_fingerprint,
    )

    checkpoint = bundle.get("continuation_checkpoint")
    if not isinstance(checkpoint, dict) or not checkpoint:
        return ""
    payload = {k: v for k, v in checkpoint.items() if k not in _VOLATILE_KEYS}
    return str(content_fingerprint(payload))


# ── 导出 ────────────────────────────────────────────────────────────────────


async def export_session(session_id: str, *, db: Any = None) -> Dict[str, Any]:
    """会话 → portable bundle（脱敏 + 有界；只读——零写入）。"""
    from app.services.chat.continuation_checkpoint import (
        load_continuation_checkpoint,
    )

    checkpoint = await load_continuation_checkpoint(session_id)
    checkpoint_clean: Optional[Dict[str, Any]] = None
    if isinstance(checkpoint, dict) and not checkpoint.get("_unavailable") \
            and not checkpoint.get("_unknown_version"):
        checkpoint_clean = sanitize_bundle_node(checkpoint)

    usage = await _usage_summary_projection(session_id, db=db)
    decisions = _decision_summary_projection(session_id)

    bundle: Dict[str, Any] = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_session_id": str(session_id or ""),
        "continuation_checkpoint": checkpoint_clean,
        "usage_summary": usage,
        "decision_log_summary": decisions,
    }
    bundle["bundle_fingerprint"] = bundle_fingerprint(bundle)
    return bundle


async def _usage_summary_projection(session_id: str, *, db: Any = None) -> Dict[str, Any]:
    """用量聚合的有界白名单投影（无 recent_turns——运营诊断不出包）。"""
    gen = None
    try:
        if db is None:
            from app.core.database import get_async_db

            gen = get_async_db()
            db = await gen.__anext__()
        from app.services.chat.model_runtime.usage_ledger import (
            session_usage_summary,
        )

        summary = await session_usage_summary(db, session_id)
    except Exception as exc:  # noqa: BLE001 — 用量缺席如实 unavailable
        logger.debug("[portable] usage summary unavailable", exc_info=True)
        return {"available": False, "reason": type(exc).__name__[:40]}
    finally:
        if gen is not None:
            # brief_tools 同款：驱动 get_async_db 生成器走清理分支（归还
            # 连接）。StopAsyncIteration 是耗尽哨兵——suppress 的语句级
            # 显式形态（WP7 棘轮：静默 except 收敛）。
            try:
                with suppress(StopAsyncIteration):
                    await gen.__anext__()
            except Exception:  # noqa: BLE001 — 归还失败不掩盖主流程
                logger.debug("[portable] db release failed", exc_info=True)
    return sanitize_bundle_node({
        "available": True,
        "totals": summary.get("totals", {}),
        "turns_recorded": summary.get("turns_recorded"),
        "turns_incomplete": summary.get("turns_incomplete"),
        "cost_total_micro_usd": summary.get("cost_total_micro_usd"),
        "cost_source": summary.get("cost_source"),
        "budget": summary.get("budget", {}),
        "coverage": summary.get("coverage", {}),
        "pi_side": summary.get("pi_side", {}),
        "out_of_band": summary.get("out_of_band", {}),
    })


def _decision_summary_projection(session_id: str) -> Dict[str, Any]:
    """决策日志摘要（ADR-0339 WP5）：JSONL 按 session 过滤的**分页全量**
    扫描（自由文本零携带）。

    - 扫描恒全量（流式逐行，不整读进内存）→ ``total_decisions`` 与决策
      日志条数一致（导出包摘要 = 日志事实，不再只是尾窗）；
    - 内容分页携带（``page_size``×``page_count``），超长日志在
      ``DECISION_SUMMARY_MAX_PAGES`` 处截断并 ``truncated=true`` 如实披露；
    - ``recent``（最后 ≤16 条）保留 —— bundle v1 读面兼容（只增不改）。
    """
    from app.services.chat.decision_log import _LOG_PATH

    matched: list[Dict[str, Any]] = []
    try:
        if _LOG_PATH.exists():
            with _LOG_PATH.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict) \
                            or record.get("session_id") != session_id:
                        continue
                    matched.append({
                        "ts": str(record.get("ts") or ""),
                        "round": record.get("round"),
                        "tool_chosen": str(record.get("tool_chosen") or "")[:96],
                        "result_quality": str(
                            record.get("result_quality") or "")[:24],
                        "failure_class": str(
                            record.get("failure_class") or "")[:48] or None,
                        "subset_size": record.get("subset_size"),
                        "total_tools": record.get("total_tools"),
                    })
    except OSError:
        # IO 失败（读中断/权限）——摘要缺席如实降级，绝不让 export 500。
        matched = []
    total = len(matched)
    page_size = DECISION_SUMMARY_PAGE_SIZE
    max_entries = page_size * DECISION_SUMMARY_MAX_PAGES
    # 保尾截断（review P1-4）：携带**最新** max_entries 条 —— recent（最后
    # ≤16 条）在任何日志长度下都是日志真实的最后 16 条；超长日志被截掉的
    # 是最旧段（truncated=true 如实披露），最新事实不丢。
    carried = matched[-max_entries:] if total > max_entries else matched
    page_count = (len(carried) + page_size - 1) // page_size
    summary: Dict[str, Any] = {
        "available": True,
        "total_decisions": total,
        "page_size": page_size,
        "page_count": page_count,
        "truncated": total > len(carried),
        "decisions": sanitize_bundle_node(carried),
    }
    # bundle v1 兼容面：recent = 最后 ≤16 条（语义不变，只是不再是唯一内容）。
    summary["recent"] = summary["decisions"][-DECISION_SUMMARY_WINDOW:]
    return summary


# ── 导入 ────────────────────────────────────────────────────────────────────


async def validate_bundle(bundle: Any) -> Dict[str, Any]:
    """导入校验：format/version/schema 三闸；返回（可能为空的）规范化视图。

    校验失败 raise ``ValueError``（端点层转 typed 422）——不产假值、不
    静默丢弃字段。
    """
    if not isinstance(bundle, dict):
        raise ValueError("bundle must be a JSON object")
    if bundle.get("format") != BUNDLE_FORMAT:
        raise ValueError(f"unsupported bundle format: {bundle.get('format')!r}")
    if bundle.get("version") != BUNDLE_VERSION:
        raise ValueError(f"unsupported bundle version: {bundle.get('version')!r}")
    if not str(bundle.get("source_session_id") or "").strip():
        raise ValueError("bundle must carry a non-empty source_session_id")
    checkpoint = bundle.get("continuation_checkpoint")
    if checkpoint is not None:
        if not isinstance(checkpoint, dict) or not checkpoint:
            raise ValueError("continuation_checkpoint must be an object")
        from app.services.chat.continuation_checkpoint import (
            CHECKPOINT_SCHEMA,
            CHECKPOINT_VERSION,
        )

        if checkpoint.get("schema") != CHECKPOINT_SCHEMA or \
                checkpoint.get("v") != CHECKPOINT_VERSION:
            raise ValueError("continuation_checkpoint schema/version mismatch")
    return bundle


async def import_session(
    bundle: Dict[str, Any],
    *,
    conflict_policy: str = "rename",
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    db: Any = None,
) -> Dict[str, Any]:
    """bundle → 会话（冲突策略 skip/rename/overwrite；ADR-0337 WP4）。

    - 校验（:func:`validate_bundle`）→ ``ValueError``；
    - checkpoint 在册 → ``save_continuation_checkpoint`` 写入目标（as-of-
      export 投影；identity 原样保留并在响应披露 ``identity_preserved``）；
    - checkpoint 缺席 → 只建会话（如实 ``checkpoint_imported: false``）。
    """
    await validate_bundle(bundle)
    if conflict_policy not in ("skip", "rename", "overwrite"):
        raise ValueError(f"unsupported conflict_policy: {conflict_policy!r}")

    from sqlalchemy import select

    from app.models.db_model import Conversation

    # #1109 陷阱前置：匿名 caller 必须携带 owner_token（SEC-08）——
    # 否则会造出 legacy NULL/NULL Conversation 行（生产守卫 fail-closed，
    # 行不可访问即「导入成功却永远打不开」）。refuse instead of create。
    _effective_user = (
        user_id if user_id and str(user_id).strip()
        and str(user_id).lower() != "anonymous" else None
    )
    if _effective_user is None and not owner_token:
        raise ValueError("import requires caller identity (user or owner_token)")

    source_sid = str(bundle.get("source_session_id") or "")
    gen = None
    own_db = False
    if db is None:
        from app.core.database import get_async_db

        gen = get_async_db()
        db = await gen.__anext__()
        own_db = True
    try:
        existing = (await db.execute(
            select(Conversation).where(Conversation.id == source_sid)
        )).scalar_one_or_none()
        if existing is not None and conflict_policy == "skip":
            return {"imported": False, "skipped": True,
                    "session_id": source_sid, "conflict_policy": "skip"}
        if existing is not None and conflict_policy == "overwrite":
            # 覆写只对 caller 自己的会话合法（生产授权谓词，越权 → ValueError
            # —— 端点层转 404，与既有守卫同方向的「不泄漏存在性」）。
            from app.services.history_service_async import AsyncHistoryService

            if await AsyncHistoryService(db).get_session_meta(
                source_sid, user_id=user_id, owner_token=owner_token,
            ) is None:
                raise ValueError("overwrite target is not owned by caller")
            target_sid = source_sid
        else:
            target_sid = f"portable-{uuid.uuid4().hex[:12]}"
            db.add(Conversation(
                id=target_sid,
                user_id=_effective_user,
                owner_token=owner_token if not _effective_user else None,
                title=f"Imported session ({source_sid[:24]})",
            ))
            await db.commit()

        checkpoint = bundle.get("continuation_checkpoint")
        checkpoint_imported = False
        if isinstance(checkpoint, dict) and checkpoint:
            from app.services.chat.continuation_checkpoint import (
                save_continuation_checkpoint,
            )

            checkpoint_imported = await save_continuation_checkpoint(
                target_sid, checkpoint,
            )
        return {
            "imported": True,
            "session_id": target_sid,
            "conflict_policy": conflict_policy,
            "checkpoint_imported": checkpoint_imported,
            "identity_preserved": True,
            "source_session_id": source_sid,
            "bundle_fingerprint": str(bundle.get("bundle_fingerprint") or ""),
        }
    finally:
        if own_db and gen is not None:
            # brief_tools 同款：驱动 get_async_db 生成器走清理分支。
            # StopAsyncIteration 是生成器耗尽的控制流哨兵——suppress 的
            # 语句级显式形态（WP7 棘轮：静默 except 收敛）。
            try:
                with suppress(StopAsyncIteration):
                    await gen.__anext__()
            except Exception:  # noqa: BLE001 — 归还失败不掩盖主流程
                logger.debug("[portable] db release failed", exc_info=True)


# ── doctor 探针（WP7：export_import_check = ok / mismatch） ─────────────────


def export_import_probe() -> Dict[str, object]:
    """导出/导入面的活体探针（pi_doctor continuation 域消费，零写副作用）。

    服务函数在场 + 版本一致 + 双端点在路由表 → ``ok``；任一缺席/漂移 →
    ``mismatch``（诚实披露，不产假 ok）。
    """
    checks: Dict[str, object] = {
        "export_session": callable(globals().get("export_session")),
        "import_session": callable(globals().get("import_session")),
        "bundle_version": BUNDLE_VERSION == 1,
    }
    try:
        from app.api.routes import session_model_views as _smv

        paths = [getattr(r, "path", "") for r in _smv.router.routes]
        checks["export_route"] = any(p.endswith("/export") for p in paths)
        checks["import_route"] = any(
            p.endswith("/sessions/import") for p in paths)
    except Exception:  # noqa: BLE001 — 路由表缺席按漂移披露
        checks["routes"] = False
    ok = all(bool(v) for v in checks.values())
    return {
        "status": "ok" if ok else "mismatch",
        "checks": checks,
        "detail": "" if ok else f"failed: {sorted(k for k, v in checks.items() if not v)}",
    }
