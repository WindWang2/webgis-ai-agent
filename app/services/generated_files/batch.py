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
  错误），staging 原子发布到 ``DATA_DIR/batch_collections``（生产部署
  与 exports/delivery 同一共享卷，冷进程/其他 API 副本可兑换）、兑换
  原子认领后清理；并发帽防止 worker 被打包任务占满。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import tempfile
import time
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

logger = logging.getLogger(__name__)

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

# ── 整包共享 staging（F-20：票据自包含，不依赖单进程登记）────────────
#
# 生产部署已把 DATA_DIR 放在 api/celery 共享卷（compose `webgis_data`、
# k8s RWX `webgis-uploads-pvc`）。整包文件名本身是服务端生成的随机安全
# basename；HMAC 票据覆盖该 basename 与 size/version 锚。兑换端只做严格
# 形态校验后在专用目录内派生路径 —— query 永远不作为路径片段直接拼接。
_BATCH_ARCHIVE_DIRNAME = "batch_collections"
_BATCH_ARCHIVE_ID_HEX = 32          # uuid4 hex：128-bit 碰撞/占位阻力
_BATCH_ARCHIVE_STEM_MAX_BYTES = 80  # Linux 255-byte basename 预算内
_BATCH_ARCHIVE_TTL_S = 30 * 60
_BATCH_ARCHIVE_MAX = 8
_HEX_DIGITS = frozenset("0123456789abcdef")


def batch_archive_root() -> Path:
    """整包 staging 根（DATA_DIR 共享存储语义；不在这里 mkdir）。"""
    from app.core.config import settings

    return Path(str(settings.DATA_DIR or "./data")).expanduser() / _BATCH_ARCHIVE_DIRNAME


def _utf8_cap(text: str, max_bytes: int) -> str:
    """UTF-8 字节帽（不在码点中间截断）。"""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def new_batch_archive_name(archive_name: Optional[str]) -> str:
    """生成服务端随机整包 basename（保留经净化的用户展示 stem）。

    只允许 ASCII ``-_`` 与 Unicode alphanumeric（与既有生成器同一字符
    族）；路径分隔符、点号、控制字符天然不在该字符族内。stem 按 UTF-8
    字节截断，避免 Unicode 名称越过文件系统 255-byte basename 上限。
    """
    stem = (archive_name or "collected-files").strip() or "collected-files"
    stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)
    stem = _utf8_cap(stem, _BATCH_ARCHIVE_STEM_MAX_BYTES) or "collected-files"
    return f"batch_{uuid.uuid4().hex}_{stem}.zip"


def valid_batch_archive_name(name: object) -> bool:
    """严格校验本服务生成的整包 basename（防任意路径兑换）。

    这不是"可用性启发"，而是兑换端的路径边界：只有结构完全等于
    ``batch_<32hex>_<safe-stem>.zip`` 的 basename 才可能被派生到
    staging 根；即使签名密钥之外的 query 被任意篡改，也不能穿越目录、
    追加后缀或指向其他文件。
    """
    if not isinstance(name, str) or len(name) > 160:
        return False
    if not name.startswith("batch_") or not name.endswith(".zip"):
        return False
    if Path(name).name != name:
        return False
    body = name[len("batch_"):-len(".zip")]
    archive_id, sep, stem = body.partition("_")
    if not sep or len(archive_id) != _BATCH_ARCHIVE_ID_HEX:
        return False
    if not archive_id or any(c not in _HEX_DIGITS for c in archive_id):
        return False
    if not stem or len(stem.encode("utf-8")) > _BATCH_ARCHIVE_STEM_MAX_BYTES:
        return False
    return all(c.isalnum() or c in "-_" for c in stem)


def batch_archive_path(name: str) -> Optional[Path]:
    """安全 basename → staging 内绝对路径；畸形输入 → None。"""
    if not valid_batch_archive_name(name):
        return None
    try:
        # 先 resolve 根，再拼 basename；绝不能 resolve 拼好的候选（否则
        # 若候选本身是 symlink，会把路径边界解析到目标文件上）。
        root = batch_archive_root().resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    return root / name


def _transient_batch_name(name: str) -> bool:
    """识别我方隐藏 tmp/claim 文件（清扫器边界；不接受陌生文件）。"""
    if not name.startswith(".batch_"):
        return False
    body = name[1:]
    for marker in (".tmp-", ".claim-"):
        base, sep, suffix = body.partition(marker)
        if sep and suffix and valid_batch_archive_name(base):
            return True
    return False


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError as exc:
        # 多副本并发清扫/兑换时文件可能已被另一个赢家删除；这不是可授权性
        # 信号，但必须留下可观测证据，不能裸吞磁盘或 NFS 异常。
        logger.debug("batch archive unlink skipped path=%s error=%s", path, exc)


def sweep_batch_archives(*, protect: Optional[str] = None) -> None:
    """有界清扫共享 staging（best-effort、多副本安全）。

    - final 包：mtime 超 TTL 删除；数量超过 ``_BATCH_ARCHIVE_MAX`` 时按
      最旧先删。``protect`` 用于刚铸票的包 —— 容量清理绝不把本次响应
      即将交付的 URL 变成结构性死票。
    - 隐藏 tmp/claim 文件：只按同款文件名结构识别并在 TTL 后清理；
      目录取证/写盘崩溃不会把半成品当成可兑换 ZIP。
    并发副本同时清扫时 unlink 幂等；容量帽是磁盘爆炸半径控制，不是
    授权真相（授权完全由 HMAC 票据与原子 claim 承担）。
    """
    root = batch_archive_root()
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    now = time.time()
    active: list[tuple[float, Path]] = []
    protected: tuple[float, Path] | None = None
    for path in entries:
        name = path.name
        is_final = valid_batch_archive_name(name)
        if not is_final and not _transient_batch_name(name):
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if now - info.st_mtime > _BATCH_ARCHIVE_TTL_S:
            _unlink_quiet(path)
            continue
        if not is_final:
            continue
        item = (info.st_mtime, path)
        if protect and name == protect:
            protected = item
        else:
            active.append(item)
    active.sort(key=lambda item: item[0])
    capacity = _BATCH_ARCHIVE_MAX - (1 if protected is not None else 0)
    while len(active) > max(0, capacity):
        _, victim = active.pop(0)
        _unlink_quiet(victim)


def claim_batch_archive(name: str) -> Optional[Path]:
    """原子认领待兑换整包：final 名 → 本进程持有的隐藏 claim 名。

    ``rename(2)`` 在目录内原子生效：多副本/多进程同时兑换同一票据时
    只有一个能取得字节；失败者看到与"已兑换/已清理"相同的 404。成功
    后文件仍按票据 size/version 复核，再交给响应层流式发送并删除。
    """
    final = batch_archive_path(name)
    if final is None:
        return None
    try:
        info = os.lstat(final)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    claimed = final.with_name(f".{final.name}.claim-{uuid.uuid4().hex}")
    try:
        os.rename(final, claimed)
    except OSError:
        return None
    try:
        claimed_info = os.lstat(claimed)
    except OSError:
        return None
    if not stat.S_ISREG(claimed_info.st_mode):
        _unlink_quiet(claimed)
        return None
    return claimed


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
    """受控批量收取入口。

    F235：解析/哈希/组包整段都在有界 ``_inflight`` 信号量内执行（超预算
    早退路径同样受并发帽约束）；解析阶段只取 stat 级证据，预算通过后才
    对成员按需补全深度摘要，避免 50×64MB 哈希先于大小预算发生。
    """
    async with _inflight:
        return await _collect_batch_locked(
            db, file_ids, user, owner_token,
            as_archive=as_archive, archive_name=archive_name,
            session_hint=session_hint,
        )


async def _collect_batch_locked(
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
                db, file_id, user, owner_token, session_hint=item_hint,
                stat_only=True)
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
        # 预算/信号量已通过 → 才做预算内深度摘要（stat_only 解析阶段未哈希）。
        evidence = resolved.evidence
        if evidence.sha256 is None:
            evidence = await asyncio.to_thread(
                file_detail.deep_evidence_for_path, Path(path))
        version = file_detail.version_anchor_for(evidence)
        members.append(_ResolvedMember(
            file_id=file_id, entry_name=resolved.name, path=Path(path),
            size_bytes=size, sha256=evidence.sha256,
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

    archive_file = new_batch_archive_name(archive_name)
    destination = batch_archive_path(archive_file)
    if destination is None:
        # 生成器与校验器同字符族；走到这里代表内部契约被破坏，fail-closed。
        raise RuntimeError("failed to allocate safe batch archive path")
    archive_path, archive_size = await asyncio.to_thread(
        _write_archive, members, rejected, destination)
    return _BatchResult(
        response=BatchCollectionResponse(
            accepted=accepted, rejected=rejected, total_bytes=total + archive_size),
        archive_path=archive_path,
        archive_name=archive_file,
    )


def _write_archive(
    members: list[_ResolvedMember],
    rejected: Optional[list[BatchCollectionItem]],
    destination: Path,
) -> tuple[Path, int]:
    """ZIP_STORED 组包（成员逐个流式写入，不整载内存）+ manifest。

    manifest 同时记录 **skipped**（未入包成员及 typed 原因，含组展开
    截断）—— 收件方可独立对账"哪些没进来、为什么"（R1 P2）。写入在
    目标目录的隐藏 tmp 文件中完成，``os.replace`` 原子发布 final 名：
    冷进程/其他副本只会看到完整 ZIP 或看不到，绝不会兑换半截包。
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.tmp-", dir=destination.parent, delete=False)
    handle.close()
    tmp = Path(handle.name)
    used: set[str] = set()
    manifest_entries = []
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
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
        os.replace(tmp, destination)
    except Exception:
        _unlink_quiet(tmp)
        raise
    return destination, destination.stat().st_size
