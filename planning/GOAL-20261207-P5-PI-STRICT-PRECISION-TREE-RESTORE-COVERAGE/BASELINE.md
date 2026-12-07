# BASELINE — GOAL-20261207-P5（2026-12-07/08 实测）

## 环境
- origin/master `4a73b6787`（开局 fetch 无前移）；vendor pin v1.8.0（867444aa6，describe=v1.8.0）
- worktree `../wt-20261207-p5`；.venv（uv lock 安装锁定环境后 doctor 六域才可跑——首轮依赖缺失时 vendor/build/surface/rpc/env SKIP 仅 extension PASS，PLAN 引用指本文件终态）
- node v24.21.0（≥22.19 满足）

## 开局基线（依赖安装后首轮，ADR-0332 遗留态 458/179）
```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ surface    PASS  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=637/672 (94.8%); strict_upload_eligible=458 optout_transform_unsafe=179; constrained_sampling_enabled=true; constrained_sampling_ratio=458/458 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
runtime mode: native — vocabulary shared with /health.agent_runtime_mode
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```

## 本波收尾态（WP2 投影后活体复跑，585/52）
```
✔ surface    PASS  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=637/672 (94.8%); strict_upload_eligible=585 optout_transform_unsafe=52; strict_upload_eligible_ratio=0.871; constrained_sampling_enabled=true; constrained_sampling_ratio=585/585 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=unavailable
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```
