"""R6 #2537 follow-up（PR #2554 合入后的独立审查）：F418 残留。

发布面板的闸门此前只比对「当前勾选 == 预览勾选」，挡不住「草稿含 secret → 取消勾选
→ 重新预览 → 发布旧草稿」。服务端把草稿快照里的可发布层与字段白名单投影为
作者面视图的 ``selection``，客户端据此核对「草稿内容 ⊆ 最新一次预览」。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.routes.publications import _publication_view, _selection_projection
from tests.unit.publication.conftest import OWNER_TOKEN_A, SESSION_A

def _publication(**overrides):
    base = dict(
        id="pub-1", product_id="prod-1", version=1, session_id=SESSION_A, title="t",
        status="draft", access_policy="private", share_code=None, share_expires_at=None,
        spec_fingerprint="fp", spec_revision=None, materialized=False,
        created_at=None, published_at=None, revoked_at=None, snapshot=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_selection_projection_keeps_publishable_layers_and_whitelists():
    snapshot = {"layers": [
        {"layer_id": "L1", "title": "t", "field_whitelist": ["name", "secret"], "feature_count": 3},
        {"layer_id": "L2", "field_whitelist": ("a", "b")},  # pydantic tuple 形态
        {"title": "缺 layer_id 的脏行"},
        "不是字典的脏行",
    ]}
    assert _selection_projection(snapshot) == {
        "layer_ids": ["L1", "L2"],
        "field_whitelists": {"L1": ["name", "secret"], "L2": ["a", "b"]},
    }


def test_selection_projection_is_empty_not_absent_for_legacy_rows():
    # 修复前创建的草稿 / 无快照行：给空投影而不是缺键 —— 客户端闸门据此要求先预览。
    assert _selection_projection({}) == {"layer_ids": [], "field_whitelists": {}}
    assert _selection_projection({"layers": None}) == {"layer_ids": [], "field_whitelists": {}}
    view = _publication_view(_publication(snapshot=None))
    assert view["selection"] == {"layer_ids": [], "field_whitelists": {}}
    assert "snapshot" not in view, "投影不是把整份快照透出"


@pytest.mark.asyncio
async def test_author_detail_view_carries_the_draft_selection(world, author_client):
    from app.services.publication.service import create_draft

    async with world["db_factory"]() as db:
        row = await create_draft(
            db, session_id=SESSION_A, owner_token=OWNER_TOKEN_A, creator_id=None, org_id=None,
            meta_params={"title": "t", "license": "CC0-SIMULATED"},
        )
        row_id = row.id
        expected = {lyr["layer_id"]: list(lyr["field_whitelist"]) for lyr in row.snapshot["layers"]}
    assert expected, "夹具应产出带字段白名单的层"

    detail = await author_client.get(f"/api/v1/publications/{row_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["data"]["selection"] == {
        "layer_ids": list(expected), "field_whitelists": expected,
    }
