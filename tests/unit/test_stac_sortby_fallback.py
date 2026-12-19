"""STAC 检索 sortby 服务端拒绝的回退回归（Open-6 r1 二层根因）。

证据：Earth Search 对 ``cop-dem-glo-30`` 检索返回 400 ——
``No mapping found for [properties.eo:cloud_cover] in order to sort on``。
``#618-18`` 的 TypeError 回退只覆盖**客户端**拒绝 sortby 的情形；服务端
（OpenSearch 索引缺字段映射）在 ``list(search.items())`` 迭代时才抛
``APIError``，导致一切无云量字段的集合（DEM 全家）检索永远失败。
修复：迭代遇 APIError 时摘掉 sortby 重试一次（本地云量排序本来就兜底
缺失字段为 inf）。
"""
from __future__ import annotations

import asyncio

import pytest
from pystac_client.exceptions import APIError


class _Item:
    def __init__(self, item_id):
        self.id = item_id
        self.bbox = [138.0, 35.0, 139.0, 36.0]
        self.assets = {}
        self.properties = {}


class _Search:
    def __init__(self, items, fail_on_iter):
        self._items = items
        self._fail = fail_on_iter

    def items(self):
        if self._fail:
            raise APIError(
                'No mapping found for [properties.eo:cloud_cover] in order to sort on'
            )
        return iter(self._items)


class _Catalog:
    """带 sortby 的检索在迭代时炸 APIError（模拟 Earth Search DEM 集合）；
    摘掉 sortby 后正常返回。"""

    def __init__(self, items):
        self._items = items
        self.seen_sortby = []

    def search(self, **kwargs):
        self.seen_sortby.append("sortby" in kwargs)
        return _Search(self._items, fail_on_iter=("sortby" in kwargs))


def test_server_side_sortby_rejection_falls_back_to_unsorted(monkeypatch):
    from app.services.rs.stac_client import StacClientPrimitive, stac_primitive

    catalog = _Catalog([_Item("dem-tile-1")])
    monkeypatch.setattr(StacClientPrimitive, "_get_catalog", lambda self: catalog)

    out = asyncio.run(
        stac_primitive.fetch_stac_items_and_bands(
            collection="cop-dem-glo-30",
            bbox=[138.6, 35.2, 138.9, 35.5],
            max_items=3,
            empty_error_msg="empty",
        )
    )
    assert "error" not in out, out.get("error")
    assert [i.id for i in out["items"]] == ["dem-tile-1"]
    # 第一次带 sortby（被服务端拒绝），第二次摘掉后成功
    assert catalog.seen_sortby == [True, False]


def test_client_side_typeerror_fallback_still_works(monkeypatch):
    """#618-18 既有行为不回归：客户端 TypeError 拒绝 sortby。"""
    from app.services.rs.stac_client import StacClientPrimitive, stac_primitive

    class _TypeErrCatalog:
        def __init__(self, items):
            self._items = items
            self.calls = 0

        def search(self, **kwargs):
            self.calls += 1
            if "sortby" in kwargs:
                raise TypeError("unexpected keyword argument 'sortby'")
            return _Search(self._items, fail_on_iter=False)

    catalog = _TypeErrCatalog([_Item("x")])
    monkeypatch.setattr(StacClientPrimitive, "_get_catalog", lambda self: catalog)
    out = asyncio.run(
        stac_primitive.fetch_stac_items_and_bands(
            collection="cop-dem-glo-30",
            bbox=[138.6, 35.2, 138.9, 35.5],
            max_items=3,
            empty_error_msg="empty",
        )
    )
    assert "error" not in out
    assert catalog.calls == 2
