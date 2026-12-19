"""GIS Artifact Runtime — ADR-0082.

会话内工具产物的事实记录层（per-session runtime state）：

- ``ArtifactRegistry``：每个工具产物一条 ``ArtifactRecord``。artifact_id
  直接复用既有 ref 字符串（``ref:geojson-…``）—— ref 已经是会话内唯一、
  且是 SessionPlan 行 / MapSpec source / layer provenance 的既有指针，
  因此 ``bound_ref`` 天然是本 registry 的兼容投影，零 schema 迁移；
- ``ArtifactGraph``：由 records **派生**的纯函数图（producer/consumer/
  lineage/replacement）—— 派生投影，不落盘、不建第二份真相；
- 生命周期：``valid → superseded``（rebind/replan 替换）``→ stale``
  （ref 存活但无活引用）``→ expired``（store 探测缺失）。session reset
  由 session store 的会话清理连带清除（registry 本身就是 session 数据）。

单一事实源不变式（ADR-0076/0080/0082）：
- SessionPlan 行仍持 ``bound_ref`` 字符串指针（canonical plan truth 不变）；
- MapSpec source 仍持 ``ref``（map truth 不变）；
- registry 只**记录**这些指针的血缘/状态并回答依赖问题（"哪些产物依赖
  X"），绝不反向驱动行状态或 spec —— 无第二 mutable truth。

并发：所有变更走 per-session lock（与 SessionPlan apply 同锁序）；在
apply 锁内只收集意图、锁外执行注册（见 session_plan 集成），避免非重入
锁自锁。注册是增值记录：任何失败降级为日志，绝不阻断工具结果路径。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# ── 契约常量 ─────────────────────────────────────────────────────────
# 会话内记录上限（超出先淘汰 superseded，再按 LRU）
MAX_ARTIFACT_RECORDS = 128
# metadata 键上限：V3（data foundation）在同一账本上追加
# logical_role / persistence / stale 诊断 / content 指纹等有界键 ——
# 12 → 24 的翻倍仍是硬预算（每键值都有界），旧记录不足 12 键不受影响。
MAX_RECORD_METADATA_KEYS = 24
# V4：profile digest 进 metadata 的键数硬界（有界存储；值侧另由
# profile_digest 生产方封顶）。
_PROFILE_DIGEST_MAX_KEYS = 24
LEDGER_PREFIX = "artifact-ledger"
LEDGER_ALIAS = "artifacts"

#: fork-merge 产物血缘重建失败的封闭原因码（ADR-0351 WP4）。逐件披露，
#: 不混入决策条目失败；目标同 id 幂等命中不是失败。
ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING = "source_artifact_missing"
ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT = "target_registration_conflict"
ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE = "lineage_edge_duplicate"
#: 整体读写失败（ADR-0353 WP6③）：账本读/写抛错不再以空报告静默通过，
#: 按阶段（source_load / target_load / target_save）原因码披露。
ARTIFACT_MERGE_IO_FAILURE = "artifact_merge_io_failure"
#: 合并编排的非 IO 异常兜底（ADR-0353 review P1-5）：与 IO 失败分码，
#: on-call 按「编程/数据形状异常」而非「IO 失败」分诊。
ARTIFACT_MERGE_FAILED = "artifact_merge_failed"
#: 血缘诊断阶段的独立失败码（ADR-0355 WP4）：登记复制/保存已经成功
#: 时，诊断异常不得把合并计数打回 0；只让诊断字段降级。
ARTIFACT_MERGE_DIAGNOSTIC_FAILED = "artifact_merge_diagnostic_failed"

# 生命周期状态（有限集合）
A_VALID = "valid"
A_STALE = "stale"
A_EXPIRED = "expired"
A_SUPERSEDED = "superseded"
A_FAILED = "failed"
_TERMINAL_GC_STATUSES = (A_SUPERSEDED, A_STALE, A_EXPIRED, A_FAILED)

# ref 前缀 → artifact_type 推断（dispatch/chart seam 无 capability 上下文时）
_PREFIX_TYPE_MAP = {
    "geojson": "feature_collection",
    "heatmap": "density_surface",
    "raster": "raster_surface",
    "chart": "chart_spec",
    "export": "map_export",
}


def infer_artifact_type(
    ref: str,
    *,
    result: Optional[Dict[str, object]] = None,
    capability_outputs: Optional[Sequence[str]] = None,
) -> str:
    """artifact_type 推断：capability 输出类型 > result 形状 > ref 前缀。"""
    if capability_outputs:
        first = str(capability_outputs[0])
        if first:
            return first
    if isinstance(result, dict) and result.get("type") == "heatmap_raster":
        return "density_surface"
    ref = str(ref or "")
    body = ref[4:] if ref.startswith("ref:") else ref
    head = body.split("-", 1)[0].split("/", 1)[0]
    return _PREFIX_TYPE_MAP.get(head, "feature_collection")


@dataclass
class ArtifactRecord:
    """单条产物记录（bounded、serializable；artifact_id = ref 字符串）。"""

    artifact_id: str
    artifact_type: str = "feature_collection"
    session_id: str = ""
    producer_capability: str = ""
    producer_tool: str = ""
    producer_node: str = ""  # DAG 侧节点（capability 行键）
    inputs: List[str] = field(default_factory=list)  # 上游 artifact_id（lineage 边）
    replaces: Optional[str] = None  # 本产物替换掉的旧 artifact_id
    revision: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    expires_at: Optional[float] = None  # store TTL 已知时填（best-effort）
    bbox: Optional[List[float]] = None
    crs: str = ""
    feature_count: Optional[int] = None
    row_count: Optional[int] = None
    empty: bool = False
    status: str = A_VALID
    storage_ref: str = ""
    metadata: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["inputs"] = list(self.inputs)[:16]
        d["metadata"] = {
            str(k): v for k, v in list(self.metadata.items())[:MAX_RECORD_METADATA_KEYS]
        }
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "ArtifactRecord":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


# ── 派生图（纯函数；不落盘）─────────────────────────────────────────


class ArtifactGraph:
    """由 records 派生的血缘图。

    edges: (producer_id, consumer_id) —— consumer.inputs 含 producer。
    answers: consumers(x) / producers(x) / lineage(x)（上游闭包）/
    dependents(x)（下游闭包）/ replacement_chain(x)。
    """

    def __init__(self, records: Dict[str, ArtifactRecord]) -> None:
        self.records = records
        self._consumers: Dict[str, List[str]] = {}
        for aid, rec in records.items():
            for dep in rec.inputs:
                if dep and dep in records:
                    self._consumers.setdefault(dep, []).append(aid)

    def consumers(self, artifact_id: str) -> List[str]:
        """直接消费 X 的产物（下游一层）。"""
        return list(self._consumers.get(artifact_id, []))

    def producers(self, artifact_id: str) -> List[str]:
        rec = self.records.get(artifact_id)
        return [d for d in (rec.inputs if rec else []) if d in self.records]

    def lineage(self, artifact_id: str) -> List[str]:
        """X 的全部上游（传递闭包，环安全）。"""
        seen: set[str] = set()
        stack = list(self.producers(artifact_id))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(self.producers(cur))
        return sorted(seen)

    def dependents(self, artifact_id: str) -> List[str]:
        """依赖 X 的全部下游（传递闭包，环安全）。"""
        seen: set[str] = set()
        stack = list(self.consumers(artifact_id))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(self.consumers(cur))
        return sorted(seen)

    def replacement_chain(self, artifact_id: str) -> List[str]:
        """X 被替换的链条：X → 替换者 → 替换者的替换者…（最新在尾部）。"""
        chain: List[str] = []
        replaced_by = {
            rec.replaces: aid for aid, rec in self.records.items() if rec.replaces
        }
        cur: Optional[str] = artifact_id
        while cur and cur in replaced_by and len(chain) <= MAX_ARTIFACT_RECORDS:
            cur = replaced_by[cur]
            chain.append(cur)
        return chain

    def latest_for_capability(self, capability: str) -> Optional[ArtifactRecord]:
        """某 capability 当前最新产物（replacement 链尾 / updated_at 最大）。"""
        cands = [
            r for r in self.records.values() if r.producer_capability == capability
        ]
        if not cands:
            return None
        live = [r for r in cands if r.status == A_VALID]
        pool = live or cands
        return max(pool, key=lambda r: (r.updated_at, r.created_at))


def build_artifact_graph(records: Dict[str, ArtifactRecord]) -> ArtifactGraph:
    return ArtifactGraph(records)


# ── Registry（per-session 记录层；alias 持久化同 SessionPlan 模式）────


async def _load_records(session_id: str, backend: Any) -> Dict[str, ArtifactRecord]:
    ref_id = await backend.resolve_alias(session_id, LEDGER_ALIAS)
    if ref_id == LEDGER_ALIAS:
        return {}
    data = await backend.get(session_id, ref_id)
    if not isinstance(data, dict):
        return {}
    raw = data.get("artifacts")
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, ArtifactRecord] = {}
    for aid, rec in raw.items():
        if isinstance(rec, dict):
            try:
                out[str(aid)] = ArtifactRecord.from_dict(rec)
            except Exception:  # noqa: BLE001 — 单条坏记录跳过
                continue
    return out


async def _save_records(
    session_id: str, records: Dict[str, ArtifactRecord], backend: Any
) -> None:
    payload = {
        "session_id": session_id,
        "updated_at": time.time(),
        "artifacts": {aid: rec.to_dict() for aid, rec in records.items()},
    }
    ref_id = await backend.resolve_alias(session_id, LEDGER_ALIAS)
    if ref_id != LEDGER_ALIAS:
        if await backend.overwrite(session_id, ref_id, payload):
            return
    new_ref = await backend.store(session_id, payload, prefix=LEDGER_PREFIX)
    await backend.set_alias(session_id, new_ref, LEDGER_ALIAS)


def _evict(records: Dict[str, ArtifactRecord]) -> Dict[str, ArtifactRecord]:
    """有界化：先淘汰 GC 态，再按 updated_at LRU。"""
    if len(records) <= MAX_ARTIFACT_RECORDS:
        return records
    gc = [
        aid
        for aid, r in records.items()
        if r.status in _TERMINAL_GC_STATUSES
    ]
    gc.sort(key=lambda aid: records[aid].updated_at)
    overflow = len(records) - MAX_ARTIFACT_RECORDS
    for aid in gc[:overflow]:
        del records[aid]
    if len(records) > MAX_ARTIFACT_RECORDS:
        lru = sorted(records.items(), key=lambda kv: kv[1].updated_at)
        for aid, _ in lru[: len(records) - MAX_ARTIFACT_RECORDS]:
            del records[aid]
    return records


def _descriptor_fields(descriptor: Optional[Dict[str, object]]) -> Dict[str, object]:
    if not isinstance(descriptor, dict):
        return {}
    out: Dict[str, object] = {}
    bbox = descriptor.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        try:
            out["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]
        except (TypeError, ValueError):
            pass
    fc = descriptor.get("feature_count")
    if isinstance(fc, int):
        out["feature_count"] = fc
        out["empty"] = fc == 0
    crs = descriptor.get("crs")
    if isinstance(crs, str) and crs:
        out["crs"] = crs[:64]
    return out


# ── Raster Artifact V4（ADR-0091 §22-23）──────────────────────────────────
# 磁盘态会话栅格（ref:raster/<id> → BASE_STORAGE_DIR/<sid>/raster/<id>.png）
# 的一等生存期：注册 + 磁盘探测 + GC unlink。探测是 O(1) stat —— 与
# session store 的 descriptor 探测同纪律（健康证据 ≠ registry 真相：探测
# 结果只驱动 sweep 的派生状态刷新，不改写注册血缘）。

_RASTER_REF_PREFIX = "ref:raster/"
_RASTER_ID_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")


def is_raster_ref(ref: str) -> bool:
    """会话磁盘栅格 ref（路径不透明 cursor；文件路径是实现细节）。"""
    return isinstance(ref, str) and ref.startswith(_RASTER_REF_PREFIX)


def raster_png_path(session_id: str, ref: str) -> Optional["Path"]:
    """ref:raster/<id> → 会话 raster 目录下的 PNG 路径（非法 id → None）。

    与 raster 路由同一 charset 白名单纪律（../ 与分隔符在边界即拒绝）。
    BASE_STORAGE_DIR 从**定义模块**（mapspec.store）取值 —— adapter
    （mapspec_store）在 import 时拷贝了一份，会错过 monkeypatch/配置变更。
    """
    raster_id = ref[len(_RASTER_REF_PREFIX):]
    if not raster_id or not _RASTER_ID_RE.match(raster_id):
        return None
    if not _RASTER_ID_RE.match(session_id or ""):
        return None
    from app.services.mapspec import store as _mapspec_store_module

    return _mapspec_store_module.BASE_STORAGE_DIR / session_id / "raster" / f"{raster_id}.png"


def raster_ref_exists(session_id: str, ref: str) -> bool:
    """磁盘栅格活性（O(1) stat；路径非法 → False）。"""
    path = raster_png_path(session_id, ref)
    if path is None:
        return False
    try:
        return path.is_file()
    except OSError:  # noqa: BLE001 — stat 失败按不存活（诚实保守）
        return False


# ── Export Artifact（ADR-0211）─────────────────────────────────────────
# ref:export/<filename> → DATA_DIR/exports/<filename> 的磁盘 cursor（与
# raster/fabric-parquet 完全同形：注册 + O(1) stat 探测 + GC **保护**）。
# 与其它磁盘 cursor 的关键差异：导出成品是用户交付物，物理生命周期归
# exports 目录策略（owner sidecar / 下载路由），会话孤儿回收绝不 unlink。

_EXPORT_REF_PREFIX = "ref:export/"
# 导出文件名由路由生成（map_export_<ts>_<hex>.<ext>）；硬 charset 白名单
# 在边界拒绝 `..` 与分隔符（与 raster_png_path 同款纪律）。
# GOAL-20261130-02（additive）：扩展名族纳入实际存在且经 /export/download
# 下载的成品格式 —— 此前 png/jpg/jpeg/svg/pdf 白名单把 GeoJSON / 时序动画
# （apng/gif）/ 逐帧 ZIP / 图册 manifest.json / 工程包 ZIP / GeoTIFF 挡在
# 台账外（下载链可见、会话目录隐身的归档漏点）。charset 边界不变：
# stem 仍拒绝 `..` 与路径分隔符，扩展名穷举白名单。
_EXPORT_NAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_-]*\.(png|jpg|jpeg|svg|pdf|geojson|json|csv|zip|gif|apng|tif|tiff)\Z"
)


def is_export_ref(ref: str) -> bool:
    """会话内导出成品 ref（路径不透明 cursor；文件路径是实现细节）。"""
    return isinstance(ref, str) and ref.startswith(_EXPORT_REF_PREFIX)


def export_file_path(ref: str) -> Optional["Path"]:
    """ref:export/<filename> → 全局 exports 目录下的成品路径（非法名 → None）。

    F14：目录段委托 export_paths.exports_root()（调用时取值单一真相）——
    与 map.py 写盘、artifact_lifecycle sweep 同一派生点。
    """
    filename = ref[len(_EXPORT_REF_PREFIX):]
    if not _EXPORT_NAME_RE.match(filename or ""):
        return None
    from app.services.export_paths import exports_root

    return exports_root() / filename


def export_ref_exists(session_id: str, ref: str) -> bool:
    """导出成品活性（O(1) stat；session_id 不参与 —— 文件名全局唯一）。"""
    path = export_file_path(ref)
    if path is None:
        return False
    try:
        return path.is_file()
    except OSError:  # noqa: BLE001 — stat 失败按不存活（诚实保守）
        return False


# ── Fabric GeoParquet 磁盘工件 V6（ADR-0249 Wave 3）───────────────────────
# ref:fabric-parquet/<id> → DATA_DIR/<sid>/fabric-geoparquet/<id>.parquet 的
# 一等生存期：与 raster disk-cursor 完全同形（注册 + O(1) stat 探测 + GC
# unlink）。此前该 ref 只写不读（无 resolver、无台账、GC 盲区）—— V6 起是
# ledger 一等公民。路径派生单点：``fabric_parquet_path`` 是唯一路径真相，
# 写入侧（materialization_service）必须复用同一派生，绝不另起目录约定。

_FABRIC_PARQUET_REF_PREFIX = "ref:fabric-parquet/"


def is_fabric_parquet_ref(ref: str) -> bool:
    """GeoParquet 磁盘工件 ref（路径不透明 cursor；文件路径是实现细节）。"""
    return isinstance(ref, str) and ref.startswith(_FABRIC_PARQUET_REF_PREFIX)


def fabric_parquet_path(session_id: str, ref: str) -> Optional["Path"]:
    """ref:fabric-parquet/<id> → 会话 fabric-geoparquet 目录下的路径。

    与 raster_png_path 同款：session/ref id 双 charset 白名单（`..` 与分隔符
    在边界即拒绝），DATA_DIR 调用时实时取值（monkeypatch/配置变更即刻生效）。
    """
    artifact_id = ref[len(_FABRIC_PARQUET_REF_PREFIX):]
    if not artifact_id or not _RASTER_ID_RE.match(artifact_id):
        return None
    if not _RASTER_ID_RE.match(session_id or ""):
        return None
    from app.core.config import settings

    return Path(settings.DATA_DIR) / session_id / "fabric-geoparquet" / (
        f"{artifact_id}.parquet"
    )


def fabric_parquet_ref_exists(session_id: str, ref: str) -> bool:
    """GeoParquet 工件活性（O(1) stat；路径非法 → False）。"""
    path = fabric_parquet_path(session_id, ref)
    if path is None:
        return False
    try:
        return path.is_file()
    except OSError:  # noqa: BLE001 — stat 失败按不存活（诚实保守）
        return False


# ── GOAL-02：COG 栅格工件 disk-cursor（fabric-cog）────────────────────────
# ref:fabric-cog/<id> → DATA_DIR/<sid>/fabric-cog/<id>.tif。coverage 受控
# 读取与远程 COG 物化共用（raster_materialization.publish_cog_artifact）。
_FABRIC_COG_REF_PREFIX = "ref:fabric-cog/"


def fabric_cog_path(session_id: str, ref: str) -> Optional["Path"]:
    """ref:fabric-cog/<id> → 会话 fabric-cog 目录下的 COG 路径。

    与 fabric_parquet_path 同款：session/ref id 双 charset 白名单（`..` 与
    分隔符在边界即拒绝），DATA_DIR 调用时实时取值。
    """
    artifact_id = ref[len(_FABRIC_COG_REF_PREFIX):]
    if not artifact_id or not _RASTER_ID_RE.match(artifact_id):
        return None
    if not _RASTER_ID_RE.match(session_id or ""):
        return None
    from app.core.config import settings

    return Path(settings.DATA_DIR) / session_id / "fabric-cog" / f"{artifact_id}.tif"


def fabric_cog_ref_exists(session_id: str, ref: str) -> bool:
    """COG 工件活性（O(1) stat；路径非法 → False）。"""
    path = fabric_cog_path(session_id, ref)
    if path is None:
        return False
    try:
        return path.is_file()
    except OSError:  # noqa: BLE001
        return False


# ── Lakehouse Cube 磁盘工件 V6（ADR-0249 Wave 7）─────────────────────────
# ref:cube/<id> → DATA_DIR/<sid>/lakehouse-cubes/<id>.zarr（**目录**形态
# 的 disk-cursor —— zarr store 是目录树）。与 raster/fabric-parquet 完全
# 同形（注册 + O(1) 探测 + GC 清除），仅"文件 → 目录"语义差。

_CUBE_REF_PREFIX = "ref:cube/"


def is_cube_ref(ref: str) -> bool:
    """lakehouse cube ref（路径不透明 cursor；目录路径是实现细节）。"""
    return isinstance(ref, str) and ref.startswith(_CUBE_REF_PREFIX)


def cube_store_path(session_id: str, ref: str) -> Optional["Path"]:
    """ref:cube/<id> → 会话 lakehouse-cubes 目录下的 zarr store 路径。"""
    cube_id = ref[len(_CUBE_REF_PREFIX):]
    if not cube_id or not _RASTER_ID_RE.match(cube_id):
        return None
    if not _RASTER_ID_RE.match(session_id or ""):
        return None
    from app.core.config import settings

    return Path(settings.DATA_DIR) / session_id / "lakehouse-cubes" / cube_id


def cube_ref_exists(session_id: str, ref: str) -> bool:
    """cube 活性（O(1) is_dir；路径非法 → False）。"""
    path = cube_store_path(session_id, ref)
    if path is None:
        return False
    try:
        return path.is_dir()
    except OSError:  # noqa: BLE001 — stat 失败按不存活（诚实保守）
        return False


async def probe_ref(
    session_id: str,
    ref: str,
    *,
    session_data_manager: Any = None,
) -> Optional[Dict[str, object]]:
    """统一 ref 探测：session store descriptor（geojson/heatmap/chart…）或
    磁盘栅格 stat（ref:raster/*）。返回 None = 不存活/不可判定。

    raster 分支返回合成 descriptor（kind=raster_png）—— 消费方
    （sweep/completion/repair）无需感知存储介质差异。
    """
    if is_raster_ref(ref):
        # stat 是同步 O(1) —— 线程卸载避免事件循环阻塞（NFS 等慢盘纪律）。
        import asyncio as _asyncio

        exists = await _asyncio.to_thread(raster_ref_exists, session_id, ref)
        return {"kind": "raster_png", "exists": exists} if exists else None
    if is_fabric_parquet_ref(ref):
        import asyncio as _asyncio

        exists = await _asyncio.to_thread(fabric_parquet_ref_exists, session_id, ref)
        return {"kind": "fabric_geoparquet", "exists": exists} if exists else None
    if is_cube_ref(ref):
        import asyncio as _asyncio

        exists = await _asyncio.to_thread(cube_ref_exists, session_id, ref)
        return {"kind": "lakehouse_cube", "exists": exists} if exists else None
    if is_export_ref(ref):
        import asyncio as _asyncio

        exists = await _asyncio.to_thread(export_ref_exists, session_id, ref)
        return {"kind": "map_export", "exists": exists} if exists else None
    if session_data_manager is None:
        from app.services.session_data import session_data_manager

        session_data_manager = session_data_manager
    try:
        return await session_data_manager.get_ref_descriptor(session_id, ref)
    except Exception:  # noqa: BLE001
        return None


def _default_ttl() -> Optional[float]:
    """Redis 后端的会话数据 TTL（best-effort；内存 LRU 后端无过期）。"""
    try:
        from app.services.session_data_redis import DATA_TTL

        return float(DATA_TTL)
    except Exception:  # noqa: BLE001
        return None


async def register_artifact(
    session_id: str,
    *,
    artifact_id: str,
    artifact_type: Optional[str] = None,
    producer_capability: str = "",
    producer_tool: str = "",
    producer_node: str = "",
    inputs: Optional[Sequence[str]] = None,
    descriptor: Optional[Dict[str, object]] = None,
    revision: int = 0,
    metadata: Optional[Dict[str, object]] = None,
    profile_digest: Optional[Dict[str, object]] = None,
    lock: Any = None,
    store: Any = None,
) -> Optional[ArtifactRecord]:
    """注册/更新一条产物记录（幂等 upsert；同 capability 换 ref 自动 supersede）。

    返回写入后的记录；失败（锁降级/存储异常）返回 None —— 注册是增值
    记录，绝不阻断工具路径。``lock``：调用方已持有 per-session lock 时
    透传复用（避免非重入自锁）；否则内部获取。

    ``profile_digest``（V4，ADR-0104 #4，additive）：DatasetProfileV3 派生的
    有界画像 digest（形状见 data_profile.profiler.profile_digest）。在场时
    写入 ``metadata["profile_digest"]`` 并派生确定性检索键
    ``metadata["profile_ref"]`` —— ArtifactContract.profile_ref 由此获得
    真实生产方。缺席 → 不写（诚实缺省，绝不虚构）。
    """
    from app.services.distributed_lock import mutation_session_lock

    if not session_id or not artifact_id:
        return None
    if lock is not None and getattr(lock, "lost", False):
        return None  # 锁已丢失：不再写共享状态
    now = time.time()
    ttl = _default_ttl()

    async def _mutate(backend: Any) -> Optional[ArtifactRecord]:
        records = await _load_records(session_id, backend)
        existing = records.get(artifact_id)
        rec = existing or ArtifactRecord(
            artifact_id=artifact_id,
            session_id=session_id,
            created_at=now,
            storage_ref=artifact_id,
        )
        rec.artifact_type = artifact_type or rec.artifact_type or infer_artifact_type(
            artifact_id
        )
        if producer_capability:
            rec.producer_capability = producer_capability
        if producer_tool:
            rec.producer_tool = producer_tool
        if producer_node:
            rec.producer_node = producer_node
        rec.inputs = [str(i) for i in (inputs or rec.inputs) if i][:16]
        rec.revision = int(revision or rec.revision)
        rec.updated_at = now
        if ttl:
            rec.expires_at = now + ttl
        for k, v in _descriptor_fields(descriptor).items():
            setattr(rec, k, v)
        if metadata:
            # 新键在前、旧键补后（同 update_record_metadata）：metadata 满 24
            # 键时 to_dict 按插入序截断 —— 丢陈旧复用证据 = 保守 miss；旧键
            # 在前则会静默丢本次写入的 staleness/指纹等新证据（不安全）。
            merged = dict(metadata)
            for k, v in rec.metadata.items():
                merged.setdefault(k, v)
            rec.metadata = dict(list(merged.items())[:MAX_RECORD_METADATA_KEYS])
        if isinstance(profile_digest, dict) and profile_digest:
            # V4：profile link 生产方（有界、确定性、无时间戳）。检索键 =
            # f"profile:v3:{artifact_id}@{revision}"（与 profiler LRU 的
            # revision 键控同一新鲜度机制 —— 不新建存储）。
            merged = dict(rec.metadata)
            merged.setdefault(
                "profile_ref",
                f"profile:v3:{str(artifact_id)[:120]}@{int(rec.revision or 0)}",
            )
            merged["profile_digest"] = {
                str(k)[:96]: v
                for k, v in list(profile_digest.items())[:_PROFILE_DIGEST_MAX_KEYS]
                if k != "created_at"  # 决定论：时间戳永不入证据
            }
            rec.metadata = merged
        # 复活必须先验尸（audit §6.2.1）：expired/failed/superseded 记录
        # 此前被重注册无条件拉回 valid —— 从不探测载荷的调用方（如
        # geocompute ARTIFACT_REGISTER 裸 ref_id）能把死载荷标记成 valid。
        # 现在：终态记录先 probe（统一探测面，raster 走磁盘 stat），命中
        # 才复活 valid；miss 保持诚实 expired 并把证据写回 metadata/返回值。
        # 快路径（valid/stale 重注册、新记录）保持无探测（热路径零成本）。
        if existing is not None and existing.status in (
            A_EXPIRED, A_FAILED, A_SUPERSEDED,
        ):
            revived = await probe_ref(session_id, artifact_id) is not None
            rec.status = A_VALID if revived else A_EXPIRED
            if not revived:
                merged_md = dict(rec.metadata)
                merged_md["revival_probe"] = "miss"
                rec.metadata = merged_md  # to_dict 有界截断（≤24 键）兜底
        else:
            rec.status = A_VALID  # 重注册（重试成功）/ 新记录 / 快路径
        # 同 capability 换 ref → 旧产物 superseded（replacement 链）
        if producer_capability:
            prev = None
            for aid, other in records.items():
                if (
                    aid != artifact_id
                    and other.producer_capability == producer_capability
                    and other.status == A_VALID
                ):
                    if prev is None or other.updated_at > records[prev].updated_at:
                        prev = aid
            if prev is not None:
                records[prev].status = A_SUPERSEDED
                records[prev].updated_at = now
                rec.replaces = prev
        records[artifact_id] = rec
        if lock is not None and getattr(lock, "lost", False):
            return None
        await _save_records(session_id, _evict(records), backend)
        return rec

    try:
        if lock is not None:
            from app.services.session_data import session_data_manager as sdm

            return await _mutate(store if store is not None else sdm)
        async with mutation_session_lock(session_id, fail_on_degraded=False) as lock:
            from app.services.session_data import session_data_manager as sdm

            return await _mutate(store if store is not None else sdm)
    except Exception:  # noqa: BLE001 — 注册失败只影响记录，不影响产物
        logger.warning(
            "[ArtifactRegistry] register failed session=%s artifact=%s",
            session_id, artifact_id,
        )
        return None


def _merge_failure_counts(failures: List[Dict[str, object]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in failures:
        code = str(item.get("reason_code") or "")
        if code:
            counts[code] = counts.get(code, 0) + 1
    return counts


def _empty_artifact_merge_report() -> Dict[str, object]:
    return {
        "merged": 0,
        "skipped_existing": 0,
        "skipped_conflicts": 0,
        "failures": [],
        "failure_counts": {},
    }


class _ArtifactMergeIOError(RuntimeError):
    """带阶段的合并整体读写失败（ADR-0353 WP6③；typed，不外泄堆栈）。"""

    def __init__(self, stage: str, cause: BaseException) -> None:
        super().__init__(f"{stage}: {type(cause).__name__}")
        self.stage = stage
        self.cause = cause


def _io_failure_artifact_merge_report(
    stage: str, cause: BaseException,
) -> Dict[str, object]:
    """整体读写失败的原因码报告（不再以空报告冒充「source 无产物」）。"""
    failures: List[Dict[str, object]] = [{
        "reason_code": ARTIFACT_MERGE_IO_FAILURE,
        "stage": stage,
        "detail": str(type(cause).__name__)[:40],
    }]
    return {
        "merged": 0,
        "skipped_existing": 0,
        "skipped_conflicts": 0,
        "failures": failures,
        "failure_counts": _merge_failure_counts(failures),
    }


def _same_registration(
    source_record: ArtifactRecord,
    target_record: ArtifactRecord,
    target_session_id: str,
) -> bool:
    """同 id 幂等判定：除会话归属外的登记字段逐字段一致。

    不使用序列化哈希：dataclass  equality 对 inputs 顺序、status/replaces/
    created_at/inputs/metadata 等登记事实逐项比较；session_id 按合并目标
    归一化（复制时唯一允许改写的字段）。
    """
    desired = ArtifactRecord.from_dict(source_record.to_dict())
    desired.session_id = target_session_id
    return desired == target_record


def _diagnose_lineage_failures(
    source_records: Dict[str, ArtifactRecord],
    final_ids: set[str],
    failures: List[Dict[str, object]],
) -> None:
    """血缘边诊断（纯诊断，不改变已落账登记；异常由调用方独立分型）。

    在全部可复制条目落地后执行：source 内部前向引用（子产物先于输入
    产物登记）不误判 missing。重复合并时已存在的同登记条目同样参与
    诊断 —— 失败事实每次如实披露，不变成静默 skip。
    """
    for aid, rec in source_records.items():
        seen_inputs: set[str] = set()
        duplicate_reported: set[str] = set()
        for raw_dep in list(rec.inputs or [])[:16]:
            dep = str(raw_dep or "")
            if not dep:
                continue
            if dep in seen_inputs and dep not in duplicate_reported:
                duplicate_reported.add(dep)
                failures.append({
                    "artifact_id": aid,
                    "input": dep,
                    "reason_code": ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE,
                    "detail": "source registration repeats the same lineage edge",
                })
            seen_inputs.add(dep)
        for dep in sorted(seen_inputs):
            if dep not in final_ids:
                failures.append({
                    "artifact_id": aid,
                    "input": dep,
                    "reason_code": ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING,
                    "detail": "lineage input is absent from source and target ledgers",
                })


async def merge_session_artifacts(
    target_session_id: str,
    source_session_id: str,
    *,
    backend: Any = None,
) -> Dict[str, object]:
    """把 source 会话登记的产物账本合并进 target（ADR-0347 WP5）。

    「以来源会话的登记为准」：条目按 source 的记录**原样**落入 target
    （status / replaces / created_at / inputs 全保留，仅 session_id 改写
    为 target）—— 血缘边（inputs / replaces）随条目落地在 target 图中
    重建，不重算、不晋升、不复活终态记录。幂等：artifact_id 已在
    target 且登记逐字段一致的条目跳过（首合并后重复合并不重复计入）。

    ADR-0351 WP4：血缘重建失败独立分型并逐件披露，不混入决策条目失败：
    - ``source_artifact_missing``：血缘输入在 source 与 target 账本都
      不存在，边没有可落地端点（产物登记本身仍按来源事实复制）；
    - ``target_registration_conflict``：target 已有同 id 但登记事实不
      一致的产物，target 登记胜出、source 条目不覆写；
    - ``lineage_edge_duplicate``：source 登记的 inputs 中同一边重复。
    返回 ``merged/skipped_existing/skipped_conflicts`` 计数与
    ``failures/failure_counts`` 逐项事实；登记保存之后的血缘诊断失败
    不影响 ``merged`` 事实计数，只以 ``artifact_merge_diagnostic_failed``
    与 ``lineage_diagnostics`` 降级披露（ADR-0355 WP4）。source 账本缺席
    （成功读到空账本）
    → ``merged=0`` 空报告（事实 0）；**整体读写失败**（source/target 账本
    读取或 target 保存抛错，ADR-0353 WP6③）→ ``artifact_merge_io_failure``
    原因码 + 失败阶段（``source_load``/``target_load``/``target_save``）
    披露；非 IO 的编排异常走独立原因码 ``artifact_merge_failed``
    （stage=``merge``）—— 两者都不再以空报告静默通过。只写 target，
    source 账本只读。
    """
    from app.services.distributed_lock import mutation_session_lock
    from app.services.session_data import session_data_manager as sdm

    backend = backend if backend is not None else sdm
    try:
        source_records = await _load_records(source_session_id, backend)
    except Exception as exc:  # noqa: BLE001 — 读失败按原因码披露（非静默空）
        logger.warning(
            "[ArtifactRegistry] merge source load failed target=%s source=%s: %s",
            target_session_id, source_session_id, type(exc).__name__,
        )
        return _io_failure_artifact_merge_report("source_load", exc)
    if not source_records:
        return _empty_artifact_merge_report()

    async def _mutate() -> Dict[str, object]:
        try:
            records = await _load_records(target_session_id, backend)
        except Exception as exc:  # noqa: BLE001
            raise _ArtifactMergeIOError("target_load", exc) from exc
        merged = 0
        skipped = 0
        conflicts = 0
        failures: List[Dict[str, object]] = []
        for aid, rec in source_records.items():
            if aid in records:
                if _same_registration(rec, records[aid], target_session_id):
                    skipped += 1
                else:
                    conflicts += 1
                    failures.append({
                        "artifact_id": aid,
                        "reason_code": ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT,
                        "detail": "target already carries a different registration",
                    })
                continue
            new_rec = ArtifactRecord.from_dict(rec.to_dict())
            new_rec.session_id = target_session_id
            records[aid] = new_rec
            merged += 1
        if merged:
            try:
                await _save_records(
                    target_session_id, _evict(records), backend)
            except Exception as exc:  # noqa: BLE001
                raise _ArtifactMergeIOError("target_save", exc) from exc
        # ADR-0355 WP4：计数/保存与诊断拆开。到这里登记复制已经落定
        # （或无需落盘）；血缘诊断只是派生检查，异常不得进入外层
        # ``artifact_merge_failed`` 兜底并把已落账 merged 打回 0。
        final_ids = set(records)
        diagnostic_failure: Optional[Exception] = None
        try:
            _diagnose_lineage_failures(source_records, final_ids, failures)
        except Exception as exc:  # noqa: BLE001 — 诊断面 typed 降级
            diagnostic_failure = exc
            failures.append({
                "artifact_id": None,
                "input": None,
                "reason_code": ARTIFACT_MERGE_DIAGNOSTIC_FAILED,
                "stage": "lineage_diagnostic",
                "detail": str(type(exc).__name__)[:40],
            })
        # 纯幂等命中（merged=0）不落盘 —— 避免无谓的 store 覆写。
        report = {
            "merged": merged,
            "skipped_existing": skipped,
            "skipped_conflicts": conflicts,
            "failures": failures,
            "failure_counts": _merge_failure_counts(failures),
        }
        if diagnostic_failure is not None:
            report["lineage_diagnostics"] = {
                "available": False,
                "reason_code": ARTIFACT_MERGE_DIAGNOSTIC_FAILED,
            }
        return report

    try:
        async with mutation_session_lock(
                target_session_id, fail_on_degraded=False):
            return await _mutate()
    except _ArtifactMergeIOError as exc:
        logger.warning(
            "[ArtifactRegistry] merge IO failed target=%s source=%s stage=%s: %s",
            target_session_id, source_session_id, exc.stage,
            type(exc.cause).__name__,
        )
        return _io_failure_artifact_merge_report(exc.stage, exc.cause)
    except Exception as exc:  # noqa: BLE001 — 合并失败只影响记录，不影响产物
        logger.warning(
            "[ArtifactRegistry] merge failed target=%s source=%s: %s",
            target_session_id, source_session_id, type(exc).__name__,
        )
        # 非 IO 的通用兜底用独立原因码（review P1-5）：stage=merge 的
        # io_failure 会误导按「IO 失败」分诊。
        failures: List[Dict[str, object]] = [{
            "reason_code": ARTIFACT_MERGE_FAILED,
            "stage": "merge",
            "detail": str(type(exc).__name__)[:40],
        }]
        return {
            "merged": 0,
            "skipped_existing": 0,
            "skipped_conflicts": 0,
            "failures": failures,
            "failure_counts": _merge_failure_counts(failures),
        }


async def register_tool_artifact(
    session_id: str,
    ref: str,
    *,
    tool: str = "",
    result: Optional[Dict[str, object]] = None,
    analysis_key: Optional[str] = None,
    input_shapes: Optional[Dict[str, dict]] = None,
    raster_fingerprints: Optional[Dict[str, str]] = None,
    ref_revisions: Optional[Dict[str, int]] = None,
    inputs: Optional[List[str]] = None,
    profile_digest: Optional[Dict[str, object]] = None,
) -> Optional[ArtifactRecord]:
    """dispatch/chart seam 的便捷注册（无 capability 上下文；type 由推断得出）。

    ``analysis_key``/``input_shapes``（V2 P10）：分析指纹与输入形状快照，
    写入 metadata 供 analysis_reuse 跨轮次确定性复用。任一缺席不阻塞
    注册（复用是增值记录，不是产物成立的条件）。
    ``raster_fingerprints``（V3，ADR-0089）：输入栅格路径 → 内容指纹
    （grid+降采样样本），复用复核时重算比对 —— 同路径 in-place 重写不再
    错误命中旧产物。
    ``ref_revisions``（V3 data foundation）：输入 ref → content_revision
    快照，捕获保形状的属性覆写（形状指纹盲区）；复核见
    analysis_reuse.find_reusable_artifact。
    ``inputs``（V3 data foundation）：本产物消费的上游 ref（dispatch
    参数级血缘捕获），写台账血缘边 —— 会话血缘图由此覆盖 dispatch 接缝
    （审计 Agent C 缺口 #1）；register_artifact 内部有界（≤16），此处
    先剔除自引用。
    ``profile_digest``（V4，ADR-0104 #4）：DatasetProfileV3 派生的有界画像
    digest。缺席时**惰性派生**：本 ref 的 session descriptor（store 时一次
    遍历产物，O(1) 读取）可得即投影 —— profile_ref 的真实生产方；描述符
    缺席/派生失败 → None（诚实缺省，绝不虚构）。
    """
    if not ref or not str(ref).startswith("ref:"):
        return None
    if profile_digest is None:
        try:
            from app.services.data_profile.profiler import descriptor_profile_digest
            from app.services.session_data import session_data_manager

            descriptor = await session_data_manager.get_ref_descriptor(session_id, ref)
            profile_digest = descriptor_profile_digest(descriptor, ref=ref)
        except Exception:  # noqa: BLE001 — digest 是增值记录，绝不阻断注册
            profile_digest = None
    metadata: Dict[str, object] = {"seam": "dispatch"} if result is None else {
        "seam": "dispatch",
        "result_type": str(result.get("type") or "")[:32],
    }
    if analysis_key:
        metadata["analysis_key"] = str(analysis_key)[:128]
    if input_shapes:
        # 有界：最多 8 个输入 ref × {feature_count, geometry_types}。
        metadata["input_shapes"] = {
            str(k)[:96]: dict(v) for k, v in list(input_shapes.items())[:8]
            if isinstance(v, dict)
        }
    if raster_fingerprints:
        # 有界：最多 4 个栅格路径 × 64 hex 指纹。
        metadata["input_raster_fps"] = {
            str(k)[:128]: str(v)[:64]
            for k, v in list(raster_fingerprints.items())[:4]
            if isinstance(v, str)
        }
    if ref_revisions:
        # 有界：最多 8 个输入 ref × revision 计数器。
        metadata["input_ref_revisions"] = {
            str(k)[:96]: int(v) for k, v in list(ref_revisions.items())[:8]
            if isinstance(v, int) and v > 0
        }
    return await register_artifact(
        session_id,
        artifact_id=ref,
        artifact_type=infer_artifact_type(ref, result=result),
        producer_tool=tool,
        inputs=[str(i) for i in (inputs or []) if i and i != ref],
        metadata=metadata,
        profile_digest=profile_digest,
    )


async def get_artifact(
    session_id: str, artifact_id: str
) -> Optional[ArtifactRecord]:
    from app.services.session_data import session_data_manager

    if not session_id or not artifact_id:
        return None
    try:
        records = await _load_records(session_id, session_data_manager)
        return records.get(artifact_id)
    except Exception:  # noqa: BLE001
        return None


async def list_artifacts(session_id: str) -> List[ArtifactRecord]:
    from app.services.session_data import session_data_manager

    try:
        records = await _load_records(session_id, session_data_manager)
        return sorted(records.values(), key=lambda r: r.updated_at)
    except Exception:  # noqa: BLE001
        return []


async def mark_status(session_id: str, artifact_id: str, status: str) -> bool:
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_data import session_data_manager

    if not session_id or not artifact_id:
        return False
    # 状态是有限集合：不收自由串（与 update_record_metadata 同纪律）
    if status not in (A_VALID, A_STALE, A_EXPIRED, A_SUPERSEDED, A_FAILED):
        return False
    try:
        async with session_lock_registry.lock(session_id, fail_on_degraded=False):
            records = await _load_records(session_id, session_data_manager)
            rec = records.get(artifact_id)
            if rec is None:
                return False
            rec.status = status
            rec.updated_at = time.time()
            await _save_records(session_id, records, session_data_manager)
            return True
    except Exception:  # noqa: BLE001
        return False


async def update_record_metadata(
    session_id: str,
    artifact_id: str,
    *,
    metadata: Optional[Dict[str, object]] = None,
    status: Optional[str] = None,
) -> bool:
    """V3 data foundation 的增量记录更新（不复活、不重注册）。

    - ``metadata``：**浅合并**进既有 metadata（同键覆盖）；合并后仍受
      MAX_RECORD_METADATA_KEYS 硬界（超出按 dict 插入序截断，先到先留）；
    - ``status``：显式状态转移（stale 标记传播等）；传非法状态值按
      False 处理（状态集是有限集合，不收自由串）；
    - 与 mark_status 同锁序同容错：更新失败只影响记录，绝不阻断调用方。
    """
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_data import session_data_manager

    if not session_id or not artifact_id:
        return False
    if status is not None and status not in (
        A_VALID, A_STALE, A_EXPIRED, A_SUPERSEDED, A_FAILED
    ):
        return False
    if metadata is None and status is None:
        return False
    try:
        async with session_lock_registry.lock(session_id, fail_on_degraded=False):
            records = await _load_records(session_id, session_data_manager)
            rec = records.get(artifact_id)
            if rec is None:
                return False
            if metadata:
                new_kv = {
                    str(k): v for k, v in list(metadata.items())[:MAX_RECORD_METADATA_KEYS]
                }
                # 新键插前、旧键补后（同键新值胜）：metadata 满时截断丢弃
                # 的是旧键 —— 丢陈旧复用证据 = 保守 miss（安全方向）；
                # 反过来会静默丢 staleness/fingerprint 等新证据（不安全）。
                merged = dict(new_kv)
                for k, v in rec.metadata.items():
                    merged.setdefault(str(k), v)
                rec.metadata = dict(list(merged.items())[:MAX_RECORD_METADATA_KEYS])
            if status is not None:
                rec.status = status
            rec.updated_at = time.time()
            await _save_records(session_id, records, session_data_manager)
            return True
    except Exception:  # noqa: BLE001
        return False


async def _load_chapter_fresh(session_id: str) -> Optional[Dict[str, object]]:
    """从 store 重载当前章节（活引用必须来自实时真相，不吃调用方快照）。"""
    try:
        from app.services.session_plan import load_session_plan

        plan = await load_session_plan(session_id)
        return plan.gis_chapter if plan is not None else None
    except Exception:  # noqa: BLE001
        return None


async def _load_mapspec_fresh(session_id: str) -> Optional[Dict[str, object]]:
    try:
        from app.services.mapspec_store import mapspec_store

        return await mapspec_store.get_mapspec(session_id)
    except Exception:  # noqa: BLE001
        return None


async def load_records_for_plan(
    session_id: str,
    chapter: Optional[Dict[str, object]],
    mapspec: Optional[Dict[str, object]],
) -> set[str]:
    """当前活引用集合（章节行 + MapSpec sources + 组件 chartRef）。

    注意：本函数不做 I/O —— 传 None 只表示"该来源缺席"；sweep/GC 在
    缺省时先经 `_load_chapter_fresh`/`_load_mapspec_fresh` 取实时真相。
    """
    live: set[str] = set()

    def _add(ref: Any) -> None:
        if isinstance(ref, str) and ref.startswith("ref:"):
            live.add(ref)

    if isinstance(chapter, dict):
        for row in list(chapter.get("data_requirements") or []) + list(
            chapter.get("analysis_steps") or []
        ):
            if isinstance(row, dict):
                _add(row.get("bound_ref"))
    if isinstance(mapspec, dict):
        raw_sources = mapspec.get("sources")
        source_defs: Iterable[Dict[str, object]]
        if isinstance(raw_sources, dict):
            source_defs = [v for v in raw_sources.values() if isinstance(v, dict)]
        else:
            source_defs = [s for s in (raw_sources or []) if isinstance(s, dict)]
        for src in source_defs:
            for key in ("ref", "ref_id", "image_ref", "imageRef", "result_ref"):
                _add(src.get(key))
        for comp in (mapspec.get("layout") or {}).get("components") or []:
            if isinstance(comp, dict):
                opts = comp.get("options") or {}
                _add(opts.get("chartRef"))
                # V4 review 修复：table_panel 的 tableRef 是独立绑定面 ——
                # 不入活集合会被 sweep 判 stale → GC 删掉仍在用的表数据。
                _add(opts.get("tableRef"))
    try:
        from app.services.georeferencing.refs import active_georef_artifact_ids

        for aid in active_georef_artifact_ids(session_id):
            _add(aid)
    except Exception:  # noqa: BLE001 — G48 purge/inactive defensive fail-open
        pass
    return live


async def sweep_statuses(
    session_id: str,
    *,
    chapter: Optional[Dict[str, object]] = None,
    mapspec: Optional[Dict[str, object]] = None,
) -> Dict[str, List[str]]:
    """生命周期巡检（派生状态刷新，不删数据）：

    - expired：store 探测 ref 缺失（TTL/LRU 驱逐）；
    - stale：ref 存活但不在活引用集合（行/spec/组件都不再指向它）；
    - valid：ref 存活且仍被引用（superseded 保持不变）。

    返回 ``{"expired": [...], "stale": [...], "valid": [...]}``。
    """
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_data import session_data_manager

    empty: Dict[str, List[str]] = {"expired": [], "stale": [], "valid": []}
    if not session_id:
        return empty
    # chapter 缺省 → 实时加载（review 终审 F3：默认参数此前把行绑定整个
    # 排除在活集合外，行绑定产物会被误判 stale）
    if chapter is None:
        chapter = await _load_chapter_fresh(session_id)
    try:
        records = await _load_records(session_id, session_data_manager)
    except Exception:  # noqa: BLE001
        return empty
    if not records:
        return empty

    if mapspec is None:
        mapspec = await _load_mapspec_fresh(session_id)

    async def _probe(aid: str) -> Tuple[str, Optional[dict]]:
        # V4：统一探测面 —— 磁盘栅格（ref:raster/*）走 stat，其余走 store
        # descriptor（sweep 对 raster 记录不再恒 None → 不再假 expired）。
        return aid, await probe_ref(session_id, aid)

    probed = dict(
        await asyncio.gather(*(_probe(aid) for aid in records.keys()))
    )
    # 回写守卫基线：探测前快照的状态（下面的循环会就地改 rec.status，先取）。
    # 探测与持锁保存之间若有并发状态写（register_artifact 复活终态记录 →
    # valid / mark_status），旧 bucket 不得覆盖 fresh 状态。
    seen_status = {aid: rec.status for aid, rec in records.items()}
    live = await load_records_for_plan(session_id, chapter, mapspec)
    now = time.time()
    result: Dict[str, List[str]] = {"expired": [], "stale": [], "valid": []}
    changed = False
    for aid, rec in records.items():
        if rec.status == A_SUPERSEDED or rec.status == A_FAILED:
            continue  # 终态记录不巡检
        desc = probed.get(aid)
        if desc is None:
            if rec.status != A_EXPIRED:
                rec.status = A_EXPIRED
                rec.updated_at = now
                changed = True
            result["expired"].append(aid)
        elif aid not in live:
            if rec.status != A_STALE:
                rec.status = A_STALE
                rec.updated_at = now
                changed = True
            result["stale"].append(aid)
        else:
            if rec.status != A_VALID:
                rec.status = A_VALID
                rec.updated_at = now
                changed = True
            result["valid"].append(aid)
    if changed:
        try:
            async with session_lock_registry.lock(session_id, fail_on_degraded=False):
                fresh = await _load_records(session_id, session_data_manager)
                for aid, bucket in (
                    [(a, "expired") for a in result["expired"]]
                    + [(a, "stale") for a in result["stale"]]
                    + [(a, "valid") for a in result["valid"]]
                ):
                    if (
                        aid in fresh
                        and fresh[aid].status == seen_status.get(aid)
                        and fresh[aid].status not in (
                            A_SUPERSEDED,
                            A_FAILED,
                        )
                    ):
                        fresh[aid].status = bucket
                        fresh[aid].updated_at = now
                await _save_records(session_id, fresh, session_data_manager)
        except Exception:  # noqa: BLE001 — 状态刷新失败下次巡检重试
            logger.info("[ArtifactRegistry] sweep persist skipped session=%s", session_id)
    return result


# V3 data foundation（§十四保护规则）：这些持久层是用户/工作空间级资产，
# 即使处于 GC 态也绝不由孤儿回收删除（plan/execute 双侧同规则 —— 仅在
# planner 里声明而执行器不执行 = 假保护）。
_GC_PROTECTED_TIERS = ("workspace", "persistent")


def _gc_protection_skip(aid: str, records: Dict[str, ArtifactRecord]) -> Optional[str]:
    """孤儿回收的额外保护判定（返回保护原因；None = 不保护）。

    - 导出成品（ref:export/*）：用户交付物，物理生命周期归 exports 目录
      策略 —— 会话孤儿回收绝不 unlink（ADR-0211）；
    - 持久层 workspace/persistent：用户/工作空间资产；
    - 血缘根保留：仍是任一 ``valid`` 记录上游的记录（删除断链会让
      replay/resume 失去重建依据）。
    """
    if is_export_ref(aid):
        return "user export deliverable"
    rec = records.get(aid)
    if rec is not None:
        md = rec.metadata if isinstance(rec.metadata, dict) else {}
        if str(md.get("persistence_tier") or "") in _GC_PROTECTED_TIERS:
            return f"persistence_tier={md.get('persistence_tier')}"
    valid_inputs: set = set()
    pending = [parent for other in records.values() if other.status == A_VALID
               for parent in other.inputs]
    while pending:
        parent = pending.pop()
        if parent in valid_inputs:
            continue
        valid_inputs.add(parent)
        ancestor = records.get(parent)
        if ancestor is not None:
            pending.extend(ancestor.inputs)
    if aid in valid_inputs:
        return "retained lineage root (has live downstream)"
    return None


async def collect_orphan_refs(
    session_id: str,
    *,
    chapter: Optional[Dict[str, object]] = None,
    mapspec: Optional[Dict[str, object]] = None,
) -> List[str]:
    """GC：删除「GC 态且不在活引用集合」产物背后的 store ref。

    只删 registry 记录为 superseded/stale/expired/failed 且行/spec/组件
    均不引用的 ref —— 活引用（哪怕记录态未刷新）绝不删除。retry/replan
    产生的新 ref 天然在活集合（行已重绑）。V3：持久层保护与血缘根
    保护在**锁内新鲜账本**上复检（与 gc planner 同规则）。
    """
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_data import session_data_manager

    if not session_id:
        return []
    deleted: List[str] = []
    try:
        records = await _load_records(session_id, session_data_manager)
        if not records:
            return []
        # 调用方快照只作加速初筛；活引用真相在锁内实时重载
        # （review 终审 F2：此前"锁内复检"用同一份陈旧快照重算纯函数，
        # 是空操作 —— 并发 rebind 刚救活的 ref 仍会被删）。
        if chapter is None:
            chapter = await _load_chapter_fresh(session_id)
        if mapspec is None:
            mapspec = await _load_mapspec_fresh(session_id)
        live = await load_records_for_plan(session_id, chapter, mapspec)
        orphans = [
            aid
            for aid, rec in records.items()
            if rec.status in _TERMINAL_GC_STATUSES and aid not in live
            and _gc_protection_skip(aid, records) is None
        ]
        if not orphans:
            return []
        async with session_lock_registry.lock(session_id, fail_on_degraded=True):
            # 锁内复检：重载实时章节/spec 与**账本本身**（review M：外层加载
            # 与获锁之间提交的注册会被 stale records 覆盖丢失），重算活集合
            # （真正的并发 rebind 保护 —— 此刻任何行/源/组件指向的 ref 都不可删）。
            # fail_on_degraded：这是破坏性路径（unlink/delete）—— 降级锁下
            # 的跨 pod 并发不可证明，宁可本轮跳过。
            fresh_chapter = await _load_chapter_fresh(session_id)
            fresh_mapspec = await _load_mapspec_fresh(session_id)
            records = await _load_records(session_id, session_data_manager)
            live_now = await load_records_for_plan(
                session_id, fresh_chapter, fresh_mapspec
            )
            for aid in orphans:
                if aid in live_now:
                    continue
                if _gc_protection_skip(aid, records) is not None:
                    continue  # V3 保护规则按新鲜账本复检
                try:
                    if is_raster_ref(aid):
                        # V4：磁盘栅格孤儿 —— unlink PNG（同一活引用复检纪律）。
                        import asyncio as _asyncio

                        def _unlink(ref: str = aid) -> bool:
                            path = raster_png_path(session_id, ref)
                            if path is None or not path.is_file():
                                return False
                            try:
                                path.unlink()
                                return True
                            except OSError:
                                return False

                        if await _asyncio.to_thread(_unlink):
                            deleted.append(aid)
                            records[aid].status = A_EXPIRED
                            records[aid].updated_at = time.time()
                    elif is_fabric_parquet_ref(aid):
                        # V6（ADR-0249）：GeoParquet 磁盘工件孤儿 —— unlink
                        # parquet（与 raster PNG 同款活引用复检纪律；注册已使其
                        # 对 sweep 可见，不再是 GC 盲区）。
                        import asyncio as _asyncio

                        def _unlink_parquet(ref: str = aid) -> bool:
                            path = fabric_parquet_path(session_id, ref)
                            if path is None or not path.is_file():
                                return False
                            try:
                                path.unlink()
                                return True
                            except OSError:
                                return False

                        if await _asyncio.to_thread(_unlink_parquet):
                            deleted.append(aid)
                            records[aid].status = A_EXPIRED
                            records[aid].updated_at = time.time()
                    elif is_cube_ref(aid):
                        # V6：lakehouse cube 孤儿 —— rmtree zarr store（目录
                        # 形态 disk-cursor；同一活引用复检纪律）。
                        import asyncio as _asyncio
                        import shutil as _shutil

                        def _rmtree_cube(ref: str = aid) -> bool:
                            path = cube_store_path(session_id, ref)
                            if path is None or not path.is_dir():
                                return False
                            try:
                                _shutil.rmtree(path)
                                return True
                            except OSError:
                                return False

                        if await _asyncio.to_thread(_rmtree_cube):
                            deleted.append(aid)
                            records[aid].status = A_EXPIRED
                            records[aid].updated_at = time.time()
                    elif await session_data_manager.delete_ref(session_id, aid):
                        deleted.append(aid)
                        records[aid].status = A_EXPIRED
                        records[aid].updated_at = time.time()
                except Exception:  # noqa: BLE001 — 单个删除失败跳过
                    continue
            await _save_records(session_id, records, session_data_manager)
    except Exception:  # noqa: BLE001 — GC 失败下次再试
        logger.info("[ArtifactRegistry] orphan GC skipped session=%s", session_id)
        return deleted
    return deleted


async def artifact_dependency_report(session_id: str) -> Dict[str, object]:
    """血缘快照（诊断/测试/未来 product-graph 输入；派生只读）。"""
    records = {
        r.artifact_id: r for r in await list_artifacts(session_id)
    }
    graph = build_artifact_graph(records)
    # V2(P2)：契约验证 findings 读回（无 contract_check 键的旧记录 → []）。
    try:
        from app.lib.gis.contract_validation import findings_from_metadata

        contract_findings = {
            aid: findings_from_metadata(r.metadata) for aid, r in records.items()
        }
    except Exception:  # noqa: BLE001 — 投影失败不影响报表主体
        contract_findings = {}
    return {
        "artifacts": [
            {
                "artifact_id": r.artifact_id,
                "type": r.artifact_type,
                "capability": r.producer_capability,
                "tool": r.producer_tool,
                "inputs": r.inputs,
                "status": r.status,
                "feature_count": r.feature_count,
                "empty": r.empty,
                "bbox": r.bbox,
                "replaces": r.replaces,
                "contract_findings": contract_findings.get(r.artifact_id, []),
            }
            for r in records.values()
        ],
        "consumers": {
            aid: graph.consumers(aid)
            for aid in records
            if graph.consumers(aid)
        },
    }
