# BASELINE（2026-12-12，origin/master 6c8d87af5）

> 目标文档基线为 19c9039c5；master 已前移至 6c8d87af5（本地制图修复，触及 app/tools/local_stats.py、terrain_measurements.py），已按协议重新核对事实。schema 基线数值需在新 tip 重测（WP4）。

## pi_doctor 六域（实测 2026-12-12）
- vendor PASS pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; capabilities 17/17
- build PASS rpc entry ready (bundle); node v24.21.0
- extension PASS 2 tools; constrained_sampling=1
- surface PASS 672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=637/672 (94.8%); strict_upload_eligible=637 optout_transform_unsafe=0; strict_upload_eligible_ratio=0.948; constrained_sampling 637/637; provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=1.0 (chaos 15/15; sample_source=chaos)
- rpc PASS handshake/turn/settled ok
- env PASS; continuation PASS restore seam supported (entries: 3); export_import_check=ok
- 尚无 cache_hit_rate / provider_switch_count（本目标新增）

## vendor
- pin v1.8.0 (867444aa6)；build-vendor-pi.sh 退出码 0；model_data cache key 3f775249b6724b8b
- 上游最新 tag：v1.9.1（v1.9.0 已发布 → WP7 六步评估条件触发）

## 环境
- worktree: /home/kevin/projects/webgis/wt-20261210-p5，分支 zcode/p5-pi-observability-cache-schema-slimming-20261210-19c9039c
- .venv (py3.12, uv, requirements.lock)
- 开放 PR：#2411（P1，触及大量 app/tools/*.py 的 Mypy 类改动 + scope 矩阵 + 刷新工具 + app/agent_pi_bridge.py）；#2410（本地制图，即 6c8d87af5 的来源分支）；issues 0
