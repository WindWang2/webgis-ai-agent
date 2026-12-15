"""工具面语义检索预热 + 控制面预算（视觉闭环 QA Case 2 回归）。

实测：内置 embedding 检索器进程内首次调用 ~8.5s（加载权重 + 建索引），
而 turn 上下文给每个 provider 的可选资料预算只有 2.5s —— 后端启动后的
第一个回合必然把 [工具面提示] 与 ACTIVE_TOOLS 控制面标记整块超时丢掉，
模型只剩默认工具面，逐个搜工具直到 no-progress 中止（没有文字答复）。
"""
import pytest

from app.services.chat import semantic_retrieval as sr
from app.services.context_assembly import flags
from app.services.context_assembly.providers import BaseProvider, ToolSurfaceProvider


def test_tool_surface_provider_is_declared_control_plane():
    assert ToolSurfaceProvider.carries_control_plane is True
    assert BaseProvider.carries_control_plane is False


def test_control_plane_budget_defaults_wider_than_optional_budget():
    assert flags.control_plane_latency_budget_s() >= 10.0
    assert flags.provider_latency_budget_s() < flags.control_plane_latency_budget_s()


def test_control_plane_budget_env_override_and_bounds(monkeypatch):
    monkeypatch.setenv("GIS_CONTEXT_CONTROL_PLANE_BUDGET_S", "30")
    assert flags.control_plane_latency_budget_s() == 30.0
    monkeypatch.setenv("GIS_CONTEXT_CONTROL_PLANE_BUDGET_S", "999")
    assert flags.control_plane_latency_budget_s() == 120.0
    monkeypatch.setenv("GIS_CONTEXT_CONTROL_PLANE_BUDGET_S", "garbage")
    assert flags.control_plane_latency_budget_s() == 15.0


def test_warm_embedding_retriever_builds_model_and_index_once(monkeypatch):
    calls = []
    monkeypatch.setattr(
        sr, "embedding_retriever",
        lambda registry, query, top_k=30: calls.append((registry, query, top_k)) or [],
    )
    monkeypatch.setenv("GIS_TOOL_SEMANTIC", "1")
    monkeypatch.delenv("TOOL_RETRIEVAL_EMBEDDING", raising=False)
    assert sr.warm_embedding_retriever("REG") is True
    assert calls == [("REG", "warmup", 1)]


@pytest.mark.parametrize("env", [
    {"TOOL_RETRIEVAL_EMBEDDING": "0"},   # embedding 检索器整体关闭
    {"GIS_TOOL_SEMANTIC": "0"},          # 语义检索关闭（词法基线）
])
def test_warm_embedding_retriever_respects_off_switches(monkeypatch, env):
    calls = []
    monkeypatch.setattr(sr, "embedding_retriever", lambda *a, **k: calls.append(a))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert sr.warm_embedding_retriever("REG") is False
    assert calls == []


def test_warm_embedding_retriever_never_raises(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("embedding model load failed")

    monkeypatch.setattr(sr, "embedding_retriever", _boom)
    monkeypatch.setenv("GIS_TOOL_SEMANTIC", "1")
    monkeypatch.delenv("TOOL_RETRIEVAL_EMBEDDING", raising=False)
    assert sr.warm_embedding_retriever("REG") is False
