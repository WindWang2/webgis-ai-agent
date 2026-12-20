"""决策日志只读索引（ADR-0351 WP3）。

索引按 session + round 组织，是 ``logs/tool_decisions.jsonl`` 的可重建
派生物：源 JSONL 写入格式不变；追加使索引失效并触发重建；重建后的
白名单投影必须与源日志逐条一致。
"""
from __future__ import annotations

import json
import os

import pytest

from app.services.chat.decision_log_index import (
    decision_log_index_path,
    indexed_fork_merge_entries,
    indexed_session_entries,
    load_or_rebuild_decision_log_index,
    rebuild_decision_log_index,
    verify_decision_log_index,
)


def _write_log(path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _row(session: str, round_no: int, tool: str, ts: str, **extra) -> dict:
    return {
        "session_id": session,
        "round": round_no,
        "user_message": "",
        "active_domains": [],
        "from_plan": False,
        "subset_size": 1,
        "total_tools": 20,
        "tool_chosen": tool,
        "tool_args": {},
        "result_quality": "ok",
        "plan_step_matched": None,
        "failure_class": None,
        "recovery_action": None,
        "ts": ts,
        **extra,
    }


@pytest.fixture
def log_path(tmp_path):
    return tmp_path / "tool_decisions.jsonl"


def test_rebuild_index_keys_entries_by_session_and_round(log_path):
    rows = [
        _row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00"),
        _row("s1", 1, "tool_b", "2026-12-17T01:00:01+00:00"),
        _row("s1", 2, "tool_c", "2026-12-17T01:00:02+00:00"),
        _row("s2", 1, "tool_d", "2026-12-17T01:00:03+00:00"),
    ]
    _write_log(log_path, rows)
    index = rebuild_decision_log_index(log_path)
    s1 = index["sessions"]["s1"]
    assert s1["rounds"]["1"] == [0, 1]
    assert s1["rounds"]["2"] == [2]
    assert index["sessions"]["s2"]["rounds"]["1"] == [0]
    assert decision_log_index_path(log_path).exists()


def test_rebuilt_index_matches_source_entry_by_entry(log_path):
    rows = [
        _row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00",
             result_quality="error", failure_class="timeout"),
        _row("s1", 2, "tool_b", "2026-12-17T01:00:01+00:00",
             recovery_action="retry"),
    ]
    _write_log(log_path, rows)
    rebuild_decision_log_index(log_path)
    mismatches = verify_decision_log_index(log_path)
    assert mismatches == []
    entries, ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert meta["index_used"] is True
    assert [(e["ordinal"], e["tool_chosen"], e["round"]) for e in entries] == [
        (0, "tool_a", 1), (1, "tool_b", 2),
    ]
    assert entries[0]["failure_class"] == "timeout"
    assert entries[1]["recovery_action"] == "retry"


def test_append_invalidates_index_and_rebuild_picks_up_new_entry(log_path):
    _write_log(log_path, [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")])
    first = rebuild_decision_log_index(log_path)
    assert first["source"]["entry_count"] == 1
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_row(
            "s1", 2, "tool_b", "2026-12-17T01:00:01+00:00"),
            ensure_ascii=False) + "\n")
    entries, ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert meta["rebuilt"] is True
    assert [e["tool_chosen"] for e in entries] == ["tool_a", "tool_b"]


def test_valid_index_is_reused_without_rebuild(log_path):
    _write_log(log_path, [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")])
    rebuild_decision_log_index(log_path)
    entries, ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert meta["rebuilt"] is False
    assert len(entries) == 1


def test_malformed_lines_are_skipped_consistently(log_path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        json.dumps(_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00"),
                   ensure_ascii=False)
        + "\nnot-json\n"
        + json.dumps(_row("s1", 2, "tool_b", "2026-12-17T01:00:01+00:00"),
                     ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    rebuild_decision_log_index(log_path)
    entries, ok, _ = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert [e["ordinal"] for e in entries] == [0, 1]
    assert [e["tool_chosen"] for e in entries] == ["tool_a", "tool_b"]
    assert verify_decision_log_index(log_path) == []


def test_missing_log_is_empty_fact_not_io_failure(log_path):
    entries, ok, meta = indexed_session_entries("missing", log_path=log_path)
    assert entries == []
    assert ok is True
    assert meta["source_exists"] is False


def test_index_preserves_per_session_ordinal_for_merge_digests(log_path):
    rows = [
        _row("other", 1, "x", "2026-12-17T01:00:00+00:00"),
        _row("s1", 1, "a", "2026-12-17T01:00:01+00:00"),
        _row("other", 2, "y", "2026-12-17T01:00:02+00:00"),
        _row("s1", 2, "b", "2026-12-17T01:00:03+00:00"),
    ]
    _write_log(log_path, rows)
    entries, ok, _ = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert [e["ordinal"] for e in entries] == [0, 1]
    assert [e["line_no"] for e in entries] == [2, 4]


def test_fork_merge_projection_is_indexed_without_free_text(log_path):
    row = _row("target", 0, "tool_x", "2026-12-17T01:00:00+00:00")
    row["tool_args"] = {"fork_merge": {
        "source_session_id": "src", "original_ts": "2026-12-17T00:59:00+00:00",
    }}
    _write_log(log_path, [row])
    entries, ok, _ = indexed_session_entries("target", log_path=log_path)
    assert ok is True
    assert entries[0]["fork_merge"] == {
        "source_session_id": "src",
        "original_ts": "2026-12-17T00:59:00+00:00",
    }
    assert "user_message" not in entries[0]
    assert "tool_args" not in entries[0]


def test_index_file_is_rebuildable_derivative_and_source_bytes_unchanged(log_path):
    rows = [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")]
    _write_log(log_path, rows)
    before = log_path.read_bytes()
    rebuild_decision_log_index(log_path)
    decision_log_index_path(log_path).unlink()
    index = load_or_rebuild_decision_log_index(log_path)
    assert index["sessions"]["s1"]["entries"][0]["tool_chosen"] == "tool_a"
    assert log_path.read_bytes() == before




def test_same_size_rewrite_invalidates_index_via_mtime(log_path):
    """review P2：同字节数重写/替换不能复用旧索引。"""
    _write_log(log_path, [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")])
    rebuild_decision_log_index(log_path)
    before_size = log_path.stat().st_size
    _write_log(log_path, [_row("s1", 1, "tool_b", "2026-12-17T01:00:00+00:00")])
    assert log_path.stat().st_size == before_size
    stat = log_path.stat()
    os.utime(log_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    entries, ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert meta["rebuilt"] is True
    assert [e["tool_chosen"] for e in entries] == ["tool_b"]


def test_fork_merge_entries_use_source_projection_and_reuse_index(log_path):
    def merged_row(source: str, ts: str) -> dict:
        row = _row("target", 0, "tool_x", ts)
        row["tool_args"] = {"fork_merge": {
            "source_session_id": source, "original_ts": ts,
        }}
        return row

    rows = [
        merged_row("src", "2026-12-17T01:00:00+00:00"),
        merged_row("other", "2026-12-17T01:00:01+00:00"),
        _row("target", 1, "tool_y", "2026-12-17T01:00:02+00:00"),
    ]
    _write_log(log_path, rows)
    entries, ok, meta = indexed_fork_merge_entries(
        "target", "src", log_path=log_path)
    assert ok is True
    assert [e["fork_merge"]["source_session_id"] for e in entries] == ["src"]
    entries, ok, meta = indexed_fork_merge_entries(
        "target", "src", log_path=log_path)
    assert ok is True
    assert meta["rebuilt"] is False
    assert len(entries) == 1


def test_verify_detects_stale_index_entry_count(log_path):
    _write_log(log_path, [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")])
    rebuild_decision_log_index(log_path)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_row(
            "s1", 2, "tool_b", "2026-12-17T01:00:01+00:00"),
            ensure_ascii=False) + "\n")
    assert verify_decision_log_index(log_path, rebuild=False)


def test_same_size_same_mtime_rewrite_invalidates_index_via_content_digest(log_path):
    """ADR-0355 WP3：size+mtime 组合不够 —— 同字节重写且 mtime 被还原时，
    必须靠内容摘要识别索引已陈旧（不得返回旧投影）。"""
    _write_log(log_path, [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")])
    rebuild_decision_log_index(log_path)
    original = log_path.stat()
    _write_log(log_path, [_row("s1", 1, "tool_b", "2026-12-17T01:00:00+00:00")])
    assert log_path.stat().st_size == original.st_size
    os.utime(log_path, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert log_path.stat().st_mtime_ns == original.st_mtime_ns
    entries, ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert ok is True
    assert meta["rebuilt"] is True
    assert [e["tool_chosen"] for e in entries] == ["tool_b"]


def test_append_between_freshness_reads_rebuilds_and_returns_complete_entries(log_path, monkeypatch):
    """ADR-0355 WP3 竞争用例：追加发生在入口 stat 预检之后、返回前
    强指纹读取之前；复核必须失配并当场重建，最终返回含新条目的完整结果。"""
    import app.services.chat.decision_log_index as idx_mod

    rows = [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")]
    _write_log(log_path, rows)
    assert rebuild_decision_log_index(log_path)["sessions"]["s1"]

    real_fingerprint = idx_mod._source_file_fingerprint
    appended = _row("s1", 2, "tool_b", "2026-12-17T01:00:05+00:00")
    calls = {"count": 0, "done": False}

    def _fingerprint_with_append(path):
        calls["count"] += 1
        if calls["count"] == 1 and not calls["done"]:
            calls["done"] = True
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(appended, ensure_ascii=False) + "\n")
        return real_fingerprint(path)

    monkeypatch.setattr(idx_mod, "_source_file_fingerprint", _fingerprint_with_append)
    entries, scan_ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert scan_ok is True
    assert calls["done"] is True
    assert meta["rebuilt"] is True
    assert [e["tool_chosen"] for e in entries] == ["tool_a", "tool_b"]


# ── ADR-0353 WP6④：消除「检查→查询」之间的追加时间窗 ────────────────


def test_append_during_query_no_longer_returns_stale_hit(log_path, monkeypatch):
    """源日志在「freshness 检查之后、查询返回之前」被追加时，命中路径
    必须落到重建（当场扫描含新条目），而不是返回落后投影。修复前该窗口
    的查询以 ``index_used=True, rebuilt=False`` 静默返回旧数据。"""
    import app.services.chat.decision_log_index as idx_mod

    rows = [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")]
    _write_log(log_path, rows)
    assert rebuild_decision_log_index(log_path)["sessions"]["s1"]

    real_query = idx_mod._query_session_entries
    appended = _row("s1", 2, "tool_b", "2026-12-17T01:00:05+00:00")

    def _query_with_concurrent_append(index_path, session_id):
        result = real_query(index_path, session_id)
        # 模拟「查询返回前一瞬」源日志被追加（append-only 语义）
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(appended, ensure_ascii=False) + "\n")
        return result

    monkeypatch.setattr(idx_mod, "_query_session_entries",
                        _query_with_concurrent_append)
    entries, scan_ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert scan_ok is True
    # 复核失配 → 重建路径：新条目必须在场，且 meta 披露 rebuilt=True
    assert meta["rebuilt"] is True
    assert [e["tool_chosen"] for e in entries] == ["tool_a", "tool_b"]


def test_no_append_during_query_keeps_index_hit(log_path, monkeypatch):
    """无并发追加时命中路径行为不变（index_used=True, rebuilt=False）。"""
    rows = [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")]
    _write_log(log_path, rows)
    assert rebuild_decision_log_index(log_path)["sessions"]["s1"]
    entries, scan_ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert scan_ok is True and meta["index_used"] is True and meta["rebuilt"] is False
    assert [e["tool_chosen"] for e in entries] == ["tool_a"]



def test_hit_path_rechecks_fingerprint_after_query_not_before(log_path, monkeypatch):
    """调用顺序锁定：命中路径必须先完成 SQLite 查询并物化投影，最后一次
    源文件强指纹复核发生在查询**之后**——否则「查询与返回之间」的窗口
    依然开放。spy 记录的事件序必须恰好是 [query, fingerprint]（入口的
    廉价预检只做 stat，不取指纹）。"""
    import app.services.chat.decision_log_index as idx_mod

    rows = [_row("s1", 1, "tool_a", "2026-12-17T01:00:00+00:00")]
    _write_log(log_path, rows)
    assert rebuild_decision_log_index(log_path)["sessions"]["s1"]

    events = []
    real_query = idx_mod._query_session_entries
    real_fingerprint = idx_mod._source_file_fingerprint

    def _query_spy(index_path, session_id):
        events.append("query")
        return real_query(index_path, session_id)

    def _fingerprint_spy(path):
        events.append("fingerprint")
        return real_fingerprint(path)

    monkeypatch.setattr(idx_mod, "_query_session_entries", _query_spy)
    monkeypatch.setattr(idx_mod, "_source_file_fingerprint", _fingerprint_spy)
    entries, scan_ok, meta = indexed_session_entries("s1", log_path=log_path)
    assert scan_ok is True and meta["index_used"] is True and meta["rebuilt"] is False
    assert entries
    assert events == ["query", "fingerprint"]
