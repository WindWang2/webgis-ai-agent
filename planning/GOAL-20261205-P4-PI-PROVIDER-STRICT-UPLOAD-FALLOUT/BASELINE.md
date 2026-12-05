# BASELINE — 2026-12-06 @ origin/master `fdb208fb4`, worktree `../wt-20261205-p4`

## 环境
- 分支 `zcode/p4-pi-provider-strict-upload-fallout-20261205-fdb208fb`（= origin/master `fdb208fb4`）
- vendor/pi gitlink `867444aa6`，`git describe --tags` = `v1.8.0`
- `bash scripts/build-vendor-pi.sh` 退出码 0（bundle 91 files / 9.7 MiB，model_data online）
- 独立 `.venv`（uv pip install -c requirements.lock -r requirements-dev.txt）
- node v24.21.0

## pi_doctor 基线（六域）
```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
△ surface    WARN  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=573/672 (85.3%); constrained_sampling_enabled=true; constrained_sampling_ratio=570/573 (99.5%)
             fix: manifest drifted from the live strict surface — rerun python -m app.services.chat.pi_strict_hygiene --dump-manifest ...
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
```

## 与 prompt「已核对事实」的差异（重要）
| 指标 | 事实记录（2026-12-05） | 本机实测（2026-12-06） |
|---|---|---|
| 工具总数 | 668 | **672** |
| strict_ratio | 570/668 (85.3%) | **573/672 (85.3%)** |
| constrained_sampling_ratio | 570/570 (100.0%) | **570/573 (99.5%)** |
| surface 域 | （PASS 口径） | **WARN：manifest 漂移** |

- 推断：master 在事实核对后有新合并（#2354 spatial-support-scale 等）新增 4 个工具，且未重生成 `strict-tool-manifest.json`，导致 live strict_clean=573 中 3 个不在 manifest → constrained_sampling_ratio=99.5%。
- **影响与对策**：WP2 的 manifest 重生成必须以本机 live surface 为准，重生成后 constrained_sampling_ratio 应回到 573/573=100%；strict_ratio ≥92% 需 strict ≥ ⌈0.92×672⌉ = **619**，即至少再注解 **46** 个工具（本目标仍按 ≥50 执行 → 预期 623/672 = 92.7%）。
- 若后续重生成后总数变化，按 `≥ ceil(0.92 × total)` 重算门槛。
