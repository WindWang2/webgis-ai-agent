# LEDGER — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> goal-loop 记账（本波专用；不改共享 `.goal-loop-ledger.md`）。

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-20261212-p2`（`55aff956c`）+ venv 软链 + 补装 requirements-dev（xdist 等锁版本）+ frontend node_modules 软链 | pytest smoke：auth+boundaries `-n 2 --no-cov` 跑通（57 passed + 1 failed=import_boundaries h01，基线红证据） | OK | WP1 基线驱动后台启动 |
| 0 | 开局三读：master `55aff956c`；open PR/issue 0；SHARD_RED_LIST（12-12 版）+ #2414 PR_BODY + #2415 PR_BODY/DECISIONS 全文 | — | OK | 基线实测中；只读预分诊 import_boundaries |
| 1 | 只读预分诊：分片4稳定核探针（8例红/5组已绿）+ 分片1 pass1 4例 + gc×3 + j2 + debt_ratchet + preflight 派生面；DECISIONS D1–D14 落盘 | 单跑/探针实测均附证据 | OK | 等 pass2+分片2–6 基线；树零改动纪律 |
| 2 | 分片1基线定稿（pass1 4F / pass2 3F）+ 落分片1三修复（multi_pod 格式断言 / live_registry 255 重钉 / gpu_holds 竞态断言改契约） | multi_pod+ratchet 4 passed；v7 cluster 全文件 16 passed | OK | 分片2基线运行中；其余修复按分片时序落 |
| 3 | 分片 2–6 基线完成（分片 2 首个 pass1 rc=137 作废、分片 4 首个 pass1 污染作废；改 `setsid nohup` 脱离会话驱动 + 独立纯净 tmpfs 树）；BASELINE 定稿：去重 42 例（稳定核 39 + 顺序型 3） | 12 遍有效基线日志 + junitxml | OK | 逐例修复 |
| 4 | 分片 4 十三例：revalidation×4（AOI 通道 + 产品回归修复）、taxonomy×2、env.py、workflow-catalog、h01 逃生口、pi_abi、v6_routes admin、simulation、O12 | 各组单跑两遍（16 / 123 / 81 / 31 …） | OK | 分片 1/3/5/6 |
| 5 | 分片 1 三例、分片 3 十一类、分片 2 skill_api、分片 5 O12/domains/local_stats 装饰器 + 平台绑定、分片 6 j2/gc×3 | 单跑两遍（79 / 3 / 8 / 38 …） | OK | 撤回误诊的 254→255 重钉（D11） |
| 6 | scale_300k RSS 量具（D17）；**取消令牌表跨测试泄漏定位**（D18，确定性复现 + 探针 544/386）→ conftest autouse 复位 | 复现对 2/2 过；探针 689/0、残留 25 无跨测试存活 | OK | findings 清账 |
| 7 | findings 43 条清零：27 工具 dispatch 测试（101 例）+ event_table 契约 + 描述符 11 + 算法变体 4 + 基线收紧；**补测修复 5 处工具面产品缺陷**（D19） | 4 个 dispatch 文件 22/17/21/28（各两遍）、event_table 7（两遍）；`findings == []`，dispatch 320→347 | OK | WP6 |
| 8 | WP6：`model_catalog_drift_check.py` 入库（.gitignore 白名单 + 契约测试 10 例两遍）、workflow-catalog 再生成、quality 链 4 轮级联 + 账本 `--update`（**跳过 lockfile/mypy 两步**，P1 所有） | `refresh`：全部派生文件 fresh；preflight 6/6 ok；派生/质量类闸门 316 passed；lexicon/surface/ABI 369 passed；ruff exit 0 | OK | 终验 |
