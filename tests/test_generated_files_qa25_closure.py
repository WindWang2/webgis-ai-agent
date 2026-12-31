"""#qa25 组 D：权威覆盖与物化证据闭环（ADR-0365）。

- D2：atlas manifest（stem 含点号）目录行 + focused member detail + preview
  kind + 下载链（owner sidecar 全程真实落盘）。
- D3：temporal 截断显式标志——精确计数 > 帽才 truncated（恰好 50 不再假
  阳性）；经 meta.truncated_sources 如实披露。
- D4：超 64MiB 预算 verified_outcome=None（诚实未知）在 schema/服务一致；
  未知不升格 ready/verified。
- D5：组展开去重 + 失败成员 typed skip（严格授权不整包放宽）不变式复核。
"""
import hashlib
import json
import os
from pathlib import Path

import pytest

from tests.test_generated_files_producers import (  # noqa: F401 — 复用 env fixture
    CATALOG_V2,
    DETAIL,
    MINT,
    _seed_temporal_job,
    producers_env,
)


# ── D3：temporal 显式截断标志 ────────────────────────────────────────


def test_temporal_truncation_exact_cap_not_flagged(producers_env):  # noqa: F811 (imported fixture)
    """恰好 50 个 job（= store 内部帽）→ truncated=False（启发式假阳性根除）。"""
    from app.services.generated_files.producers import (
        _TEMPORAL_LIST_CAP,
        temporal_list_items,
    )

    for i in range(_TEMPORAL_LIST_CAP):
        _seed_temporal_job(job_id=f"cap-{i:03d}", status="pending")
    items, capped = temporal_list_items("sess-anon")
    assert capped is False, "恰好等于帽不得判截断（显式计数语义）"
    assert isinstance(items, list)


def test_temporal_truncation_over_cap_flagged_and_disclosed(producers_env):  # noqa: F811 (imported fixture)
    """51 个 job → truncated=True 且经 meta.truncated_sources 披露。"""
    from app.services.generated_files.producers import (
        _TEMPORAL_LIST_CAP,
        temporal_list_items,
    )

    for i in range(_TEMPORAL_LIST_CAP + 1):
        _seed_temporal_job(job_id=f"capx-{i:03d}", status="pending")
    items, capped = temporal_list_items("sess-anon")
    assert capped is True


@pytest.mark.asyncio
async def test_temporal_truncation_meta_disclosure(producers_env):  # noqa: F811 (imported fixture)
    """端到端：meta.truncated_sources 含 temporal（>帽时）。"""
    from app.services.generated_files.producers import _TEMPORAL_LIST_CAP

    client = producers_env["client"]
    for i in range(_TEMPORAL_LIST_CAP + 1):
        _seed_temporal_job(job_id=f"capm-{i:03d}", status="pending")
    res = await client.get(
        CATALOG_V2.format(sid="sess-anon") + "?limit=500",
        headers={"X-Session-Token": "anon-token-1"})
    assert res.status_code == 200, res.text
    meta = res.json().get("meta") or {}
    assert "temporal" in (meta.get("truncated_sources") or [])


# ── D2：atlas manifest（stem 含点号）投影与下载链 ────────────────────


@pytest.mark.asyncio
async def test_atlas_manifest_dotted_stem_projects_and_downloads(producers_env):  # noqa: F811 (imported fixture)
    """manifest（atlas_x.manifest.json，stem 含点号）走真实 job 行 → 目录行
    / focused member detail / 票据铸发全链可投影可交付（真实 exports 根与
    owner sidecar）。ref:export 台账不含点号 stem（正则字符族边界）——
    atlas 成员行是 manifest 的权威投影面（ADR-0320 已知边界的本波闭合）。"""
    from app.services import export_paths, export_storage

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    exports = export_paths.ensure_exports_root()
    manifest_name = "atlas_j42_20261230.manifest.json"
    manifest_bytes = json.dumps({
        "schema": "atlas_publication_manifest.v1",
        "job_id": 42,
        "pages": [{"page_id": "p1", "status": "ok"}],
    }).encode()
    (exports / manifest_name).write_bytes(manifest_bytes)
    export_storage.set_export_owner(manifest_name, "session:sess-anon")

    from app.models.db_model import AnalysisTask

    with sync_factory() as db:
        db.add(AnalysisTask(
            id=42, task_type="atlas_export", status="completed", parameters={},
            session_id="sess-anon", creator_id="anonymous", progress=100,
            result_summary={
                "title": "成都会诊图册",
                "artifacts": {"manifest": manifest_name},
                "page_count_pdf": 0, "page_count_expected": 0,
                "lineage_recorded": True, "simulated_data": False,
                "pages": [],
            },
        ))
        db.commit()

    # 1) 目录：manifest 成员行可见、ready、铸 URL（owner sidecar 在场）。
    catalog = await client.get(
        CATALOG_V2.format(sid="sess-anon") + "?limit=500",
        headers={"X-Session-Token": "anon-token-1"})
    assert catalog.status_code == 200, catalog.text
    rows = {i["id"]: i for i in catalog.json()["items"]
            if i.get("source") == "atlas"}
    manifest_row = rows.get("atlas:42:manifest")
    assert manifest_row is not None, rows.keys()
    assert manifest_row["name"] == manifest_name
    assert manifest_row["status"] == "ready"
    assert manifest_row["download_url"]
    assert manifest_row["size_bytes"] == len(manifest_bytes)

    # 2) focused member detail：sha256 证据 + preview kinds（text 面）。
    detail = await client.get(
        DETAIL, params={"file_id": "atlas:42:manifest",
                        "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["id"] == "atlas:42:manifest"
    assert body["evidence"]["sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    # 无 producer checksum 锚 → verified_outcome=None（诚实未知）；
    # 严禁升格为 match（D4 不变式）。
    assert body["evidence"]["verified_outcome"] is None

    # 3) 票据铸发（typed 版本锚 → 兑换链由既有 journeys/契约测试覆盖）。
    mint = await client.post(MINT, json={
        "file_id": "atlas:42:manifest", "disposition": "attachment",
        "session_id": "sess-anon",
    }, headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 200, mint.text
    assert mint.json().get("ticket_url")


# ── D4：超预算 verified_outcome=None（未知不升格）────────────────────


@pytest.mark.asyncio
async def test_oversize_evidence_verifies_to_none_not_ready(producers_env):  # noqa: F811 (imported fixture)
    """>64MiB 文件：sha256=None（诚实未知）——evidence 不升格 match，
    version 锚退化为 size 相等仍 fail-closed（字节身份可核对）。"""
    from app.services import export_paths
    from app.services.generated_files.detail import _evidence_from_path

    exports = export_paths.ensure_exports_root()
    big = exports / "big_qa25.bin"
    # 稀疏写：64MiB+1（不物化 64MiB 随机字节，seek 截断写尾字节）。
    with open(big, "wb") as fh:
        fh.seek(64 * 1024 * 1024)
        fh.write(b"\0")
    evidence = _evidence_from_path(big)
    assert evidence.sha256 is None, "超预算 sha256 必须诚实 None"
    assert evidence.attestation == "stat_only"
    # version 锚退化语义：{sha}@{size} 不可得 → size:{n} 锚仍可核对。
    from app.services.generated_files.detail import version_anchor_for

    anchor = version_anchor_for(evidence)
    assert anchor == f"size:{big.stat().st_size}"
    # 清理稀疏大文件（免污染 exports 根）。
    big.unlink(missing_ok=True)


# ── D5：组展开不变式复核（既有契约的回归锁定）────────────────────────


@pytest.mark.asyncio
async def test_group_id_shape_and_batch_caps(producers_env):  # noqa: F811 (imported fixture)
    """D1 矩阵锚点：四类组 id 形态判定（成员/ref id 不是组）+ 批包字节帽常量。

    展开去重与 typed skip 的**行为**契约由既有测试覆盖
    （tests/test_generated_files_producers.py::test_batch_collection_
    expands_groups_and_dedupes / ::test_batch_collection_selective_member；
    tests/test_generated_files_tools.py::test_batch_eligibility_reports_
    rejections）——本测试只钉它们依赖的形态判定与帽值，不重复断言行为。
    """
    from app.services.generated_files.batch import (
        MAX_BATCH_MEMBER_BYTES,
        MAX_BATCH_TOTAL_BYTES,
        _GROUP_KINDS,
        is_group_file_id,
    )

    assert _GROUP_KINDS == ("delivery", "atlas", "temporal", "batch")
    assert MAX_BATCH_TOTAL_BYTES == 2 * 1024**3
    assert MAX_BATCH_MEMBER_BYTES == 1 * 1024**3
    # 组 id 形态（delivery/temporal 无第二段；atlas/batch 数字段）。
    assert is_group_file_id("delivery:71") is True
    assert is_group_file_id("temporal:9") is True
    assert is_group_file_id("atlas:41") is True
    assert is_group_file_id("batch:91") is True
    assert is_group_file_id("atlas:41:manifest") is False, "成员 id 不是组"
    assert is_group_file_id("ref:export/x.png") is False
    assert is_group_file_id("delivery:71:member.csv") is False


# ── F 组：预览安全 / 损坏字节 / 仅下载格式（ADR-0365）────────────────


def test_f1_svg_html_never_inline_whitelist():
    """INLINE_MEDIA_TYPES 仅位图族——svg/html 恒 attachment（mint/redeem
    双侧裁决）。"""
    from app.services.generated_files.media_types import INLINE_MEDIA_TYPES

    assert INLINE_MEDIA_TYPES == frozenset(
        {"image/png", "image/jpeg", "image/apng", "image/gif"})
    for media in ("image/svg+xml", "text/html", "application/xhtml+xml"):
        assert media not in INLINE_MEDIA_TYPES


@pytest.mark.asyncio
async def test_f1_svg_member_inline_downgraded_and_redeem_attachment(producers_env):  # noqa: F811 (imported fixture)
    """svg 成员：请求 inline → typed inline_downgraded；兑换头恒 attachment
    + nosniff + CSP sandbox。"""
    from app.services import export_paths, export_storage
    from app.models.db_model import AnalysisTask

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    exports = export_paths.ensure_exports_root()
    svg_name = "atlas_j43_overlay.svg"
    svg_bytes = b"<svg xmlns='http://www.w3.org/2000/svg'><rect/></svg>"
    (exports / svg_name).write_bytes(svg_bytes)
    export_storage.set_export_owner(svg_name, "session:sess-anon")
    with sync_factory() as db:
        db.add(AnalysisTask(
            id=43, task_type="atlas_export", status="completed", parameters={},
            session_id="sess-anon", creator_id="anonymous", progress=100,
            result_summary={"title": "标注图册",
                            "artifacts": {"manifest": svg_name},
                            "pages": []},
        ))
        db.commit()

    mint = await client.post(MINT, json={
        "file_id": "atlas:43:manifest", "disposition": "inline",
        "session_id": "sess-anon",
    }, headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 200, mint.text
    body = mint.json()
    assert body.get("inline_downgraded") is True, body
    assert "disposition=attachment" in body["ticket_url"]

    redeem = await client.get(body["ticket_url"])
    assert redeem.status_code == 200, redeem.text
    assert redeem.headers.get("content-disposition", "").startswith("attachment")
    assert redeem.headers.get("x-content-type-options") == "nosniff"
    assert "sandbox" in (redeem.headers.get("content-security-policy") or "")


def test_f2_corrupt_geojson_preview_typed_failed():
    """损坏 GeoJSON：parse=failed + 截断文本回退（零 ok/ready 升格）。"""
    from app.services.generated_files.preview import geojson_summary

    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".geojson", delete=False) as fh:
        fh.write(b'{"type": "FeatureCollection", "features": [BROKEN')
        path = fh.name
    try:
        res = geojson_summary(Path(path), media_type="application/geo+json")
        assert (res.geo or {}).get("parse") == "failed"
        assert res.content is not None  # 截断文本回退（诚实降级非空壳）
    finally:
        os.unlink(path)


def test_f2_corrupt_manifest_preview_typed_failed():
    from app.services.generated_files.preview import manifest_summary

    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".manifest.json", delete=False) as fh:
        fh.write(b'{"schema": "atlas_publication_manifest.v1", BROKEN')
        path = fh.name
    try:
        res = manifest_summary(Path(path), media_type="application/json")
        assert (res.meta or {}).get("parse") == "failed"
    finally:
        os.unlink(path)


def test_f2_oversize_manifest_budget_disclosure():
    from app.services.generated_files.preview import (
        MANIFEST_PARSE_BUDGET,
        manifest_summary,
    )

    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".manifest.json", delete=False) as fh:
        fh.write(b"x" * (MANIFEST_PARSE_BUDGET + 1))
        path = fh.name
    try:
        res = manifest_summary(Path(path), media_type="application/json")
        assert (res.meta or {}).get("parse") == "skipped_budget"
        assert res.truncated is True
    finally:
        os.unlink(path)


def test_f2_digest_mismatch_never_upgrades_to_match():
    """producer 锚在、字节被替换 → verified_outcome=mismatch（zero 升格）。"""
    from app.services.generated_files.producers import _detail_evidence

    import tempfile
    payload = b"original-bytes"
    good = hashlib.sha256(payload).hexdigest()
    with tempfile.NamedTemporaryFile(delete=False) as fh:
        fh.write(b"replaced-bytes")
        path = fh.name
    try:
        evidence = _detail_evidence(Path(path), expected_sha256=good)
        assert evidence.verified_outcome == "mismatch"
    finally:
        os.unlink(path)


def test_f2_corrupt_not_downloadable_status():
    """corrupt 状态不在下载白名单（DOWNLOADABLE_STATUSES 不含 corrupt）。"""
    from app.schemas.generated_files_schema import DOWNLOADABLE_STATUSES

    assert "corrupt" not in DOWNLOADABLE_STATUSES
    assert "ready" in DOWNLOADABLE_STATUSES


@pytest.mark.asyncio
async def test_f3_binary_geo_formats_download_only(producers_env):  # noqa: F811 (imported fixture)
    """gpkg/tiff/flatgeobuf/parquet：无 preview kind → typed 仅下载
    （content=None），零新依赖（纯扩展名裁决）。成员走真实键词表
    （manifest/index_map/qa_report）。"""
    from app.services import export_paths, export_storage
    from app.models.db_model import AnalysisTask

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    exports = export_paths.ensure_exports_root()
    cases = {
        "atlas_j44.gpkg": "application/geopackage+sqlite3",
        "atlas_j45.tif": "image/tiff; application=geotiff; profile=cloud-optimized",
        "atlas_j46.fgb": "application/flatgeobuf",
        "atlas_j47.parquet": "application/x-parquet",
    }
    members = [
        ("atlas:44:manifest", "atlas_j44.gpkg"),
        ("atlas:44:index_map", "atlas_j45.tif"),
        ("atlas:44:qa_report", "atlas_j46.fgb"),
        ("atlas:45:manifest", "atlas_j47.parquet"),
    ]
    for name in cases:
        (exports / name).write_bytes(b"binary-payload")
        export_storage.set_export_owner(name, "session:sess-anon")
    with sync_factory() as db:
        db.add(AnalysisTask(
            id=44, task_type="atlas_export", status="completed", parameters={},
            session_id="sess-anon", creator_id="anonymous", progress=100,
            result_summary={"title": "二进制格式图册 A",
                            "artifacts": {"manifest": "atlas_j44.gpkg",
                                          "index_map": "atlas_j45.tif",
                                          "qa_report": "atlas_j46.fgb"},
                            "pages": []},
        ))
        db.add(AnalysisTask(
            id=45, task_type="atlas_export", status="completed", parameters={},
            session_id="sess-anon", creator_id="anonymous", progress=100,
            result_summary={"title": "二进制格式图册 B",
                            "artifacts": {"manifest": "atlas_j47.parquet"},
                            "pages": []},
        ))
        db.commit()

    from app.services.generated_files.preview import preview_kind_for

    for name in cases:
        assert preview_kind_for(name) is None, name
    for file_id, name in members:
        detail = await client.get(
            DETAIL, params={"file_id": file_id, "session_id": "sess-anon"},
            headers={"X-Session-Token": "anon-token-1"})
        assert detail.status_code == 200, (file_id, detail.text)
        preview_res = await client.get(
            "/api/v1/files/preview",
            params={"file_id": file_id, "session_id": "sess-anon"},
            headers={"X-Session-Token": "anon-token-1"})
        assert preview_res.status_code == 200, preview_res.text
        body = preview_res.json()
        assert body.get("content") is None, file_id
        assert body.get("truncated") is not True
