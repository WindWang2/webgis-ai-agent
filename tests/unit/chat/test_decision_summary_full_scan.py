"""ADR-0339 WP5 → ADR-0342 WP2 — 会话导出决策摘要的**分页全量**（去截断）。

覆盖（任务书 Oracle：≥4 用例）：
1. 完整导出：``total_decisions`` 与 JSONL 条数一致；``decisions`` 全量；
   ``pages`` 游标链完整（首页 p0 → 尾页 next_cursor=null）；
   ``truncated`` 键缺席（零截断语义）；
2. 超长日志分页：页数 = ceil(N/256)；游标链逐页连续、计数一致；
3. 显式限制：``max_entries`` → 保尾截断 + ``truncated=true`` +
   ``truncation_reason=explicit_limit``（total 仍为真实全量数）；
4. 空日志：available=true + total=0 + pages=[]（诚实空，不产假值）；
5. 导入侧游标校验：缺页/断链/计数矛盾 → ValueError（端点层 422）；
   合法包通过；旧 v1 形状（无 pages 键）向后兼容。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services.chat.portable_session import (
    DECISION_SUMMARY_PAGE_SIZE,
    DECISION_SUMMARY_TRUNCATION_EXPLICIT_LIMIT,
    _decision_summary_projection,
    validate_bundle,
)

SID = "sess-decision-scan"


def _write_log(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _rec(i: int, sid: str = SID) -> dict:
    return {
        "ts": f"2026-12-12T00:{(i // 60) % 60:02d}:{i % 60:02d}+00:00",
        "session_id": sid,
        "round": i,
        "tool_chosen": f"tool_{i}",
        "result_quality": "ok",
        "failure_class": None,
        "subset_size": 10,
        "total_tools": 672,
        "user_message": "自由文本不出包",
    }


@pytest.fixture
def log_path(monkeypatch, tmp_path) -> Path:
    import app.services.chat.decision_log as dl

    p = tmp_path / "decisions.jsonl"
    monkeypatch.setattr(dl, "_LOG_PATH", p)
    return p


def _assert_cursor_chain(summary: dict) -> None:
    pages = summary["pages"]
    assert pages, "非空日志必须携带页面结构"
    for idx, page in enumerate(pages):
        assert page["cursor"] == f"p{idx}"
        if idx < len(pages) - 1:
            assert page["next_cursor"] == f"p{idx + 1}"
        else:
            assert page["next_cursor"] is None
    assert sum(p["count"] for p in pages) == len(summary["decisions"])


def test_full_export_no_truncation_and_cursor_chain(log_path):
    """50 条（> 旧尾窗 16）：total=50，decisions 全量，pages 游标链完整，
    truncated 键缺席（分页全量 —— ADR-0342 WP2 去截断）。"""
    others = [_rec(i, sid="sess-other") for i in range(5)]
    mine = [_rec(i) for i in range(50)]
    _write_log(log_path, others + mine + [_rec(999, sid="sess-other")])

    summary = _decision_summary_projection(SID)

    assert summary["available"] is True
    assert summary["total_decisions"] == 50  # 只数本会话（与日志一致）
    assert len(summary["decisions"]) == 50
    assert summary["decisions"][0]["tool_chosen"] == "tool_0"
    assert summary["decisions"][-1]["tool_chosen"] == "tool_49"
    _assert_cursor_chain(summary)
    assert summary["page_count"] == (
        50 + DECISION_SUMMARY_PAGE_SIZE - 1) // DECISION_SUMMARY_PAGE_SIZE
    # 去截断语义：无显式限制 → truncated 键缺席（不是 false）
    assert "truncated" not in summary
    assert "truncation_reason" not in summary
    # bundle v1 兼容面：recent 仍 = 最后 ≤16 条
    assert len(summary["recent"]) == 16
    assert summary["recent"][-1]["tool_chosen"] == "tool_49"
    # 字段边界：自由文本（user_message）零携带
    assert all("user_message" not in d for d in summary["decisions"])


def test_long_log_fully_paginated_no_cap(log_path):
    """超长日志（> 旧 4096 容量）：分页全量携带，零截断。"""
    total = DECISION_SUMMARY_PAGE_SIZE * 20 + 123  # 旧容量闸的 20 倍以上
    _write_log(log_path, [_rec(i) for i in range(total)])
    summary = _decision_summary_projection(SID)
    assert summary["total_decisions"] == total
    assert len(summary["decisions"]) == total  # 全量 —— 不再有 4096 上界
    assert summary["page_count"] == (total + DECISION_SUMMARY_PAGE_SIZE - 1) \
        // DECISION_SUMMARY_PAGE_SIZE
    _assert_cursor_chain(summary)
    assert "truncated" not in summary
    # 保尾兼容面不变：recent = 日志真实的最后 16 条
    assert summary["recent"][-1]["tool_chosen"] == f"tool_{total - 1}"


def test_explicit_limit_truncates_with_reason(log_path):
    """显式 max_entries → 保尾截断 + truncated=true + 原因（total 不失真）。"""
    total = DECISION_SUMMARY_PAGE_SIZE * 2 + 7
    _write_log(log_path, [_rec(i) for i in range(total)])
    summary = _decision_summary_projection(SID, max_entries=300)
    assert summary["total_decisions"] == total  # 全量扫描的真实总数
    assert len(summary["decisions"]) == 300
    assert summary["truncated"] is True
    assert summary["truncation_reason"] == DECISION_SUMMARY_TRUNCATION_EXPLICIT_LIMIT
    # 保尾：携带最新 300 条；recent = 日志真实的最后 16 条
    oldest_kept = total - 300
    assert summary["decisions"][0]["tool_chosen"] == f"tool_{oldest_kept}"
    assert summary["recent"][-1]["tool_chosen"] == f"tool_{total - 1}"
    _assert_cursor_chain(summary)


def test_empty_log_is_honest_empty(log_path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("", encoding="utf-8")
    summary = _decision_summary_projection(SID)
    assert summary["available"] is True
    assert summary["total_decisions"] == 0
    assert summary["decisions"] == []
    assert summary["pages"] == []
    assert summary["recent"] == []
    assert summary["page_count"] == 0
    assert "truncated" not in summary


def test_malformed_lines_skipped_not_fatal(log_path):
    """坏行跳过不致命（既有纪律保留）：合法行照常入账。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "not-json\n\n"
        + json.dumps(_rec(1), ensure_ascii=False)
        + "\n"
        + '["not","a","dict"]\n'
        + json.dumps(_rec(2), ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    summary = _decision_summary_projection(SID)
    assert summary["total_decisions"] == 2
    assert [d["tool_chosen"] for d in summary["decisions"]] == ["tool_1", "tool_2"]


# ── 导入侧游标完整性校验（ADR-0342 WP2） ──────────────────────────────────


def _bundle_with_summary(summary: dict) -> dict:
    return {
        "format": "webgis.portable_session",
        "version": 1,
        "source_session_id": SID,
        "decision_log_summary": summary,
    }


def _valid_summary() -> dict:
    return {
        "total_decisions": 3,
        "page_size": 2,
        "page_count": 2,
        "pages": [
            {"cursor": "p0", "offset": 0, "count": 2, "next_cursor": "p1"},
            {"cursor": "p1", "offset": 2, "count": 1, "next_cursor": None},
        ],
        "decisions": [{"tool_chosen": "a"}, {"tool_chosen": "b"},
                      {"tool_chosen": "c"}],
    }


def test_import_accepts_valid_cursor_chain():
    assert asyncio.run(
        validate_bundle(_bundle_with_summary(_valid_summary())))


@pytest.mark.parametrize("mutation,fragment", [
    ("drop_page", "does not terminate"),
    ("break_count", "incomplete"),
    ("bad_tail", "does not terminate"),
    ("bad_next", "cursor chain broken"),
    ("count_mismatch_total", "incomplete"),
])
def test_import_rejects_broken_cursor_chain(mutation, fragment):
    summary = _valid_summary()
    if mutation == "drop_page":
        summary["pages"] = [summary["pages"][0]]
    elif mutation == "break_count":
        summary["pages"][0]["count"] = 1
    elif mutation == "bad_tail":
        summary["pages"][-1]["next_cursor"] = "p2"
    elif mutation == "bad_next":
        summary["pages"][0]["next_cursor"] = "p9"
    elif mutation == "count_mismatch_total":
        summary["total_decisions"] = 99
    with pytest.raises(ValueError, match=fragment):
        asyncio.run(validate_bundle(_bundle_with_summary(summary)))


def test_import_legacy_bundle_without_pages_still_valid():
    """旧 bundle v1 形状（无 pages 键）→ 跳过游标校验（向后兼容）。"""
    bundle = _bundle_with_summary({
        "total_decisions": 2, "page_size": 256, "page_count": 1,
        "decisions": [{"tool_chosen": "a"}, {"tool_chosen": "b"}],
    })
    assert asyncio.run(validate_bundle(bundle)) is not None
