# LEDGER — GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION

> 本文件为本波唯一记账（共享 `.goal-loop-ledger.md` 不改）。

- 第1轮 | worktree+venv+开局三读（master=5b4e8b45b 无漂移；gh/GraphQL 与 github TLS 中断 → fake-IP/代理诊断） | worktree 就绪、vendor/pi 本地克隆检出 v1.10.0、基线构建（#1）EXIT=0、doctor 基线全 PASS | 通过 | 下一步：等 github 恢复 fetch v1.11.0；预算 CLI 基线在跑；落 PLAN/DECISIONS/DEDUP
- 第2轮 | github 侦破：earendil-works/pi git 端点提供陈旧镜像（main=12-01、tags≤v1.10.0、968e9384 "not our ref"），badlogic/pi-mono git 端点为真身（v1.11.0=968e9384 确认）→ 按 URL 强制 fetch tags+main | fetch EXIT=0，cat-file commit，describe v1.11.0，968e9384∈main | 通过 | 下一步：哨兵复跑×2、升级六步
- 第3轮 | WP5 前哨发现：v1.10.0/v1.11.0/main 三版聚合器摘要同为 843110b7616ae3bb，但模型数据字节已变（anthropic/google 等 10+ 文件 + .manifest.json）→ 缓存键碰撞；三新模型在 v1.11.0 数据中确认（claude-opus-5-6 / claude-sonnet-5-6 / gemini-helium）| tarball 提取 + 种子验证通过 | 通过 | 记入 DECISIONS D4/D5 与兼容矩阵
- 第4轮 | 预算 CLI 两种 JSON 组合（--report --json 与 --check --report --json）单文档 + json.loads 解析通过（基线侧预验） | 两命令 EXIT=0 | 通过 | 升级后复验
