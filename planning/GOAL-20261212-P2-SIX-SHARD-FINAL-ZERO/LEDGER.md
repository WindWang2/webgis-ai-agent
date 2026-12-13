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
| 9 | 终验第一轮（V2 `1363af3c4` 干净检出，六分片 × pass1/pass2/rev）：分片 4/5 三遍全绿；分片 1 仅 `debt_ratchet`；新红 3 类逐例定位（D27 认证表账本盲区 / D28 在飞 turn 表泄漏 / D29 RSS 生命期量具）；记 D30（分片 2 首趟 worker 段错误，判 VOID） | 18 趟日志 + junitxml；纯净树单进程复现 1 failed / 逆序 23 passed；真实 2.4GiB 前身让旧断言红在 2,526,640KB、新量具 3,400KB；生成器 `--check` 在 V2 检出 exit 1 | OK（3 类均已修并复验） | 提交 V3 |
| 10 | 独立 review 两轮（第一轮 ACCEPT-AFTER-FIXES → 第二轮 ACCEPT；P2-1、P3-1…P3-6 清偿） | 见 REVIEW.md | OK（P0 0 / P1 0） | 终验收尾 |
| 11 | **交付形态变更**：收尾时发现 #2417 已于 12-13 13:16 被合并，head 只是 12-12 早期快照 `8dfa2f8df`（1 提交 10 文件）；本波主体 V2 未推送不在 master。origin/master → `d018321bb`（同批合入 P1 #2416 / P3 #2418 / P4 #2419 / P5 #2420 / #2421 / #2435 / #2436）。`git rebase origin/master`：9 个两边都改的派生物一律取上游，其余自动合并 | merge-base = origin/master；P1 所有权文件 0 触碰；`diff --check` 干净 | OK | rebase 后重跑 WP6 与终验 |
| 12 | rebase 后 WP6：完整刷新链（账本判 stale 后再生 10 件，含两张认证表）+ `RELEASE_READINESS` 显式再生 + 账本 `--update` + 逐生成器 `--check` 18/18；修 #2436 工作流治理契约（D33）；纯净 master 对照 5 红 / 74 绿（D32）；残余定性 D34（#2421）/ D35（P1 基线） | 派生/质量/文档闸门 90 passed + 2 残余（两遍一致）；鉴权+边界 59 passed ×2；`check_import_boundaries.py` OK；ruff 全过；preflight PASS | OK（残余 2 例，均他波所有） | 干净检出 `9d8a41803` 六分片 × 三遍 |
