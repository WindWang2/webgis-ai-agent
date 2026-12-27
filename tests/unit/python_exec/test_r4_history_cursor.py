"""R4 F194 补全回归：运行历史 (created_at, id) keyset 游标（``until`` + ``until_id``）。

此前只能用 ``created_at <= until`` 闭区间：同一 ``created_at`` 超过一页 limit 时
第 2 页整页都是已加载行，前端去重后 0 个新行即判定翻完 → 后面的行永久看不到。
现在给定 ``until_id`` 时服务端用严格开区间
``(created_at, id) < (until, until_id)``（按 ``created_at DESC, id DESC``）翻页，
同时间戳再多行也无重无漏；``until_id`` 缺席保持原闭区间行为。
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.models.python_exec_run import PythonExecRun
from app.services.python_exec import runs as run_store

RUNS = "/api/v1/sessions/{}/python/runs"
SAME_TS = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc).replace(tzinfo=None)


async def _seed_tied_rows(sessions, sid: str, n: int) -> None:
    async with sessions.begin() as db:
        for i in range(n):
            db.add(PythonExecRun(
                id=f"run-{i:04d}", session_id=sid, status="succeeded", mode="sync",
                script_label="<inline>", code_sha256="a" * 64, code_bytes=1,
                created_at=SAME_TS,
            ))


async def test_f194_keyset_pages_all_tied_rows_without_duplicates(pyexec_env, new_session_id):
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        from app.models.db_model import Conversation

        db.add(Conversation(id=sid, user_id="alice"))
    await _seed_tied_rows(sessions, sid, 60)

    collected: list[str] = []
    cursor: datetime | None = None
    cursor_id: str | None = None
    pages = 0
    while True:
        async with sessions() as db:
            rows, truncated = await run_store.list_run_rows(
                db, sid, limit=25, until=cursor, until_id=cursor_id,
            )
        assert all(r.id not in collected for r in rows)
        collected.extend(r.id for r in rows)
        pages += 1
        if not truncated:
            break
        assert pages <= 5, "pagination did not converge"
        cursor, cursor_id = rows[-1].created_at, str(rows[-1].id)

    assert pages == 3
    assert len(collected) == 60
    assert set(collected) == {f"run-{i:04d}" for i in range(60)}
    # 排序与既有 order_by(created_at DESC, id DESC) 一致
    assert collected == sorted(collected, reverse=True)


async def test_f194_until_without_until_id_keeps_closed_interval(pyexec_env, new_session_id):
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        from app.models.db_model import Conversation

        db.add(Conversation(id=sid, user_id="alice"))
    await _seed_tied_rows(sessions, sid, 5)

    async with sessions() as db:
        rows, truncated = await run_store.list_run_rows(
            db, sid, limit=50, until=SAME_TS,
        )
    assert len(rows) == 5  # 闭区间包含恰好等于 until 的行（向后兼容）
    assert truncated is False


async def test_f194_route_forwards_until_id(pyexec_env, owned_headers, new_session_id):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        from app.models.db_model import Conversation

        db.add(Conversation(id=sid, user_id="alice"))
    await _seed_tied_rows(sessions, sid, 5)

    resp = await client.get(
        RUNS.format(sid), headers=owned_headers,
        params={"limit": 25, "until": SAME_TS.isoformat(), "until_id": "run-0002"},
    )
    assert resp.status_code == 200, resp.text
    ids = [item["run_id"] for item in resp.json()["items"]]
    # id < "run-0002" 的只剩 run-0001 / run-0000（run-0002 本身不再重取）
    assert ids == ["run-0001", "run-0000"]
