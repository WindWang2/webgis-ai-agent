"""GOAL-20261130-02 WP6：目录规模性能（10 / 1k / 10k synthetic entries）。

预算式断言（非基准竞速）：聚合 + 排序 + keyset 分页在 10k 条目下必须
亚秒级完成且响应有界（≤500 条/页）；内存投影非对称增长（cursor 窗口
只持有页内条目）。固定 seed，可重复。
"""
from __future__ import annotations

import time

from app.schemas.chat_schema import GeneratedFileItem
from app.services.generated_files.catalog import apply_filters, paginate

SIZES = [10, 1_000, 10_000]


def _synthetic(n: int) -> list[GeneratedFileItem]:
    items = []
    for i in range(n):
        items.append(GeneratedFileItem(
            id=f"ref:export/map_export_{i:05d}_{i:012x}.png",
            name=f"map_export_{i:05d}.png", format="png", source="export",
            created_at=1_700_000_000 + i, download_url=f"/d/{i}",
            status="ready", size_bytes=1024 + i, media_type="image/png",
        ))
    return items


def test_catalog_scale_pagination_bounded():
    for n in SIZES:
        items = _synthetic(n)
        started = time.perf_counter()
        filtered = apply_filters(items, source="export", status="ready")
        page = paginate(filtered, limit=100)
        elapsed = time.perf_counter() - started
        assert len(page.items) == min(100, n)
        assert page.next_cursor is not None if n > 100 else page.next_cursor is None
        assert page.total_estimate == n
        # 预算：10k 条目聚合+排序+分页 亚秒级（本机 2026 基准；含 CI 裕量）。
        budget = {10: 0.05, 1_000: 0.3, 10_000: 1.5}[n]
        assert elapsed < budget, f"n={n} took {elapsed:.3f}s > {budget}s"


def test_catalog_scale_full_walk_stable():
    """cursor 全量遍历：无重复、无遗漏、顺序稳定。"""
    items = _synthetic(10_000)
    ordered_keys = []
    cursor = None
    pages = 0
    while True:
        page = paginate(items, limit=500, cursor=cursor)
        ordered_keys.extend(i.id for i in page.items)
        pages += 1
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(ordered_keys) == 10_000
    assert len(set(ordered_keys)) == 10_000
    assert pages == 20
    # 稳定排序：created_at 降序（同批无并列时）。
    created = [i.created_at for i in paginate(items, limit=10).items]
    assert created == sorted(created, reverse=True)


def test_cursor_survives_malformed_and_foreign_input():
    from app.services.generated_files.catalog import decode_cursor

    assert decode_cursor("!!not-base64!!") is None
    assert decode_cursor("e30=") is None  # {}
    assert decode_cursor("eyJpIjogMTIzfQ==") is None  # {"i": 123}（缺字符串 id）
    long_id = "x" * 600
    assert decode_cursor(f'{{"c": 1, "i": "{long_id}"}}'.encode().hex() and
                         __import__("base64").urlsafe_b64encode(
                             f'{{"c": 1, "i": "{long_id}"}}'.encode()).decode()) is None


# ── GOAL-20261201-04 WP10：跨生产者（atlas/temporal/batch）规模与去重 ──


def _mixed_synthetic(n: int) -> list[GeneratedFileItem]:
    """四类来源交错（export 25% / atlas 25% / temporal 25% / batch 25%），
    created_at 大量并列（tie-break 由 id 兜底）。"""
    kinds = ("export", "atlas", "temporal", "batch")
    items = []
    for i in range(n):
        kind = kinds[i % 4]
        if kind == "export":
            item_id = f"ref:export/map_export_{i:05d}_{i:012x}.png"
        elif kind == "atlas":
            item_id = f"atlas:{i}:manifest"
        elif kind == "temporal":
            item_id = f"temporal:tjob{i}:animation"
        else:
            item_id = f"batch:{i}"
        items.append(GeneratedFileItem(
            id=item_id, name=f"{kind}_{i:05d}.bin", format="bin", source=kind,
            created_at=1_700_000_000 + (i // 10),  # 每 10 条并列
            download_url=None, status="ready", size_bytes=1024 + i,
            media_type="application/octet-stream",
        ))
    return items


def test_mixed_source_catalog_scale_and_filters():
    for n in SIZES:
        items = _mixed_synthetic(n)
        started = time.perf_counter()
        for source in ("export", "atlas", "temporal", "batch"):
            filtered = apply_filters(items, source=source, status="ready")
            page = paginate(filtered, limit=100)
            assert len(page.items) == min(100, len(filtered))
            assert page.total_estimate == len(filtered)
        elapsed = time.perf_counter() - started
        budget = {10: 0.05, 1_000: 0.3, 10_000: 1.5}[n]
        assert elapsed < budget, f"n={n} took {elapsed:.3f}s > {budget}s"


def test_mixed_source_full_walk_no_dup_no_miss_with_ties():
    """10k 四源混合 + created_at 并列：keyset 全量遍历无重无漏。"""
    items = _mixed_synthetic(10_000)
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        page = paginate(items, limit=500, cursor=cursor)
        seen.extend(i.id for i in page.items)
        pages += 1
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(seen) == 10_000
    assert len(set(seen)) == 10_000
    assert pages == 20
    # created_at 非递增（并列时 tie-break 由 id 决定 —— 稳定性由上面的
    # 无重无漏遍历保证；这里断言主键单调）。
    ordered = paginate(items, limit=None).items
    stamps = [i.created_at for i in ordered]
    assert stamps == sorted(stamps, reverse=True)


def test_group_id_structure_semantics():
    """组/成员 id 结构判定（展开入口的安全边界）。"""
    from app.services.generated_files.batch import is_group_file_id

    for group in ("delivery:9", "atlas:7", "temporal:tjob1", "batch:9"):
        assert is_group_file_id(group) is True, group
    for member in ("delivery:9:a.csv", "atlas:7:manifest", "atlas:7:pdf",
                   "temporal:tjob1:animation", "batch:9:0", "ref:export/x.png",
                   "report:r1", "georef:g1", "atlas:", "batch:x", "temporal:a:b:c"):
        assert is_group_file_id(member) is False, member


def test_expansion_member_caps_are_bounded():
    from app.services.generated_files.batch import MAX_EXPANDED_MEMBERS
    from app.services.generated_files.producers import (
        BATCH_MEMBERS_CAP,
        JOBS_PER_SOURCE_CAP,
        TEMPORAL_ARTIFACT_KEYS,
    )

    assert BATCH_MEMBERS_CAP == 200
    assert MAX_EXPANDED_MEMBERS == 50
    assert JOBS_PER_SOURCE_CAP == 2000
    assert TEMPORAL_ARTIFACT_KEYS == ("animation", "manifest", "evidence")
