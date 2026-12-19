"""工具决策日志的只读索引（ADR-0351 WP3）。

``tool_decisions.jsonl`` 仍是唯一事实源，写入格式不变。本模块把既有
线性扫描沉淀为可重建的 SQLite 派生索引：按 ``session_id`` 与 ``round``
建复合索引，分叉合并与会话导出只读取命中会话的投影行，不再为单次
查询扫描/解析全量日志。自由文本与完整 ``tool_args`` 不进索引。

索引文件与源日志同目录、同名 ``.index.sqlite``。有效性指纹 =
``(size, mtime_ns)``：日志是 append-only，追加必然增大文件；mtime
再覆盖「同字节数重写/替换」的运维边界，同指纹才视为没有新增事实。
索引损坏、缺席或落后于追加时在临时库整体重建并原子替换；落盘失败
不影响当次内存索引的读取结果。消费方对索引只有 SELECT —— 「只读」
指读面绝不回写源日志或把索引当成第二事实源。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

DECISION_LOG_INDEX_VERSION = 1

_SCHEMA = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE entries (
    session_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    round_key TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    fork_merge_source TEXT,
    fork_merge_original_ts TEXT,
    entry_json TEXT NOT NULL,
    PRIMARY KEY (session_id, ordinal)
);
CREATE INDEX idx_entries_session_round
    ON entries (session_id, round_key, ordinal);
CREATE INDEX idx_entries_fork_source
    ON entries (session_id, fork_merge_source, ordinal);
"""


def _resolve_log_path(log_path: Optional[Path] = None) -> Path:
    if log_path is not None:
        return Path(log_path)
    from app.services.chat import decision_log

    return Path(decision_log._LOG_PATH)


def decision_log_index_path(log_path: Optional[Path] = None) -> Path:
    """源日志对应的 SQLite 索引路径（``tool_decisions.index.sqlite``）。"""
    path = _resolve_log_path(log_path)
    return path.with_suffix(".index.sqlite")


def _project_record(record: dict[str, Any], *, ordinal: int, line_no: int) -> dict[str, Any]:
    """源记录 → 索引白名单投影（自由文本零携带；数值字段原样引用）。"""
    entry: dict[str, Any] = {
        "ordinal": ordinal,
        "line_no": line_no,
        "session_id": str(record.get("session_id") or ""),
        "round": record.get("round"),
        "ts": str(record.get("ts") or ""),
        "tool_chosen": str(record.get("tool_chosen") or "")[:96],
        "result_quality": str(record.get("result_quality") or "")[:24],
        "failure_class": str(record.get("failure_class") or "")[:48] or None,
        "recovery_action": str(record.get("recovery_action") or "")[:48] or None,
        "subset_size": record.get("subset_size"),
        "total_tools": record.get("total_tools"),
    }
    args = record.get("tool_args")
    fork_merge = args.get("fork_merge") if isinstance(args, dict) else None
    if isinstance(fork_merge, dict):
        entry["fork_merge"] = {
            "source_session_id": str(fork_merge.get("source_session_id") or ""),
            "original_ts": str(fork_merge.get("original_ts") or ""),
        }
    return entry


def _scan_source(log_path: Path) -> tuple[
    list[tuple[int, dict[str, Any]]], int, int, int, bool,
]:
    """逐行扫描源 JSONL。

    返回 ``(有效记录, 源字节数, 坏行数, mtime_ns, 源是否存在)``。
    ``mtime_ns`` 取自扫描开始时打开的同一文件句柄；扫描期间的并发追加
    只会让索引偏旧并在下次读取时重建（保守方向），不会把缺失条目误标
    为新鲜。
    """
    try:
        with log_path.open("rb") as fh:
            stat = os.fstat(fh.fileno())
            raw = fh.read()
    except FileNotFoundError:
        return [], 0, 0, 0, False
    text = raw.decode("utf-8", errors="replace")
    rows: list[tuple[int, dict[str, Any]]] = []
    malformed = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if not isinstance(record, dict):
            malformed += 1
            continue
        rows.append((line_no, record))
    return rows, len(raw), malformed, int(stat.st_mtime_ns), True


def _project_rows(rows: list[tuple[int, dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """源行 → per-session 投影（ordinal 是同一事实源内的稳定扫描序）。"""
    sessions: dict[str, list[dict[str, Any]]] = {}
    ordinals: dict[str, int] = {}
    for line_no, record in rows:
        session_id = str(record.get("session_id") or "")
        if not session_id:
            continue
        ordinal = ordinals.get(session_id, 0)
        ordinals[session_id] = ordinal + 1
        sessions.setdefault(session_id, []).append(
            _project_record(record, ordinal=ordinal, line_no=line_no))
    return sessions


def _index_payload(
    rows: list[tuple[int, dict[str, Any]]],
    *,
    log_path: Path,
    source_size: int,
    source_mtime_ns: int,
    malformed_lines: int,
    source_exists: bool,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    sessions_entries = _project_rows(rows)
    sessions: dict[str, dict[str, Any]] = {}
    for session_id, entries in sessions_entries.items():
        rounds: dict[str, list[int]] = {}
        for entry in entries:
            rounds.setdefault(str(entry.get("round")), []).append(
                int(entry["ordinal"]))
        sessions[session_id] = {"entries": entries, "rounds": rounds}
    index = {
        "version": DECISION_LOG_INDEX_VERSION,
        "source": {
            "path": str(log_path),
            "exists": source_exists,
            "size": source_size,
            "mtime_ns": source_mtime_ns,
            "entry_count": len(rows),
            "malformed_lines": malformed_lines,
        },
        "sessions": sessions,
    }
    return index, sessions_entries


def _write_sqlite_index(
    path: Path,
    index: dict[str, Any],
    sessions_entries: dict[str, list[dict[str, Any]]],
) -> None:
    """临时库重建 + 原子替换（reader 永远看到完整旧库或完整新库）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.executescript(_SCHEMA)
            source = index["source"]
            meta_rows = [
                ("version", str(index["version"])),
                ("path", str(source["path"])),
                ("exists", "1" if source["exists"] else "0"),
                ("size", str(source["size"])),
                ("mtime_ns", str(source.get("mtime_ns") or 0)),
                ("entry_count", str(source["entry_count"])),
                ("malformed_lines", str(source["malformed_lines"])),
            ]
            conn.executemany(
                "INSERT INTO meta(key, value) VALUES (?, ?)", meta_rows)
            entry_rows = []
            for session_id, entries in sessions_entries.items():
                for entry in entries:
                    fork_merge = entry.get("fork_merge")
                    entry_rows.append((
                        session_id,
                        int(entry["ordinal"]),
                        str(entry.get("round")),
                        int(entry["line_no"]),
                        (str(fork_merge.get("source_session_id") or "")
                         if isinstance(fork_merge, dict) else None),
                        (str(fork_merge.get("original_ts") or "")
                         if isinstance(fork_merge, dict) else None),
                        json.dumps(entry, ensure_ascii=False,
                                   separators=(",", ":")),
                    ))
            conn.executemany(
                "INSERT INTO entries("
                "session_id, ordinal, round_key, line_no, "
                "fork_merge_source, fork_merge_original_ts, entry_json"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                entry_rows,
            )
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink()
        except OSError as cleanup_exc:
            logger.debug(
                "decision log index temp file cleanup failed path=%s: %s",
                tmp_path, cleanup_exc,
            )
        raise


def rebuild_decision_log_index(log_path: Optional[Path] = None) -> dict[str, Any]:
    """全量重建索引并尽力原子落盘；返回本次内存索引。

    源日志读失败按 ``OSError`` 上抛（调用方分型披露）；索引文件自身写
    失败只记 warning —— 索引是可重建缓存，绝不反压读取主流程。
    """
    path = _resolve_log_path(log_path)
    rows, source_size, malformed, source_mtime_ns, exists = _scan_source(path)
    index, sessions_entries = _index_payload(
        rows, log_path=path, source_size=source_size,
        source_mtime_ns=source_mtime_ns,
        malformed_lines=malformed, source_exists=exists,
    )
    try:
        _write_sqlite_index(decision_log_index_path(path), index, sessions_entries)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("[decision_log_index] index write failed: %s", exc)
    return index


def _connect_readonly(path: Path) -> sqlite3.Connection:
    quoted = quote(str(path), safe="/")
    return sqlite3.connect(f"file:{quoted}?mode=ro", uri=True)


def _read_meta(path: Path) -> Optional[dict[str, str]]:
    if not path.exists():
        return None
    try:
        conn = _connect_readonly(path)
        try:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return None
    return {str(k): str(v) for k, v in rows}


def _meta_is_fresh(meta: dict[str, str], log_path: Path) -> bool:
    """append-only 源的廉价有效性判定：``(size, mtime_ns)`` 均不变。"""
    if meta.get("version") != str(DECISION_LOG_INDEX_VERSION):
        return False
    exists = log_path.exists()
    if not exists:
        return meta.get("exists") == "0"
    try:
        stat = log_path.stat()
    except OSError:
        return False
    return (
        meta.get("exists") == "1"
        and int(meta.get("size") or -1) == stat.st_size
        and int(meta.get("mtime_ns") or -1) == int(stat.st_mtime_ns)
    )


def _materialize_index(path: Path, meta: dict[str, str]) -> dict[str, Any]:
    """把 SQLite 索引物化为诊断/测试用的 dict 形状（消费热路径不用）。"""
    sessions: dict[str, dict[str, Any]] = {}
    conn = _connect_readonly(path)
    try:
        rows = conn.execute(
            "SELECT session_id, entry_json FROM entries "
            "ORDER BY session_id, ordinal"
        ).fetchall()
    finally:
        conn.close()
    for session_id, entry_json in rows:
        entry = json.loads(str(entry_json))
        bucket = sessions.setdefault(str(session_id), {"entries": [], "rounds": {}})
        bucket["entries"].append(entry)
        bucket["rounds"].setdefault(str(entry.get("round")), []).append(
            int(entry["ordinal"]))
    return {
        "version": int(meta.get("version") or 0),
        "source": {
            "path": str(meta.get("path") or ""),
            "exists": meta.get("exists") == "1",
            "size": int(meta.get("size") or 0),
            "mtime_ns": int(meta.get("mtime_ns") or 0),
            "entry_count": int(meta.get("entry_count") or 0),
            "malformed_lines": int(meta.get("malformed_lines") or 0),
        },
        "sessions": sessions,
    }


def load_or_rebuild_decision_log_index(log_path: Optional[Path] = None) -> dict[str, Any]:
    """读取新鲜索引；缺席/损坏/落后则重建。返回诊断用物化 dict。"""
    path = _resolve_log_path(log_path)
    index_path = decision_log_index_path(path)
    meta = _read_meta(index_path)
    if meta is not None and _meta_is_fresh(meta, path):
        try:
            return _materialize_index(index_path, meta)
        except (OSError, sqlite3.Error, ValueError) as materialize_exc:
            logger.debug(
                "decision log index cache unreadable path=%s (%s: %s), "
                "rebuilding", index_path,
                type(materialize_exc).__name__, materialize_exc,
            )
    return rebuild_decision_log_index(path)


def _query_session_entries(index_path: Path, session_id: str) -> list[dict[str, Any]]:
    """索引命中路径：只读取该会话的投影行（SQLite B-tree 索引）。"""
    conn = _connect_readonly(index_path)
    try:
        rows = conn.execute(
            "SELECT entry_json FROM entries WHERE session_id = ? "
            "ORDER BY ordinal",
            (str(session_id or ""),),
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(str(row[0])) for row in rows]


def _query_fork_merge_entries(
    index_path: Path,
    target_session_id: str,
    source_session_id: str,
) -> list[dict[str, Any]]:
    """fork-merge 命中路径：只读取 target 内指定 source 的已并条目。"""
    conn = _connect_readonly(index_path)
    try:
        rows = conn.execute(
            "SELECT entry_json FROM entries "
            "WHERE session_id = ? AND fork_merge_source = ? "
            "ORDER BY ordinal",
            (str(target_session_id or ""), str(source_session_id or "")),
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(str(row[0])) for row in rows]


def _indexed_entries(
    session_id: str,
    *,
    log_path: Optional[Path],
    fork_merge_source: Optional[str] = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    """索引读取共享路径；``fork_merge_source`` 限定合并来源投影。

    ADR-0353 WP6④：命中路径在查询完成后用**同一 meta 快照**复核源日志
    ``(size, mtime_ns)`` —— 消除「检查已过、查询期间源被追加 → 命中返回
    落后投影」的检查→查询窗（append-only 语义下追加必然改变两者）。复核
    通过到返回之间仍存在无锁读固有的残余窗（复核→返回），append-only 下
    由下一次读取自愈。复核失配或索引损坏都落到重建路径（物化 dict 来自
    当场扫描，无窗）。
    """
    path = _resolve_log_path(log_path)
    index_path = decision_log_index_path(path)
    meta_out: dict[str, Any] = {
        "index_used": False,
        "rebuilt": False,
        "source_exists": path.exists(),
    }
    meta = _read_meta(index_path)
    if meta is not None and _meta_is_fresh(meta, path):
        entries = None
        try:
            if fork_merge_source is None:
                entries = _query_session_entries(index_path, session_id)
            else:
                entries = _query_fork_merge_entries(
                    index_path, session_id, fork_merge_source)
        except (OSError, sqlite3.Error, ValueError):
            # 索引文件损坏按可重建缓存处理，落到重建路径。
            entries = None
        if entries is not None and _meta_is_fresh(meta, path):
            meta_out["index_used"] = True
            meta_out["source_exists"] = meta.get("exists") == "1"
            return [dict(e) for e in entries if isinstance(e, dict)], True, meta_out
    try:
        index = rebuild_decision_log_index(path)
    except OSError as exc:
        meta_out["reason_code"] = "decision_log_unreadable"
        meta_out["error"] = type(exc).__name__[:40]
        return [], False, meta_out
    meta_out["index_used"] = True
    meta_out["rebuilt"] = True
    meta_out["source_exists"] = bool(
        (index.get("source") or {}).get("exists"))
    bucket = (index.get("sessions") or {}).get(str(session_id or ""))
    entries = bucket.get("entries") if isinstance(bucket, dict) else None
    if not isinstance(entries, list):
        return [], True, meta_out
    projected = [dict(e) for e in entries if isinstance(e, dict)]
    if fork_merge_source is not None:
        projected = [
            e for e in projected
            if isinstance(e.get("fork_merge"), dict)
            and str(e["fork_merge"].get("source_session_id") or "")
            == str(fork_merge_source)
        ]
    return projected, True, meta_out


def indexed_session_entries(
    session_id: str,
    *,
    log_path: Optional[Path] = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    """按会话读取索引投影。返回 (entries, scan_ok, meta)。

    ``scan_ok=False`` 只表示源日志/索引读取失败；源文件缺席是事实 0，
    与既有线性扫描口径一致。``meta`` 披露是否重建、源是否存在，供调用
    方与测试区分索引命中和降级。
    """
    return _indexed_entries(session_id, log_path=log_path)


def indexed_fork_merge_entries(
    target_session_id: str,
    source_session_id: str,
    *,
    log_path: Optional[Path] = None,
) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    """按 target+merge-source 读取已并条目（使用 fork-source 辅助索引）。"""
    return _indexed_entries(
        target_session_id,
        log_path=log_path,
        fork_merge_source=str(source_session_id or ""),
    )

def verify_decision_log_index(
    log_path: Optional[Path] = None,
    *,
    rebuild: bool = True,
) -> list[str]:
    """索引与源日志逐条一致性校验。返回人类可读 mismatch 列表（空=一致）。

    默认先重建（测试与诊断的诚实口径：验证的是重建产物）；``rebuild=False``
    校验磁盘上的现状索引，用于证明追加会使旧索引失效。
    """
    path = _resolve_log_path(log_path)
    if rebuild:
        index = rebuild_decision_log_index(path)
    else:
        index_path = decision_log_index_path(path)
        meta = _read_meta(index_path) or {}
        if not _meta_is_fresh(meta, path):
            return ["index is stale or missing"]
        try:
            index = _materialize_index(index_path, meta)
        except (OSError, sqlite3.Error, ValueError) as exc:
            return [f"index unreadable: {type(exc).__name__}"]
    rows, _size, _malformed, _mtime_ns, _exists = _scan_source(path)
    expected = _project_rows(rows)
    actual = {
        str(sid): (bucket.get("entries") or [])
        for sid, bucket in (index.get("sessions") or {}).items()
        if isinstance(bucket, dict)
    }
    mismatches: list[str] = []
    if set(actual) != set(expected):
        mismatches.append(
            f"session keys differ: index={sorted(actual)!r} source={sorted(expected)!r}")
    for sid in sorted(set(actual) & set(expected)):
        if actual[sid] != expected[sid]:
            mismatches.append(f"session {sid!r} entries differ")
    return mismatches
