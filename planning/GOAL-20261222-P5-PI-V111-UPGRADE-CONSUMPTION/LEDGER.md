# LEDGER — GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION

> 本文件为本波唯一记账（共享 `.goal-loop-ledger.md` 不改）。

- 第1轮 | worktree+venv+开局三读（master=5b4e8b45b 无漂移；gh/GraphQL 与 github TLS 中断 → fake-IP/代理诊断） | worktree 就绪、vendor/pi 本地克隆检出 v1.10.0、基线构建（#1）EXIT=0、doctor 基线全 PASS | 通过 | 下一步：等 github 恢复 fetch v1.11.0；预算 CLI 基线在跑；落 PLAN/DECISIONS/DEDUP
- 第2轮 | github 侦破：earendil-works/pi git 端点提供陈旧镜像（main=12-01、tags≤v1.10.0、968e9384 "not our ref"），badlogic/pi-mono git 端点为真身（v1.11.0=968e9384 确认）→ 按 URL 强制 fetch tags+main | fetch EXIT=0，cat-file commit，describe v1.11.0，968e9384∈main | 通过 | 下一步：哨兵复跑×2、升级六步
- 第3轮 | WP5 前哨发现：v1.10.0/v1.11.0/main 三版聚合器摘要同为 843110b7616ae3bb，但模型数据字节已变（anthropic/google 等 10+ 文件 + .manifest.json）→ 缓存键碰撞；三新模型在 v1.11.0 数据中确认（claude-opus-5-6 / claude-sonnet-5-6 / gemini-helium）| tarball 提取 + 种子验证通过 | 通过 | 记入 DECISIONS D4/D5 与兼容矩阵
- 第4轮 | 预算 CLI 两种 JSON 组合（--report --json 与 --check --report --json）单文档 + json.loads 解析通过（基线侧预验） | 两命令 EXIT=0 | 通过 | 升级后复验
- 第5轮 | WP1 哨兵复跑×2（→v1.11.0 EXIT=0 四文档零 diff 隔离三步全 PASS；→main EXIT=0 main=9df9d5dfa9=v1.11.0-52 未发布）| 两份报告原文落 planning/ | 通过 | 发布说明四段甄别表入 §15.3
- 第6轮 | WP2 六步升级：gitlink→968e9384（mode 160000 保持）、build #2 EXIT=0（tarball 数据播种→build:offline）、doctor 无 FAIL（升级提交后 vendor PASS 1.11.0 entry_probe）、预算字段逐字节一致（tier2 1522/surface 1360）、契约 23 passed+golden 零变化、旅程 1 passed（28.78s）、发布守卫（API prerelease/draft=false）| 升级提交 cdb1a5d12 | 通过 | floor 未动
- 第7轮 | WP4 落地：directCallErrorForRegistry（前门 direct 代言 deferred，指引=tool_search 激活，与 native_wrap_rejected 文案同源）+ 单元 4 用例 + 活体 2 lane（真实 rpc-entry）| 4+2 passed；strict 清单重生成逐字节一致；doctor surface/extension 零漂移 | 通过 | 消费提交 e3ba06890；其余 a/c/d/e/f 记 no-consumer（矩阵 H56/H58–H61）
- 第8轮 | WP5 模型数据键核对：drift_check 本地命令 NO DRIFT（EXIT=0）=键碰撞盲区实证；三新模型在构建树数据目录在架；v1.10.0 缓存条目备份 models-v1100-backup | 记录入矩阵 H62/契约 §26.3/ADR | 通过 | 改进建议另行成 PR
- 第9轮 | WP6 回归：批1 对话链+决策+分叉合并 207 passed；批2 bridge+结构门禁+护栏 96 passed 1 skipped；双验证第二遍（契约+新测试+ADR编号）41 passed | 三批全绿 | 通过 | 预算 CLI --json 两种组合单文档可解析（两遍）
- 第10轮 | WP7 文档：ADR-0362、矩阵（头部 pin/§3 六步/§4.17 H56–H63/§5 历史行）、契约 §26、哨兵 §15/§16 | ADR 编号测试 12 passed；文档提交 f1ea8cd25 | 通过 | 独立 review 运行中
- 第11轮 | 独立对抗 review（只读 subagent）：无 P0/P1；P2×5（探针临时目录/死通道、fixture 保留名、release 原文归档、行号引用、webgis_execute 死槽）| 全部当场清偿（6ebab60bb），6 测试复跑全绿 + doctor 零漂移 | 通过 | REVIEW.md 落盘
- 第12轮 | 收尾链：rebase（origin/master 未动，no-op）、preflight EXIT=0、derived --check（1 项 lockfile-freshness FAIL——零 requirements 变更下 master 同态继承，只记录不重生成）、simulate_merge P2/P3 双 EXIT=0、ci-local --fast（首两跑 127=venv 缺 ruff 的调用方式问题；补装 uv==0.13.1/ruff==0.17.6 后三跑）| 结果见 PR body | 进行中 | 推送 + PR
- 第13轮 | ci-local --fast 十道车道逐一验毕：9/10 PASS（ruff/mypy/deps/eslint/typecheck/vitest/契约层101/import-boundaries/skills-lock）；唯一 FAIL=debt ratchet 为 master 同态继承（pristine master measure 逐值相同；漂移=python_exec×2〔12-19 P5〕+notification_delivery×1〔P4 并行所有权〕，越界不可修、重锁=放宽护栏禁止）| 证据链入 PR body | 通过（本波边界内最大诚实口径）| 推送 + PR
- 第14轮（完结） | PR #2503 已创建未合并（https://github.com/WindWang2/webgis-ai-agent/pull/2503）；本回合不回读其检查状态（任务书硬规则）| 分支 7 提交：cdb1a5d12（升级）→ e3ba06890（消费）→ f1ea8cd25/bc62d4fd0（文档+台账）→ 6ebab60bb（review 清偿）→ 9a4f2443f/64578c7df（收尾文档）| 通过 | worktree 保留；frontend/node_modules 为指向 P2 worktree 的符号链接（package.json/pnpm-lock 双 diff 为空，供后续本地车道复用）
- 第15轮 | 用户「继续」：刷新远端事实——origin/master 未动（5b4e8b45b）；P4 PR #2504 后开放（00a645c49）→ 对全部三个已开放同波分支（P2/P3/P4）重跑 simulate_merge 均 EXIT=0（ok=true）、preflight 复跑 EXIT=0 | 三项 OK 实证 | 通过 | 回填 PR body 与 DEDUP_MATRIX
- 第16轮 | 复核 master 继承红灯根因：①lockfile-freshness = PyPI 新发 cuda-pathfinder 1.10.2 / pygments 2.21.1（时间耦合闸，零 requirements 改动实证）；②debt ratchet 四项违规含 P4 唯一所有者 notification_delivery.py:664（P4 DEDUP_MATRIX 明文 P5 列 `—`）——边界禁碰该文件、禁放宽基线，本分支单独无法转绿，但 pristine master 与本分支 measure 逐项相同（本波债务增量=0）| 证据链写入 PR body 并 gh pr edit 更新描述 | 通过（边界内诚实口径）| 更新 PR body 完成
