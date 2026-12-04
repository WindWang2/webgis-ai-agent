"""WP1 — 续作检查点跨进程重放集成测试（真实子解释器 + 共享后端）。

验证：
1. 进程 A（测试驱动进程或子进程 1）通过共享 RedisSessionDataManager + MapSpecStore
   写入 SessionPlan、数据 ref 与 MapSpec(revision=12)，并在 alias
   ``continuation-checkpoint:latest`` 下落盘续作检查点；
2. ``subprocess`` 启动第二个独立 Python 解释器（``sys.executable``，同一 worktree），
   共享同一 Redis 后端与 MapSpec 存储目录，调用 ``revalidate_continuation``：
   - 首次重放返回 ``status == "ok"`` 与 ``map_verdict == "unchanged"``；
3. 进程 A 将 MapSpec 推进到 ``revision=13`` 后，进程 B 再次调用
   ``revalidate_continuation``（含热 L1 缓存失效跨进程验证）：
   - 返回 ``map_verdict == "rebind_required"``，pending 步骤进入
     ``requires_replan``，completed 步骤绝不进入重执行桶。

门控：优先探测真实可达 Redis（``TEST_REDIS_URL`` / ``REDIS_URL``）；未配置/不可达时
使用 ``fakeredis.TcpFakeServer`` 提供真实跨进程 RESP2 TCP 共享后端；两者均不可用时
显式 ``pytest.skip``（绝不静默绿）。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_PROCESS_A_SCRIPT = r'''
import asyncio
import json
import os
import sys

sys.path.insert(0, os.environ["CP_REPO_ROOT"])

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_ALIAS,
    CHECKPOINT_SCHEMA,
    build_continuation_checkpoint,
    save_continuation_checkpoint,
)
from app.services.data_ingest.pipeline import compute_payload_fingerprint
from app.services.harness_kernel.models import PlanStep, StepEvidence
from app.services.mapspec.store import mapspec_store_instance
from app.services.session_data import session_data_manager
from app.services.session_plan import SessionPlan, save_session_plan


async def main() -> None:
    sid = os.environ["CP_SESSION_ID"]
    seeded_ref = None
    for raw in sys.stdin:
        action = raw.strip()
        if not action:
            continue
        if action == "quit":
            break
        if action == "seed":
            payload = {"rows": 42, "city": "chengdu"}
            seeded_ref = await session_data_manager.store(sid, payload, prefix="ingest")
            fp = compute_payload_fingerprint(payload)[:32]
            plan = SessionPlan(
                envelope_id=f"env-{sid}",
                session_id=sid,
                user_goal="成都小学密度分析",
                steps=[
                    PlanStep(
                        id="s-done",
                        goal="区县统计",
                        status="succeeded",
                        evidence=[StepEvidence(tool="stats", ref=seeded_ref, summary="ok")],
                    ),
                    PlanStep(id="s-next", goal="生成密度图", status="pending"),
                ],
            )
            assert await save_session_plan(plan) is True
            spec12 = {
                "revision": 12,
                "layers": [{"id": "l-a", "layout": {"visibility": "visible"}}],
                "workbench": {"lockedLayerIds": ["l-a"]},
                "sources": {"src-1": {"refId": seeded_ref}},
            }
            await mapspec_store_instance.save_mapspec(sid, spec12, mutation_revision=12)
            cp = await build_continuation_checkpoint(
                sid,
                turn_id="turn-a1",
                refs=[{"ref": seeded_ref, "fingerprint": fp}],
            )
            assert cp["schema"] == CHECKPOINT_SCHEMA
            assert await save_continuation_checkpoint(sid, cp) is True
            resolved = await session_data_manager.resolve_alias(sid, CHECKPOINT_ALIAS)
            assert resolved != CHECKPOINT_ALIAS
            print(json.dumps({
                "pid": os.getpid(),
                "checkpoint_id": cp["checkpoint_id"],
                "fingerprint": cp["fingerprint"],
                "ref": seeded_ref,
                "revision": 12,
            }), flush=True)
        elif action == "advance_mapspec":
            spec13 = {
                "revision": 13,
                "layers": [
                    {"id": "l-a", "layout": {"visibility": "visible"}},
                    {"id": "l-added-by-a", "layout": {"visibility": "visible"}},
                ],
                "workbench": {"lockedLayerIds": ["l-a"]},
                "sources": {},
            }
            await mapspec_store_instance.save_mapspec(sid, spec13, mutation_revision=13)
            print(json.dumps({"pid": os.getpid(), "revision": 13}), flush=True)
        else:
            print(json.dumps({"error": f"unknown action: {action}"}), flush=True)
    await asyncio.sleep(0)


asyncio.run(main())
'''

_PROCESS_B_SCRIPT = r'''
import asyncio
import json
import os
import sys

sys.path.insert(0, os.environ["CP_REPO_ROOT"])

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_ALIAS,
    load_continuation_checkpoint,
    revalidate_continuation,
)
from app.services.session_data import session_data_manager


async def main() -> None:
    sid = os.environ["CP_SESSION_ID"]
    for raw in sys.stdin:
        cmd = raw.strip()
        if not cmd:
            continue
        if cmd == "quit":
            break
        if cmd == "revalidate":
            l1_warm_before = session_data_manager._l1_get(sid, "map_state") is not None
            cp = await load_continuation_checkpoint(sid)
            res = await revalidate_continuation(sid)
            resolved = await session_data_manager.resolve_alias(sid, CHECKPOINT_ALIAS)
            print(json.dumps({
                "pid": os.getpid(),
                "l1_warm_before": l1_warm_before,
                "resolved_alias": resolved,
                "checkpoint_id": (cp or {}).get("checkpoint_id"),
                "fingerprint": (cp or {}).get("fingerprint"),
                "reval": res,
            }), flush=True)
        else:
            print(json.dumps({"error": f"unknown command: {cmd}"}), flush=True)
    await asyncio.sleep(0)


asyncio.run(main())
'''


def _probe_live_redis_url() -> str | None:
    """探测显式配置或本机默认端口的真实 Redis（超时 1s）。"""
    import redis

    candidates = [
        os.getenv("TEST_REDIS_URL", "").strip(),
        os.getenv("REDIS_URL", "").strip(),
    ]
    for url in candidates:
        if not url:
            continue
        try:
            client = redis.Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=1.0)
            if client.ping():
                client.close()
                return url
        except Exception:  # noqa: BLE001
            continue
    return None


def _shared_redis_backend():
    """返回 (redis_url, cleanup_fn, backend_kind)；无可用后端则 pytest.skip。"""
    live_url = _probe_live_redis_url()
    if live_url:
        return live_url, (lambda: None), "live_redis"

    try:
        import fakeredis
        import redis as _redis  # noqa: F401
    except ImportError as exc:
        pytest.skip(
            f"cross-process continuation test requires live Redis or fakeredis+redis ({exc})"
        )

    try:
        server = fakeredis.TcpFakeServer(("127.0.0.1", 0))
    except OSError as exc:
        pytest.skip(f"fakeredis.TcpFakeServer failed to bind loopback socket: {exc}")

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    url = f"redis://127.0.0.1:{port}/0"

    def _cleanup() -> None:
        try:
            server.server_close()
        except Exception:  # noqa: BLE001
            pass

    return url, _cleanup, "fakeredis_tcp"


def _ask_worker(proc: subprocess.Popen, cmd: str, label: str, timeout_s: float = 30.0) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(cmd + "\n")
    proc.stdin.flush()

    async def _readline() -> str:
        return await asyncio.wait_for(
            asyncio.to_thread(proc.stdout.readline),
            timeout=timeout_s,
        )

    line = asyncio.run(_readline())
    assert line.strip(), f"{label} closed prematurely (rc={proc.poll()})"
    return json.loads(line)


def _stop_worker(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.write("quit\n")
            proc.stdin.flush()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        proc.kill()
        proc.wait(timeout=5)


@pytest.mark.timeout(90)
def test_continuation_checkpoint_cross_process_replay_and_mapspec_drift(tmp_path: Path):
    """进程 A 写入检查点 → 进程 B revalidate=unchanged → A 推 MapSpec → B(热 L1)=rebind_required。"""
    redis_url, cleanup, backend_kind = _shared_redis_backend()
    script_a = tmp_path / "proc_a.py"
    script_b = tmp_path / "proc_b.py"
    script_a.write_text(_PROCESS_A_SCRIPT, encoding="utf-8")
    script_b.write_text(_PROCESS_B_SCRIPT, encoding="utf-8")

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()
    session_id = f"sess-xproc-{os.getpid()}"
    child_env = {
        **os.environ,
        "CP_REPO_ROOT": str(REPO_ROOT),
        "CP_SESSION_ID": session_id,
        "USE_REDIS": "true",
        "REDIS_URL": redis_url,
        "DATA_DIR": str(storage_dir),
        "MAPSPEC_STORAGE_DIR": str(storage_dir),
        "GIS_REF_SPILL_DIR": str(storage_dir / "ref_spill"),
        "JWT_SECRET_KEY": os.environ.get(
            "JWT_SECRET_KEY", "test-cross-process-secret-key-32-chars"
        ),
        "LLM_API_KEY": os.environ.get("LLM_API_KEY", "test-key-not-real"),
        "PI_AUTOSTART": "false",
    }

    proc_a = None
    proc_b = None
    try:
        # 1) 启动持久进程 A + 进程 B（避免第二次 cold spawn 超过 L1_TTL_SECONDS=2.0s）。
        proc_a = subprocess.Popen(
            [sys.executable, str(script_a)],
            cwd=str(REPO_ROOT),
            env=child_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        seeded = _ask_worker(proc_a, "seed", "Process A")
        pid_a = seeded["pid"]

        proc_b = subprocess.Popen(
            [sys.executable, str(script_b)],
            cwd=str(REPO_ROOT),
            env=child_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        # 2) 进程 B 首次 revalidate：返回 unchanged，并预热进程 B 的 L1 缓存。
        resp_1 = _ask_worker(proc_b, "revalidate", "Process B")
        assert resp_1["pid"] != pid_a, (pid_a, resp_1["pid"])
        assert resp_1["checkpoint_id"] == seeded["checkpoint_id"]
        assert resp_1["fingerprint"] == seeded["fingerprint"]
        reval_1 = resp_1["reval"]
        assert reval_1["status"] == "ok", (backend_kind, reval_1)
        assert reval_1["map_verdict"] == "unchanged", reval_1
        assert reval_1["ref_verdicts"].get(seeded["ref"]) == "unchanged", reval_1
        assert [s["step_id"] for s in reval_1["plan"]["resumable"]] == ["s-next"]

        # 3) 常驻进程 A 在 <0.1s 内推进 MapSpec revision 12 → 13。
        adv = _ask_worker(proc_a, "advance_mapspec", "Process A")
        assert adv["revision"] == 13

        # 4) 进程 B 在 L1 仍热命中（l1_warm_before=True）时再次 revalidate：必须穿透 L1 并看到 rebind_required。
        resp_2 = _ask_worker(proc_b, "revalidate", "Process B")
        assert resp_2["l1_warm_before"] is True, (
            "expected Process B L1 map_state cache to still be hot within TTL (<2.0s)"
        )
        reval_2 = resp_2["reval"]
        assert reval_2["status"] == "ok", reval_2
        assert reval_2["map_verdict"] == "rebind_required", reval_2
        assert "12" in reval_2["map_verdict_reason"] and "13" in reval_2["map_verdict_reason"]
        plan_2 = reval_2["plan"]
        assert plan_2["resumable"] == []
        assert [s["step_id"] for s in plan_2["requires_replan"]] == ["s-next"]
        all_planned_ids = (
            [s["step_id"] for s in plan_2["resumable"]]
            + [s["step_id"] for s in plan_2["requires_replan"]]
            + [s["step_id"] for s in plan_2.get("requires_receipt_check", [])]
        )
        assert "s-done" not in all_planned_ids
    finally:
        _stop_worker(proc_a)
        _stop_worker(proc_b)
        cleanup()


async def test_revalidate_ref_full_uses_ref_exists_and_redis_ping_probe(monkeypatch):
    """验证 _revalidate_ref_full 在无 .has 时回退 ref_exists + _ensure_connected().ping() 区分 stale 与 unknown。"""
    import app.services.session_data as sd_mod
    from app.services.chat.continuation_checkpoint import _revalidate_ref_full

    class _NoHasStaleStore:
        async def ref_exists(self, sid: str, ref: str) -> bool:
            return False

        async def get(self, sid: str, ref: str):
            return None

    class _PingHealthyClient:
        async def ping(self) -> bool:
            return True

    class _RedisHealthyMissingStore(_NoHasStaleStore):
        async def _ensure_connected(self):
            return _PingHealthyClient()

    class _RedisUnreachableStore(_NoHasStaleStore):
        async def _ensure_connected(self):
            raise ConnectionError("redis unreachable")

    monkeypatch.setattr(sd_mod, "session_data_manager", _NoHasStaleStore())
    assert await _revalidate_ref_full("s-ref", {"ref": "ref:missing:1"}) == "stale"

    monkeypatch.setattr(sd_mod, "session_data_manager", _RedisHealthyMissingStore())
    assert await _revalidate_ref_full("s-ref", {"ref": "ref:missing:2"}) == "stale"

    monkeypatch.setattr(sd_mod, "session_data_manager", _RedisUnreachableStore())
    assert await _revalidate_ref_full("s-ref", {"ref": "ref:missing:3"}) == "unknown"
