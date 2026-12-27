"""环境锁文件（ADR-0358 WP2）—— 固化与只读校验，不安装任何包。

- **固化（生成）**：数据源是沙箱既有内省 ``state.packages`` ——
  ``_sandbox_entry._collect_run_state`` 按 ``sys.modules`` exec 前后差集
  记录「本次实际 import 的第三方 top-level 模块 + ``importlib.metadata``
  版本」（帽 100）。本模块把它整理成 ``{generated_at, packages}`` 锁结构
  落 ``python_exec_runs.env_lock``；``introspected`` 缺席（cancelled /
  timeout / 未收集）→ 返回 None，调用方以 typed 422 拒绝 —— 不伪造锁。
- **校验（按锁复核）**：再次运行时可引用一次持锁运行，逐项对照当前
  解释器的 ``importlib.metadata.version``（与 ``env_check`` 同机制、同一
  解释器前缀等价性口径）。版本不一致 / 缺失逐项列出 —— **仍然不安装
  任何包**，差异是拒绝理由而不是修复输入。
"""
from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

#: 与沙箱内省的包数帽一致（state.packages 生成时已截到 100）。
MAX_LOCK_PACKAGES = 100


@dataclass(frozen=True)
class EnvLockDiffItem:
    """一条锁差异（结构化披露面：locked 是锁内版本、installed 是当前版本）。"""

    name: str
    reason: str  # missing | version_mismatch
    locked: Optional[str] = None
    installed: Optional[str] = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "reason": self.reason,
            "locked": self.locked,
            "installed": self.installed,
        }


@dataclass(frozen=True)
class EnvLockVerifyResult:
    """按锁校验结果（ok=True 时 diffs 为空；checked 为实际对照的项数）。"""

    ok: bool
    diffs: list[EnvLockDiffItem] = field(default_factory=list)
    checked: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "checked": self.checked,
            "diffs": [item.to_dict() for item in self.diffs or []],
        }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def build_env_lock_from_state(state: object) -> Optional[dict[str, object]]:
    """运行行 ``state`` 投影 → 环境锁 dict；内省缺席 → None（诚实缺席）。

    与依赖面板同纪律：畸形条目逐条跳过（不冒充、不 500）；同名去重取
    首见；版本查不到（命名空间包）记 ``version=None`` —— 锁里如实缺席，
    校验时该项不比对（无法固化的版本不做假校验）。
    """
    raw = state if isinstance(state, dict) else {}
    if not raw.get("introspected"):
        return None
    packages: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in raw.get("packages") or []:
        if not (isinstance(item, dict) and item.get("name")):
            continue
        name = str(item["name"])[:128]
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        version = item.get("version")
        packages.append({
            "name": name,
            "version": str(version)[:64] if version else None,
        })
    packages.sort(key=lambda p: str(p["name"]).lower())
    return {
        "generated_at": _utcnow().isoformat(),
        "packages": packages[:MAX_LOCK_PACKAGES],
    }


def verify_env_lock_against_runtime(lock: object) -> EnvLockVerifyResult:
    """逐项对照当前解释器（只读 ``importlib.metadata``；不安装、不联网）。

    - 缺失（发行版不存在）→ ``missing``；
    - 锁内版本非空且与当前版本不等 → ``version_mismatch``；
    - 锁内版本为空（生成时即无法固化的命名空间包）→ 不比对（诚实缺席）。
    畸形条目跳过；与生成侧同帽。
    """
    diffs: list[EnvLockDiffItem] = []
    checked = 0
    entries = lock.get("packages") if isinstance(lock, dict) else None
    for item in entries or []:
        if not (isinstance(item, dict) and item.get("name")):
            continue
        if checked >= MAX_LOCK_PACKAGES:
            break
        name = str(item["name"])[:128]
        locked_version = item.get("version")
        locked_version = str(locked_version)[:64] if locked_version else None
        checked += 1
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            diffs.append(EnvLockDiffItem(
                name=name, reason="missing", locked=locked_version, installed=None,
            ))
            continue
        if locked_version is not None and installed != locked_version:
            diffs.append(EnvLockDiffItem(
                name=name, reason="version_mismatch",
                locked=locked_version, installed=installed,
            ))
    return EnvLockVerifyResult(ok=not diffs, diffs=diffs, checked=checked)
