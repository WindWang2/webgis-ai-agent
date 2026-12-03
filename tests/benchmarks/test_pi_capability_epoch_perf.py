"""WP6（GOAL-20261130-01）：能力代际投影的性能预算。

1k synthetic descriptors 下：

- anchored manifest 重编译（含 v5 descriptor_fingerprint 摘要）的墙钟；
- 重编译期间 turn 准入读路径（``current_registry_generation`` / manifest
  读缓存）不被编译阻塞的证明（锁纪律：编译持锁 → 观测读在编译进行时
  返回旧代，绝不等待整轮编译 —— 读多写少无惊群）。

预算（本机实测基线，见 planning LEDGER）：1k 工具重编译 p95 ≤ 2.5s；
读路径在编译期间的单次读取 ≤ 50ms（旧代快照语义，不阻塞不惊群）。
门槛放宽/收紧须同步本文件与 runbook 阈值。
"""
from __future__ import annotations

import threading
import time

import pytest

pytestmark = pytest.mark.perf


def _register_synthetic_tools(registry, count: int) -> None:
    for i in range(count):
        name = f"epoch_bench_tool_{i}"

        @registry.tool(
            name,
            f"synthetic benchmark tool #{i} for capability epoch projection",
            tier=2,
            domains=["meta"],
            tags=(f"bench{i}",),
        )
        def _bench(x: int = 0, y: str = "s"):
            return {"x": x, "y": y}


def test_thousand_descriptor_anchored_refresh_budget(monkeypatch):
    """1k descriptors：anchored 重编译墙钟预算 + 编译期间读路径不阻塞。"""
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.services.chat.pi_capability_epoch import (
        reset_epoch_transitions_for_tests,
    )
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    monkeypatch.setenv("PI_CAPABILITY_EPOCH_REFRESH", "1")
    reset_epoch_transitions_for_tests()
    saved = try_get_tool_registry()
    registry = ToolRegistry()
    init_tools(registry)
    try:
        set_tool_registry(registry)  # 基线锚定（真实全量 + 合成 1k）
        _register_synthetic_tools(registry, 1000)
        gen1 = current_registry_generation()

        # 后台线程做 anchored 重编译；主线程持续读 generation —— 编译持锁
        # 期间读取必须立即返回旧代快照（或不阻塞的等待），证明读路径无惊群。
        timings: list[float] = []
        stop = threading.Event()

        def _reader():
            while not stop.is_set():
                t0 = time.perf_counter()
                current_registry_generation()
                timings.append((time.perf_counter() - t0) * 1000.0)
                time.sleep(0.001)

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        t0 = time.perf_counter()
        from app.lib.gis.runtime_manifest import (
            refresh_runtime_manifest_if_anchored,
        )

        refresh_runtime_manifest_if_anchored(registry)
        compile_ms = (time.perf_counter() - t0) * 1000.0
        stop.set()
        reader.join(timeout=2)

        gen2 = current_registry_generation()
        assert gen2 != gen1
        assert timings, "读路径采样不得为空"
        read_p95 = sorted(timings)[int(len(timings) * 0.95) - 1]
        assert compile_ms <= 2500.0, f"1k 重编译墙钟 {compile_ms:.0f}ms 超 2.5s 预算"
        assert read_p95 <= 50.0, (
            f"编译期间读路径 p95 {read_p95:.1f}ms 超 50ms —— 编译持锁阻塞了观测读"
        )
    finally:
        reset_epoch_transitions_for_tests()
        set_tool_registry(saved)  # None 亦重置注入点
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            invalidate_runtime_manifest_cache()
