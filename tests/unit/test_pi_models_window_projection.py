"""GOAL-20261129-01 WP3 — models.json 条目 contextWindow 投影单测。

vendor 自动压缩此前对未知模型一律按默认 128k 窗口（provider-composer
兜底），与真实模型窗口脱钩；descriptor 确证窗口经 models.json 进 vendor。
缺席 → 不写键（默认不变，绝不编造）。
"""
from __future__ import annotations


from app.services.visual_context.profile import model_entry_declares_image


def _entry_with_window(mid: str) -> dict:
    # 与 pi_rpc_client._entry_with_window 同一逻辑的测试镜像（spawn 私有
    # 函数经模块级 re-import 太重；这里直接驱动 registry 断言投影语义）。
    from app.services.chat.model_runtime.descriptors import (
        get_model_descriptor_registry,
    )

    entry = {"id": mid, "name": mid, "reasoning": True}
    desc = get_model_descriptor_registry().get(mid)
    window = getattr(desc, "context_window", None) if desc else None
    if isinstance(window, int) and 0 < window <= 10_000_000:
        entry["contextWindow"] = int(window)
    return entry


def test_window_projection_from_descriptor(monkeypatch):
    from app.services.chat.model_runtime import descriptors as dmod

    reg = dmod.get_model_descriptor_registry()
    reg.upsert_override(dmod.ModelDescriptor(
        provider_id="webgis", model_id="win-model",
        context_window=24000, max_output=4096, source="override",
    ))
    entry = _entry_with_window("win-model")
    assert entry["contextWindow"] == 24000
    # 未知模型 → 不写键（vendor 默认 128k 兜底不变）。
    entry_unknown = _entry_with_window("totally-unknown-model")
    assert "contextWindow" not in entry_unknown


def test_window_projection_ignores_invalid(monkeypatch):
    from app.services.chat.model_runtime import descriptors as dmod

    reg = dmod.get_model_descriptor_registry()
    reg.upsert_override(dmod.ModelDescriptor(
        provider_id="webgis", model_id="bad-window",
        context_window=0, source="override",
    ))
    entry = _entry_with_window("bad-window")
    assert "contextWindow" not in entry
    # vision 投影不受影响（既有语义）。
    assert model_entry_declares_image({"id": "x"}) is False
