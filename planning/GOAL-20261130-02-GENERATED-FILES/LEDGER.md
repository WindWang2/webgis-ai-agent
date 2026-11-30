# LEDGER — GOAL-20261130-02-GENERATED-FILES

运行记录（worktree：webgis-generated-files-20261130T154936Z，分支 zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z）

| 阶段 | commit | 内容 | 测试 |
|---|---|---|---|
| WP0 | (planning) | 勘察+BASELINE/RECON/DEDUP/OWNERSHIP/PLAN | 基线 4 passed 记录 |
| WP1 | (feat files) | 统一 File ID 投影 + 生命周期状态 + `_EXPORT_NAME_RE` 归档漏点 + geojson lineage | 6 passed |
| WP2+WP3 后端 | (v2 catalog endpoints) | 分页/过滤/detail/票据端点 + authorized_session 能力路径 | 12 passed |
| WP3 前端 | (ticket download web) | size-aware 下载（票据+原生导航）、状态 chip、i18n | 47 passed（vitest 目标面） |
| WP4 后端 | (batch/preview/tools/project) | 批量收取、安全预览、Agent 工具、项目范围、快照再生 | 14+2 passed |
| WP4 前端 | (batch UI) | 多选打包 | 476 passed（lib+components 全量） |
| WP5 | (journeys) | 真实服务链 J1-J3 后端 | 5 passed |
| WP5b/WP6 | (e2e + scale) | chromium journey j31 + 10k 规模测试 | 2+3 passed |
| 修复 | 12a548376 | MapBriefRelease 导入路径、工具返回约定、契约豁免登记、惰性导入修复测试序依赖 | 24 passed |

## 事故记录（诚实披露）

**2026-12-01 stash 事故**：在干净树上执行 `git stash -q`（无变更 → 无条目创建），
随后 `git stash pop -q` 弹出了仓库里 2026-11-06 的第三方旧 stash（codex/all-issues-deep-review），
造成数百个 UU 冲突。处置：`git reset --hard HEAD`（所有工作均已提交，HEAD 完好），
逐项验证 24 个本线测试通过、`git diff HEAD` 为零。旧 stash 条目**原样保留**未被破坏。
教训：本仓库多 worktree/多 stash 环境禁止裸 `git stash`/`git stash pop`；恢复对比应使用
临时 commit 或显式 `-m` 命名条目。

## 基线对比证据

- 基线（origin/master=316d8d1590）本线锚点测试 `pytest tests/test_session_generated_files.py`：4 passed（BASELINE.md 记录）。
- 最终：14 passed（同文件，additive 契约扩展 + 新特性）。
- OpenAPI 快照：基线快照即过期（76 个 path 来自已合并 PR 未刷新）；本线 `API_SNAPSHOT_UPDATE=1` 再生，零 breaking（test_api_compatibility 15 passed）。
- 字段契约：同理再生（`API_CONTRACT_FIELDS_UPDATE=1`），唯一字段漂移 `sessions/{id}/usage:+budget` 来自已合并的他线 PR。

## Token 用量

ZCode 无 token 计数接口可读 → unknown（不编造）。三个 R1 评审 subagent + 两个 WP0 勘察 subagent 各自消耗见各自 output 记录（主上下文无访问）。
