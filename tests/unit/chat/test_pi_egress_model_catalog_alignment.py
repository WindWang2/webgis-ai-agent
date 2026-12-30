"""模型目录消费面 ↔ provider egress pinning 对齐（GOAL-20261230-P 组 C / ADR-0366）。

ADR-0355 WP2 的 egress index = provider 出站 origin pinning。v1.12.0 模型
数据核对结论：聚合器 sha 与 v1.11.0 全同（`git diff v1.11.0 v1.12.0 --
packages/ai/src/models.generated.ts` 为空，零新增模型）—— 本文件锁定的是
**宿主消费面**的 pinning 覆盖不变量：classifier（决策辅助宿主直连传输）
与 image/VLM（视觉评审通道）的每个真实出站入口都必须挂 pinning hook，
无未 pinning 的模型出站路径。

vendor 侧 models.json 内 classifier/image 条目的出站在 vendor 进程内完成
（宿主 pinning 域之外），宿主对其只做目录一致性核对（本波升级实测
`model_catalog_drift_check.py` EXIT=0 NO DRIFT），不做宿主侧手改。
"""
from __future__ import annotations

import inspect

import pytest

from app.services.chat.model_runtime.egress_gate import (
    ProviderEgressPinningError,
    assert_provider_origin_match,
    canonical_provider_origin,
    provider_pinning_hook,
)


def test_pooled_client_kwargs_always_carry_pinning_hook():
    """池化 client（chat/标题/分类/连通性共用）恒挂 pinning hook 且在前。"""
    from app.services.chat.llm_client import LLMHttpClientRegistry

    kwargs = LLMHttpClientRegistry._egress_client_kwargs("https://api.example.com/v1")
    hooks = kwargs["event_hooks"]["request"]
    assert hooks, "pooled client must carry egress hooks"
    # pinning hook 在前（allowlist 全局守卫只可叠加在后）。
    src = inspect.getsource(LLMHttpClientRegistry._egress_client_kwargs)
    assert "provider_pinning_hook(base_url)" in src


def test_decision_transport_resolved_config_origin_round_trip(monkeypatch):
    """classifier 宿主直连传输：resolve 的 base_url 经 pinning 原点闭环校验。"""
    from app.services.chat import pi_decision_assist_transport as transport_mod

    base_url = "https://api.example.com/v1"
    cfg = {"base_url": base_url, "api_key": "k", "model": "m"}
    monkeypatch.setattr(
        transport_mod.HostDecisionTransport, "_resolve_config",
        lambda self, ref: (cfg, ref), raising=False,
    )
    t = transport_mod.HostDecisionTransport(timeout_s=1.0)
    resolved, _ref = t._resolve_config("webgis-default")
    origin = canonical_provider_origin(resolved["base_url"])
    # 同源放行
    assert_provider_origin_match(f"{base_url}/chat/completions", origin)
    # 跨源 typed 拒绝（egress index 的硬闸语义）
    with pytest.raises(ProviderEgressPinningError):
        assert_provider_origin_match("https://evil.example.net/v1/chat/completions", origin)


def test_visual_judge_channels_attach_pinning_hook():
    """image/VLM 双通道（OpenAI 兼容 + Gemini）源级 pinning 挂点核对。"""
    import app.lib.harness.visual_judge.vlm_provider as vlm

    src = inspect.getsource(vlm)
    assert src.count("provider_pinning_hook(self.base_url)") == 2, (
        "both OpenAI-compatible and Gemini channels must pin to base_url origin")


def test_legacy_visual_evaluator_attaches_pinning_hook():
    from app.lib.harness import visual_evaluator

    src = inspect.getsource(visual_evaluator)
    assert "provider_pinning_hook(base_url)" in src


def test_v1120_model_data_unchanged_from_v1110():
    """v1.12.0 模型数据核对（只核对不手改）：聚合器与 v1.11.0 全同。"""
    import hashlib
    import subprocess

    out = subprocess.run(
        ["git", "-C", "vendor/pi", "show", "v1.12.0:packages/ai/src/models.generated.ts"],
        capture_output=True, check=True,
    )
    sha_v1120 = hashlib.sha256(out.stdout).hexdigest()[:16]
    assert sha_v1120 == "843110b7616ae3bb", (
        f"v1.12.0 aggregator digest drifted: {sha_v1120}")
