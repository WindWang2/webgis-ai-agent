"""ModelLineageStore —— 模型版本 lineage / 指标 / 部署状态（V3 §F）。

设计裁决：registry 记录**保持不可变**（ADR-0124：条目不可变，seq 单调）
——训练指标、评估引用、晋升/退役状态是**持续追加**的时间线，塞进不可变
记录会迫使 schema 不断 bump + 全量重写。故采用 side-car append-only 日志：

- 存储：``{registry_dir}/lineage/<model_id>@<version>.jsonl``（每模型
  版本一个文件；每行一个事件，O_APPEND 小写入）；
- 事件词表（封闭）：``training_metrics`` / ``evaluation`` / ``promotion``
  / ``retirement`` / ``provenance_note``；
- payload：JSON object，大小上限 + secret 键扫描（descriptor 同纪律）；
- 查询：``history``（时间线）、``latest_metrics``（最近指标/评估摘要）、
  ``deployment_state``（由 promotion/retirement 事件推导；缺省 registered）。

跨进程：追加经专用 ``.lock`` 文件的跨进程排他锁（POSIX ``fcntl.flock`` /
Windows ``msvcrt.locking``）串行，且 seq 在锁内从磁盘最新内容重算，杜绝多
worker 并发晋升/退役产生重复 seq 或回退 seq。
"""
from __future__ import annotations

from app.contracts.modelops import (
    LineageEvent,
)

import contextlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.lib.modelops.errors import DescriptorError

LINEAGE_SCHEMA_VERSION = "modelops.lineage/v1"

EVENT_TRAINING_METRICS = "training_metrics"
EVENT_EVALUATION = "evaluation"
EVENT_PROMOTION = "promotion"
EVENT_RETIREMENT = "retirement"
EVENT_PROVENANCE_NOTE = "provenance_note"

EVENT_TYPES = frozenset(
    {
        EVENT_TRAINING_METRICS,
        EVENT_EVALUATION,
        EVENT_PROMOTION,
        EVENT_RETIREMENT,
        EVENT_PROVENANCE_NOTE,
    }
)

_MAX_PAYLOAD_BYTES = 256 * 1024
#: 单文件事件数的设计上限。轮转会破坏"registry 记录不可变 + append-only
#: 时间线 + seq 全局单调"的冻结契约（段文件与 seq 归零），故本版只做读取
#: 侧 memo（见 ``load``），不引入轮转；常量保留为文档化上限。
_MAX_EVENTS_PER_FILE = 10_000
#: 解析结果 memo 的键数上界（防长期模型版本集合无界增长）。
_MAX_CACHED_FILES = 64

_SECRET_MARKERS = ("password", "secret", "token", "api_key", "apikey", "credential")
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\-.]")


def _safe(component: str) -> str:
    return _SAFE_RE.sub("_", component)[:160]


@contextlib.contextmanager
def _interprocess_file_lock(lock_path: Path, *, timeout_s: float = 30.0):
    """跨进程排他文件锁（POSIX flock / Windows msvcrt.locking）。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    deadline = time.monotonic() + timeout_s
    acquired = False
    try:
        while True:
            try:
                if os.name == "nt":  # pragma: no cover - 平台分支
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                # 锁被其他进程占用（EAGAIN/EACCES 等）时退避重试至 deadline
                if time.monotonic() >= deadline:
                    raise DescriptorError(
                        f"lineage lock acquisition timed out: {lock_path}"
                    ) from exc
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _max_seq_on_disk(path: Path) -> int:
    """读取 JSONL 当前最大 seq（优先读末尾非空行，异常时全文件兜底）。"""
    if not path.exists():
        return 0
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    non_empty = [ln for ln in text.splitlines() if ln.strip()]
    if non_empty:
        try:
            parsed = json.loads(non_empty[-1])
            if isinstance(parsed, dict) and isinstance(parsed.get("seq"), int):
                return max(0, int(parsed["seq"]))
        except (ValueError, TypeError):
            pass
    max_seq = 0
    for line in non_empty:
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                max_seq = max(max_seq, int(parsed.get("seq", 0)))
        except (ValueError, TypeError):
            continue
    return max_seq


def _scan_secret_keys(where: str, node: Any, depth: int = 0) -> None:
    if depth > 6 or not isinstance(node, dict):
        return
    for key, value in node.items():
        if isinstance(key, str) and any(m in key.lower() for m in _SECRET_MARKERS):
            raise DescriptorError(
                f"{where}: key {key!r} looks like a secret — pass a reference, "
                "never a secret value"
            )
        _scan_secret_keys(where, value, depth + 1)


class ModelLineageStore:
    """append-only 模型 lineage 日志（每版本一文件）。"""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._lock = threading.Lock()
        self._seqs: Dict[str, int] = {}
        # P2 perf：load() 的全量读入 + 排序按 (size, mtime) memo ——
        # latest_metrics/deployment_state/history 每次调用都重读全文件，
        # 耗时随事件数线性增长；缓存键含 size/mtime，跨进程追加仍可见。
        self._event_cache: Dict[str, Tuple[Tuple[int, int], list]] = {}

    def _file(self, model_id: str, model_version: str) -> Path:
        return self._root / f"{_safe(model_id)}@{_safe(model_version)}.jsonl"

    def append(
        self,
        model_id: str,
        model_version: str,
        *,
        event_type: str,
        payload: Optional[Dict[str, Any]] = None,
        actor: str = "",
    ) -> LineageEvent:
        """追加一个 lineage 事件（typed 校验；返回规范化事件）。"""
        if event_type not in EVENT_TYPES:
            raise DescriptorError(
                f"unknown lineage event_type {event_type!r} (known: {sorted(EVENT_TYPES)})"
            )
        payload = dict(payload or {})
        raw = json.dumps(payload, ensure_ascii=False)
        if len(raw.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise DescriptorError(
                f"lineage payload exceeds {_MAX_PAYLOAD_BYTES} bytes"
            )
        _scan_secret_keys(f"lineage.{event_type}", payload)
        key = f"{model_id}@{model_version}"
        path = self._file(model_id, model_version)
        lock_path = self._root / f"{path.name}.lock"
        with self._lock, _interprocess_file_lock(lock_path):
            # 锁内每次从磁盘重读最新 max seq（其他 worker 可能已推进），
            # 并与进程内记忆取 max，保证单调递增且跨进程不重复。
            disk_max = _max_seq_on_disk(path)
            seq = max(self._seqs.get(key, 0), disk_max) + 1
            event: LineageEvent = {
                "schema_version": LINEAGE_SCHEMA_VERSION,
                "seq": seq,
                "ts": time.time(),
                "model_id": model_id,
                "model_version": model_version,
                "event_type": event_type,
                "actor": actor[:128],
                "payload": payload,
            }
            line_bytes = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line_bytes)
            finally:
                os.close(fd)
            self._seqs[key] = seq
            self._event_cache.pop(str(path), None)
            return event

    def load(self, model_id: str, model_version: str) -> list[LineageEvent]:
        """读取一个版本的全部事件（按 seq 升序；坏行跳过并计数上报）。"""
        path = self._file(model_id, model_version)
        if not path.exists():
            return []
        try:
            stat = path.stat()
            stamp = (stat.st_size, stat.st_mtime_ns)
        except OSError:  # pragma: no cover — 竞态删除
            return []
        cache_key = str(path)
        with self._lock:
            cached = self._event_cache.get(cache_key)
        if cached is not None and cached[0] == stamp:
            return list(cached[1])
        events: list[LineageEvent] = []
        bad = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if not isinstance(parsed, dict):
                bad += 1
                continue
            events.append(parsed)
        events.sort(key=lambda e: int(e.get("seq", 0)))
        with self._lock:
            key = f"{model_id}@{model_version}"
            if events:
                self._seqs[key] = max(
                    self._seqs.get(key, 0), int(events[-1].get("seq", 0))
                )
            if len(self._event_cache) >= _MAX_CACHED_FILES:
                self._event_cache.clear()  # 有界：长期版本集合不让 memo 无界增长
            self._event_cache[cache_key] = (stamp, events)
        if bad:  # pragma: no cover — 观测面（交错行容忍）
            import logging

            logging.getLogger(__name__).warning(
                "lineage %s@%s: %d unparsable lines skipped",
                model_id, model_version, bad,
            )
        return list(events)

    def history(self, model_id: str, model_version: Optional[str] = None) -> list[LineageEvent]:
        """时间线（单版本或全部版本；全版本按文件名glob + seq 归并）。"""
        if model_version is not None:
            return self.load(model_id, model_version)
        events: list[LineageEvent] = []
        if self._root.exists():
            prefix = f"{_safe(model_id)}@"
            for path in sorted(self._root.glob(f"{prefix}*.jsonl")):
                version = path.stem.split("@", 1)[1]
                events.extend(self.load(model_id, version))
        events.sort(key=lambda e: (str(e.get("model_version")), int(e.get("seq", 0))))
        return events

    def latest_metrics(self, model_id: str, model_version: str) -> Optional[Dict[str, Any]]:
        """最近一次 training_metrics / evaluation 事件的 payload（无则 None）。"""
        for event in reversed(self.load(model_id, model_version)):
            if event.get("event_type") in (EVENT_TRAINING_METRICS, EVENT_EVALUATION):
                return dict(event.get("payload") or {})
        return None

    def deployment_state(self, model_id: str, model_version: str) -> str:
        """部署状态（promotion/retirement 事件推导；缺省 registered）。"""
        state = "registered"
        for event in self.load(model_id, model_version):
            if event.get("event_type") == EVENT_PROMOTION:
                state = str((event.get("payload") or {}).get("stage") or "production")
            elif event.get("event_type") == EVENT_RETIREMENT:
                state = "retired"
        return state


__all__ = [
    "EVENT_TYPES",
    "ModelLineageStore",
]
