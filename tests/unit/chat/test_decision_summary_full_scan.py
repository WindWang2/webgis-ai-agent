"""ADR-0339 WP5 — 会话导出决策摘要的分页全量扫描（goal P5）。

覆盖（任务书 Oracle：≥3 用例）：
1. 一致性：导出包 ``decision_log_summary.total_decisions`` 与 JSONL 中该
   会话的记录条数一致，``decisions`` 全量携带（不再只是 16 条尾窗）；
   ``recent``（bundle v1 兼容面）仍为最后 ≤16 条；
2. 空日志：available=true + total=0 + decisions=[]（诚实空，不产假值）；
3. 超长日志分页：条数 > page_size → page_count 正确；条数超页面总容量 →
   ``truncated=true`` 且携带条数 = 容量上界，total 仍为真实全量数。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.chat.portable_session import (
    DECISION_SUMMARY_MAX_PAGES,
    DECISION_SUMMARY_PAGE_SIZE,
    DECISION_SUMMARY_WINDOW,
    _decision_summary_projection,
)

SID = "sess-decision-scan"


def _write_log(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _rec(i: int, sid: str = SID) -> dict:
    return {
        "ts": f"2026-12-12T00:00:{i:02d}+00:00",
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


def test_full_scan_consistent_with_log_and_recent_compat(log_path):
    """50 条（> 旧尾窗 16）：total=50，decisions 全量 50 条，recent=16 条。"""
    others = [_rec(i, sid="sess-other") for i in range(5)]
    mine = [_rec(i) for i in range(50)]
    _write_log(log_path, others + mine + [_rec(999, sid="sess-other")])

    summary = _decision_summary_projection(SID)

    assert summary["available"] is True
    assert summary["total_decisions"] == 50  # 只数本会话（与日志一致）
    assert len(summary["decisions"]) == 50  # 分页全量：不再截到 16
    assert summary["decisions"][0]["tool_chosen"] == "tool_0"
    assert summary["decisions"][-1]["tool_chosen"] == "tool_49"
    assert summary["page_count"] == (50 + DECISION_SUMMARY_PAGE_SIZE - 1) // DECISION_SUMMARY_PAGE_SIZE
    assert summary["truncated"] is False
    # bundle v1 兼容面：recent 仍 = 最后 ≤16 条
    assert len(summary["recent"]) == DECISION_SUMMARY_WINDOW
    assert summary["recent"][-1]["tool_chosen"] == "tool_49"
    # 字段边界：自由文本（user_message）零携带
    assert all("user_message" not in d for d in summary["decisions"])


def test_empty_log_is_honest_empty(log_path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("", encoding="utf-8")
    summary = _decision_summary_projection(SID)
    assert summary["available"] is True
    assert summary["total_decisions"] == 0
    assert summary["decisions"] == []
    assert summary["recent"] == []
    assert summary["page_count"] == 0
    assert summary["truncated"] is False


def test_long_log_paginates_and_truncates_honestly(log_path):
    """页数正确 + 超容量截断如实披露（total 不失真）。"""
    within_cap = DECISION_SUMMARY_PAGE_SIZE + 7  # 2 页
    _write_log(log_path, [_rec(i) for i in range(within_cap)])
    summary = _decision_summary_projection(SID)
    assert summary["total_decisions"] == within_cap
    assert summary["page_count"] == 2
    assert summary["truncated"] is False

    over_cap = DECISION_SUMMARY_PAGE_SIZE * DECISION_SUMMARY_MAX_PAGES + 123
    _write_log(log_path, [_rec(i) for i in range(over_cap)])
    capped = _decision_summary_projection(SID)
    assert capped["total_decisions"] == over_cap  # 全量扫描的真实总数
    assert len(capped["decisions"]) == (
        DECISION_SUMMARY_PAGE_SIZE * DECISION_SUMMARY_MAX_PAGES
    )
    assert capped["page_count"] == DECISION_SUMMARY_MAX_PAGES
    assert capped["truncated"] is True
    # 保尾截断（review P1-4）：携带的是**最新**段 —— decisions[0] 是第
    # （over_cap - 容量）条，recent = 日志真实的最后 16 条（不是被截断
    # 段的尾部）。
    oldest_kept = over_cap - DECISION_SUMMARY_PAGE_SIZE * DECISION_SUMMARY_MAX_PAGES
    assert capped["decisions"][0]["tool_chosen"] == f"tool_{oldest_kept}"
    assert capped["recent"][-1]["tool_chosen"] == f"tool_{over_cap - 1}"
    assert len(capped["recent"]) == DECISION_SUMMARY_WINDOW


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
