"""Unit tests for the Pi subprocess env allowlist (review F16) plus the
GOAL-20261128-01 v1.7.0 alignment negatives.

v1.7.0 adds the OSC 7577 program-resume protocol: a terminal-set
``OSC7577_TOKEN`` lets a terminal re-run the resume command **with the
user's rights** (vendor scrubs it from its own env in every mode —
``takeProgramResumeToken``, packages/tui/src/program-resume.ts:35-39).
The host must never forward it to the vendor subprocess in the first
place: the allowlist is the single gate, and this lane pins that.
"""
from app.services.chat.pi_rpc_client import _pi_subprocess_env


def _source_env() -> dict[str, str]:
    return {
        "PATH": "/usr/bin",
        "HOME": "/home/op",
        "LANG": "C.UTF-8",
        "PI_OFFLINE": "1",
        "PI_CODING_AGENT_DIR": "/repo/.pi/agent",
        "PI_SESSION_DIR": "/repo/.pi/sessions",
        # secrets / ambient junk that must never reach the vendor child
        "DATABASE_URL": "postgres://secret",
        "JWT_SECRET": "hush",
        "OSC7577_TOKEN": "resume-with-user-rights",
        "AWS_SECRET_ACCESS_KEY": "nope",
        "CGO_ENABLED": "0",
    }


def test_allowlist_passes_only_sanctioned_names():
    env = _pi_subprocess_env(_source_env())
    assert env["PATH"] == "/usr/bin"
    assert env["PI_CODING_AGENT_DIR"] == "/repo/.pi/agent"
    assert env["PI_SESSION_DIR"] == "/repo/.pi/sessions"
    assert "DATABASE_URL" not in env
    assert "JWT_SECRET" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "CGO_ENABLED" not in env


def test_osc7577_resume_token_is_never_forwarded():
    """v1.7.0 C27 对齐：host 不得把 OSC 7577 token 交给 vendor 子进程
    （vendor 侧会自删，但 host 是第一道闸——纵深防御）。"""
    env = _pi_subprocess_env(_source_env())
    assert "OSC7577_TOKEN" not in env


def test_pi_env_passthrough_is_explicit_operator_opt_in(monkeypatch):
    """PI_ENV_PASSTHROUGH 逗号名单是显式运维通道（F16 既有语义锁定）：
    点名的非敏感变量放行；未点名的仍然剥离。"""
    source = _source_env()
    source["MY_SERVICE_FLAG"] = "1"
    source["PI_ENV_PASSTHROUGH"] = "MY_SERVICE_FLAG"
    env = _pi_subprocess_env(source)
    assert env.get("MY_SERVICE_FLAG") == "1"
    assert "OSC7577_TOKEN" not in env
    assert "DATABASE_URL" not in env


def test_empty_and_whitespace_passthrough_entries_ignored():
    source = _source_env()
    source["PI_ENV_PASSTHROUGH"] = " , ,, "
    env = _pi_subprocess_env(source)
    assert env["PATH"] == "/usr/bin"
