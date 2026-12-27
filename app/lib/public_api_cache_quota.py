"""公开 API **落盘**缓存的容量配额与过期清扫（F413；独立模块，尚未接线）。

背景：运维设置 ``PUBLIC_API_CACHE_DIR`` 后，``app/lib/public_api_cache.py`` 的
``_write_disk`` 对每个独特 URL 写一个 JSON 信封文件，磁盘面既没有累计上限也不清扫
过期文件——用户 / LLM 持续请求不同的合法 URL 就能跨会话慢慢写满共享卷。进程内缓存
早有 ``MAX_ENTRIES`` / ``MAX_BYTES`` 帽，磁盘面一直没有。

本模块提供 ``DiskCacheQuota.reserve()``：在**写入之前**判定容量（资源上限类闸门必须
在物化之前生效），顺序为

1. **过期清扫**：信封 ``expires_at`` 已过的文件直接删除（只读文件头 4 KiB，不整读
   大文件；读不出 ``expires_at`` 的按 mtime + ``UNKNOWN_ENVELOPE_MAX_AGE_S`` 兜底，
   零字节文件视为已过期）。清扫按 ``sweep_interval_s`` 节流，目录已超预算时立即清扫。
2. **LRU 驱逐**：按 mtime（最近写入；接线方可在命中时 ``os.utime`` 刷新为"最近使用"）
   从旧到新删除**未过期**文件，直到 ``incoming_bytes`` 放得下且文件数不超 ``max_files``。
3. 单条本身超过 ``max_bytes``（或 ``max_files < 1``）→ 返回 False，调用方跳过落盘
   （回源结果照常交付，只是不持久化）。

只管理匹配 ``file_pattern``（缺省 = ``public_api_cache._disk_file_name`` 的
``<sha256 hex>.json``）的文件，目录里的其他文件一律不碰。删除幂等（``FileNotFoundError``
忽略）；多进程并发写同一目录时各自判定，最坏情形超出预算一个条目，下次写入即回收。

与 ``public_api_cache`` 零耦合（不 import），接线方式见模块末尾 ``WIRING`` 注释。
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

#: 缺省磁盘预算（可用 PUBLIC_API_CACHE_MAX_BYTES / PUBLIC_API_CACHE_MAX_FILES 覆盖）。
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_FILES = 2048
#: 过期清扫最小间隔（秒）：避免每次写入都读全部文件头。
DEFAULT_SWEEP_INTERVAL_S = 30.0
#: 信封前缀里找不到 ``expires_at`` 时的兜底寿命（秒）。
UNKNOWN_ENVELOPE_MAX_AGE_S = 24 * 3600.0
#: 只读信封开头这么多字节来找 ``expires_at``。
_HEADER_BYTES = 4096
_EXPIRES_AT_RE = re.compile(rb'"expires_at"\s*:\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?)')
#: 与 public_api_cache._disk_file_name 同形（sha256 hex + .json）。
DEFAULT_FILE_RE = re.compile(r"^[0-9a-f]{64}\.json$")

ENV_MAX_BYTES = "PUBLIC_API_CACHE_MAX_BYTES"
ENV_MAX_FILES = "PUBLIC_API_CACHE_MAX_FILES"


def _env_int(name: str, default: int) -> int:
    """环境变量 → 正整数；缺省 / 非法 / 非正数一律回落默认值（不因配置错误关闭上限）。"""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not an integer; using default %d", name, raw[:64], default)
        return default
    if value <= 0:
        logger.warning("%s=%r must be positive; using default %d", name, raw[:64], default)
        return default
    return value


@dataclass(slots=True)
class _Entry:
    name: str
    size: int
    mtime: float
    expires_at: Optional[float] = None  # None = 信封头里读不出


@dataclass(slots=True)
class QuotaDecision:
    """一次 ``reserve()`` 的判定与统计（供测试 / 面板披露）。"""

    allowed: bool
    files_before: int = 0
    bytes_before: int = 0
    swept_expired: int = 0
    evicted: int = 0
    files_after: int = 0
    bytes_after: int = 0


@dataclass(slots=True)
class _Usage:
    files: int = 0
    total_bytes: int = 0


@dataclass(slots=True)
class DiskCacheQuota:
    """单个落盘缓存目录的字节 / 文件数预算（线程安全；实例按目录复用）。"""

    directory: Path
    max_bytes: int = DEFAULT_MAX_BYTES
    max_files: int = DEFAULT_MAX_FILES
    sweep_interval_s: float = DEFAULT_SWEEP_INTERVAL_S
    file_pattern: re.Pattern[str] = field(default=DEFAULT_FILE_RE)
    clock: Callable[[], float] = time.time
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _last_sweep: float = field(default=float("-inf"), repr=False)
    last_decision: Optional[QuotaDecision] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.directory = Path(self.directory)

    @classmethod
    def for_env(cls, directory: Path, **overrides: object) -> DiskCacheQuota:
        """按环境变量构建（接线方的默认入口）。"""
        kwargs: dict[str, object] = dict(
            max_bytes=_env_int(ENV_MAX_BYTES, DEFAULT_MAX_BYTES),
            max_files=_env_int(ENV_MAX_FILES, DEFAULT_MAX_FILES),
        )
        kwargs.update(overrides)
        return cls(directory, **kwargs)  # type: ignore[arg-type]

    # ── 内部 ──────────────────────────────────────────────────────────
    def _scan(self) -> list[_Entry]:
        entries: list[_Entry] = []
        try:
            with os.scandir(self.directory) as it:
                for dirent in it:
                    if not dirent.is_file() or not self.file_pattern.match(dirent.name):
                        continue
                    try:
                        stat = dirent.stat()
                    except OSError:
                        continue  # 正被别的进程删除 / 写入
                    entries.append(_Entry(dirent.name, stat.st_size, stat.st_mtime))
        except FileNotFoundError:
            return []
        except OSError as exc:  # noqa: BLE001 — 目录不可读视作空（调用方写盘仍会报错）
            logger.debug("public api cache quota scan failed: %s", exc)
            return []
        return entries

    @staticmethod
    def _read_expires_at(path: Path) -> Optional[float]:
        try:
            with open(path, "rb") as fh:
                head = fh.read(_HEADER_BYTES)
        except OSError:
            return None
        match = _EXPIRES_AT_RE.search(head)
        if not match:
            return None
        try:
            return float(match.group(1))
        except ValueError:
            return None

    def _is_expired(self, entry: _Entry, now: float) -> bool:
        if entry.size == 0:
            return True
        if entry.expires_at is None:
            return (now - entry.mtime) >= UNKNOWN_ENVELOPE_MAX_AGE_S
        return entry.expires_at <= now

    @staticmethod
    def _unlink(path: Path) -> bool:
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:  # noqa: BLE001
            logger.debug("public api cache quota unlink failed for %s: %s", path.name, exc)
            return False

    def _sweep_expired(self, entries: Iterable[_Entry], now: float) -> tuple[list[_Entry], int]:
        kept: list[_Entry] = []
        swept = 0
        for entry in entries:
            entry.expires_at = self._read_expires_at(self.directory / entry.name)
            if self._is_expired(entry, now):
                if self._unlink(self.directory / entry.name):
                    swept += 1
                continue
            kept.append(entry)
        return kept, swept

    def _usage(self, entries: Iterable[_Entry]) -> _Usage:
        usage = _Usage()
        for entry in entries:
            usage.files += 1
            usage.total_bytes += entry.size
        return usage

    # ── 公开 ──────────────────────────────────────────────────────────
    def sweep_expired(self, now: Optional[float] = None) -> int:
        """立即清扫过期文件，返回删除数。"""
        with self._lock:
            moment = self.clock() if now is None else now
            _, swept = self._sweep_expired(self._scan(), moment)
            self._last_sweep = moment
            return swept

    def usage(self) -> tuple[int, int]:
        """``(files, bytes)`` 当前占用（只统计匹配命名的缓存文件）。"""
        usage = self._usage(self._scan())
        return usage.files, usage.total_bytes

    def reserve(
        self,
        *,
        incoming_bytes: int,
        keep_name: str = "",
        now: Optional[float] = None,
    ) -> bool:
        """写入 ``incoming_bytes`` 之前调用：清扫 + 驱逐到放得下为止。

        返回 True = 可以写；False = 这一条不要落盘（单条超过 ``max_bytes``，或预算
        非正）。``keep_name`` 是即将（覆盖）写入的文件名，不计入现有占用、绝不被驱逐。
        """
        if incoming_bytes < 0:
            raise ValueError("incoming_bytes must be >= 0")
        with self._lock:
            moment = self.clock() if now is None else now
            entries = [e for e in self._scan() if e.name != keep_name]
            before = self._usage(entries)
            swept = 0
            over_budget = (
                before.files + 1 > self.max_files
                or before.total_bytes + incoming_bytes > self.max_bytes
            )
            if over_budget or (moment - self._last_sweep) >= self.sweep_interval_s:
                entries, swept = self._sweep_expired(entries, moment)
                self._last_sweep = moment
                remaining = self._usage(entries)
            else:
                remaining = _Usage(before.files, before.total_bytes)
            # 单条本身放不下 / 预算非正：不驱逐别人也不写（资源上限在物化前判定）。
            if self.max_files < 1 or self.max_bytes < 1 or incoming_bytes > self.max_bytes:
                self.last_decision = QuotaDecision(
                    allowed=False, files_before=before.files, bytes_before=before.total_bytes,
                    swept_expired=swept, evicted=0,
                    files_after=remaining.files, bytes_after=remaining.total_bytes,
                )
                return False
            # LRU：mtime 最旧的未过期文件先走，直到新条目放得下。
            entries.sort(key=lambda e: (e.mtime, e.name))
            evicted = 0
            while entries and (
                len(entries) + 1 > self.max_files
                or remaining.total_bytes + incoming_bytes > self.max_bytes
            ):
                victim = entries.pop(0)
                if self._unlink(self.directory / victim.name):
                    evicted += 1
                    remaining.files -= 1
                    remaining.total_bytes -= victim.size
            # 删不掉（权限 / 被占用）又仍超预算 → 不写（不能把上限当软建议）。
            fits = (
                len(entries) + 1 <= self.max_files
                and remaining.total_bytes + incoming_bytes <= self.max_bytes
            )
            self.last_decision = QuotaDecision(
                allowed=fits, files_before=before.files, bytes_before=before.total_bytes,
                swept_expired=swept, evicted=evicted,
                files_after=remaining.files, bytes_after=remaining.total_bytes,
            )
            return fits


# ── 接线说明（本包不接线：public_api_cache.py 正被 #2530 F317 并行修改）──────────
# 在 app/lib/public_api_cache.py 的 _write_disk()（当前 L180-198）里：
#     payload = json.dumps({...}, ensure_ascii=False)
#     quota = DiskCacheQuota.for_env(d)          # 按目录复用（可模块级缓存 dict）
#     if not quota.reserve(incoming_bytes=len(payload.encode("utf-8")), keep_name=name):
#         return                                  # 单条超预算：不落盘，结果照常返回
#     (d / name).write_text(payload, encoding="utf-8")
# 可选：_read_disk() 命中后 os.utime(path, None) 让磁盘 LRU 真正按"最近使用"驱逐。
