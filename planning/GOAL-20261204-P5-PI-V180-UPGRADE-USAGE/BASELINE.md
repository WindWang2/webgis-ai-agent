# BASELINE（2026-12-05，worktree wt-20261204-p5）

- 基线 commit：origin/master `d73b0d47d`（与目标「已核对事实」一致，未前移）
- 分支：`zcode/p5-pi-v180-upgrade-usage-20261204-d73b0d47`
- vendor/pi submodule：`fb0fe823539f6d04850f6e34748c01f01f212e1f`，`git describe --tags` = **v1.7.0**
- open PR 对照：#2356(P1)/#2355(P2)/#2354 开放；**P4 PR 未开放**（wt-20261204-p4 存在但无 PR）；#2354 39 文件清单已核对（含 api-docs.md、snapshots/*、endpoint-scope-matrix.csv —— 本目标契约快照 rebase 后重刷）
- 基线构建（v1.7.0）：`bash scripts/build-vendor-pi.sh` exit 0，bundle ready，manifest pin=fb0fe8235 entry_sha16=1367ad033600e651
- 基线 doctor（v1.7.0，worktree venv python 3.12 装锁后）：EXIT=0，六域全 PASS：
  - vendor PASS pin ok (v1.7.0-0-gfb0fe8235); floor v1.5.1; version 1.7.0 (entry_probe); manifest consistent; capabilities 16/16
  - build PASS rpc entry ready (bundle); node v24.21.0
  - extension PASS loads clean; registers 2 tools
  - surface PASS 668 tools; native 7/7; strict_ratio=456/668 (68.3%); constrained_sampling_enabled=false
  - rpc PASS handshake/turn/settled ok; 事件词表全量 10 事件
  - env PASS bridge secret resolvable; entry self-contained
  - runtime mode: native
