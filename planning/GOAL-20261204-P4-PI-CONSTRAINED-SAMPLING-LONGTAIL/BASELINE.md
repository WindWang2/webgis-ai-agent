# BASELINE — P4 Pi 扩展侧 constrainedSampling opt-in + 长尾 strict 注解

- 日期：2026-12-05
- 基线：origin/master `d73b0d47d`（2026-12-04），worktree `../wt-20261204-p4`，分支 `zcode/p4-pi-constrained-sampling-longtail-20261204-d73b0d47`
- vendor pin：v1.7.0（gitlink `fb0fe823539f6d04850f6e34748c01f01f212e1f`，`describe --tags` = `v1.7.0-0-gfb0fe8235`）
- node：v24.21.0；Python：worktree 独立 `.venv`（uv + requirements.lock 锁定环境）

## build-vendor-pi.sh（基线，仅此一次）

```
[build-vendor-pi] OK bundle: .../vendor/pi/packages/coding-agent/dist/bundle/rpc-entry.js
[build-vendor-pi] OK dist:   .../vendor/pi/packages/coding-agent/dist/rpc-entry.js
[build-vendor-pi] manifest: .../vendor/pi/.build-manifest.json (pin fb0fe8235, entry sha16 780bbafaefb4df7e)
[build-vendor-pi] done (pin fb0fe8235)
退出码 0
```

## pi_doctor 六域（基线）

```
✔ vendor     PASS  pin ok (v1.7.0-0-gfb0fe8235); floor v1.5.1; version 1.7.0 (entry_probe); manifest consistent; capabilities 16/16
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools
✔ surface    PASS  668 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=668; exposure direct=7 deferred=661; strict_ratio=456/668 (68.3%); constrained_sampling_enabled=false
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
runtime mode: native — vocabulary shared with /health.agent_runtime_mode
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```

## 目标口径（改动后应达到）

- `constrained_sampling_enabled=true`
- `constrained_sampling_ratio=100%`（启用数 / strict_clean 数）
- `strict_ratio ≥ 0.80`（前值 68.3%，456/668）
