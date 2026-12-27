"""R6 P2 #2527 原型/沙箱/配额批次（F308/F322/F315/F316/F310/F357/F356）+ F314 回归测试。

F309（Electron will-navigate / IPC / userinfo）已随 PR #2542 合入并附测试。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prototype.agent_harness.harness import AgentHarness
from prototype.agent_harness.models import AgentSession
from prototype.agent_harness.turn_loop import TurnContext
from prototype.agent_harness.server import create_app
from prototype.agent_harness.store import SQLiteStore
from prototype.agent_harness.turn_loop import MockTurnLoop


# ── F308 (#2527) 原型 loopback 服务 Host/Origin/token 与错误脱敏 ──────────────


def _make_proto_client():
    store = SQLiteStore(":memory:")
    harness = AgentHarness(store, MockTurnLoop(step_delay=0))
    app = create_app(store=store, harness=harness, local_token="proto-test-token-f308")
    client = TestClient(app, base_url="http://127.0.0.1")
    return app, client, store


def test_f308_prototype_server_rejects_rebinding_cross_origin_and_missing_token():
    _app, client, store = _make_proto_client()
    try:
        # 缺 token 拒绝
        assert client.get("/api/sessions").status_code == 401
        # 错 token 拒绝
        assert client.get("/api/sessions", headers={"Authorization": "Bearer wrong"}).status_code == 401
        # DNS rebinding：Host 非 loopback 拒绝（即便带了正确 token）
        reb = client.get(
            "/api/sessions",
            headers={"Host": "evil.example.com", "Authorization": "Bearer proto-test-token-f308"},
        )
        assert reb.status_code == 403
        # 外部 Origin 跨站盲写拒绝
        co = client.post(
            "/api/sessions",
            json={"title": "x"},
            headers={
                "Authorization": "Bearer proto-test-token-f308",
                "Origin": "https://evil.example.com",
            },
        )
        assert co.status_code == 403

        # 正确 token + loopback Origin → 放行
        ok = client.get(
            "/api/sessions",
            headers={
                "Authorization": "Bearer proto-test-token-f308",
                "Origin": "http://127.0.0.1:8787",
            },
        )
        assert ok.status_code == 200

        # 健康探测无 token 可用；首页注入本地 token 与同源 fetch 包装
        assert client.get("/api/health").json()["ok"] is True
        home = client.get("/")
        assert home.status_code == 200 and "window.__AGENT_HARNESS_TOKEN__" in home.text

        # 内部 500 不回传异常原文
        def boom(**kw):
            raise TypeError("internal DB password at C:/secret/path")

        store_fail_app = _app
        def boom_bundle(sid):
            raise TypeError("internal DB password at C:/secret/path")
        _app.state.harness.get_bundle = boom_bundle
        r500 = client.get(
            "/api/sessions/s-x", headers={"Authorization": "Bearer proto-test-token-f308"}
        )
        assert r500.status_code == 500
        assert r500.json()["detail"] == "internal server error"
        assert "C:/secret" not in r500.text
        _ = store_fail_app
    finally:
        store.close()


# ── F322 (#2527) 首个 SSE 事件处断开不永久卡死会话 ─────────────────────────────


async def test_f322_close_after_first_or_second_sse_event_cleans_active_turn_and_db():
    for read_count in (1, 2):
        store = SQLiteStore(":memory:")
        h = AgentHarness(store, MockTurnLoop(step_delay=0))
        s = h.create_session(title="sse-close-test")
        agen = h.stream_turn(s.id, "做缓冲区")
        events = []
        for _ in range(read_count):
            events.append(await agen.__anext__())
        assert events[0]["type"] == "turn.started"
        await agen.aclose()

        # 关键断言：active_turn_id 不残留、DB turn 落 cancelled、后续可再次开轮
        assert h.active_turn_id == {}, f"active turn leaked after {read_count} event(s)"
        turns = [e for e in store.list_events(s.id) if e.type == "turn.cancelled"]
        assert turns, "turn.cancelled must be persisted on early stream close"
        t_row = store.get_turn(events[0]["payload"]["turn_id"])
        assert t_row is not None and t_row.status == "cancelled", t_row

        follow = [e async for e in h.stream_turn(s.id, "查看地图状态")]
        assert follow[-1]["type"] == "turn.completed"
        assert h.active_turn_id == {}
        store.close()


# ── F314 (#2532 顺带原型同域) agent_end 不提前终止轮次，agent_settled 才是终态 ──


async def test_f314_pi_turn_loop_continues_after_agent_end_until_agent_settled(monkeypatch):
    from prototype.agent_harness.pi_turn_loop import PiTurnLoopAdapter

    def _line(obj) -> bytes:
        return (json.dumps(obj) + "\n").encode("utf-8")

    def _delta(text: str) -> dict:
        return {
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": text},
        }

    async def _collect_with_lines(lines: list[bytes]):
        class FakeStdin:
            def write(self, b): pass
            async def drain(self): pass
            def is_closing(self): return False
            def close(self): pass

        class FakeProc:
            def __init__(self, data: bytes):
                self.stdout = asyncio.StreamReader()
                self.stdout.feed_data(data)
                self.stdout.feed_eof()
                self.stderr = asyncio.StreamReader()
                self.stderr.feed_eof()
                self.stdin = FakeStdin()
                self.returncode = None

            def terminate(self):
                self.returncode = -15

            def kill(self):
                self.returncode = -9

            async def wait(self):
                if self.returncode is None:
                    self.returncode = 0
                return self.returncode

        fake_proc = FakeProc(b"".join(lines))

        async def fake_spawn(*a, **kw):
            return fake_proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
        monkeypatch.setattr(PiTurnLoopAdapter, "_build_args", lambda self, ctx: ["fake-pi"])

        adapter = PiTurnLoopAdapter(timeout=5)
        session = AgentSession(id="s314", title="t", model="pi/glm-5.3")
        ctx = TurnContext(
            session=session, turn_id="t314", user_input="hi",
            cancel_event=asyncio.Event(), model="pi/glm-5.3",
            permission_mode="auto", map_layers=[], recent_messages=[],
        )
        agen = adapter.run_turn(ctx)
        out = []
        try:
            async for draft in agen:
                out.append(draft)
        finally:
            await agen.aclose()
        return out

    # 1) agent_end(willRetry=True) 之后还有续跑文本，直到 agent_settled 才结束
    drafts = await _collect_with_lines([
        _line(_delta("PART1")),
        _line({"type": "agent_end", "willRetry": True}),
        _line(_delta("PART2_RETRY")),
        _line({"type": "agent_settled"}),
    ])
    texts = [d.payload.get("text") for d in drafts if d.type == "assistant.delta"]
    assert texts == ["PART1", "PART2_RETRY"], f"stream cut at agent_end instead of agent_settled: {texts}"

    # 2) 只有 agent_end（willRetry=true）随后进程 EOF（无 agent_settled）→ 报错提前退出而非假 completed
    with pytest.raises(RuntimeError, match="提前退出"):
        await _collect_with_lines([
            _line(_delta("PARTIAL")),
            _line({"type": "agent_end", "willRetry": True}),
        ])


# ── F315 (#2527) read_single_link_bytes 统一兜底出生时间检查 ──────────────────


def test_f315_read_single_link_bytes_enforces_foreign_check(tmp_path, monkeypatch):
    import app.services.python_exec.workspace as ws

    base = tmp_path / "workspaces"
    ws_root = base / "sess-1"
    sub = ws_root / "sub"
    sub.mkdir(parents=True)
    target = sub / "run.py"
    target.write_text("print('secret')", encoding="utf-8")

    monkeypatch.setattr(ws, "workspaces_base_dir", lambda: base)
    seen_roots = []
    foreign_flag = [True]

    def fake_foreign(path, root):
        seen_roots.append(Path(root))
        return foreign_flag[0]

    monkeypatch.setattr(ws, "is_foreign_workspace_file", fake_foreign)
    # 不传 workspace_root 自动推断会话工作区根 → 命中外来检查返回 None
    assert ws.read_single_link_bytes(target) is None
    assert seen_roots[-1] == ws_root

    # 显式传 workspace_root 同样生效；非外来文件正常读取
    foreign_flag[0] = False
    assert ws.read_single_link_bytes(target, workspace_root=ws_root) == b"print('secret')"


# ── F316 (#2527) meta_out.json 有界读取 + error_message 截断 ──────────────────


def test_f316_meta_out_bounded_reader_never_reads_giant_file(tmp_path, monkeypatch):
    from app.services.python_exec.runner import _read_meta_out_capped

    huge = tmp_path / "meta_out.json"
    # 3 MiB 的合法 JSON dict（超过 1 MiB 预算）→ 整体忽略返回 {}
    huge.write_text(json.dumps({"pad": "x" * (3 * 1024 * 1024), "exit_code": 1}), encoding="utf-8")
    assert _read_meta_out_capped(huge, max_bytes=1024 * 1024) == {}

    small = tmp_path / "small_meta.json"
    small.write_text(json.dumps({"exit_code": 0, "error_message": "ok"}), encoding="utf-8")
    assert _read_meta_out_capped(small) == {"exit_code": 0, "error_message": "ok"}

    # 沙箱入口 meta error_message 长度封顶 4000 字符
    src = Path("app/services/python_exec/_sandbox_entry.py").read_text(encoding="utf-8")
    assert '"error_message": str(error_message or "")[:4000]' in src


# ── F310 (#2527) 公开抓取写工作区纳入累计配额 ─────────────────────────────────


async def test_f310_fetch_payload_write_enforces_workspace_quota(tmp_path, monkeypatch):
    import app.tools.public_fetch_tools as pf
    from app.services.python_exec.workspace import WorkspaceError

    calls = []

    def fake_quota(root, limits, *, incoming_bytes=0, incoming_files=0):
        calls.append((incoming_bytes, incoming_files))
        if incoming_files > 5:
            raise WorkspaceError("WORKSPACE_QUOTA_EXCEEDED", "file count cap hit")

    monkeypatch.setattr(
        "app.services.python_exec.workspace.enforce_workspace_quota", fake_quota
    )
    monkeypatch.setattr(pf, "ensure_workspace", lambda sid: tmp_path / sid)

    rel, err = await pf.write_payload_to_workspace("s310", "a.json", b"hello")
    assert err is None and rel == "fetched/a.json"
    assert calls[0] == (5, 1)
    assert (tmp_path / "s310" / "fetched" / "a.json").read_bytes() == b"hello"

    # 覆盖已有文件只计增量字节、文件数 incoming=0
    calls.clear()
    rel2, err2 = await pf.write_payload_to_workspace("s310", "a.json", b"hello world")
    assert err2 is None and rel2 == "fetched/a.json"
    assert calls[0] == (6, 0)

    # 超配额 → 不写新文件并返回错误
    monkeypatch.setattr(pf, "ensure_workspace", lambda sid: tmp_path / sid)
    # 制造 6 个新文件触发 fake_quota incoming_files > 5 直接改单次阈值
    def deny_quota(root, limits, *, incoming_bytes=0, incoming_files=0):
        raise WorkspaceError("WORKSPACE_QUOTA_EXCEEDED", "100MiB cap exceeded")

    monkeypatch.setattr("app.services.python_exec.workspace.enforce_workspace_quota", deny_quota)
    rel3, err3 = await pf.write_payload_to_workspace("s310", "blocked.json", b"data")
    assert rel3 is None and err3 and "WORKSPACE_QUOTA_EXCEEDED" in err3
    assert not (tmp_path / "s310" / "fetched" / "blocked.json").exists()


# ── F357 (#2527) raster_reclassify 250M 像元资源闸 ────────────────────────────


def test_f357_raster_reclassify_calls_resource_guard_before_read(monkeypatch, tmp_path):
    import app.lib.geo_analysis.raster_math as rm
    from app.lib.geo_analysis.raster_guard import RasterResourceExceededError

    calls = []

    class FakeSrc:
        width = 20_000
        height = 20_000  # 400M > 250M
        dtypes = ["float32"]
        nodata = None
        profile = {"width": 20_000, "height": 20_000}
        bounds = (0.0, 0.0, 20000.0, 20000.0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def read(self, *a, **kw):
            raise AssertionError("must not read windows before resource guard passes")

    fake_src = FakeSrc()

    def spy_check_grid(**kw):
        calls.append(kw)
        raise RasterResourceExceededError(
            "over 250M pixels", kw["width"], kw["height"],
            kw["width"] * kw["height"], 1 << 30, [10.0],
        )

    monkeypatch.setattr(rm.RasterResourceGuard, "check_grid", staticmethod(spy_check_grid))
    monkeypatch.setattr("rasterio.open", lambda *a, **kw: fake_src)
    monkeypatch.setattr(
        "app.utils.path.validate_raster_input_path", lambda p: str(tmp_path / "in.tif")
    )
    monkeypatch.setattr(rm, "_suffix_output_path", lambda p, suf, params=None: str(tmp_path / "out.tif"))

    scheme = [{"min": 0, "max": 10, "value": 1}]
    with pytest.raises(RasterResourceExceededError):
        rm.reclassify(str(tmp_path / "in.tif"), scheme)
    assert calls and calls[0]["input_pixels"] == 400_000_000


# ── F356 (#2527) Atlas 要素扫描惰性有界，不全量物化中间列表 ───────────────────


def test_f356_atlas_inline_scan_stops_at_cap_plus_one_without_full_list():
    from app.lib.cartography import publication_ir as pir

    n_total = 200_000
    touched = [0]

    class LazyList(list):
        """记录迭代访问量的 list 子类（_iter_source_features 要求 isinstance list）。"""

        def __iter__(self):
            for i in range(n_total):
                touched[0] += 1
                yield {"type": "Feature", "properties": {"i": i}, "geometry": None}

    features = LazyList([None] * n_total)
    doc = {
        "sources": {
            "s1": {
                "type": "geojson",
                "inlineData": {"type": "FeatureCollection", "features": features},
            }
        }
    }
    layers = [{"id": "lyr1", "type": "fill", "source": "s1"}]
    layer_id, feats, truncated = pir._inline_feature_collection(doc, layers, "")
    assert layer_id == "lyr1" and truncated is True
    assert len(feats) == pir.MAX_ATLAS_SCAN_FEATURES
    # 只迭代了 cap+1（5001）+ 图层预检 1 次（缓存前 1 个），绝不扫完全部 200,000
    assert touched[0] <= pir.MAX_ATLAS_SCAN_FEATURES + 2, f"iterated too far: {touched[0]}"
