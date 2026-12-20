"""ADR-0354 WP4 —— 环境声明单元格（只检查不安装）。

声明行解析（packaging Requirement）+ 只读可用性检查（importlib.metadata
+ 版本 SpecifierSet）；缺失 / 版本不符 → 拒绝运行（typed
``PYTHON_ENV_UNSATISFIED`` + 结构化缺失清单），同步与异步同口径；声明
文本永不作为代码执行、不产生任何安装副作用（subprocess 面全拦截断言）。
"""
from __future__ import annotations

import pytest

from app.services.python_exec import env_check

RUNS = "/api/v1/sessions/{}/python/runs"

HEADERS = {"X-Test-User": "alice"}


async def _make_session(sessions, sid):
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))


def _spy_runner(monkeypatch):
    calls: list[dict] = []

    async def fake_runner(session_id, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        from app.services.python_exec.models import PythonExecOutcome

        return PythonExecOutcome(
            ok=True, exit_code=0, timed_out=False, duration_ms=5, script="<inline>",
            stdout="ok\n", stderr="", stdout_truncated=False, stderr_truncated=False,
            result_data=None, staged_inputs=[], created_files=[], modified_files=[],
            artifacts=[], geojson_refs=[], result_images=[], error_code=None,
            error_message=None, correction_hint=None,
        )

    monkeypatch.setattr(
        __import__("app.services.python_exec.runs", fromlist=["run_python_in_session"]),
        "run_python_in_session", fake_runner,
    )
    return calls


# ── 解析与检查（纯函数） ──────────────────────────────────────────────


def test_parse_requirement_line_valid():
    parsed = env_check.parse_requirement_line("pandas>=2.0,<3")
    assert parsed.name == "pandas"
    assert parsed.specifier == "<3,>=2.0"  # packaging 归一化排序


def test_parse_requirement_line_empty_and_comment():
    assert env_check.parse_requirement_line("") is None
    assert env_check.parse_requirement_line("   ") is None
    assert env_check.parse_requirement_line("# 注释行") is None


def test_parse_requirement_line_invalid_raises():
    with pytest.raises(env_check.EnvDeclarationError):
        env_check.parse_requirement_line("not a requirement!!")


def test_parse_requirements_dedupes_and_caps():
    lines = ["pandas>=2.0", "PANDAS>=1.0", "# c", "numpy"]
    parsed = env_check.parse_requirements(lines)
    assert [p.name.lower() for p in parsed] == ["pandas", "numpy"]  # 小写归并（后者覆盖前者）
    with pytest.raises(env_check.EnvDeclarationError):
        env_check.parse_requirements([f"pkg{i}" for i in range(env_check.MAX_REQUIREMENT_LINES + 1)])


def test_overlong_line_rejected_not_truncated():
    """review P1：超长声明 typed 拒绝（400 面），绝不静默截断改写约束。"""
    long_line = "pkg" + ">" * 1 + "=" * 1 + "1." * 200 + "9"
    assert len(long_line) > env_check.MAX_REQUIREMENT_LENGTH
    with pytest.raises(env_check.EnvDeclarationError) as exc_info:
        env_check.parse_requirements([long_line])
    assert "too long" in str(exc_info.value)


def test_url_direct_reference_rejected():
    """review：URL 直链（pkg @ https://…）无法只读核实 → typed 拒绝，不降级裸名。"""
    with pytest.raises(env_check.EnvDeclarationError) as exc_info:
        env_check.parse_requirements(["pkg @ https://example.com/pkg.whl"])
    assert "URL" in str(exc_info.value)


def test_marker_not_applicable_line_is_skipped():
    """review：marker 按当前默认环境求值 —— 不适用 → 整行无约束（不误判 missing）。"""
    parsed = env_check.parse_requirements(['no-such-zz-pkg>=1.0; python_version < "3.0"'])
    assert parsed == []


def test_inline_trailing_comment_is_stripped_like_pip():
    """review P3：pip 合法的行尾注释（空白后的 #）被剥离而非 400。"""
    parsed = env_check.parse_requirements(
        ["pandas>=2.0  # 生产环境用", "numpy\t# 科学计算", "  # 纯注释行", ""]
    )
    assert [(p.name, p.specifier) for p in parsed] == [("pandas", ">=2.0"), ("numpy", "")]
    # 紧贴版本约束的 # 不是注释（pip 同语义）→ 非法行。
    with pytest.raises(env_check.EnvDeclarationError):
        env_check.parse_requirement_line("pandas>=2.0#egg=x")


def test_check_missing_package():
    result = env_check.check_requirements(env_check.parse_requirements(["no-such-zz-pkg==1.0"]))
    assert result.ok is False
    item = result.missing[0]
    assert item.name == "no-such-zz-pkg"
    assert item.reason == "missing"
    assert item.installed is None
    assert item.declared == "no-such-zz-pkg==1.0"


def test_check_version_mismatch_reports_installed():
    # pytest 一定已安装；声明一个不满足的范围 → version_mismatch + installed 值。
    import importlib.metadata

    installed = importlib.metadata.version("pytest")
    result = env_check.check_requirements(env_check.parse_requirements(["pytest<1.0"]))
    assert result.ok is False
    item = result.missing[0]
    assert item.reason == "version_mismatch"
    assert item.installed == installed


def test_check_satisfied_passes_and_check_is_readonly(monkeypatch):
    """满足声明 → ok；检查路径零安装副作用（subprocess/pip 全不可用）。"""
    import subprocess

    def _forbidden(*args, **kwargs):
        raise AssertionError("env check must never spawn subprocesses (no installs)")

    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "check_call", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)
    result = env_check.check_requirements(env_check.parse_requirements(["pytest>=1.0", "packaging"]))
    assert result.ok is True
    assert result.missing == []


def test_check_declaration_lines_empty_returns_none():
    parsed, result = env_check.check_declaration_lines(["# 只有注释"])
    assert parsed == [] and result is None


# ── 运行编排接入 ──────────────────────────────────────────────────────


async def test_sync_run_rejected_with_missing_package(pyexec_env, new_session_id, monkeypatch):
    """缺失包 → 同步运行拒绝：failed + PYTHON_ENV_UNSATISFIED + 结构化清单；不进沙箱。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)",
                                   "env_requirements": ["no-such-zz-pkg>=1.0"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "PYTHON_ENV_UNSATISFIED"
    assert body["env_check"]["ok"] is False
    assert body["env_check"]["missing"][0]["reason"] == "missing"
    assert body["result_data"]["env_check"]["missing"][0]["declared"] == "no-such-zz-pkg>=1.0"
    assert calls == []  # 不进沙箱


async def test_sync_run_rejected_with_version_mismatch(pyexec_env, new_session_id, monkeypatch):
    """版本不符 → 同样拒绝，清单披露已安装版本。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)", "env_requirements": ["pytest<1.0"]})
    body = resp.json()
    assert body["status"] == "failed"
    assert body["env_check"]["missing"][0]["reason"] == "version_mismatch"
    assert body["env_check"]["missing"][0]["installed"]
    assert calls == []


async def test_satisfied_declaration_runs_normally(pyexec_env, new_session_id, monkeypatch):
    """满足声明 → 正常执行（检查通过即放行，声明本身不进沙箱）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)", "env_requirements": ["pytest>=1.0"]})
    body = resp.json()
    assert body["status"] == "succeeded"
    assert len(calls) == 1


async def test_async_run_rejected_immediately_without_queueing(
    async_exec_env, new_session_id, monkeypatch
):
    """异步模式：声明不满足 → 直接落 failed 终态（不排队、不执行）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS,
                             json={"code": "print(1)", "env_requirements": ["no-such-zz-pkg"]})
    body = resp.json()
    assert body["status"] == "failed"
    assert body["mode"] == "async"
    assert body["error_code"] == "PYTHON_ENV_UNSATISFIED"
    assert calls == []
    # detail（轮询面）同样读到 failed + 结构化数据。
    detail = await client.get(f"{RUNS.format(sid)}/{body['run_id']}", headers=HEADERS)
    assert detail.json()["error_code"] == "PYTHON_ENV_UNSATISFIED"


async def test_invalid_declaration_line_typed_400(pyexec_env, new_session_id):
    """声明行非法 → typed 400（PYTHON_ENV_DECLARATION_INVALID）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)", "env_requirements": ["not a requirement!!"]})
    assert resp.status_code == 400
    assert "PYTHON_ENV_DECLARATION_INVALID" in resp.json()["detail"]


async def test_too_many_declarations_typed_400_service_authoritative(pyexec_env, new_session_id):
    """超过声明帽（16 行）→ typed 400（review：schema/服务层不设两种码，
    服务层是唯一权威；守卫与上限）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)",
                                   "env_requirements": [f"pkg{i}" for i in range(17)]})
    assert resp.status_code == 400
    assert "PYTHON_ENV_DECLARATION_INVALID" in resp.json()["detail"]


async def test_declaration_cap_not_in_sandbox_payload(pyexec_env, new_session_id, monkeypatch):
    """声明不进沙箱：runner 收到的 kwargs 无 env_requirements。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS,
                             json={"code": "print(1)", "env_requirements": ["pytest>=1"]})
    assert resp.json()["status"] == "succeeded"
    assert len(calls) == 1
    assert "env_requirements" not in calls[0]
