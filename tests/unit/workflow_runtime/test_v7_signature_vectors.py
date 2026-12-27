"""签名固定向量（ADR-0359 WP5）：仓库参考实现对向量通过 + 用户指南的
独立校验示例（与仓库实现零 import）对同一向量通过——外部接收方照文档
实现即可校验。向量值由独立 stdlib 实现生成（见指南「固定测试向量」表）。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.workflow_runtime.notification_delivery import (
    build_signature_header,
    compute_signature,
    parse_signature_header,
    secret_digest_of,
    verify_signature_reference,
)

pytestmark = pytest.mark.unit

# ── 固定向量（与 docs/user-guide/workflow-notification-outbound.md 一致）──
SECRET = "whsec_vec20261220_deadbeefcafe0123456789"
TIMESTAMP = 1797724800  # 2026-12-20T00:00:00Z
BODY = (
    '{"type":"workflow_notification","id":"wfnt_vec1",'
    '"event_type":"budget_threshold_exceeded","severity":"warning",'
    '"project_id":"proj-vec","created_at":"2026-12-20T00:00:00",'
    '"payload":{"budget_id":"b-vec-1","workflow_id":"wf-vec"}}'
)
EXPECT_V1 = "32a090d5832711961c263a8b9b656dc63f48974a13958d7d8db90cf861a4c2de"
EXPECT_HEADER = f"t={TIMESTAMP},v1={EXPECT_V1}"

_DOC = Path(__file__).resolve().parents[3] / "docs" / "user-guide" / "workflow-notification-outbound.md"


def _doc_snippet() -> str:
    src = _DOC.read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", src, re.S)
    assert blocks, "指南必须包含独立校验示例代码块"
    return blocks[-1]


def test_repo_reference_verifies_fixed_vector():
    assert verify_signature_reference(
        SECRET, TIMESTAMP, BODY, EXPECT_V1, now=TIMESTAMP) is True


def test_repo_signature_build_matches_pinned_header():
    digest = secret_digest_of(SECRET)
    sig = compute_signature(digest, TIMESTAMP, BODY)
    assert sig == EXPECT_V1
    assert build_signature_header(TIMESTAMP, sig) == EXPECT_HEADER


def test_repo_reference_rejects_tampered_body_and_stale_timestamp():
    assert verify_signature_reference(
        SECRET, TIMESTAMP, BODY + " ", EXPECT_V1, now=TIMESTAMP) is False
    # 时间窗 ±300s：偏移 301s 即无效（防重放）。
    assert verify_signature_reference(
        SECRET, TIMESTAMP, BODY, EXPECT_V1, now=TIMESTAMP + 301) is False
    assert verify_signature_reference(
        SECRET, TIMESTAMP, BODY, EXPECT_V1, now=TIMESTAMP + 299) is True


def test_parse_header_extracts_vector_t_and_v1():
    ts, sig = parse_signature_header(EXPECT_HEADER)
    assert ts == TIMESTAMP
    assert sig == EXPECT_V1


def test_doc_standalone_snippet_verifies_same_vector():
    """指南代码块 exec 运行（独立实现自带向量断言 + 篡改反例）。"""
    ns: dict = {}
    exec(compile(_doc_snippet(), "<guide-signature-snippet>", "exec"), ns)
    # 代码块内 assert 已过（valid 向量 + 篡改失效）；函数对象再验一次：
    verify = ns["verify_webgis_signature"]
    assert verify(SECRET, TIMESTAMP, BODY, EXPECT_V1) is True
    assert verify(SECRET, TIMESTAMP, BODY + " ", EXPECT_V1) is False
    assert verify(SECRET, TIMESTAMP - 1, BODY, EXPECT_V1) is False


def test_doc_snippet_is_independent_of_repo_implementation():
    """独立实现的字面纪律：代码块不得 import 仓库模块（外部接收方零依赖）。"""
    snippet = _doc_snippet()
    assert "from app" not in snippet
    assert "import app" not in snippet
    assert "notification_delivery" not in snippet
