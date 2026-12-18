"""WP4 变量与依赖面板（ADR-0348）—— state 端点投影 / 披露边界。

核心断言：**不返回对象本体**（只有名称 / 类型 / 大小摘要）；缺失包以
运行期 ModuleNotFoundError 的真实失败为准。
"""
from __future__ import annotations

import pytest

from app.services.python_exec import runs as run_store

RUNS = "/api/v1/sessions/{}/python/runs"

_STATE = {
    "variables": [
        {"name": "df", "type": "DataFrame", "bytes": 2048, "length": 42},
        {"name": "path", "type": "str", "bytes": 88},
    ],
    "packages": [
        {"name": "pandas", "version": "2.2.1"},
        {"name": "numpy", "version": None},
    ],
}


def _conv(sid, user_id=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


@pytest.fixture
def state_runner(monkeypatch):
    """假 runner：按 code 携带 / 不携带 state 投影。"""

    async def fake(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        from tests.unit.python_exec.conftest import make_standalone_outcome

        if code == "with-state":
            return make_standalone_outcome(state=dict(_STATE))
        if code == "missing-module":
            return make_standalone_outcome(
                ok=False,
                exit_code=1,
                error_code="PYTHON_EXECUTION_ERROR",
                error_type="ModuleNotFoundError",
                error_message="ModuleNotFoundError: No module named 'geopandas'",
                state={
                    "variables": [],
                    "packages": [{"name": "pandas", "version": "2.2.1"}],
                },
            )
        return make_standalone_outcome()

    fake.has_state = True
    monkeypatch.setattr(run_store, "run_python_in_session", fake)
    return fake


async def test_state_endpoint_returns_summary_without_object_bodies(
    pyexec_env, owned_headers, state_runner, new_session_id
):
    """state 端点：变量清单只有名称/类型/大小摘要 —— 无对象本体。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "with-state"})
    run_id = resp.json()["run_id"]
    state = await client.get(RUNS.format(sid) + "/" + run_id + "/state", headers=owned_headers)
    assert state.status_code == 200, state.text
    body = state.json()
    assert body["available"] is True
    assert body["status"] == "succeeded"
    assert body["variables"] == [
        {"name": "df", "type": "DataFrame", "bytes": 2048, "length": 42},
        {"name": "path", "type": "str", "bytes": 88, "length": None},
    ]
    assert body["packages"] == [
        {"name": "pandas", "version": "2.2.1"},
        {"name": "numpy", "version": None},
    ]
    # 披露边界：变量条目只有元数据键，绝无对象本体（value/data/repr 类键不存在）。
    for entry in body["variables"]:
        assert set(entry) <= {"name", "type", "bytes", "length"}


async def test_state_available_false_when_absent(
    pyexec_env, owned_headers, state_runner, new_session_id
):
    """无内省投影（如未收集）→ available=False 诚实缺席。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "plain"})
    run_id = resp.json()["run_id"]
    state = await client.get(RUNS.format(sid) + "/" + run_id + "/state", headers=owned_headers)
    body = state.json()
    assert body["available"] is False
    assert body["variables"] == []


async def test_missing_packages_from_runtime_module_not_found(
    pyexec_env, owned_headers, state_runner, new_session_id
):
    """缺失包 = 运行期 ModuleNotFoundError 的真实失败（非环境猜测）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "missing-module"})
    run_id = resp.json()["run_id"]
    state = await client.get(RUNS.format(sid) + "/" + run_id + "/state", headers=owned_headers)
    body = state.json()
    assert body["missing_packages"] == ["geopandas"]
    # 成功导入的第三方包照常列出（前端据 missing 标「运行环境不支持」）。
    assert {"name": "pandas", "version": "2.2.1"} in body["packages"]


async def test_state_endpoint_is_session_scoped(
    pyexec_env, owned_headers, state_runner, new_session_id
):
    """跨会话访问他人 run 的 state → 404（不泄漏存在性）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    other = new_session_id()
    await _make_session(sessions, sid)
    await _make_session(sessions, other)
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "with-state"})
    run_id = resp.json()["run_id"]
    cross = await client.get(RUNS.format(other) + "/" + run_id + "/state", headers=owned_headers)
    assert cross.status_code == 404


async def test_declared_imports_extracted_from_code(
    pyexec_env, owned_headers, state_runner, new_session_id
):
    """AST 声明导入面：第三方候选入 declared_imports（stdlib 不入）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(
        RUNS.format(sid), headers=owned_headers,
        json={"code": "import pandas as pd\nimport os\nfrom scipy import stats\n"},
    )
    run_id = resp.json()["run_id"]
    state = await client.get(RUNS.format(sid) + "/" + run_id + "/state", headers=owned_headers)
    body = state.json()
    assert "pandas" in body["declared_imports"]
    assert "scipy" in body["declared_imports"]
    assert "os" not in body["declared_imports"]


def test_missing_packages_require_structured_module_not_found_error():
    """P2：普通 ValueError 文本不得伪造缺失包。"""
    from tests.unit.python_exec.conftest import make_standalone_outcome

    outcome = make_standalone_outcome(
        ok=False,
        error_type="ValueError",
        error_message="ValueError: No module named 'fake'",
        state={"variables": [], "packages": []},
    )
    state = run_store._augment_state(outcome, code_text="import fake")
    assert state["missing_packages"] == []
