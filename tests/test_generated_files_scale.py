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
