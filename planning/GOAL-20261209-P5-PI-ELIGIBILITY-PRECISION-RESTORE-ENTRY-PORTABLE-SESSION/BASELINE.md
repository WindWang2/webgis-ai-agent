# BASELINE — GOAL-20261209-P5（2026-12-10 实测）

## 环境
- origin/master `b89447ec8`（开局 fetch 无前移；`git log --first-parent -12` 头即 `b89447ec8` Merge PR #2403）
- vendor pin v1.8.0（`867444aa6`，describe=v1.8.0）；`bash scripts/build-vendor-pi.sh` EXIT=0（缓存收割 key `3f775249b6724b8b`，model_data online）
- worktree `../wt-20261209-p5`；.venv（uv sync --frozen，uv.lock 自主 checkout 拷入）
- node v24.21.0（≥22.19 满足）
- 上游 tags：`git -C vendor/pi tag --sort=-creatordate | head -1` = **v1.8.0**（无 v1.9.0 → WP6 无六步评估报告义务，只复跑哨兵）
- nightly real-provider：`gh secret list` 为空 → **未 armed** → WP2 只报合成样本 `sample_source=chaos`
- open PR：仅 #2404（P1 波：lock/CHANGELOG/派生文件——与本波禁区一致，无 index.mjs 交叠）；issues 0

## 开局基线（pi_doctor 六域 + continuation，EXIT=0）
```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ surface    PASS  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=637/672 (94.8%); strict_upload_eligible=585 optout_transform_unsafe=52; strict_upload_eligible_ratio=0.871; constrained_sampling_enabled=true; constrained_sampling_ratio=585/585 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=unavailable
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
✔ continuation PASS  restore_continuation seam present; host fork entry residual=host_fork_unwired (not product-closed)
runtime mode: native
```

## 目标态（验收 Oracle 对照）
- `strict_upload_eligible ≥ 615/672`（optout ≤ 57→ 目标翻转 ≥30：585→≥615）；`strict_ratio ≥ 94.8%`
- `fallback_signal_precision` = 实测值（五类 ×≥3 混淆矩阵；`sample_source=chaos`）
- `restore_seam=supported`（前后值：`host_fork_unwired` → wired）
- `export_import_check=ok`；哨兵新节 §6；pin `867444aa6` 与 floor `v1.5.1` 不变

## 本波收尾态（活体 pi_doctor --offline，EXIT=0）
```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ surface    PASS  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=637/672 (94.8%); strict_upload_eligible=637 optout_transform_unsafe=0; strict_upload_eligible_ratio=0.948; constrained_sampling_enabled=true; constrained_sampling_ratio=637/637 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=1.0 (chaos 15/15; sample_source=chaos)
✔ env        PASS  bridge secret resolvable; entry self-contained
✔ continuation PASS  restore seam supported (entries: 3); export_import_check=ok
runtime mode: native
```
前后值：eligible 585 → **637/672**；optout 52 → **0**；ratio 0.871 → **0.948**；
precision unavailable → **1.0 (chaos 15/15)**；restore seam host_fork_unwired →
**supported (entries: 3)**；export_import_check → **ok**。
