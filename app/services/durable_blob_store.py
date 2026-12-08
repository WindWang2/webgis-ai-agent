"""Durable Blob Store — the single durable content backend (Wave 1, Goal D).

单一事实源边界（single-truth boundary）：**BlobStore 是唯一的内容持久后端；
本模块不是第二个 registry，也不新增第三份真相** —— 它把既有晋升内容库
（``project_artifacts/<shard4>/<key>.json``，audit §7.1）的提升式存储机制
提炼成最小接口，供 promotion / GC / pin / clone 复用。会话内账本仍归
session store（alias ``artifacts``）；内容寻址真相归这里。

Layout compatibility contract（与 project_artifact_promotion.py:84-90 同一
布局，既有 JSON blob 原样可读）:

    <root>/<key[:4]>/<key>.json        JSON blobs（与既有晋升文件同路径）
    <root>/<key[:4]>/<key>.bin         binary blobs
    <root>/<key[:4]>/<key>.bin.meta    binary sidecar {content_type, byte_size}

Keys: 新写入一律 ``<64hex sha256>``（内容寻址，天然全局去重）；历史晋升
内容以 descriptor 指纹为键（非 hex）仍可读写 —— 键校验只要求文件名安全
（拒绝 ``/`` ``\\`` ``..``），不做 hex 强制，读路径向后兼容。

Write discipline（与晋升/磁盘缓存同款）: idempotent put-if-absent（文件已
在场即跳过，同 promotion :168-169）+ 原子发布（tmp + ``os.replace``，失败
清理 tmp，无半截文件）+ digest 校验读（expected_sha256 不匹配返回 None，
绝不静默顶替内容，同 read_content :189-223）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from pathlib import Path
from collections.abc import Iterator
from typing import Callable, NamedTuple, Optional, Union

logger = logging.getLogger(__name__)

#: JSON blob 后缀（既有晋升内容库布局的一部分，不可更改）
_JSON_SUFFIX = ".json"
#: binary blob 后缀 + sidecar
_BIN_SUFFIX = ".bin"
_META_SUFFIX = ".meta"


def _touch_dedup_hit(path: Path) -> None:
    """CP-09：CAS 去重命中时刷新 mtime。

    promotion GC 以「近期写入」（mtime 在 grace 窗口内）作为未被引用 blob
    的保护信号；去重快路径跳过写入会保留旧 mtime，令刚被重新 promote、
    引用行尚未提交的 blob 被 GC 误删。best-effort：失败不影响写入语义。
    """
    try:
        os.utime(path, None)
    except OSError:
        logger.debug("[blob_store] utime on dedup hit failed for %s", path, exc_info=True)


class BlobKeyError(ValueError):
    """键不安全（空 / 含路径分隔符 / 含 ``..``）—— 派生路径越界即拒绝。"""


class PutResult(NamedTuple):
    """put_blob 结果：put_new=False 表示内容已在场（去重命中，未重写）。"""

    put_new: bool
    location: str  # 相对 root 的位置（存入 Artifact.metadata_json.content_location）


class BlobDigestMismatch(RuntimeError):
    """流式读的 digest 校验失败（typed —— get_blob 的 None 语义在流式
    面上的等价物：字节已消费，只能以异常诚实终止）。"""

    code = "BLOB_DIGEST_MISMATCH"

    def __init__(self, key: str) -> None:
        super().__init__(f"digest mismatch while streaming blob {key[:16]}")
        self.key = key
        self.message = str(self)

    def to_dict(self) -> dict:
        return {"success": False, "code": self.code, "message": self.message}


#: get_blob 全量物化的读取上限（#1439）：当前载荷是 durable job 的
#: snapshot/metadata JSON（KB-MB 级），但接口层此前无结构性上限 —— 一旦
#: 有大对象入库，整块 read() 会直接放大进内存。超限拒绝而非 OOM。
MAX_BLOB_READ_BYTES = 64 * 1024 * 1024


class BlobSizeExceeded(RuntimeError):
    """get_blob 遇到超过 MAX_BLOB_READ_BYTES 的对象（typed，防 OOM 面）。"""

    code = "BLOB_SIZE_EXCEEDED"

    def __init__(self, key: str, size: int) -> None:
        super().__init__(
            f"blob {key[:16]} is {size} bytes (> {MAX_BLOB_READ_BYTES}); "
            "refusing full materialization — use get_blob_stream"
        )
        self.key = key
        self.size = size
        self.message = str(self)

    def to_dict(self) -> dict:
        return {"success": False, "code": self.code, "message": self.message}


def safe_blob_key(key: str) -> str:
    """键守卫：非空 + 无 ``/`` ``\\`` ``..`` + 无控制字符（与晋升同规则）。"""
    key = str(key or "").strip()
    if not key or len(key) > 200:
        raise BlobKeyError(f"invalid blob key: {key[:32]!r}")
    if any(c in key for c in ("/", "\\", "\x00")) or ".." in key:
        raise BlobKeyError(f"unsafe blob key: {key[:32]!r}")
    if any(ord(c) < 0x20 for c in key):
        raise BlobKeyError(f"unsafe blob key: {key[:32]!r}")
    return key


def _is_content_key(key: str) -> bool:
    """64 位小写 hex = sha256 内容寻址键。"""
    return len(key) == 64 and all(c in "0123456789abcdef" for c in key)


def sha256_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BlobStore:
    """最小内容寻址后端接口（put/get/exists/size/delete + put_json 便捷层）。

    S3 等其它后端日后挂同一接口（audit §7.1）；调用方永远经由此抽象，
    不直接触碰文件路径。
    """

    def put_blob(self, key: str, data: bytes, content_type: str = "json") -> PutResult:
        raise NotImplementedError

    def get_blob(self, key: str, expected_sha256: Optional[str] = None) -> Optional[bytes]:
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError

    def size(self, key: str) -> Optional[int]:
        raise NotImplementedError

    def delete_blob(self, key: str) -> bool:
        raise NotImplementedError

    def location(self, key: str) -> str:
        raise NotImplementedError

    def put_json(self, payload: object) -> "tuple[str, str]":
        """canonical 序列化 → sha256 → put。返回 (key, sha256)（CAS 下相等）。

        使用既有 canonical 序列化口径（app/lib/data/fingerprints.canonical_dumps，
        与 provenance/fingerprint 同 sort_keys+紧凑分隔符），保证同输入必同键。
        不可序列化 / 含 NaN·Inf → BlobKeyError 之外的 ValueError 透传（调用方
        决定诚实降级），绝不写半截内容。
        """
        from app.lib.data.fingerprints import canonical_dumps, sha256_hex

        blob = canonical_dumps(payload)
        digest = sha256_hex(blob)
        self.put_blob(digest, blob.encode("utf-8"), "json")
        return digest, digest

    # ── V7 流式/枚举面（有界内存；后端可选实现）────────────────────────

    def put_blob_from_path(
        self, key: str, path: object, content_type: str = "binary", *,
        chunk_size: int = 1024 * 1024,
    ) -> PutResult:
        """文件 → blob 的流式发布（峰值内存 O(chunk_size)，评审 R0-27：
        publish 第二遍绝不 read_bytes 全量驻留）。默认实现 = 分块读 +
        put_blob（仍驻留整体 —— 后端应覆写为真流式）。"""
        from pathlib import Path as _Path

        key = safe_blob_key(key)
        src = _Path(path)
        # Byte-only third-party backends have an explicit materialization cap;
        # the shipped filesystem/S3 backends override this with streaming I/O.
        with src.open("rb") as source:
            data = source.read(MAX_BLOB_READ_BYTES + 1)
        if len(data) > MAX_BLOB_READ_BYTES:
            raise BlobSizeExceeded(key, len(data))
        return self.put_blob(key, data, content_type)

    def get_blob_stream(
        self, key: str, expected_sha256: Optional[str] = None, *,
        chunk_size: int = 1024 * 1024,
    ):
        """blob → 字节迭代器（峰值内存 O(chunk_size)；发送首块前校验摘要，
        不符拒绝 —— 不符抛 :class:`BlobDigestMismatch`）。"""
        import hashlib as _hashlib

        key = safe_blob_key(key)
        data = self.get_blob(key, expected_sha256=expected_sha256)
        if data is None:
            return
        if expected_sha256 and _hashlib.sha256(data).hexdigest() != expected_sha256:
            raise BlobDigestMismatch(key)
        for i in range(0, len(data), chunk_size):
            yield data[i:i + chunk_size]

    def iter_objects(self, *, limit: int = 10_000) -> Iterator[dict]:
        """有界对象枚举（元数据级；孤儿扫描/GC 的后端 parity 面）。
        产出 ``{"key", "size", "etag", "last_modified"}``（key 为相对
        布局键，如 ``<shard>/<key>.json``）。不支持枚举的后端 = 空迭代 +
        ``supports_enumeration=False``。"""
        return iter(())

    @property
    def supports_enumeration(self) -> bool:
        return False

    def remote_etag(self, key: str) -> Optional[str]:
        """远端 ETag（DR scrub 用；后端无 ETag 语义 = None —— 诚实缺席，
        scrub 跳过 etag 比对并披露）。"""
        return None


class FilesystemBlobStore(BlobStore):
    """晋升内容库同布局的文件系统实现（sharded `<key[:4]>/<key>` + 后缀）。

    ``root`` 可以是路径或 **root provider 可调用**（单例用后者绑定
    promotion 的 ``content_store_root()``，保证 settings 覆写/测试
    monkeypatch 时根地址实时解析，不固化陈旧路径）。
    """

    def __init__(self, root: Union[str, Path, Callable[[], Path]]) -> None:
        self._root_provider: Callable[[], Path] = (
            root if callable(root) else (lambda: Path(root))  # type: ignore[arg-type,return-value]
        )

    @property
    def root(self) -> Path:
        return self._root_provider()

    # ── 路径派生（唯一的路径真相；读向后兼容既有布局）─────────────────

    def _candidate_paths(self, key: str) -> tuple[Path, Path, Path]:
        """读序：JSON（既有晋升布局）→ binary → 无后缀（防御性兼容）。"""
        shard = key[:4]
        base = self.root / shard
        return (
            base / f"{key}{_JSON_SUFFIX}",
            base / f"{key}{_BIN_SUFFIX}",
            base / key,
        )

    def primary_path(self, key: str, content_type: str = "json") -> Path:
        """写入路径：JSON 走既有 ``<key>.json`` 布局（layout-compatible）。

        键守卫在唯一路径派生点强制（越界键在成为路径前即拒绝）。
        """
        key = safe_blob_key(key)
        shard = key[:4]
        if content_type == "binary":
            return self.root / shard / f"{key}{_BIN_SUFFIX}"
        return self.root / shard / f"{key}{_JSON_SUFFIX}"

    def sidecar_path(self, key: str, content_type: str = "binary") -> Path:
        return self.primary_path(key, content_type).with_name(
            self.primary_path(key, content_type).name + _META_SUFFIX
        )

    def location(self, key: str, content_type: str = "json") -> str:
        # POSIX 分隔符契约（audit §7.1 布局 ``<shard4>/<key>.json``）：location
        # 会持久化进 Artifact.metadata_json.content_location / 修订行 / manifest，
        # 必须平台无关（Windows 的 ``str(Path)`` 反斜杠会破坏 POSIX 侧回读与
        # GC 的 exact-string 保护比对）。``Path / "a/b.json"`` 在全平台可 join。
        return self.primary_path(key, content_type).relative_to(self.root).as_posix()

    # ── 核心操作 ─────────────────────────────────────────────────────────

    def put_blob(self, key: str, data: bytes, content_type: str = "json") -> PutResult:
        key = safe_blob_key(key)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("put_blob expects bytes")
        data = bytes(data)
        path = self.primary_path(key, content_type)
        location = path.relative_to(self.root).as_posix()  # POSIX 契约，同 location()
        if path.exists():
            # put-if-absent：同键 = 同内容（CAS），跳过重写（同 promotion :168-169）。
            # 信任前先验（round-1 review MINOR）：既有文件的 size+digest 与本次
            # 内容一致才按去重命中跳过；不符（磁盘损坏 / 外部覆写 / 外来内容
            # 占位）即原子重写 —— 绝不把坏字节当命中，也绝不去删别人的键。
            try:
                existing_size = path.stat().st_size
                existing_digest = self._digest_of(path)
            except OSError:
                existing_size, existing_digest = None, None
            if (existing_size is not None
                    and existing_size == len(data)
                    and existing_digest == sha256_of_bytes(data)):
                _touch_dedup_hit(path)
                return PutResult(put_new=False, location=location)
            # 审查 B4：内容寻址键（64 位 hex）下既有文件**自证正确**
            # （sha256(existing)==key）时，不符的是本次调用方的字节 —— 绝不
            # 用未验证的新字节覆盖被他人引用的好对象；只有既有文件自身
            # 不符（损坏/外来占位）才原子重写。
            if (existing_digest is not None
                    and _is_content_key(key)
                    and existing_digest == key):
                raise BlobDigestMismatch(key)
            logger.warning(
                "[blob_store] existing blob %s failed identity check "
                "(size/digest mismatch) — rewriting atomically", key,
            )
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:8]}")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, path)  # 原子发布：读者只见完整文件或无文件
            except Exception:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                raise
            if content_type == "binary":
                self._write_sidecar(key, len(data), content_type)
            return PutResult(put_new=True, location=location)
        except BlobKeyError:
            raise
        except Exception as e:  # noqa: BLE001 — 持久化失败由调用方诚实披露
            logger.warning("[blob_store] put failed for %s: %s", key, e)
            raise

    def _write_sidecar(self, key: str, byte_size: int, content_type: str) -> None:
        """binary sidecar（同样原子写纪律；失败不回滚主件 —— 主件自校验）。"""
        meta_path = self.sidecar_path(key, content_type)
        try:
            meta_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = meta_path.with_name(f".{meta_path.name}.tmp-{uuid.uuid4().hex[:8]}")
            try:
                tmp.write_text(
                    json.dumps({"content_type": content_type, "byte_size": byte_size}),
                    encoding="utf-8",
                )
                os.replace(tmp, meta_path)
            except Exception:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                raise
        except Exception as e:  # noqa: BLE001 — sidecar 缺失只影响展示元数据
            logger.warning("[blob_store] sidecar write failed for %s: %s", key, e)

    def read_meta(self, key: str) -> Optional[dict]:
        """读 binary sidecar（JSON blob / 缺 sidecar → None）。"""
        for candidate in self._candidate_paths(key):
            meta_path = candidate.with_name(candidate.name + _META_SUFFIX)
            if meta_path.is_file():
                try:
                    return json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001 — 坏 sidecar 按缺失处理
                    return None
        return None

    # ── V7 流式/枚举面（真流式实现）────────────────────────────────────

    def put_blob_from_path(
        self, key: str, path: object, content_type: str = "binary", *,
        chunk_size: int = 1024 * 1024,
    ) -> PutResult:
        """文件 → blob 真流式（分块读写临时文件 + 原子 rename）；
        峰值内存 O(chunk_size)。digest 边写边算，供 sidecar/校验。"""
        import hashlib as _hashlib

        key = safe_blob_key(key)
        src = Path(path)
        path_final = self.primary_path(key, content_type)
        location = path_final.relative_to(self.root).as_posix()  # POSIX 契约，同 location()
        if path_final.exists():
            # put-if-absent：与 put_blob 同纪律（流式 digest 一致 = 命中）。
            existing_digest = self._digest_of(src)
            live_digest = self._digest_of(path_final)
            if existing_digest == live_digest:
                _touch_dedup_hit(path_final)
                return PutResult(put_new=False, location=location)
        path_final.parent.mkdir(parents=True, exist_ok=True)
        tmp = path_final.with_name(f".{path_final.name}.tmp-{uuid.uuid4().hex[:8]}")
        hasher = _hashlib.sha256()
        size = 0
        try:
            with src.open("rb") as src_fh, tmp.open("wb") as dst_fh:
                for chunk in iter(lambda: src_fh.read(chunk_size), b""):
                    hasher.update(chunk)
                    size += len(chunk)
                    dst_fh.write(chunk)
            # 内容寻址键守卫（评审 R1-16）：发布两遍之间源被改写 →
            # 键不符 = typed 拒绝（绝不存错键字节）。
            if len(key) == 64 and all(c in "0123456789abcdef" for c in key) \
                    and hasher.hexdigest() != key:
                tmp.unlink(missing_ok=True)
                raise BlobDigestMismatch(key)
            os.replace(tmp, path_final)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            raise
        if content_type == "binary":
            self._write_sidecar(key, size, content_type)
        return PutResult(put_new=True, location=location)

    @staticmethod
    def _digest_of(path: Path, _ignore: object=None) -> str:
        import hashlib as _hashlib

        h = _hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def get_blob_stream(
        self, key: str, expected_sha256: Optional[str] = None, *,
        chunk_size: int = 1024 * 1024,
    ):
        """blob → 字节迭代器（真流式；校验完成后才从有界内存/磁盘 spool 发送）。"""
        import hashlib as _hashlib

        key = safe_blob_key(key)
        path = self._first_existing(key)
        if path is None:
            return
        import tempfile
        # Verified spool also prevents a source-file mutation between hash and
        # send from leaking bytes that were never checked.
        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as verified:
            hasher = _hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(chunk_size), b""):
                    hasher.update(chunk)
                    verified.write(chunk)
            if expected_sha256 and hasher.hexdigest() != expected_sha256:
                raise BlobDigestMismatch(key)
            verified.seek(0)
            for chunk in iter(lambda: verified.read(chunk_size), b""):
                yield chunk

    @property
    def supports_enumeration(self) -> bool:
        return True

    def iter_objects(self, *, limit: int = 10_000) -> Iterator[dict]:
        """有界对象枚举（FS rglob；相对布局键）。"""
        root = self.root
        n = 0
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.endswith(_META_SUFFIX):
                continue
            if path.name.startswith("."):
                continue
            if n >= max(0, int(limit)):
                return
            n += 1
            try:
                st = path.stat()
            except OSError:
                continue
            yield {
                # 相对布局键同样 POSIX 化（与 location()/S3 key 同契约；
                # 消费方 lakehouse_gc 已做分隔符归一化，此处归一不歧义）。
                "key": path.relative_to(root).as_posix(),
                "size": st.st_size,
                "etag": None,
                "last_modified": st.st_mtime,
            }

    def get_blob(self, key: str, expected_sha256: Optional[str] = None) -> Optional[bytes]:
        key = safe_blob_key(key)
        path = self._first_existing(key)
        if path is None:
            return None
        # #1439：全量物化前先看体积 —— 超限拒绝（typed）而不是 OOM。
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size > MAX_BLOB_READ_BYTES:
            raise BlobSizeExceeded(key, size)
        try:
            raw = path.read_bytes()
        except OSError as e:  # noqa: BLE001 — 读失败按缺内容（诚实）
            logger.warning("[blob_store] read failed for %s: %s", key, e)
            return None
        if expected_sha256:
            actual = sha256_of_bytes(raw)
            if actual != expected_sha256:
                logger.warning(
                    "[blob_store] digest mismatch for %s (expected %s, got %s)",
                    key, expected_sha256, actual,
                )
                return None  # 内容被篡改/损坏 → 绝不静默顶替（同 read_content）
        return raw

    def get_text(self, key: str, expected_sha256: Optional[str] = None) -> Optional[str]:
        """JSON blob 的文本读（调用方自行 json.loads；digest 校验语义同上）。"""
        raw = self.get_blob(key, expected_sha256)
        if raw is None:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def exists(self, key: str) -> bool:
        try:
            key = safe_blob_key(key)
        except BlobKeyError:
            return False
        return self._first_existing(key) is not None

    def size(self, key: str) -> Optional[int]:
        try:
            key = safe_blob_key(key)
        except BlobKeyError:
            return None
        path = self._first_existing(key)
        if path is None:
            return None
        try:
            return path.stat().st_size
        except OSError:
            return None

    def delete_blob(self, key: str) -> bool:
        """删除键的全部物理形态（含 sidecar 与崩溃遗留 tmp）。返回主件是否删除。"""
        try:
            key = safe_blob_key(key)
        except BlobKeyError:
            return False
        deleted_primary = False
        for candidate in self._candidate_paths(key):
            try:
                if candidate.is_file():
                    candidate.unlink()
                    if not candidate.name.endswith(_META_SUFFIX):
                        deleted_primary = deleted_primary or True
            except OSError as e:  # noqa: BLE001 — 单文件失败不阻断清扫
                logger.warning("[blob_store] delete failed for %s: %s", candidate, e)
            meta = candidate.with_name(candidate.name + _META_SUFFIX)
            try:
                if meta.is_file():
                    meta.unlink()
            except OSError:
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        return deleted_primary

    def iter_blob_files(self) -> Iterator[tuple[str, Path]]:
        """全量枚举（GC 清扫器用）：产出 (key, path)。非 blob 后缀跳过。"""
        root = self.root
        if not root.is_dir():
            return
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            name = path.name
            if name.endswith(_JSON_SUFFIX):
                key = name[: -len(_JSON_SUFFIX)]
            elif name.endswith(_BIN_SUFFIX):
                key = name[: -len(_BIN_SUFFIX)]
            elif name.endswith(_META_SUFFIX) or ".tmp-" in name:
                continue  # sidecar / 临时件不是独立 blob
            else:
                key = name  # 无后缀（防御性兼容形态）
            yield key, path

    def blob_mtime(self, path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    # ── 内部 ─────────────────────────────────────────────────────────────

    def _first_existing(self, key: str) -> Optional[Path]:
        for candidate in self._candidate_paths(key):
            try:
                if candidate.is_file():
                    return candidate
            except OSError:  # noqa: BLE001 — stat 失败按缺席（诚实保守）
                continue
        return None


#: 进程级单例（root 经 provider 实时绑定 promotion 的 content_store_root ——
#: 同一 DATA_DIR/project_artifacts 根，绝不另起目录）。
_FS_STORE: Optional[FilesystemBlobStore] = None


def get_filesystem_blob_store() -> FilesystemBlobStore:
    """Singleton BlobStore rooted at the promotion store's own root.

    root 用 provider 延迟解析（而非构建期取值）：settings 的
    PROJECT_ARTIFACT_CONTENT_DIR/DATA_DIR 覆写与测试 monkeypatch
    （``pap.content_store_root``）即刻生效。
    """
    global _FS_STORE
    if _FS_STORE is None:
        from app.services import project_artifact_promotion as _pap

        def _root() -> Path:
            return _pap.content_store_root()

        _FS_STORE = FilesystemBlobStore(root=_root)
    return _FS_STORE


def reset_filesystem_blob_store() -> None:
    """Test hook: singleton 重置（root provider 重新绑定）。"""
    global _FS_STORE
    _FS_STORE = None
