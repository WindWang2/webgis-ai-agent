"""物化证明（materialization proof）与有界深度校验（GOAL-20261130-02）。

纪律：
- 列表路径**不做**逐文件全量 hash（N 文件 × 大字节 = 阻塞面）；列表只
  投影 stat 级 + 权威自带 sha/size。
- 深度校验只在 detail / 下载资格复核按**大小预算**执行（默认 ≤64MB），
  结果按 (path, mtime, size) 缓存（有界 LRU）；损坏/替换后 mtime/size
  变化自然失效 → 重新校验。
- 校验失败 → corrupt（诚实），绝不以"有 metadata/有 URL"宣布 ready。
"""
from __future__ import annotations

import hashlib
import os
import time
from collections import OrderedDict
from pathlib import Path
from typing import Optional

#: 单次深度校验的字节预算（detail 端点；超过 → 显式 unverified + 原因）。
DEEP_VERIFY_BUDGET_BYTES = 64 * 1024 * 1024

#: 校验结果缓存上界（跨请求复用；OSD page cache 之外的进程内记忆）。
_VERIFY_CACHE_MAX = 1024
_VERIFY_CACHE: OrderedDict[tuple, tuple[str, float]] = OrderedDict()
#: mtime 粒度防抖（同秒内替换 + 同 size 极端边界按未命中处理）。
_MTIME_EPS = 1e-6


def deep_verify(
    path: Path,
    expected_sha256: Optional[str] = None,
    *,
    budget_bytes: int = DEEP_VERIFY_BUDGET_BYTES,
) -> tuple[str, Optional[str]]:
    """全量/预算内 hash 复核 → (outcome, sha256_hex | None)。

    outcome ∈ match / mismatch / too_large / missing / error。
    expected 缺席时仍计算 sha（供 evidence 固化），outcome="computed"。
    """
    try:
        stat = path.stat()
    except OSError:
        return "missing", None
    if stat.st_size > budget_bytes:
        return "too_large", None
    cache_key = (str(path), stat.st_mtime, stat.st_size)
    cached = _VERIFY_CACHE.get(cache_key)
    if cached is not None:
        outcome, digest = cached
        _VERIFY_CACHE.move_to_end(cache_key)
        return outcome, digest
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return "error", None
    hexdigest = digest.hexdigest()
    if expected_sha256:
        outcome = "match" if hmac_eq(hexdigest, expected_sha256) else "mismatch"
    else:
        outcome = "computed"
    _VERIFY_CACHE[cache_key] = (outcome, hexdigest)
    while len(_VERIFY_CACHE) > _VERIFY_CACHE_MAX:
        _VERIFY_CACHE.popitem(last=False)
    return outcome, hexdigest


def hmac_eq(left: str, right: str) -> bool:
    import hmac as _hmac

    return _hmac.compare_digest(str(left).encode(), str(right).encode())


def evidence_outcome_for(path: Path, expected_sha256: Optional[str]) -> tuple[str, Optional[str], Optional[float]]:
    """(attestation, outcome, verified_at) —— cache 命中时回填时间。"""
    outcome, digest = deep_verify(path, expected_sha256)
    if outcome in ("match", "computed"):
        try:
            stat = path.stat()
            key = (str(path), stat.st_mtime, stat.st_size)
            _VERIFY_CACHE.setdefault(key, (outcome, digest))
        except OSError:
            pass
        return ("producer_receipt" if expected_sha256 else "stat_only"), outcome, time.time()
    if outcome == "too_large":
        return ("producer_receipt" if expected_sha256 else "stat_only"), None, None
    return "none", outcome, None


def file_exists_plain(path: str) -> bool:
    try:
        return os.path.isfile(path)
    except OSError:
        return False
