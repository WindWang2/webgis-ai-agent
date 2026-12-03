"""受控批量收取（GOAL-20261130-02 WP4；GOAL-20261201-04 WP5 深化）。

语义边界：
- 这是"收取已生成成果"的**传输组包**，不是 #2293 的可复现 GIS 工程包
  （无 manifest 依赖闭包/标准格式物化/复现证据 —— 那是 exchange 的职责）。
- 逐文件授权：每个 file_id 都过权威解析器（授权不过 = typed 拒绝，
  绝不整包放宽）；ZIP 成员只含授权通过的字节。
- **组展开**（GOAL-20261201-04）：group id（``delivery:{job}`` /
  ``atlas:{job}`` / ``temporal:{job}`` / ``batch:{job}``）在服务端展开为
  成员逐项解析 —— 成员授权逐项复核，缺字节/失败成员带 typed skip 原因，
  绝不暗中包含失败文件；同物理路径去重（多入口不重复计费/重复入包）。
- ZIP 用 **ZIP_STORED**（已压缩大文件不二次压缩）；成员名即展示名
  （各权威已保证无分隔符/穿越）；manifest.json 入包（file id/version/
  大小/sha256/来源/状态 —— 可独立对账）。
- 有界：文件数 ≤50（schema）、总字节 ≤2GiB（超限整体拒绝 + 逐项
  错误），staging 写系统临时目录、响应完成后清理；并发帽防止 worker
  被打包任务占满。
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.generated_files_schema import (
    BatchCollectionItem,
    BatchCollectionResponse,
)
from app.services.generated_files import detail as file_detail

#: 批量包总字节帽（超过 → 整体 422 + 超限成员逐项标注）。
MAX_BATCH_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
#: 单文件参与批量包的字节帽（超大文件请走单文件票据流式下载）。
MAX_BATCH_MEMBER_BYTES = 1 * 1024 * 1024 * 1024
#: 进行中的批量包进程帽（防 worker 被打包占满；其余 typed 429）。
_MAX_INFLIGHT = 2
#: 组展开后的成员总数帽（防一次收取把 1000-child 批次全部展开）。
MAX_EXPANDED_MEMBERS = 50

_inflight = asyncio.Semaphore(_MAX_INFLIGHT)

#: 允许的组 id 结构（group = 无成员后缀；成员 id 逐项解析）。
_GROUP_KINDS = ("delivery", "atlas", "temporal", "batch")


def is_group_file_id(file_id: str) -> bool:
    """结构判定（不解析资源）：``{kind}:{job}`` 且 rest 无成员后缀。"""
    if not isinstance(file_id, str) or ":" not in file_id:
        return False
    kind, rest = file_id.split(":", 1)
    if kind not in _GROUP_KINDS or not rest:
        return False
    if kind in ("delivery", "temporal"):
        return ":" not in rest
    # atlas/batch：job id 为数字（成员后缀为 :pdf/:manifest/:{idx}）。
    return rest.isdigit()


@dataclass
class _BatchResult:
    response: BatchCollectionResponse
    archive_path: Optional[Path] = None
    archive_name: Optional[str] = None
    #: 总量超限截断时显式标注（accepted 项存在但整包未产出 —— R1-A P2-7）。
    archive_omitted: bool = False


@dataclass
class _ResolvedMember:
    file_id: str
    entry_name: str
    path: Path
    size_bytes: int
    sha256: Optional[str] = None
    source: str = ""
    media_type: Optional[str] = None
    #: 不可变字节身份锚（GOAL-20261201-04 D1；manifest 对账用）。
    version: str = ""
    status: str = "ready"


def _entry_name(name: str, used: set[str]) -> str:
    """ZIP 成员名 = 展示名（权威已限字符）；``..`` 段中和（B F-12 纵深）
    + 控制字符/``:`` 归一（Windows 解压面/替代数据流）+ 重名追加序号。"""
    safe = "".join(
        "_" if (ord(ch) < 0x20 or ord(ch) == 0x7f or ch == ":") else ch
        for ch in str(name)
    )
    safe = (safe.replace("/", "_").replace("\\", "_")
            .replace("..", "_").strip(".") or "file")
    candidate = safe
    index = 1
    while candidate in used:
        stem, dot, ext = safe.rpartition(".")
        candidate = f"{stem or safe}_{index}{dot}{ext}" if dot else f"{safe}_{index}"
        index += 1
    used.add(candidate)
    return candidate


async def collect_batch(
    db: AsyncSession,
    file_ids: list[str],
    user: dict,
    owner_token: str | None,
    *,
    as_archive: bool = True,
    archive_name: Optional[str] = None,
    session_hint: Optional[str] = None,
) -> _BatchResult:
    accepted: list[BatchCollectionItem] = []
    rejected: list[BatchCollectionItem] = []
    members: list[_ResolvedMember] = []
    total = 0
    oversize_total = False
    #: 已收取物理路径去重（同资产多入口 → 单次入包，不重复计费）。
    seen_paths: set[str] = set()

    # 组展开（有界：外层 ≤50 输入，展开后成员总数再受 MAX_EXPANDED_MEMBERS
    # 帽）。队列按索引推进（R1 修复：旧守卫在 append 后立即退出，>约 99
    # 成员的组会整组静默丢弃）；超帽成员逐项 typed skip，绝不静默。
    # 队列元素 = (file_id, 会话 hint)。组成员继承组权威的会话锚
    # （temporal 等会话锚权威的成员解析需要 hint；组解析本身已过授权，
    # 成员解析仍逐项复核 owner 链 —— 不放宽）。
    queue: list[tuple[str, Optional[str]]] = [
        (fid, session_hint) for fid in file_ids[:50]
    ]
    queued_ids = {fid for fid, _ in queue}
    expanded_total = 0
    index = 0
    while index < len(queue):
        file_id, item_hint = queue[index]
        index += 1
        try:
            resolved = await file_detail.resolve_file_detail(
                db, file_id, user, owner_token, session_hint=item_hint)
        except file_detail.FileResolutionError:
            # R1-B F-5：统一枚举，不泄漏存在性/授权细分（明细仅日志面）。
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="not_available"))
            continue
        if is_group_file_id(file_id) and resolved.members:
            member_hint = resolved.provenance.session_id or item_hint
            room = max(0, MAX_EXPANDED_MEMBERS - expanded_total)
            for member in resolved.members[:room]:
                if member.id not in queued_ids:
                    queue.append((member.id, member_hint))
                    queued_ids.add(member.id)
                    expanded_total += 1
            for dropped in resolved.members[room:]:
                rejected.append(BatchCollectionItem(
                    file_id=dropped.id, ok=False, error="expansion_truncated"))
            continue
        path = resolved.path
        if path is None:
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="no_streamable_bytes"))
            continue
        if not resolved.capabilities.download:
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="not_downloadable"))
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="missing"))
            continue
        if str(Path(path).resolve()) in seen_paths:
            # 同物理资产已入包（多入口/组+成员混选）—— 去重，不重复计。
            continue
        if size > MAX_BATCH_MEMBER_BYTES:
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="member_too_large",
                size_bytes=size))
            continue
        if total + size > MAX_BATCH_TOTAL_BYTES:
            oversize_total = True
            rejected.append(BatchCollectionItem(
                file_id=file_id, ok=False, error="batch_total_exceeded",
                size_bytes=size))
            continue
        total += size
        seen_paths.add(str(Path(path).resolve()))
        version = file_detail.version_anchor_for(resolved.evidence)
        members.append(_ResolvedMember(
            file_id=file_id, entry_name=resolved.name, path=Path(path),
            size_bytes=size, sha256=resolved.evidence.sha256,
            source=resolved.source, media_type=resolved.media_type,
            version=version,
            status=(resolved.lifecycle.status.value
                    if resolved.lifecycle.status else "ready")))
        accepted.append(BatchCollectionItem(
            file_id=file_id, ok=True, size_bytes=size, version=version or None))

    if oversize_total:
        # R1-A P2-7：截断时 accepted 仍逐项 ok=true（单项资格真实），
        # 但 archive_omitted=True 显式披露"整包未产出"。
        return _BatchResult(response=BatchCollectionResponse(
            accepted=accepted, rejected=rejected, total_bytes=total,
            archive_omitted=True), archive_omitted=True)

    if not as_archive or not members:
        return _BatchResult(response=BatchCollectionResponse(
            accepted=accepted, rejected=rejected, total_bytes=total))

    async with _inflight:
        archive_path, archive_size = await asyncio.to_thread(
            _write_archive, members, archive_name, rejected)
    archive_id = uuid.uuid4().hex[:12]
    stem = (archive_name or "collected-files").strip() or "collected-files"
    stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)[:80]
    archive_file = f"batch_{archive_id}_{stem}.zip"
    return _BatchResult(
        response=BatchCollectionResponse(
            accepted=accepted, rejected=rejected, total_bytes=total + archive_size),
        archive_path=archive_path,
        archive_name=archive_file,
    )


def _write_archive(
    members: list[_ResolvedMember], archive_name: Optional[str],
    rejected: Optional[list[BatchCollectionItem]] = None,
) -> tuple[Path, int]:
    """ZIP_STORED 组包（成员逐个流式写入，不整载内存）+ manifest。

    manifest 同时记录 **skipped**（未入包成员及 typed 原因，含组展开
    截断）—— 收件方可独立对账"哪些没进来、为什么"（R1 P2）。
    """
    handle = tempfile.NamedTemporaryFile(prefix="wg-batch-", suffix=".zip", delete=False)
    handle.close()
    archive = Path(handle.name)
    used: set[str] = set()
    manifest_entries = []
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zf:
        for member in members:
            entry = _entry_name(member.entry_name, used)
            zf.write(member.path, arcname=entry)
            manifest_entries.append({
                "file_id": member.file_id, "entry": entry,
                "bytes": member.size_bytes, "sha256": member.sha256,
                "version": member.version or None,
                "status": member.status,
                "source": member.source, "media_type": member.media_type,
            })
        manifest = {
            "kind": "webgis-batch-collection",
            "note": "收集已生成成果的传输包（非 #2293 可复现工程包）",
            "members": manifest_entries,
            "total_members": len(manifest_entries),
            "skipped": [
                {"file_id": item.file_id, "error": item.error}
                for item in (rejected or [])
            ],
            "total_skipped": len(rejected or []),
        }
        zf.writestr("manifest.json", json.dumps(
            manifest, ensure_ascii=False, indent=1))
    return archive, archive.stat().st_size
