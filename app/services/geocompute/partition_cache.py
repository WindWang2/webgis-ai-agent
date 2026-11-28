"""分区 tile 结果缓存与指纹（GOAL-20261128-05 WP3）。

节点级复用（``reuse_index`` / ``geocompute_node_results``）只在整节点
指纹命中时生效 —— 输入微变即全部重算。本模块把复用细化到**分区 tile**：

- **tile 指纹**（``compute_tile_fingerprint``）：算子语义（节点语义指纹）
  + 契约版本 + 分区布局（tile 元数据）+ **该 tile 输入切片的内容指纹**
  （vector = owned 要素 canonical 指纹；raster = 源文件流式 sha256 +
  header + 窗口）。内容真绑定 —— 输入局部变化只改变受影响 tile 的指纹
  （移动要素自然同时失效旧/新两端格）；参数/CRS/契约/布局变化 → 全部
  tile 指纹变化（保守全量重算）。
- **缓存通道**：复用既有 ``geocompute_node_results`` 表（不建第二存
  储），键命名空间 ``pt`` 前缀与节点级条目隔离；owner 域隔离、匿名拒
  写、fail-open、会话绑定 ref 解析全部继承 reuse_index 纪律。LRU 剪枝
  按命名空间分桶（tile 条目不挤占节点条目预算）。

诚实边界：tile 指纹未命中 ≠ 错误 —— 按普通 tile 重派（缓存是加速，不
是正确性依赖）；raster 命中须通过输出文件 checksum 复核（路径稳定但
内容可能被外部改写）；vector 命中须通过会话 ref 存活解析。合并 oracle
永远执行，不因复用跳过。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from app.lib.data.fingerprints import canonical_fingerprint

logger = logging.getLogger(__name__)

#: tile 指纹版本（seam/契约语义演进时 bump —— 旧条目自然失效）。
PTILE_FP_VERSION = "v1"

#: reuse_index 表的 node_fingerprint 列宽 32 —— tile 键 = 前缀 + 截断
#: 指纹，两个命名空间互不碰撞（节点语义指纹是 16 hex，无 "pt" 前缀）。
_TILE_KEY_PREFIX = "pt"
_TILE_KEY_FP_CHARS = 30

#: tile 条目的每 owner LRU 上界（reuse_index 节点条目 64/owner 的 tile
#: 域独立预算；写入侧剪枝，键前缀过滤）。
MAX_TILE_RESULTS_PER_OWNER = 256


def tile_cache_key(tile_fingerprint: str) -> str:
    """tile 指纹 → reuse_index 表键（命名空间隔离 + 列宽一致）。"""
    return (_TILE_KEY_PREFIX + tile_fingerprint[:_TILE_KEY_FP_CHARS])


def compute_tile_fingerprint(
    *,
    node_fingerprint: str,
    contract_version: str,
    partition_class: str,
    tile_meta: dict[str, Any],
    input_fingerprints: dict[str, str],
) -> str:
    """单 tile 的内容绑定指纹（确定性纯函数）。

    ``tile_meta``：分区布局元数据（index/bbox/halo_bbox/owner cell/window
    —— 布局变化即指纹变化，缓存键不碰撞）。``input_fingerprints``：
    {src: 该 tile 输入切片内容指纹} —— vector canonical 指纹 / raster
    文件 sha256。
    """
    payload = {
        "v": PTILE_FP_VERSION,
        "node_fp": str(node_fingerprint),
        "contract_v": str(contract_version),
        "class": str(partition_class),
        "tile": tile_meta,
        "inputs": {str(k): str(v)
                   for k, v in sorted(input_fingerprints.items())},
    }
    return canonical_fingerprint(payload)


def tile_input_fingerprint(features: list[Any]) -> Optional[str]:
    """vector 切片内容指纹（canonical JSON sha256；同内容必同键）。

    不可 canonical 化（非 JSON 值 / NaN / Inf 坐标）→ None —— 调用方
    诚实放弃本 run 的 tile 缓存（全派发），绝不因指纹失败打挂节点
    （B 线审查 #1：canonical 异常曾在 fan-out 前崩溃整个分区节点，
    且绕过 fallback_full 政策）。
    """
    from app.lib.data.fingerprints import safe_canonical_fingerprint

    return safe_canonical_fingerprint(features)


# ── reuse_index 通道（fail-open 纪律继承）─────────────────────────

def lookup_tile(
    owner_scope: str, tile_fingerprint: str,
) -> Optional[dict[str, Any]]:
    """查 tile 缓存条目；owner 无效/DB 不可用 → None（诚实重算）。"""
    if not owner_scope or owner_scope == "anonymous":
        return None
    try:
        from app.services.geocompute import reuse_index

        return reuse_index.find_result(owner_scope, tile_cache_key(tile_fingerprint))
    except Exception:  # noqa: BLE001 - 缓存读取绝不倒灌执行
        logger.debug("[geocompute] partition tile cache lookup failed",
                     exc_info=True)
        return None


def record_tile(
    *,
    owner_scope: str,
    tile_fingerprint: str,
    result_ref: str,
    session_id: str,
    extra: Optional[dict[str, str]] = None,
) -> bool:
    """记录 tile 缓存条目（fail-open；写不进 ≠ 失败，只是下次重算）。"""
    if not owner_scope or owner_scope == "anonymous" or not result_ref:
        return False
    try:
        from app.services.geocompute import reuse_index

        return reuse_index.record_result(
            owner_scope=owner_scope,
            node_fingerprint=tile_cache_key(tile_fingerprint),
            result_ref=result_ref[:512],
            session_id=str(session_id),
            upstream_fingerprints=dict(extra or {}),
            tile=True,
        )
    except Exception:  # noqa: BLE001
        logger.debug("[geocompute] partition tile cache record failed",
                     exc_info=True)
        return False


def forget_tile(owner_scope: str, tile_fingerprint: str) -> bool:
    """移除死条目（ref 失效/checksum 漂移时的索引卫生；尽力而为）。"""
    if not owner_scope or owner_scope == "anonymous":
        return False
    try:
        from app.services.geocompute import reuse_index

        return reuse_index.delete_result(owner_scope,
                                         tile_cache_key(tile_fingerprint))
    except Exception:  # noqa: BLE001
        logger.debug("[geocompute] partition tile cache forget failed",
                     exc_info=True)
        return False


def resolve_cached_vector(
    entry: dict[str, Any],
    *,
    session_id: str,
    resolver: Callable[[str, str], Optional[dict[str, Any]]],
) -> Optional[dict[str, Any]]:
    """vector tile 命中 → 会话 ref 解析回载荷（失效/不可解析 → None）。"""
    ref = entry.get("result_ref")
    sid = entry.get("session_id") or session_id
    if not ref or not sid:
        return None
    try:
        return resolver(str(sid), str(ref))
    except Exception:  # noqa: BLE001 - 探测失败 = 未命中
        return None


def resolve_cached_raster(
    entry: dict[str, Any],
    *,
    file_sha256: Callable[[str], str],
    session_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """raster tile 命中 → 同会话 + 文件存在 + checksum 一致才复用。

    raster tile 路径是**会话域**的（scoped roots）—— 跨会话条目的路径
    在当前会话不可解析（B 线审查 #3：曾以裸安全异常打挂合并），前置同
    会话约束。路径是稳定通货但内容可能被外部改写/回收 —— checksum 复
    核是 exact 复用的证明，不匹配/缺失/IO 异常一律视为未命中（诚实重
    算）。
    """
    path = entry.get("result_ref")
    expected = (entry.get("upstream_fingerprints") or {}).get("out_sha256")
    if not path or not expected:
        return None
    if (session_id and entry.get("session_id")
            and str(entry["session_id"]) != str(session_id)):
        return None
    try:
        actual = file_sha256(str(path))
    except Exception:  # noqa: BLE001 - 文件缺失/不可读 = 未命中
        return None
    if actual != expected:
        return None
    return {"raster_path": str(path), "metadata": {
        "partition_tile_cache": "hit",
    }}
