"""R4 review fix —— 地图出版面板 publish 的 JobOrigin（review F173 的同类实例）。

工作台出版入口已绑 JobOrigin；本路由同样直接 ``submit_durable_job``。不绑定
时 durable job 行的归属两列皆空，提交者经 ``/tasks/jobs/{id}``
（``DurableJobStore.get_for_owner``）查看 / 取消 / 重试恒 404。

真实提交链（durable 行 + 原子认领），只把 broker 投递换成桩；两条归属链
（匿名作者 owner_token / 登录作者 creator_id）各自证明 —— 属主判定沿用路由
既有的 ``_creator_id(user)`` / ``owner_token``，不改变谁是属主。
"""
from __future__ import annotations

import itertools

import pytest

from tests.unit.publication.conftest import OWNER_TOKEN_A, OWNER_TOKEN_B, SESSION_A

Publish = "/api/v1/publications/{}/publish"

_META = {
    "title": "区县学校分布专题图",
    "purpose": "合成数据演示",
    "attribution": "合成数据（simulated）",
    "license": "CC0-SIMULATED",
}


def _stub_broker(monkeypatch) -> None:
    """只换 broker 投递（每次投递回一个唯一的 celery id —— 该列唯一）。"""
    from app.services.publication.tasks import run_publication_publish

    sequence = itertools.count(1)

    class _StubBroker:
        def __init__(self, *args, **kwargs):
            self.id = f"celery-pub-origin-{next(sequence)}"

    monkeypatch.setattr(run_publication_publish, "apply_async", _StubBroker)


@pytest.mark.parametrize(
    ("chain", "token", "user_id"),
    [
        ("owner-token", OWNER_TOKEN_A, None),  # 匿名作者：owner_token 链
        ("creator-id", None, "alice"),          # 登录作者：creator_id 链
    ],
)
async def test_publish_job_is_loadable_by_the_submitter(world, monkeypatch, chain, token, user_id):
    """出版任务提交后，提交者能按自己的归属证明读到 job；他人一律 JobNotFound。"""
    from app.services.jobs.store import DurableJobStore, JobNotFound
    from app.services.publication.service import create_draft
    from tests.unit.publication.author_client import author_request

    _stub_broker(monkeypatch)
    async with world["db_factory"]() as db:
        draft = await create_draft(
            db,
            session_id=SESSION_A,
            owner_token=token,
            creator_id=user_id,
            org_id=None,
            meta_params=_META,
            selected_layer_ids=["lyr-schools"],
            field_whitelists={"lyr-schools": ["school_name", "level", "students"]},
        )
        draft_id = draft.id

    status, body = await author_request(
        world, "POST", Publish.format(draft_id), json={"confirm": True},
        token=token, user_id=user_id,
    )
    assert status == 200, body
    job_id = body["data"]["job"]["job_id"]
    assert body["data"]["job"]["idempotent_reuse"] is False

    async with world["db_factory"]() as db:
        # /tasks/jobs/{id} 的读取面（``_durable_or_404`` → get_for_owner）。
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=token
        )
        assert record.task_type == "publication_publish"
        assert record.parameters == {"publication_id": draft_id}
        assert record.session_id == SESSION_A
        assert str(record.id) == str(job_id)
        # 他人（另一 owner_token / 另一用户）读不到 —— 不泄漏存在性。
        with pytest.raises(JobNotFound):
            await DurableJobStore.get_for_owner(
                db, job_id, owner_id="mallory", owner_token=OWNER_TOKEN_B
            )
        with pytest.raises(JobNotFound):
            await DurableJobStore.get_for_owner(db, job_id)
