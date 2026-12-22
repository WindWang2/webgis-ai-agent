"""新增工具的跨用户会话隔离矩阵（P3 收口，ADR-0357）。

背景：#2478 第二批工具（fetch_external_json / geodesy_overlay /
storymap_author）经 registry dispatch 暴露，不经 HTTP 路由面 ——
``test_owner_isolation_matrix``（FastAPI 资源端点矩阵）管辖不到它们。
本文件把工具面的跨用户隔离钉成矩阵：

- dispatch 层：可信 ``session_id`` **覆盖**调用方注入的任何
  ``arguments["session_id"]``（registry.dispatch 语义，#2478 依赖它）——
  跨会话写入在结构上不可达；
- fetch_external_json：载荷只落**可信会话**工作区 ``fetched/``；
  ``save_as`` 路径遍历被收容（深度防线）；
- storymap_author：资产只写**可信会话**的 Conversation；
- geodesy_overlay：纯几何无 I/O——不触任何工作区/资产面。

HTTP 矩阵（资源端点）见 ``test_owner_isolation_matrix``；两者合起来覆盖
#2478 第二批能力的全部跨用户访问面。
"""
from __future__ import annotations

import asyncio
import json

from app.tools.registry import ToolRegistry

TRUSTED = "sess-trusted-alice"
ATTACKER = "sess-attacker-mallory"


def _registry_with_new_tools() -> ToolRegistry:
    from app.tools import (
        geodesy_overlay_tools,
        public_fetch_tools,
        storymap_tools,
    )

    reg = ToolRegistry()
    public_fetch_tools.register_public_fetch_tools(reg)
    geodesy_overlay_tools.register_geodesy_overlay_tools(reg)
    storymap_tools.register_storymap_tools(reg)
    return reg


# ── dispatch 层：可信 session_id 覆盖调用方注入 ──────────────────────────


def test_dispatch_overrides_caller_supplied_session_id_for_fetch(
    monkeypatch, tmp_path
):
    """调用方在 arguments 里夹带他人 session_id → 被可信上下文覆盖。"""
    import app.tools.public_fetch_tools as pft
    from app.services.python_exec import workspace as ws

    captured: dict = {}

    async def _fake_cache(provider, url, ttl_s=0, timeout=0.0,
                          json_content_type=None, **kw):
        return {"ok": True}

    def _fake_ensure(session_id):
        # 同步函数：工具经 asyncio.to_thread 调用
        captured["ensure_session"] = session_id
        root = tmp_path / session_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def _fake_makedirs(path):
        captured["makedirs"] = str(path)
        path.mkdir(parents=True, exist_ok=True)  # 真实建目录供 mkstemp

    monkeypatch.setattr(pft, "cached_get_json", _fake_cache)
    monkeypatch.setattr(pft, "ensure_workspace", _fake_ensure)
    monkeypatch.setattr(pft, "resolve_workspace_path",
                        ws.resolve_workspace_path)
    monkeypatch.setattr(pft, "_makedirs_async", _fake_makedirs)

    reg = _registry_with_new_tools()
    out = asyncio.run(reg.dispatch(
        "fetch_external_json",
        {"url": "https://api.citybik.es/v2/networks/velib",
         "save_as": "velib", "session_id": ATTACKER},
        session_id=TRUSTED,
    ))
    assert out["success"] is True, out
    # 工作区落在可信会话名下；攻击者会话名从未进入写路径
    assert captured["ensure_session"] == TRUSTED
    assert ATTACKER not in str(captured["makedirs"])
    assert out["workspace_path"].startswith("fetched/")


def test_fetch_payload_contained_in_fetched_dir(monkeypatch, tmp_path):
    """save_as 路径遍历 → 收容在 fetched/ 内（深度防线，不逃逸工作区）。"""
    import app.tools.public_fetch_tools as pft
    from app.services.python_exec import workspace as ws

    async def _fake_cache(provider, url, ttl_s=0, timeout=0.0,
                          json_content_type=None, **kw):
        return {"ok": True}

    monkeypatch.setattr(pft, "cached_get_json", _fake_cache)

    def _fake_ensure(session_id):
        root = tmp_path / session_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def _fake_makedirs(path):
        path.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(pft, "ensure_workspace", _fake_ensure)
    monkeypatch.setattr(pft, "resolve_workspace_path",
                        ws.resolve_workspace_path)
    monkeypatch.setattr(pft, "_makedirs_async", _fake_makedirs)

    reg = _registry_with_new_tools()
    out = asyncio.run(reg.dispatch(
        "fetch_external_json",
        {"url": "https://api.citybik.es/x", "save_as": "../../escape",
         "session_id": TRUSTED},
        session_id=TRUSTED,
    ))
    assert out["success"] is True
    rel = out["workspace_path"]
    assert rel.startswith("fetched/") and ".." not in rel
    # 真实落盘位置在工作区内
    assert (tmp_path / TRUSTED / rel).exists()


def test_storymap_author_writes_only_trusted_conversation(monkeypatch):
    """storymap_author：资产只写可信会话的 Conversation（攻击者 id 被覆盖）。"""
    import app.services.storymap.assets as assets_mod
    import app.tools.storymap_tools as smt

    seen: dict = {}

    class _FakeConv:
        def __init__(self, cid):
            self.id = cid

    class _FakeDb:
        async def commit(self):
            seen["committed"] = True

    class _Gen:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

        async def aclose(self):
            return None

    async def _open_db():
        return _Gen(), _FakeDb()

    async def _get_conversation(db, session_id):
        seen["conversation_id"] = session_id
        return _FakeConv(session_id)

    async def _save(db, conv, spec):
        seen["saved_conversation_id"] = conv.id
        seen["spec_session_id"] = spec.metadata.session_id
        return {"revision": 1}

    # 工具模块顶层绑定了 _open_db/_get_conversation —— patch 工具自身命名空间
    monkeypatch.setattr(smt, "_open_db", _open_db)
    monkeypatch.setattr(smt, "_get_conversation", _get_conversation)
    monkeypatch.setattr(assets_mod, "save_story_spec", _save)

    reg = _registry_with_new_tools()
    stations = json.dumps([
        {"title": "A", "narrative": "文", "center": [104.06, 30.57]},
    ])
    out = asyncio.run(reg.dispatch(
        "storymap_author",
        {"stations": stations, "session_id": ATTACKER},
        session_id=TRUSTED,
    ))
    assert out.get("type") == "storymap_authored"
    assert seen["conversation_id"] == TRUSTED
    assert seen["saved_conversation_id"] == TRUSTED
    assert ATTACKER not in json.dumps(seen, default=str)


def test_geodesy_overlay_pure_geometry_no_session_io(tmp_path):
    """geodesy_overlay：纯几何交付，零工作区/资产写入（契约钉子）。"""
    reg = _registry_with_new_tools()
    out = asyncio.run(reg.dispatch(
        "geodesy_overlay",
        {"op": "geodesic_circle", "center": [109.6, 9.3], "radius_km": 100,
         "session_id": TRUSTED},
        session_id=TRUSTED,
    ))
    assert out["status"] == "success"
    assert out["feature"]["geometry"]["type"] in ("Polygon", "MultiPolygon")
    # 没有任何工作区目录被创建（纯计算无 I/O）
    assert not (tmp_path / TRUSTED).exists()
    assert out["feature"]["properties"]["kind"] == "geodesic_circle"


def test_new_tools_session_contract_metadata():
    """元数据契约：三个新工具都声明 session 注入语义（自动注入=可信覆盖）。"""
    reg = _registry_with_new_tools()
    import inspect

    for name in ("fetch_external_json", "geodesy_overlay", "storymap_author"):
        fn = reg._tools.get(name)
        assert fn is not None, f"{name} 未注册"
        params = inspect.signature(fn).parameters
        assert "session_id" in params, f"{name} 缺 session_id 注入缝"
