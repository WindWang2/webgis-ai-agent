"""
FAISS Vector Store implementation of VectorStoreProtocol.
"""
import contextlib
import copy
import json
import logging
import os
import tempfile
import threading
from typing import Any, Dict, Iterator, List, Optional, TYPE_CHECKING
import numpy as np
from app.services.rag.pair_transaction import pair_transaction, recover_pending_pair

if TYPE_CHECKING:
    import faiss

try:  # POSIX：跨进程 flock 可用
    import fcntl  # type: ignore

    _HAS_FCNTL = True
except ImportError:  # 非 POSIX（Windows dev）：降级进程内锁（trace_store 同款披露）
    fcntl = None  # type: ignore[assignment]
    _HAS_FCNTL = False

logger = logging.getLogger(__name__)

# #662：离线加载依赖 SentenceTransformer 构造器的 local_files_only 参数
# （requirements.txt 下界 >=2.2.2 保证存在；更老的版本会对未知 kwarg 抛
# TypeError，同样是有界失败而非挂起）。
_EMBEDDING_MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"

# Thread-local re-entrancy depth for _write_lock (see its docstring).
_lock_state = threading.local()

# Windows 降级锁（_HAS_FCNTL=False 时 _write_lock 的进程内互斥）。
_fallback_write_lock = threading.Lock()

INDEX_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))),
    "data",
    "vectors_store",
)


class RagPersistenceError(RuntimeError):
    """Raised when the on-disk index or metadata fails to persist.

    Callers (rag_service adapter) catch this and surface a real error to
    the user rather than reporting success for an upload that was lost on
    its way to disk (REVIEW-P0-PROMOTED, faiss_store.add_vectors).
    """


@contextlib.contextmanager
def _write_lock(index_dir: str) -> Iterator[None]:
    """Sidecar lock file that covers BOTH index.faiss and metadata.json.

    The previous fcntl.LOCK_EX on metadata.json alone left index.faiss
    uncovered — concurrent workers (multi-uvicorn or uvicorn + Celery
    compact task) could tear the file mid-write. A single sidecar file
    whose flock spans the whole critical section is the standard fix.

    Re-entrant within a thread. fcntl.flock() on a *second* fd for the
    same file does NOT re-enter — it blocks forever. So a method that
    holds this lock and then calls save_metadata()/save_index() (which
    also take it) would deadlock. Guard with a thread-local depth
    counter: nested acquisitions are no-ops, the outermost one owns the
    real flock. Found by mutating add_vectors to call save_metadata
    while holding the lock, which hung the test suite.
    """
    depth = getattr(_lock_state, "depth", 0)
    if depth > 0:
        # Already held by this thread — nested acquisition is a no-op.
        _lock_state.depth = depth + 1
        try:
            yield
        finally:
            _lock_state.depth -= 1
        return

    os.makedirs(index_dir, exist_ok=True)
    lock_path = os.path.join(index_dir, ".rag-write.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if _HAS_FCNTL:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            # Windows dev 降级：进程内互斥（单进程部署语义等价；跨进程
            # 写并发不在该平台的支撑矩阵内，POSIX 生产路径不受影响）。
            _fallback_write_lock.acquire()
        _lock_state.depth = 1
        yield
    finally:
        _lock_state.depth = 0
        if _HAS_FCNTL:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            _fallback_write_lock.release()
        os.close(fd)


def _atomic_write_json(target_path: str, payload: dict) -> None:
    """Write payload to target_path atomically.

    Pattern: NamedTemporaryFile in the same directory (so the rename is
    on the same filesystem, required for atomicity), write + fsync, then
    os.replace() which is atomic on POSIX. If the process dies between
    write and rename, the temp file is orphaned and target_path is
    untouched — the previous consistent state survives.
    """
    directory = os.path.dirname(target_path) or "."
    os.makedirs(directory, exist_ok=True)
    # delete=False + manual close so we can os.replace() on Windows too.
    fd, tmp_path = tempfile.mkstemp(
        prefix=os.path.basename(target_path) + ".", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        # Best-effort cleanup of orphaned temp file.
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def _atomic_write_faiss(index_path: str, faiss_index: Any) -> None:
    """Atomic counterpart to faiss.write_index()."""
    directory = os.path.dirname(index_path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=os.path.basename(index_path) + ".", suffix=".tmp", dir=directory
    )
    os.close(fd)
    try:
        import faiss

        faiss.write_index(faiss_index, tmp_path)
        # fsync the file so the bytes are durable before the rename.
        with contextlib.suppress(OSError):
            with open(tmp_path, "rb") as f:
                os.fsync(f.fileno())
        os.replace(tmp_path, index_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


class FaissVectorStore:
    """Encapsulates FAISS index management, metadata storage, and file locks."""

    def __init__(self, index_dir: str = INDEX_DIR):
        self.index_dir = index_dir
        self._index: Optional["faiss.Index"] = None
        self._model = None
        # (mtime_ns, parsed_dict) cache for load_metadata. None until first
        # load. See load_metadata docstring for invalidation semantics.
        self._metadata_cache: Optional[tuple] = None
        # (index_file mtime_ns) of the last loaded index.faiss, None when no
        # file backs the in-memory index. #544: _get_index refreshes the
        # in-memory index on this signal (same protocol as load_metadata),
        # so a cross-process compact/rewrite is picked up before search or
        # add_vectors use stale positions.
        self._index_sig: Optional[int] = None

    def _get_embedding_model(self):
        """Lazy load sentence transformer model.

        #662：``RAG_EMBEDDING_OFFLINE`` 开启时以 ``local_files_only=True``
        构造 —— 完全不发起网络请求，未缓存的部署秒级失败（有界），而不是
        无超时的 HF 下载把 ``asyncio.to_thread`` 的 worker 线程永久挂死
        （#660 在测试进程里炸出的机制，生产面同理）。
        """
        if self._model is None:
            from app.core.config import settings

            try:
                from sentence_transformers import SentenceTransformer

                if settings.RAG_EMBEDDING_OFFLINE:
                    # #662：local_files_only —— 不发起任何网络请求，
                    # 未缓存的部署秒级失败（有界）。
                    self._model = SentenceTransformer(
                        _EMBEDDING_MODEL_NAME,
                        local_files_only=True,
                    )
                else:
                    self._model = SentenceTransformer(_EMBEDDING_MODEL_NAME)
                logger.info(f"[RAG] Loaded embedding model: {_EMBEDDING_MODEL_NAME}")
            except Exception as e:
                if settings.RAG_EMBEDDING_OFFLINE:
                    logger.error(
                        "[RAG] Offline embedding-model load failed (no network "
                        "attempted): %s. 预置 HF 模型缓存，或关闭 "
                        "RAG_EMBEDDING_OFFLINE（见 docs/DEPLOYMENT.md）", e,
                    )
                else:
                    logger.error(f"[RAG] Failed to load embedding model: {e}")
                raise
        return self._model

    def embed_texts(self, texts: List[str]) -> np.ndarray:
        """Encode text strings into normalized vector embeddings."""
        model = self._get_embedding_model()
        vectors = model.encode(texts, normalize_embeddings=True)
        return np.array(vectors, dtype=np.float32)

    def _stamp_index_sig(self) -> None:
        """Record the index.faiss mtime backing ``self._index``.

        Called after every successful in-process write of index.faiss so the
        mtime signature tracks the file the in-memory index was built from.
        """
        index_file = os.path.join(self.index_dir, "index.faiss")
        try:
            st = os.stat(index_file)
        except OSError:
            self._index_sig = None
            return
        self._index_sig = st.st_mtime_ns

    def _recover_pending_pair(self) -> None:
        try:
            if not recover_pending_pair(self.index_dir):
                return
        except Exception as exc:
            self._index = None
            self._index_sig = None
            self._metadata_cache = None
            raise RagPersistenceError("RAG pair recovery failed; refusing uncertain generation") from exc
        self._index = None
        self._index_sig = None
        self._metadata_cache = None

    def _get_index(self, dim: int = 384):
        """Get or initialize FAISS index.

        #544 cross-process staleness: the in-memory index is refreshed on
        the same mtime signal that ``load_metadata`` uses. Any writer (this
        process, another uvicorn worker, a Celery compact task) rewrites
        index.faiss atomically (tempfile + os.replace), so a changed mtime
        means the cached index is stale — positions no longer match
        metadata, and search would return wrong-document content or surface
        deleted content. The mtime check is a single stat() syscall on the
        hot path; the re-read happens only when the file actually changed.
        Reads share the sidecar lock with writes. Pending pair transactions
        are rolled back before either generation's index or metadata is read.
        """
        with _write_lock(self.index_dir):
            self._recover_pending_pair()
            index_file = os.path.join(self.index_dir, "index.faiss")
            try:
                file_sig = os.stat(index_file).st_mtime_ns
            except FileNotFoundError:
                file_sig = None

            if self._index is None or self._index_sig != file_sig:
                try:
                    import faiss
                    meta_file = os.path.join(self.index_dir, "metadata.json")
                    if file_sig is not None and os.path.exists(meta_file):
                        self._index = faiss.read_index(index_file)
                        logger.info("[RAG] Loaded existing FAISS index")
                        # REVIEW-P0-PROMOTED, faiss_store startup recovery:
                        # if a crash left index.faiss newer than metadata.json
                        # (or vice versa) the on-disk state is inconsistent.
                        # Trust the index, drop metadata entries that have no
                        # matching vector. Survives the partial-write case
                        # that used to silently corrupt results. Runs on every
                        # mtime-triggered reload too (#544).
                        self._recover_index_metadata_consistency()
                    else:
                        self._index = faiss.IndexFlatIP(dim)
                    self._index_sig = file_sig
                except Exception as e:
                    logger.error(f"[RAG] Failed to init FAISS: {e}")
                    raise
            return self._index

    def _recover_index_metadata_consistency(self) -> None:
        """If on-disk index and metadata have diverged, REPAIR it on disk.

        The chosen direction is "trust the index" because the in-memory
        index is rebuilt from index.faiss on every load; metadata
        without a backing vector is dead weight.

        Both divergence directions are repaired, not just logged:

        - index behind metadata (ntotal < len(chunks)): truncate the
          metadata to ntotal and rewrite it.
        - index ahead of metadata (ntotal > len(chunks)): pad the
          metadata up to ntotal with explicit ``unavailable``
          placeholder entries (#1704). A crash in add_vectors between
          its index.faiss write and its metadata.json write leaves
          exactly this state. The orphan vectors' text never reached
          disk, but their slots must stay addressable so that list
          position == vector slot — the invariant add_vectors'
          base_idx and search()'s positional lookup both rely on.
          Padding rather than truncating the index is deliberate:
          load_metadata() returns {"chunks": []} on ANY parse error,
          so truncating would destroy real vectors whenever
          metadata.json is merely corrupt. search() skips unavailable
          entries, so orphans are never surfaced as hits.

        Repairing matters because add_vectors numbers new chunks from
        len(metadata chunks): leaving a divergence in place makes the
        next add_vectors write its new metadata onto slots already
        held by orphan vectors — permanent, silent metadata↔vector
        misalignment that no reload or compact can undo.
        """
        try:
            ntotal = int(self._index.ntotal) if self._index is not None else 0
        except Exception:
            return
        try:
            meta = self.load_metadata()
        except Exception:
            return
        chunks = meta.get("chunks", []) if isinstance(meta, dict) else []
        if len(chunks) == ntotal:
            return
        if ntotal < len(chunks):
            # Index behind metadata. A crash between metadata save and
            # index save is the most likely cause. Drop the metadata
            # entries with no vector. (The next add_vectors base_idx will
            # be ntotal, so re-adds are coherent.)
            dropped = len(chunks) - ntotal
            # Write a COPY: load_metadata hands out the object it cached,
            # and mutating it here would make a failed write look
            # succeeded to every later reader in this process (#1704).
            repaired = dict(meta)
            repaired["chunks"] = [
                {**ch, "index": i} for i, ch in enumerate(chunks[:ntotal])
            ]
            try:
                with _write_lock(self.index_dir):
                    _atomic_write_json(
                        os.path.join(self.index_dir, "metadata.json"), repaired
                    )
            except Exception as e:
                logger.warning(
                    f"[RAG] recovery: failed to truncate metadata to match index: {e}"
                )
            else:
                # #2434：修复已落盘 —— load_metadata 只看 st_mtime_ns，
                # 同一时间刻度内的替换（inode 已变、mtime 未变）会继续命中
                # 修复前的缓存，同 tick 的 add_vectors 会以 ntotal != chunks
                # 误拒。成功语义的日志也只在写盘成功后打。
                self._metadata_cache = None
                logger.warning(
                    f"[RAG] recovery: index ntotal={ntotal} < metadata chunks={len(chunks)}; "
                    f"truncated {dropped} orphaned metadata entries"
                )
        else:
            # Index ahead of metadata: vectors exist whose metadata entry
            # is missing — a crash in add_vectors between its index.faiss
            # write and its metadata.json write (#1704), or a metadata
            # save that failed before error propagation existed. Pad the
            # metadata to ntotal with explicit placeholders so list
            # position == vector slot again (see the docstring for why
            # padding beats truncating here). Persist, don't just log:
            # add_vectors numbers new chunks from len(chunks), so a
            # divergence left on disk would misalign the next add.
            orphan_count = ntotal - len(chunks)
            if isinstance(meta, dict):
                padded = list(chunks)
                for slot in range(len(chunks), ntotal):
                    padded.append({"index": slot, "unavailable": True})
                # Write a copy — same reason as the branch above: the
                # cached dict must keep describing what is on disk, so a
                # failed pad write stays visible to add_vectors' check.
                repaired = dict(meta)
                repaired["chunks"] = padded
                try:
                    with _write_lock(self.index_dir):
                        _atomic_write_json(
                            os.path.join(self.index_dir, "metadata.json"), repaired
                        )
                except Exception as e:
                    logger.warning(
                        f"[RAG] recovery: failed to pad metadata to match index: {e}"
                    )
                else:
                    # #2434：同 truncate 分支 —— 写盘成功才失效缓存、才打
                    # 成功语义日志（失败时不让运维误以为已修好）。
                    self._metadata_cache = None
                    logger.warning(
                        f"[RAG] recovery: index ntotal={ntotal} > metadata chunks={len(chunks)}; "
                        f"padded {orphan_count} orphan slot(s) with unavailable placeholders"
                    )

    def save_index(self) -> None:
        """Persist FAISS index to disk. Public; preserved for tests; the
        critical-section wrapper is now add_vectors / compact, which is
        where production callers should go. Raises RagPersistenceError on
        write failure so callers don't silently lose the index."""
        with _write_lock(self.index_dir):
            self._recover_pending_pair()
            if self._index is not None:
                try:
                    _atomic_write_faiss(
                        os.path.join(self.index_dir, "index.faiss"), self._index
                    )
                    self._stamp_index_sig()
                    logger.info("[RAG] Saved FAISS index to disk")
                except Exception as e:
                    logger.warning(f"[RAG] Failed to save index: {e}")
                    raise RagPersistenceError(f"save_index failed: {e}") from e

    def load_metadata(self) -> Dict[str, Any]:
        """Load metadata. Uses a shared read lock so writers don't tear
        the file mid-parse.

        REVIEW-P2 perf: caches the parsed dict keyed by the file's mtime.
        search() calls this on every query; without the cache each query
        re-opened, flocked, and json.load'd the whole file (megabytes for
        any non-trivial KB). The mtime check is a single stat() syscall,
        and when the file hasn't changed we return the cached parse
        directly. Cross-instance correctness is preserved: any writer
        (this process, another uvicorn worker, a Celery compact task)
        changes the mtime on save, so the next reader re-parses.
        """
        with _write_lock(self.index_dir):
            self._recover_pending_pair()
            meta_file = os.path.join(self.index_dir, "metadata.json")
            try:
                stat = os.stat(meta_file)
            except FileNotFoundError:
                # Cache the empty-dict result too, so a missing-file case
                # also avoids the os.path.exists check on every call.
                self._metadata_cache = (None, {"chunks": []})
                return {"chunks": []}
            except OSError:
                # stat failed for some other reason — fall through to the
                # uncached read path, which has its own error handling.
                return self._load_metadata_uncached(meta_file)

            cached = getattr(self, "_metadata_cache", None)
            if cached is not None:
                cached_mtime, cached_meta = cached
                if cached_mtime == stat.st_mtime_ns:
                    return cached_meta

            meta = self._load_metadata_uncached(meta_file)
            self._metadata_cache = (stat.st_mtime_ns, meta)
            return meta

    def _load_metadata_uncached(self, meta_file: str) -> Dict[str, Any]:
        """Read+parse metadata.json from disk, no cache."""
        try:
            with open(meta_file, "r", encoding="utf-8") as f:
                if _HAS_FCNTL:
                    fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                    try:
                        loaded = json.load(f)
                    finally:
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                else:
                    # Windows dev：共享锁缺席，读侧依赖写侧原子替换
                    # （_atomic_write_json 的 os.replace）保证不撕裂。
                    loaded = json.load(f)
                # Legal-but-non-object JSON ([]/null/"str"/number) would
                # propagate to every unguarded meta.get("chunks") caller
                # (add_vectors/search/get_stats/mark_deleted/compact) as an
                # AttributeError → 500. Treat it as unreadable metadata and
                # fall back to the empty dict, matching the parse-error path.
                if not isinstance(loaded, dict):
                    logger.warning(
                        f"[RAG] metadata.json is not a JSON object "
                        f"({type(loaded).__name__}); ignoring its contents"
                    )
                    return {"chunks": []}
                return loaded
        except Exception as e:
            logger.warning(f"[RAG] Failed to load metadata: {e}")
            return {"chunks": []}

    def save_metadata(self, meta: Dict[str, Any]) -> None:
        """Save metadata. Public; preserved for tests. add_vectors and
        compact wrap this in _write_lock for cross-file atomicity."""
        try:
            with _write_lock(self.index_dir):
                self._recover_pending_pair()
                _atomic_write_json(
                    os.path.join(self.index_dir, "metadata.json"), meta
                )
        except Exception as e:
            logger.warning(f"[RAG] Failed to save metadata: {e}")
            raise RagPersistenceError(f"save_metadata failed: {e}") from e

    def add_vectors(self, vectors: Any, chunks_metadata: List[Dict[str, Any]]) -> None:
        """Add embedding vectors and associated metadata.

        REVIEW-P0-PROMOTED, faiss_store durability. The previous
        implementation wrote metadata.json then index.faiss with no
        atomicity, and swallowed every exception in the writers. A
        crash between the two writes left the files permanently
        divergent; a disk-full / permission-denied was reported as
        success.

        The fix:
          1. hold a single sidecar write lock for the whole op
          2. resolve the index inside the lock via the mtime-refreshing
             _get_index, then reconcile the metadata against it (#1704)
             so base_idx numbers real vector slots
          3. build the new metadata in memory, validate size, then
             write the FAISS index first, then the metadata
          4. propagate every OS / IO failure as RagPersistenceError

        Write order chosen so a partial failure loses *at most* the
        new chunks: the index lands with the new vectors while the
        metadata still lacks them, and the next load pads those orphan
        slots as unavailable placeholders (#1704) rather than letting
        the next add write its metadata onto them — see
        _recover_index_metadata_consistency.

        #544: the index is resolved INSIDE the lock, via the mtime-refreshing
        _get_index. A cross-process compact that happened after a stale
        in-memory load is therefore re-read first, so this call never
        overwrites index.faiss with an index missing other writers' state.

        #1704: _get_index runs recovery only when it actually reloads
        index.faiss (mtime changed). metadata.json can diverge on its
        own — a crash between this method's index write and metadata
        write leaves the index ahead, and an external rewrite can
        shrink metadata without touching the index. So reconciliation
        runs explicitly, inside the lock, BEFORE the new chunks are
        numbered: base_idx must equal the number of vectors already in
        the index, or the new metadata lands on orphan vector slots and
        every later search returns another document's text.
        """
        index_path = os.path.join(self.index_dir, "index.faiss")
        meta_path = os.path.join(self.index_dir, "metadata.json")

        with _write_lock(self.index_dir):
            idx = self._get_index(vectors.shape[1])
            # #1704: align metadata with the (possibly just-reloaded)
            # index before numbering the new chunks — see the docstring.
            # Idempotent: a no-op when the two files already agree.
            self._recover_index_metadata_consistency()
            meta = copy.deepcopy(self.load_metadata())
            base_idx = len(meta.get("chunks", []))
            if base_idx != idx.ntotal:
                # Recovery could not bring the two files into agreement
                # (its metadata write failed — disk full, permission
                # denied). Numbering anyway would either overwrite orphan
                # vector slots (base_idx < ntotal) or leave holes the
                # search path cannot fill (base_idx > ntotal): permanent,
                # silent metadata↔vector misalignment. Fail closed.
                raise RagPersistenceError(
                    f"add_vectors refused: index ntotal={idx.ntotal} != "
                    f"metadata chunks={base_idx} after recovery"
                )
            for i, ch_meta in enumerate(copy.deepcopy(chunks_metadata)):
                ch_meta["index"] = base_idx + i
                meta.setdefault("chunks", []).append(ch_meta)
            # Never mutate the live cached index before BOTH writes commit.
            # A metadata failure may leave disk-only orphan vector slots; a
            # fresh load marks those unavailable instead of reviving this batch.
            import faiss
            staged_index = faiss.clone_index(idx)
            staged_index.add(vectors)
            try:
                # Index first: a crash here leaves the new metadata behind,
                # which the next load truncates (safe direction).
                _atomic_write_faiss(index_path, staged_index)
                _atomic_write_json(meta_path, meta)
            except Exception as e:
                self._index = None
                self._index_sig = None
                self._metadata_cache = None
                raise RagPersistenceError(
                    f"add_vectors persistence failed: {e}"
                ) from e
            self._index = staged_index
            self._metadata_cache = None
            # In-memory index now matches disk — refresh the signature so
            # the next _get_index is a cache hit, not a wasteful re-read.
            self._stamp_index_sig()

    def search(
        self,
        query_vector: Any,
        top_k: int = 5,
        user_id: Optional[str] = None,
        org_id: Optional[str] = None,
        is_admin: bool = False,
    ) -> List[Dict[str, Any]]:
        """Search top-k most similar vectors with optional tenant filtering."""
        with _write_lock(self.index_dir):
            idx = self._get_index()
            # #1219（B-18）：渐进扩取 —— 固定 4× 超取在多租户索引（近邻大量
            # 属他人）下耗尽即止，即便更深处仍有本租户块。不足 top_k 时加倍
            # 直至 idx.ntotal（有界：至多 log2(ntotal) 次额外 search）。
            fetch_count = min(top_k * 4, idx.ntotal) if idx.ntotal > 0 else top_k
            meta = self.load_metadata()
            results: List[Dict[str, Any]] = []
            while True:
                # Review F3: each widened pass re-scans from rank 0, so results
                # must be rebuilt per pass — accumulating across passes appended
                # the same top hits again (duplicates) and starved deeper matches.
                results = []
                scores, indices = idx.search(query_vector, fetch_count)
                for score, i in zip(scores[0], indices[0]):
                    if i < 0 or i >= len(meta.get("chunks", [])):
                        continue
                    chunk_meta = dict(meta["chunks"][int(i)])

                    if chunk_meta.get("deleted", False):
                        continue

                    # #1704: recovery pads orphan vector slots (index ahead of
                    # metadata) with explicit unavailable placeholders so list
                    # position stays == vector slot. A placeholder carries no
                    # text and no tenant, so it must never be surfaced — and it
                    # must not count toward top_k either, or one orphan would
                    # starve a real hit.
                    if chunk_meta.get("unavailable", False):
                        continue

                    # Tenant filtering check (fail-closed, SEC-02)
                    if not is_admin:
                        c_user = chunk_meta.get("user_id") or None
                        c_org = chunk_meta.get("org_id") or None
                        u_id = user_id or None
                        o_id = org_id or None

                        if (not u_id and not o_id) or (c_user is None and c_org is None):
                            continue
                        else:
                            if c_user is not None and c_user != u_id:
                                continue
                            if c_org is not None and c_org != o_id:
                                continue

                    chunk_meta["score"] = float(score)
                    results.append(chunk_meta)
                    if len(results) >= top_k:
                        break
                if len(results) >= top_k or fetch_count >= idx.ntotal or fetch_count == 0:
                    break
                fetch_count = min(fetch_count * 2, idx.ntotal)
            return results

    def mark_deleted(self, document_id: str, *, user_id: Optional[str] = None, org_id: Optional[str] = None, is_admin: bool = False, enforce_tenant: bool = False) -> bool:
        """Mark chunks of document as deleted in metadata.

        Issue #601: the load+modify+save RMW must happen entirely under
        _write_lock, matching add_vectors/compact. The previous code read
        metadata OUTSIDE the lock and only wrapped the save — a concurrent
        add_vectors (or a compact on a worker thread) could interleave
        between the read and the save, and the stale snapshot then
        overwrote the other writer's state: a concurrent add's new chunks
        vanished from metadata (index kept the vectors, search silently
        skipped them), or a compact's renumbered metadata was clobbered and
        a deleted document resurrected. save_metadata re-enters the
        (thread-local) lock, so nesting is safe.
        """
        with _write_lock(self.index_dir):
            meta = copy.deepcopy(self.load_metadata())
            targets = [chunk for chunk in meta.get("chunks", []) if chunk.get("document_id") == document_id and not chunk.get("deleted")]
            if not targets:
                return False
            if enforce_tenant and not is_admin:
                if not (user_id or org_id):
                    return False
                for chunk in targets:
                    owner, organization = chunk.get("user_id"), chunk.get("org_id")
                    if (not owner and not organization) or (owner and owner != user_id) or (organization and organization != org_id):
                        return False
            for chunk in targets:
                chunk["deleted"] = True
            try:
                self.save_metadata(meta)
            finally:
                # Failed persistence must not hide live chunks in this process.
                self._metadata_cache = None
            return True


    def compact(self, batch_size: int = 64) -> Dict[str, Any]:
        """Compact index by purging deleted chunks and rebuilding FAISS index.

        REVIEW-P0-PROMOTED, faiss_store durability. The previous
        implementation wrote the renumbered metadata FIRST, then rebuilt
        the index. A crash between the two left positions misaligned
        (metadata points to N chunks, index has the old layout with
        indices from a different sequence), and search silently
        returned wrong-chunk content. It also filtered texts on
        `ch.get("content") or ch.get("text")`, dropping content-less
        chunks from the rebuilt index but keeping them in renumbered
        metadata, permanently breaking alignment.

        Build a new index and metadata without mutating cached rows. A durable
        rollback marker protects the old pair until BOTH replacements commit;
        failed or interrupted compaction restores that pair before any reader
        proceeds. Row-count reconciliation cannot repair reordered vectors.
        """
        import faiss

        with _write_lock(self.index_dir):
            meta = copy.deepcopy(self.load_metadata())
            chunks = meta.get("chunks", [])
            active_chunks = [ch for ch in chunks if not ch.get("deleted", False)
                             and not ch.get("unavailable", False)
                             and bool(ch.get("content") or ch.get("text"))]
            purged_count = len(chunks) - len(active_chunks)

            if purged_count == 0:
                return {"purged": 0, "total": len(active_chunks)}

            # Preserve the exact embedding model output and original slot
            # mapping. Compaction must never initialize or rerun an encoder.
            old_index = self._get_index()
            new_index = None
            if active_chunks:
                new_index = faiss.IndexFlatIP(old_index.d)
                size = max(1, min(int(batch_size), 1024))
                for start in range(0, len(active_chunks), size):
                    batch = active_chunks[start:start + size]
                    positions = [int(chunk["index"]) for chunk in batch]
                    if any(position < 0 or position >= old_index.ntotal for position in positions):
                        raise RagPersistenceError("compact metadata/vector position mismatch")
                    vectors = np.asarray([old_index.reconstruct(position) for position in positions], dtype=np.float32)
                    new_index.add(vectors)
                for position, chunk in enumerate(active_chunks):
                    chunk["index"] = position
            meta["chunks"] = active_chunks

            index_path = os.path.join(self.index_dir, "index.faiss")
            meta_path = os.path.join(self.index_dir, "metadata.json")

            # Reordering cannot be repaired by row-count reconciliation.
            # Preserve a durable old pair until BOTH replacements commit.
            try:
                with pair_transaction(self.index_dir):
                    if new_index is not None:
                        _atomic_write_faiss(index_path, new_index)
                    elif os.path.exists(index_path):
                        os.unlink(index_path)
                    _atomic_write_json(meta_path, meta)
            except Exception as e:
                self._index = None
                self._index_sig = None
                self._metadata_cache = None
                raise RagPersistenceError(f"compact persistence failed: {e}") from e

            # Update in-memory state to match.
            self._index = new_index
            self._metadata_cache = None
            self._stamp_index_sig()

        logger.info(
            f"[FaissVectorStore] Compacted index: purged {purged_count} "
            f"deleted vectors, kept {len(meta['chunks'])}"
        )
        return {"purged": purged_count, "total": len(meta["chunks"])}

    def get_stats(self) -> Dict[str, Any]:
        """Return index statistics (total_vectors, index_dim, deleted_count)."""
        with _write_lock(self.index_dir):
            idx = self._get_index()
            meta = self.load_metadata()
            chunks = meta.get("chunks", [])
            deleted_count = sum(1 for ch in chunks if ch.get("deleted", False))

            return {
                "total_vectors": idx.ntotal,
                "dimension": idx.d,
                "total_chunks": len(chunks),
                "deleted_count": deleted_count,
            }
