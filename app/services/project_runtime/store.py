"""ProjectRuntimeStore —— 项目域 runtime snapshot 存储（ADR-0226 §6/§7）。

- 家：``DATA_DIR/workspaces/<project_id>/runtime-snapshots/``（项目域，
  在 mapspec 会话清扫的 ``workspaces`` 白名单之下 —— 不随会话 TTL 蒸发）；
- 原子写（tmp + replace）：快照要么完整落盘，要么不存在 —— 绝无半成品；
- 有界保留（每项目 ≤25，最旧先删，镜像 workspace snapshot 的 cap 纪律）；
- resume lease：同 snapshot 并发 resume 的第二请求 fail-fast（诚实冲突，
  绝不 last-write-wins）；
- schema fail-closed：读路径遇到更新 schema_version 的 manifest 返回
  ``unsupported_schema``（原样数据带回给 validation 层判定，不投机升级）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.services.project_runtime.contract import (
    RUNTIME_SNAPSHOT_SCHEMA_VERSION,
    ProjectRuntimeSnapshotV1,
)
from app.services.project_runtime.lease_file import acquire_lease_fd, reclaim_lease_file

logger = logging.getLogger(__name__)

#: 每项目 runtime snapshot 保留上限（runtime snapshot 语义上重于 workspace
#: snapshot —— 每个都承诺一个可验证恢复面；25 与 workspace 50 相比更保守）。
MAX_RUNTIME_SNAPSHOTS_PER_PROJECT = 25

#: resume lease 文件名后缀（``<snapshot>.json`` + 本后缀）。
_RESUME_LEASE_SUFFIX = ".resume-lease"

#: manifest 已被 cap 轮转掉的 lease，超过这个时长且此刻无人持有才回收
#: （F398 follow-up）。
RESUME_LEASE_STALE_S = 3600.0

#: project/snapshot id 白名单（与 workspace snapshot 同款 charset 纪律）。
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SNAPSHOT_ID_RE = re.compile(r"^prs-[A-Za-z0-9_-]{1,64}$")


def _schema_version_of(data: Dict[str, Any]) -> Optional[int]:
    """Parse schema_version. Non-integers are corrupt rows, not HTTP 500s."""
    try:
        return int(data.get("schema_version") or 1)
    except (TypeError, ValueError):
        return None

#: resume lease TTL（同 snapshot 并发 resume 的 fail-fast 窗口）。
RESUME_LEASE_TTL_SECONDS = 300


def validate_project_id(project_id: str) -> bool:
    return bool(_PROJECT_ID_RE.match(project_id or ""))


def validate_snapshot_id(snapshot_id: str) -> bool:
    return bool(_SNAPSHOT_ID_RE.match(snapshot_id or ""))


def runtime_snapshots_dir(project_id: str) -> Optional[Path]:
    if not validate_project_id(project_id):
        return None
    from app.services.workspace.snapshot import workspaces_root

    return workspaces_root() / project_id / "runtime-snapshots"


def _snapshot_path(project_id: str, snapshot_id: str) -> Optional[Path]:
    if not validate_project_id(project_id) or not validate_snapshot_id(snapshot_id):
        return None
    directory = runtime_snapshots_dir(project_id)
    if directory is None:
        return None
    return directory / f"{snapshot_id}.json"


class UnsupportedSnapshotSchema(Exception):
    """manifest 的 schema_version 超出本进程可理解范围（fail-closed）。

    携带原始 dict 供 validation 层产出诚实的 unsupported_schema 报告 ——
    读路径绝不投机升级或丢弃字段。
    """

    def __init__(self, raw: Dict[str, Any], schema_version: Any) -> None:
        super().__init__(
            f"runtime snapshot schema_version={schema_version!r} unsupported "
            f"(supported: <= {RUNTIME_SNAPSHOT_SCHEMA_VERSION})"
        )
        self.raw = raw
        self.schema_version = schema_version


def _atomic_write_json_sync(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            logger.debug("[RuntimeSnapshot] tmp manifest cleanup failed: %s", tmp)
        raise


def _read_json_sync(path: Path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


class ProjectRuntimeStore:
    """runtime snapshot 的落盘 / 读取 / 清单 / 删除 / lease 原语。"""

    def __init__(self) -> None:
        self._lease_fds: dict[str, int] = {}
        self._lease_guard = threading.Lock()

    async def save(self, snapshot: ProjectRuntimeSnapshotV1) -> bool:
        """原子写 manifest（要么完整，要么不存在）。"""
        path = _snapshot_path(snapshot.project_id, snapshot.snapshot_id)
        if path is None:
            return False
        try:
            await asyncio.to_thread(
                _atomic_write_json_sync, path, snapshot.model_dump(mode="json")
            )
        except OSError as e:
            logger.warning(
                "[RuntimeSnapshot] disk write failed project=%s: %s",
                snapshot.project_id, e,
            )
            return False
        await self._enforce_cap(snapshot.project_id)
        return True

    async def _enforce_cap(self, project_id: str) -> None:
        directory = runtime_snapshots_dir(project_id)
        if directory is None:
            return

        def _cap() -> None:
            if not directory.is_dir():
                return
            now = time.time()
            for tmp in directory.glob("*.tmp-*"):
                try:
                    if now - tmp.stat().st_mtime > 3600:
                        tmp.unlink()
                except OSError:
                    continue
            files = sorted(
                directory.glob("prs-*.json"), key=lambda p: p.stat().st_mtime
            )
            overflow = len(files) - MAX_RUNTIME_SNAPSHOTS_PER_PROJECT
            for f in files[: max(0, overflow)]:
                try:
                    f.unlink()
                except OSError:
                    continue
            # F398 follow-up：release 不再 unlink lease（防同路径双持有者），而
            # lease 按 snapshot 逐个生成 → manifest 被 cap 轮转掉之后它的
            # ``.resume-lease`` 就是孤儿，不回收目录只增不减。只回收「manifest
            # 已不存在、mtime 超过 1h 且此刻无人持有」的：回收方全程持锁并核对
            # inode（lease_file.reclaim_lease_file），在途 resume 的令牌绝不会被删。
            for lease in directory.glob(f"prs-*{_RESUME_LEASE_SUFFIX}"):
                if (directory / lease.name[: -len(_RESUME_LEASE_SUFFIX)]).exists():
                    continue
                try:
                    if now - lease.stat().st_mtime <= RESUME_LEASE_STALE_S:
                        continue
                except OSError:
                    continue
                reclaim_lease_file(str(lease))

        try:
            await asyncio.to_thread(_cap)
        except OSError:
            logger.debug(
                "[RuntimeSnapshot] retention cap sweep failed project=%s",
                project_id, exc_info=True,
            )

    def _load_raw(self, project_id: str, snapshot_id: str) -> Optional[dict]:
        path = _snapshot_path(project_id, snapshot_id)
        if path is None or not path.is_file():
            return None
        return _read_json_sync(path)

    def load(
        self, project_id: str, snapshot_id: str
    ) -> Optional[ProjectRuntimeSnapshotV1]:
        """读取 + schema 校验（fail-closed：更新版本抛 UnsupportedSnapshotSchema）。"""
        raw = self._load_raw(project_id, snapshot_id)
        if raw is None:
            return None
        version = raw.get("schema_version")
        try:
            version_int = int(version)
        except (TypeError, ValueError):
            version_int = -1
        if version_int > RUNTIME_SNAPSHOT_SCHEMA_VERSION:
            raise UnsupportedSnapshotSchema(raw, version)
        try:
            return ProjectRuntimeSnapshotV1.model_validate(raw)
        except Exception:  # noqa: BLE001 — 损坏/字段漂移按不存在处理（诚实）
            logger.warning(
                "[RuntimeSnapshot] manifest invalid project=%s snapshot=%s",
                project_id, snapshot_id,
            )
            return None

    async def list_snapshots(
        self, project_id: str
    ) -> List[Dict[str, Any]]:
        """有界清单（最旧 → 最新；≤25；摘要字段，不解析重载入模型）。"""

        def _list() -> List[Dict[str, Any]]:
            directory = runtime_snapshots_dir(project_id)
            if directory is None or not directory.is_dir():
                return []
            out: List[Dict[str, Any]] = []
            for f in sorted(
                directory.glob("prs-*.json"), key=lambda p: p.stat().st_mtime
            ):
                data = _read_json_sync(f)
                if not isinstance(data, dict):
                    continue
                schema_version = _schema_version_of(data)
                if schema_version is None:
                    continue
                out.append({
                    "snapshot_id": str(data.get("snapshot_id") or f.stem),
                    "label": str(data.get("label") or ""),
                    "created_at": data.get("created_at"),
                    "freeze_reason": str(data.get("freeze_reason") or ""),
                    "session_id": str(data.get("session_id") or ""),
                    "sources": len(data.get("source_bindings") or []),
                    "datasets": len(data.get("datasets") or []),
                    "schema_version": schema_version,
                    "workspace_snapshot_id": str(
                        data.get("workspace_snapshot_id") or ""),
                })
            return out[:MAX_RUNTIME_SNAPSHOTS_PER_PROJECT]

        try:
            return await asyncio.to_thread(_list)
        except OSError:
            return []

    async def delete(
        self, project_id: str, snapshot_id: str, *, owner_id: str = "", allow_legacy_owner: bool = False
    ) -> Optional[Dict[str, Any]]:
        """定点删除（仅 unlink manifest；blob 归 artifact lifecycle GC 引用计数）。"""
        path = _snapshot_path(project_id, snapshot_id)
        if path is None or not path.is_file():
            return None
        raw = _read_json_sync(path) or {}
        created_by = str(raw.get("created_by") or "")
        # 非本人创建：拒绝（不删别人的项目资产；路由侧已做项目鉴权，
        # 此处是服务侧第二道守卫，与 workspace snapshot delete 同款）。
        if (created_by and (not owner_id or created_by != str(owner_id))) or (not created_by and not allow_legacy_owner):
            return None
        try:
            await asyncio.to_thread(path.unlink)
        except OSError:
            return None
        return {
            "snapshot_id": snapshot_id,
            "deleted": True,
            "durable_pointers": sum(
                1 for b in (raw.get("source_bindings") or [])
                if isinstance(b, dict) and b.get("durable_pointer")
            ),
        }

    # ── resume lease（并发 resume fail-fast）────────────────────────────

    def _lease_path(self, project_id: str, snapshot_id: str) -> Optional[Path]:
        path = _snapshot_path(project_id, snapshot_id)
        return path.with_name(path.name + _RESUME_LEASE_SUFFIX) if path else None

    def acquire_resume_lease(
        self, project_id: str, snapshot_id: str
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Kernel-owned nonblocking lease; process death releases ownership."""
        lease = self._lease_path(project_id, snapshot_id)
        if lease is None:
            return False, {"reason": "invalid ids"}
        try:
            import fcntl  # noqa: F401 -- 平台可用性探测：无 fcntl 时先于 mkdir 返回
        except ImportError:
            return False, {"reason": "advisory file locks unavailable"}
        lease.parent.mkdir(parents=True, exist_ok=True)
        # F398 follow-up：flock 成功后复核 inode（lease_file.acquire_lease_fd）——
        # 与 cap 扫描的孤儿 lease 回收配套，否则回收会重新制造同路径双持有者。
        fd = acquire_lease_fd(str(lease))
        if fd is None:
            return False, {"reason": "resume already running", **(_read_json_sync(lease) or {})}
        try:
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"pid": os.getpid(), "acquired_at": time.time()}).encode())
            with self._lease_guard:
                self._lease_fds[str(lease)] = fd
        except BaseException:
            os.close(fd)
            raise
        return True, None

    def release_resume_lease(self, project_id: str, snapshot_id: str) -> None:
        lease = self._lease_path(project_id, snapshot_id)
        if lease is None:
            return
        with self._lease_guard:
            fd = self._lease_fds.pop(str(lease), None)
        if fd is not None:
            # F398：绝不 unlink 锁文件 —— 否则他进程 open(O_CREAT) 会在旧 inode
            # 仍持锁时于同名路径创建新 inode 并加锁成功（双持有者窗口）。
            # 只解锁 + close，锁文件常驻（进程死亡由内核释放 flock）。
            try:
                import fcntl as _fcntl
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            except Exception:
                pass
            os.close(fd)



_store: Optional[ProjectRuntimeStore] = None


def get_project_runtime_store() -> ProjectRuntimeStore:
    global _store
    if _store is None:
        _store = ProjectRuntimeStore()
    return _store


def reset_project_runtime_store() -> None:
    global _store
    _store = None
