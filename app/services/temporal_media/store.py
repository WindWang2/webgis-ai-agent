"""G35 状态仓库：owner 隔离、原子写、有界帧缓存、授权发布。

复用既有事实源：``export_paths.exports_root()``（DATA_DIR/exports 唯一真相）、
``map._persist_export_file / _set_export_owner``、``core.signing.sign_path``。
本模块不建新队列/版本库/Agent loop；只保存本领域计划、阶段投影与成果引用。
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from app.lib.runtime.file_lock import exclusive_file_lock

from .contracts import (
    MAX_FRAME_CACHE_BYTES, MAX_FRAME_CACHE_ENTRIES, MAX_MANIFEST_CHARS,
    TemporalMediaError,
)

_TERMINAL = frozenset(("completed", "cancelled", "failed"))
_PREVIEW_TTL_SECONDS = 24 * 60 * 60
_MAX_PREVIEW_ENTRIES = 64
#: Serializes submit decisions for one (principal, plan_hash) across threads.
_SUBMIT_THREAD_LOCK = threading.Lock()


def owner_key(principal: str) -> str:
    """owner 作用域目录（不可逆摘要，避免路径穿越与跨 owner 缓存命中）。"""
    return hashlib.sha256(str(principal).encode("utf-8")).hexdigest()[:24]


def media_root() -> Path:
    from app.services.export_paths import ensure_exports_root
    return ensure_exports_root() / "temporal_media"


def job_dir(principal: str, job_id: str) -> Path:
    safe = "".join(c for c in str(job_id) if c.isalnum() or c in "-_")[:64]
    if not safe:
        raise TemporalMediaError("INVALID_JOB_ID", "invalid job id", status_code=422)
    return media_root() / owner_key(principal) / safe


@contextmanager
def submit_lock(principal: str, plan_hash: str) -> Iterator[None]:
    """Serialize the check-create-dispatch-register submit transaction.

    Two concurrent submits of the same frozen plan (e.g. double click / Pi
    retry across uvicorn workers) must not race on the deterministic attempt
    job id: without this lock B can observe A's freshly written
    ``pending + durable_job_id=None`` state, mark it failed and dispatch
    attempt+1 while A still dispatches attempt 0 (duplicate execution, attempt
    0 permanently failed). The lock is a sidecar file under the owner's media
    directory, held across the whole transaction.
    """
    root = media_root() / owner_key(principal)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / f".submit-{str(plan_hash)[:16]}.lock"
    with _SUBMIT_THREAD_LOCK:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            with exclusive_file_lock(fd):
                yield
        finally:
            os.close(fd)


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_json(path: Path, payload: Dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str).encode("utf-8")
    _atomic_bytes(path, data)


def read_json(path: Path, *, max_bytes: int = MAX_MANIFEST_CHARS) -> Dict[str, Any]:
    if not path.is_file() or path.stat().st_size > max_bytes:
        raise TemporalMediaError(
            "STATE_UNAVAILABLE", "owned media state record is missing or oversized",
            status_code=404)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TemporalMediaError("STATE_CORRUPT", "media state record is corrupt",
                                 status_code=500)
    return payload


def save_plan(principal: str, job_id: str, plan: Dict[str, Any]) -> None:
    atomic_json(job_dir(principal, job_id) / "plan.json", plan)


def load_plan(principal: str, job_id: str) -> Dict[str, Any]:
    return read_json(job_dir(principal, job_id) / "plan.json",
                     max_bytes=16 * 1024 * 1024)


def _prune_previews(principal: str) -> None:
    root = media_root() / owner_key(principal)
    if not root.is_dir():
        return
    now = time.time()
    entries: List[Tuple[float, Path]] = []
    for directory in root.glob("preview_*"):
        try:
            modified = (directory / "plan.json").stat().st_mtime
        except OSError:
            continue
        if now - modified > _PREVIEW_TTL_SECONDS:
            shutil.rmtree(directory, ignore_errors=True)
        else:
            entries.append((modified, directory))
    entries.sort(key=lambda item: item[0])
    overflow = max(0, len(entries) - _MAX_PREVIEW_ENTRIES)
    for _, directory in entries:
        if overflow <= 0:
            break
        shutil.rmtree(directory, ignore_errors=True)
        overflow -= 1


def save_preview(principal: str, plan: Dict[str, Any]) -> str:
    """owner 作用域的预览计划句柄（16 位短 ref → 完整冻结计划）。"""
    ref = str(plan["plan_hash"])[:16]
    atomic_json(job_dir(principal, "preview_" + ref) / "plan.json", plan)
    _prune_previews(principal)
    return ref


def resolve_preview(principal: str, ref: str) -> Dict[str, Any]:
    if len(ref) != 16 or not all(c in "0123456789abcdef" for c in ref):
        raise TemporalMediaError("PLAN_VERSION_MISMATCH",
                                 "unknown preview plan_ref", status_code=409)
    try:
        plan_path = job_dir(principal, "preview_" + ref) / "plan.json"
        if time.time() - plan_path.stat().st_mtime > _PREVIEW_TTL_SECONDS:
            raise TemporalMediaError(
                "STATE_UNAVAILABLE", "preview plan_ref has expired", status_code=404)
        plan = load_plan(principal, "preview_" + ref)
    except (TemporalMediaError, OSError) as exc:
        raise TemporalMediaError("PLAN_VERSION_MISMATCH",
                                 "unknown or expired preview plan_ref",
                                 status_code=409) from exc
    if str(plan.get("plan_hash"))[:16] != ref:
        raise TemporalMediaError("PLAN_VERSION_MISMATCH",
                                 "preview plan_ref fingerprint mismatch",
                                 status_code=409)
    return plan


def initial_state(principal: str, job_id: str, plan: Dict[str, Any],
                  durable_job_id: Optional[str] = None) -> Dict[str, Any]:
    return {
        "schema_version": "temporal_media_state.v1",
        "job_id": str(job_id),
        "owner_key": owner_key(principal),
        "durable_job_id": durable_job_id,
        "plan_hash": plan["plan_hash"],
        "status": "pending",
        "phase": "queued",
        "created_at": time.time(),
        "progress": None,
        "message": "媒体任务已登记，等待 worker 认领",
        "version": 1,
        "attempt": 0,
        "current_frame": 0,
        "total_frames": int(plan["resource_estimate"]["unique_digital_frames"]),
        "rendered_frames": 0,
        "cache_hits": 0,
        "encoded_frames": 0,
        "artifacts": {},
        "error": None,
        "cancel_requested": False,
    }


def save_state(principal: str, job_id: str, state: Dict[str, Any]) -> None:
    atomic_json(job_dir(principal, job_id) / "state.json", state)


def load_state(principal: str, job_id: str) -> Dict[str, Any]:
    state = read_json(job_dir(principal, job_id) / "state.json")
    if str(state.get("job_id") or "") != str(job_id):
        raise TemporalMediaError("STATE_CORRUPT",
                                 "media state record does not belong to this job id",
                                 status_code=500)
    return state


def update_state(principal: str, job_id: str,
                 mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    """跨进程文件锁下的读-改-写；终态字段整体保护 + 版本单调 CAS。

    uvicorn（取消）与 Celery worker（finalize）是不同进程，纯内存 CAS 会
    出现「两者都读到 running，最后落盘者胜」的竞态。用 state.lock 的跨进程
    排他锁（POSIX flock / Windows msvcrt）把读-改-写收口为一次临界区；终态
    一旦成立，迟到成功/进度/成果一律整体回退，而不是只回退 status。
    """
    directory = job_dir(principal, job_id)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "state.lock").open("a+b") as lock_file:
        with exclusive_file_lock(lock_file.fileno()):
            state = load_state(principal, job_id)
            before = dict(state)
            mutator(state)
            if before.get("status") in _TERMINAL:
                # 终态不可被任何迟到写入改写（含 artifacts/phase/progress）。
                for key in ("status", "phase", "progress", "artifacts",
                            "verification", "error", "message",
                            "rendered_frames", "encoded_frames",
                            "cache_hits", "current_frame", "total_frames"):
                    state[key] = before.get(key)
                state["cancel_requested"] = bool(before.get("cancel_requested"))
            state["version"] = int(before.get("version") or 0) + 1
            save_state(principal, job_id, state)
            return state


def request_cancel(principal: str, job_id: str) -> Dict[str, Any]:
    def mutate(state: Dict[str, Any]) -> None:
        if state.get("status") in ("completed",):
            return
        state["cancel_requested"] = True
        if state.get("status") in ("pending", "running"):
            state["status"] = "cancelled"
            state["phase"] = "cancelled"
            state["message"] = "用户取消：后续帧与编码停止，迟到成功不得覆盖"
    return update_state(principal, job_id, mutate)


def is_cancelled(principal: str, job_id: str) -> bool:
    try:
        state = load_state(principal, job_id)
    except TemporalMediaError:
        return False
    return bool(state.get("cancel_requested")) or state.get("status") == "cancelled"


# ── 有界数字帧缓存（条目 + 字节双上限；只复用同指纹且可解码的帧）─────────
def cache_dir(principal: str) -> Path:
    return media_root() / "_frame_cache" / owner_key(principal)


def frame_key(plan: Dict[str, Any], segment: Dict[str, Any]) -> str:
    """owner + 计划 + 源 + frame + renderer 指纹共同决定缓存身份。"""
    fp = plan["frozen_fingerprints"]
    parts = [
        owner_key(plan["owner"]),
        plan["plan_hash"],
        fp["document"], fp["temporal"], fp["style"], fp["viewport"],
        str(fp["renderer"]), str(fp["font"]),
        str(plan["canvas"]["width"]), str(plan["canvas"]["height"]),
        segment["window"]["start"], segment["window"]["end"],
        segment["time_label"], str(segment["held_from"]), segment["kind"],
        str(plan["format"]),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:40]


def cached_frame(principal: str, key: str) -> Optional[Tuple[Path, Dict[str, Any]]]:
    """缓存命中必须可读取且 checksum 正确，否则视为未命中。"""
    from .freeze import sha256_bytes

    base = cache_dir(principal) / key
    png, meta = base.with_suffix(".png"), base.with_suffix(".json")
    if not png.is_file() or not meta.is_file():
        return None
    try:
        evidence = read_json(meta, max_bytes=256 * 1024)
        data = png.read_bytes()
    except (OSError, TemporalMediaError):
        return None
    if "sha256:" + sha256_bytes(data) != evidence.get("png_sha256"):
        return None
    from PIL import Image
    import io
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            if list(im.size) != list(evidence.get("size") or []):
                return None
    except Exception:  # noqa: BLE001 — 损坏帧一律不复用
        return None
    return png, evidence


def put_cached_frame(principal: str, key: str, png_bytes: bytes,
                     evidence: Dict[str, Any]) -> Path:
    base = cache_dir(principal) / key
    _atomic_bytes(base.with_suffix(".png"), png_bytes)
    atomic_json(base.with_suffix(".json"), evidence)
    _evict(cache_dir(principal))
    return base.with_suffix(".png")


def _evict(root: Path) -> None:
    if not root.is_dir():
        return
    def _sidecars(path: Path) -> List[Path]:
        return [path, path.with_suffix(".json"), path.with_suffix(".svg")]

    def _bytes(path: Path) -> int:
        return sum(p.stat().st_size for p in _sidecars(path) if p.is_file())

    entries = sorted((p for p in root.glob("*.png") if p.is_file()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    total = sum(_bytes(p) for p in entries)
    for path in entries[MAX_FRAME_CACHE_ENTRIES:]:
        total -= _bytes(path)
        for side in _sidecars(path):
            side.unlink(missing_ok=True)
    if total > MAX_FRAME_CACHE_BYTES:
        for path in reversed(entries[:MAX_FRAME_CACHE_ENTRIES]):
            if total <= MAX_FRAME_CACHE_BYTES:
                break
            total -= _bytes(path)
            for side in _sidecars(path):
                side.unlink(missing_ok=True)


def _signed_export_url(filename: str, principal: str) -> str:
    from app.core.signing import sign_path

    path = f"/api/v1/export/download/{filename}"
    exp, sig = sign_path(path, ttl_seconds=3600, principal=principal)
    return f"{path}?exp={exp}&sig={sig}"


def stage_export_bytes(filename: str, data: bytes, ext: str,
                       principal: str) -> Dict[str, Any]:
    """Write artifact bytes to a hidden staging file inside the exports root.

    The final filename/owner receipt only appears on
    :func:`commit_staged_exports`; until then nothing is downloadable and a
    cancelled/failed publish can roll back without leaving orphaned exports.
    """
    from app.services import export_paths

    root = Path(export_paths.ensure_exports_root())
    root.mkdir(parents=True, exist_ok=True)
    staged_name = f".staging-{uuid.uuid4().hex}-{filename}"
    staged_path = root / staged_name
    tmp = root / f".{staged_name}.{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, staged_path)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        "filename": filename,
        "staged_path": str(staged_path),
        "ext": ext,
        "principal": principal,
        "bytes": len(data),
        "url": _signed_export_url(filename, principal),
    }


def commit_staged_exports(staged: List[Dict[str, Any]]) -> None:
    """Publish staged files (rename into place + owner receipts), rolling back
    everything already moved if any step fails."""
    from app.services import export_paths
    from app.services.export_storage import EXPORT_OWNERS, set_export_owner

    root = Path(export_paths.ensure_exports_root())
    committed: List[str] = []
    owned: List[str] = []
    try:
        for item in staged:
            filename = str(item["filename"])
            source = Path(str(item["staged_path"]))
            if not source.is_file():
                raise FileNotFoundError(
                    f"staged temporal media export missing: {source.name}")
            os.replace(source, root / filename)
            committed.append(filename)
        for item in staged:
            filename = str(item["filename"])
            set_export_owner(filename, str(item["principal"]))
            owned.append(filename)
    except BaseException:
        for filename in owned:
            try:
                (root / f"{filename}.owner").unlink(missing_ok=True)
            except OSError:
                pass
            EXPORT_OWNERS.pop(filename, None)
        for filename in committed:
            try:
                (root / filename).unlink(missing_ok=True)
            except OSError:
                pass
        raise


def discard_staged_exports(staged: List[Dict[str, Any]]) -> None:
    """Remove staged files after a cancelled/failed publish (best effort)."""
    for item in staged:
        try:
            Path(str(item.get("staged_path") or "")).unlink(missing_ok=True)
        except OSError:
            pass


def discard_published_exports(staged: List[Dict[str, Any]]) -> None:
    """Remove already-committed export files + owner receipts (best effort).

    用于「文件已发布但随后核验失败或取消终态已抢先成立」的回滚路径。
    """
    from app.services import export_paths
    from app.services.export_storage import EXPORT_OWNERS

    root = Path(export_paths.ensure_exports_root())
    for item in staged:
        filename = str(item.get("filename") or "")
        if not filename:
            continue
        try:
            (root / filename).unlink(missing_ok=True)
            (root / f"{filename}.owner").unlink(missing_ok=True)
        except OSError:
            pass
        EXPORT_OWNERS.pop(filename, None)


def publish_bytes(filename: str, data: bytes, ext: str,
                  principal: str) -> str:
    """原子发布到既有 exports 根 + 注册 .owner；返回签名下载 URL。"""
    staged = stage_export_bytes(filename, data, ext, principal)
    try:
        commit_staged_exports([staged])
    except BaseException:
        discard_staged_exports([staged])
        raise
    return str(staged["url"])


def new_artifact_name(job_id: str, stem: str, ext: str) -> str:
    safe = "".join(c for c in str(job_id) if c.isalnum() or c in "-_")[:24]
    return f"temporal_media_{safe}_{stem}_{uuid.uuid4().hex[:10]}{ext}"


def list_jobs(principal: str) -> List[Dict[str, Any]]:
    root = media_root() / owner_key(principal)
    if not root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for state_path in sorted(root.glob("*/state.json")):
        try:
            state = read_json(state_path)
        except (TemporalMediaError, OSError, ValueError):
            continue
        out.append({k: state.get(k) for k in (
            "job_id", "status", "phase", "plan_hash", "progress", "message",
            "created_at")})
    # 按创建时间而非 job_id 字典序；重开页面要恢复「最近一次」任务。
    out.sort(key=lambda item: float(item.get("created_at") or 0))
    return out[-50:]


__all__ = [
    "owner_key", "media_root", "job_dir", "atomic_json", "read_json",
    "save_plan", "load_plan", "save_preview", "resolve_preview",
    "initial_state", "save_state", "load_state", "submit_lock",
    "update_state", "request_cancel", "is_cancelled", "frame_key",
    "cached_frame", "put_cached_frame", "stage_export_bytes",
    "commit_staged_exports", "discard_staged_exports", "discard_published_exports",
    "publish_bytes",
    "new_artifact_name", "list_jobs",
]
