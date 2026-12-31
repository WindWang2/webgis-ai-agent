"""Agent 生成文件工具面（GOAL-20261130-02 WP4）。

信任边界（refs-only 纪律）：
- 只读查询：列表/详情返回有界 typed 投影 + 稳定 file id —— **不返回**
  签名 URL、票据 URL、磁盘路径或文件字节（这些是用户面的下载通道）。
- 批量收取资格校验：逐文件权威授权的 eligibility 投影（哪些可收、哪些
  拒绝、总字节）—— 实际组包与下载由用户在交付面板/REST 完成或经
  ``archive_receipt`` 引用；工具不持有任何可下载凭据。
- 破坏性/分享动作（删除/撤销/分享）不在本工具族：任何此类操作必须走
  产品显式确认面，LLM 无越权入口。

身份：与 data_delivery_tools 同款 —— 从 JobOrigin 上下文取调用方
（user_id/owner_token），无上下文时匿名（工具在会话内执行）。
"""
import logging
from typing import Optional

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)


def _origin_context() -> tuple[Optional[str], Optional[str], Optional[str]]:
    """→ (user_id, owner_token, session_id)。"""
    from app.services.jobs.context import current_origin

    origin = current_origin()
    if origin is None:
        return None, None, None
    return origin.owner_id, origin.owner_token, getattr(origin, "session_id", None)


def register_generated_files_tools(registry: ToolRegistry) -> None:
    """注册生成文件目录工具族（查询 → 详情 → 收取资格）。"""

    @tool(
        registry,
        tier=2, domains=["dataset"], name="list_generated_files",
        description=(
            "查询会话已生成文件目录（地图导出/报告/数据交付/地理配准/简报，"
            "含生成中与失败条目）。返回稳定 file id、状态、大小、格式与来源"
            " —— 不含下载 URL。"
            "\n返回：{status, total, files: [{id, name, format, source, status, "
            "size_bytes, media_type, created_at}], truncated}"
        ),
        param_descriptions={
            "session_id": "目标会话 id（缺省 = 当前会话）",
            "source": "可选过滤：export|report|delivery|georef|brief|atlas|temporal|batch",
            "status": "可选过滤：ready|pending|failed|cancelled|expired|superseded|stale|corrupt|unavailable|unknown",
            "limit": "可选上限（1-200，默认 50）",
        },
        side_effect="pure",
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        scale_class="small",
        tags=["生成文件", "交付", "目录", "文件管理"],
        failure_modes=["session_not_found", "unauthorized"],
        capabilities=['generated_files_registry'],
    )
    async def list_generated_files_tool(
        session_id: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> dict:
        from app.services.auth_history_bridge import verify_session_owner
        from app.services.generated_files import catalog

        origin_user, origin_token, origin_session = _origin_context()
        target_session = session_id or origin_session
        if not target_session:
            return {"status": "error", "error_type": "INVALID_ARGS",
                    "error": "缺少 session_id（当前上下文无会话）"}
        capped = max(1, min(int(limit or 50), 200))
        actor_user = {"user_id": origin_user} if origin_user else {"user_id": None}
        # 会话属主校验（404 语义；与 REST 目录端点同守卫）。异步查询走
        # 线程隔离引擎（与 atlas executor 同纪律，绝不跨 loop 复用连接）。
        from app.core.async_runner import get_thread_async_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(bind=get_thread_async_engine(), expire_on_commit=False)
        async with factory() as db:
            try:
                await verify_session_owner(
                    db, target_session,
                    user_id=origin_user or None, owner_token=origin_token or None)
            except Exception as exc:  # noqa: BLE001 — typed 404
                code = getattr(exc, "status_code", None)
                _type = "NOT_FOUND" if code == 404 else "UNAUTHORIZED"
                return {"status": "error", "error_type": _type,
                        "error": "会话不存在或不可访问"}
            items = await catalog.list_session_files(db, target_session, actor_user, origin_token)
        filtered = catalog.apply_filters(items.items, source=source, status=status)
        total = len(filtered)
        window = filtered[:capped]
        return {
            "status": "success",
            "total": total,
            "truncated": total > len(window),
            "truncated_sources": items.truncated_sources or None,
            "files": [
                {
                    "id": item.id, "name": item.name, "format": item.format,
                    "source": item.source, "status": item.status,
                    "size_bytes": item.size_bytes, "media_type": item.media_type,
                    "created_at": item.created_at,
                }
                for item in window
            ],
        }

    @tool(
        registry,
        tier=2, domains=["dataset"], name="get_generated_file",
        description=(
            "查询单个生成文件的权威详情（生命周期/物化证据/来源链/成员清单/"
            "版本关系）。refs-only：不返回下载 URL/票据/磁盘路径。"
            "\n返回：{status, file: {id, name, lifecycle, evidence, capabilities, "
            "provenance, members, versions}}"
        ),
        param_descriptions={
            "file_id": "list_generated_files 返回的稳定 file id",
            "session_id": "georef 类文件的会话 hint（其他类型可省略）",
        },
        side_effect="pure",
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        scale_class="small",
        tags=["生成文件", "交付", "详情", "证据"],
        failure_modes=["not_found", "unauthorized", "invalid_id"],
        capabilities=['generated_files_registry'],
    )
    async def get_generated_file_tool(
        file_id: str,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.generated_files.detail import (
            FileResolutionError,
            resolve_file_detail,
        )
        from app.core.async_runner import get_thread_async_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker

        origin_user, origin_token, _origin_session = _origin_context()
        actor_user = {"user_id": origin_user} if origin_user else {"user_id": None}
        factory = async_sessionmaker(bind=get_thread_async_engine(), expire_on_commit=False)
        async with factory() as db:
            try:
                detail = await resolve_file_detail(
                    db, file_id, actor_user, origin_token,
                    # georef / export-action 类文件按会话存储：缺省回落当前
                    # 会话 origin，模型无需知道要额外传 session_id。
                    session_hint=session_id or _origin_session)
            except FileResolutionError as exc:
                return {"status": "error", "error_type": exc.reason.upper(),
                        "error": "文件不存在或不可访问"}
            except Exception as exc:  # noqa: BLE001
                logger.warning("[generated-files-tool] detail failed: %s", exc)
                return {"status": "error", "error_type": "UNAVAILABLE",
                        "error": "详情暂不可用"}
        payload = detail.model_dump(mode="json", exclude={"path"})
        payload.pop("download_url", None)  # refs-only：URL 不进 LLM 上下文
        for member in payload.get("members", []) or []:
            member.pop("download_url", None)
        return {"status": "success", "file": payload}

    @tool(
        registry,
        tier=2, domains=["dataset"], name="check_batch_collection",
        description=(
            "批量收取资格校验（不组包、不下载）：逐文件权威授权 → 哪些可收/"
            "哪些拒绝及原因、总字节预算。实际收取由用户在交付面板/REST 完成"
            "（POST /api/v1/files/batch-collection）。"
            "\n返回：{status, accepted: [{file_id, size_bytes}], rejected: "
            "[{file_id, error}], total_bytes, within_budget}"
        ),
        param_descriptions={
            "file_ids": "稳定 file id 列表（≤50；group id 会在服务端展开为成员）",
            "session_id": "georef 类文件的会话 hint（其他类型可省略）",
        },
        side_effect="pure",
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        scale_class="small",
        tags=["生成文件", "批量收取", "资格", "预算"],
        failure_modes=["invalid_id", "not_found", "unauthorized", "batch_total_exceeded"],
        capabilities=['data_delivery'],
    )
    async def check_batch_collection_tool(
        file_ids: list[str],
        session_id: Optional[str] = None,
    ) -> dict:
        import os

        from app.services.generated_files import batch as batch_svc
        from app.services.generated_files.detail import (
            FileResolutionError,
            resolve_file_detail,
        )
        from app.core.async_runner import get_thread_async_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker

        ids = [str(f) for f in (file_ids or []) if f][:50]
        if not ids:
            return {"status": "error", "error_type": "INVALID_ARGS",
                    "error": "file_ids 为空"}
        origin_user, origin_token, _origin_session = _origin_context()
        actor_user = {"user_id": origin_user} if origin_user else {"user_id": None}
        accepted, rejected = [], []
        total = 0
        # group id 展开（与 REST 收取同语义：成员逐项授权，失败成员 skip；
        # LLM 面只回资格投影，不回凭据/URL）。
        queue = list(ids)
        seen: set[str] = set()
        queued_ids: set[str] = set(queue)
        factory = async_sessionmaker(bind=get_thread_async_engine(), expire_on_commit=False)
        async with factory() as db:
            expanded_total = 0
            index = 0
            while index < len(queue):
                file_id = queue[index]
                index += 1
                if file_id in seen:
                    continue
                seen.add(file_id)
                try:
                    detail = await resolve_file_detail(
                        db, file_id, actor_user, origin_token, session_hint=session_id)
                except FileResolutionError:
                    # R1-B F-5：统一枚举（细分 reason 不外泄给 LLM）。
                    rejected.append({"file_id": file_id, "error": "not_available"})
                    continue
                if batch_svc.is_group_file_id(file_id) and detail.members:
                    # R1 P1：索引推进 + 剩余预算帽；超帽成员逐项披露，
                    # 绝不因 append 触发旧守卫而整组静默丢弃。排队去重
                    # 覆盖未处理队列（R2 P3：防重复占预算/重复 skip 行）。
                    room = max(0, batch_svc.MAX_EXPANDED_MEMBERS - expanded_total)
                    added = [m.id for m in detail.members[:room]
                             if m.id not in seen and m.id not in queued_ids]
                    queue.extend(added)
                    queued_ids.update(added)
                    expanded_total += len(added)
                    for dropped in detail.members[room:]:
                        rejected.append({"file_id": dropped.id,
                                         "error": "expansion_truncated"})
                    continue
                if not detail.path or not detail.capabilities.download:
                    rejected.append({"file_id": file_id, "error": "not_downloadable"})
                    continue
                try:
                    size = os.path.getsize(detail.path)
                except OSError:
                    rejected.append({"file_id": file_id, "error": "missing"})
                    continue
                if size > batch_svc.MAX_BATCH_MEMBER_BYTES:
                    rejected.append({"file_id": file_id, "error": "member_too_large"})
                    continue
                if total + size > batch_svc.MAX_BATCH_TOTAL_BYTES:
                    rejected.append({"file_id": file_id, "error": "batch_total_exceeded"})
                    continue
                total += size
                accepted.append({"file_id": file_id, "size_bytes": size})
        return {
            "status": "success",
            "accepted": accepted, "rejected": rejected,
            "total_bytes": total,
            "within_budget": total <= batch_svc.MAX_BATCH_TOTAL_BYTES,
            "hint": "实际收取走 REST POST /api/v1/files/batch-collection 或交付面板",
        }

    @tool(
        registry,
        tier=2, domains=["dataset"], name="check_download_eligibility",
        description=(
            "查询生成文件的下载资格与保留语义（不铸票、不下载、不返回任何"
            "凭据）：下载能力、阻断原因、物化证据等级（verified_outcome）与"
            "逐权威保留/清理语义。实际下载由用户在面板/REST 完成。"
            "\n返回：{status, file_id, downloadable, blockers, lifecycle,"
            " verified_outcome, size_bytes, media_type, retention}"
        ),
        param_descriptions={
            "file_id": "稳定 file id（list_generated_files 返回）",
            "session_id": "georef 类文件的会话 hint（其他类型可省略）",
        },
        side_effect="pure",
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        scale_class="small",
        tags=["生成文件", "下载资格", "保留语义", "文件管理"],
        failure_modes=["not_found", "unauthorized", "invalid_id"],
        capabilities=['generated_files_registry'],
    )
    async def check_download_eligibility_tool(
        file_id: str,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.generated_files.detail import (
            FileResolutionError,
            resolve_file_detail,
        )
        from app.core.async_runner import get_thread_async_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker

        origin_user, origin_token, _origin_session = _origin_context()
        actor_user = {"user_id": origin_user} if origin_user else {"user_id": None}
        factory = async_sessionmaker(bind=get_thread_async_engine(), expire_on_commit=False)
        async with factory() as db:
            try:
                detail = await resolve_file_detail(
                    db, str(file_id or ""), actor_user, origin_token,
                    session_hint=session_id or _origin_session)
            except FileResolutionError as exc:
                return {"status": "error", "error_type": exc.reason.upper(),
                        "error": "文件不存在或不可访问"}
            except Exception as exc:  # noqa: BLE001
                logger.warning("[generated-files-tool] eligibility failed: %s", exc)
                return {"status": "error", "error_type": "UNAVAILABLE",
                        "error": "资格查询暂不可用"}
        blockers: list[str] = []
        if not detail.capabilities.download:
            blockers.append("download_capability_absent")
        lifecycle_status = detail.lifecycle.status if detail.lifecycle else None
        if lifecycle_status in ("pending", "verifying"):
            blockers.append("not_ready")
        elif lifecycle_status in ("expired", "superseded", "stale"):
            blockers.append(f"lifecycle_{lifecycle_status}")
        elif lifecycle_status in ("failed", "cancelled"):
            blockers.append(f"terminal_{lifecycle_status}")
        elif lifecycle_status in ("corrupt", "unavailable"):
            blockers.append("bytes_missing")
        retention = _retention_note(detail.source, detail.provenance.kind if detail.provenance else "")
        evidence = detail.evidence
        return {
            "status": "success",
            "file_id": detail.id,
            "downloadable": bool(detail.capabilities.download) and not blockers,
            "blockers": blockers,
            "lifecycle": lifecycle_status,
            "verified_outcome": evidence.verified_outcome if evidence else None,
            "attestation": evidence.attestation if evidence else None,
            "size_bytes": evidence.size_bytes if evidence else None,
            "media_type": detail.media_type,
            "retention": retention,
            "hint": "实际下载由用户在交付面板或 REST 票据通道完成（本工具无凭据）",
        }


def _retention_note(source: Optional[str], provenance_kind: Optional[str]) -> dict:
    """逐权威保留/清理语义（refs-only 披露；不新增 GC 通道）。"""
    kind = str(provenance_kind or source or "").lower()
    if kind == "batch":
        return {
            "policy": "batch_staging",
            "note": "整包 staging 30min TTL + 容量帽 8；一次性兑换；未兑换包不入目录投影",
        }
    if kind in ("export", "atlas", "temporal"):
        return {
            "policy": "exports_dir",
            "note": "exports 目录策略（owner sidecar）+ ledger 生命周期；expired/superseded 如实投影，字节被清→unavailable",
        }
    if kind == "delivery":
        return {
            "policy": "delivery_receipt",
            "note": "receipt 生命周期 + staged 清理既有权威；stale→expired 如实投影",
        }
    return {
        "policy": "authority_managed",
        "note": "物理清理由既有权威执行（本工具面无删除/GC 通道）",
    }
