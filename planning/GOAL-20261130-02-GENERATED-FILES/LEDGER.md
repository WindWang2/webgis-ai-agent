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

## 终验对账（终验 A–H，任务书 §9）

| 项 | 结论 | 证据 |
|---|---|---|
| A. ≥3 类真实 producer/多成员统一稳定 ID 收录、项目/会话授权一致 | ✅ | export/report/delivery(+members)+georef+brief 五类进目录；`tests/test_session_generated_files.py`（owner 矩阵）+ `test_j3_project_scope_membership_gate`（项目 membership） |
| B. 生成/取消/失败/重试/过期/历史恢复/版本关系真实 | ✅ 大部分 | 真实 runner 生成→pending→ready；真实 request_cancel；失败/过期投影；georef superseded_artifacts versions 投影。重试=新 attempt 复用 durable 既有语义（未新增面） |
| C. 大文件流式下载、中文名/Range 语义 | ✅ | 票据+原生导航（32MiB 阈值）；FileResponse Range 206 实测；中文名 `filename*=UTF-8''`（map/export 既有 + 票据同款）；512MB+ 实测列为资源受限未验证项 |
| D. owner/token/路径/票据/撤销/GC 对抗零越权 | ✅ | R1-B 专项评审无越权；J3 对抗矩阵 + R2 复审；撤销=owner rotate 后 u:/s: 票据纵深拒绝 |
| E. 真实消息/面板/项目入口和预览/批量收取，Agent refs-only | ✅ | journey-52 真实 chromium；预览端点有界；Agent 工具 refs-only 有测试 |
| F. 实际文件独立读回、哈希/来源可追溯 | ✅ | 下载字节独立 hashlib 对账 receipt sha；stdlib CSV 反读；manifest 入包 |
| G. 兼容旧下载/项目包/成图验收；性能指标与本地审查通过 | ✅ | 旧端点字节兼容（4+1 additive 字段）；契约快照零 breaking；10k 分页预算实测；R1/R2 独立审查通过 |
| H. PR | ✅ | **PR #2311**（见下） |

## 交付终态

- **PR**: https://github.com/WindWang2/webgis-ai-agent/pull/2311（open，未合并，`CI: not_waited`）
- **最终 HEAD**: `178549983`（代码与冻结验证 HEAD `9738ee055` 一致，其后仅 docs commit）
- **commits**: 25（origin/master..HEAD）
- **审查**: R1 三向独立（A/B/C）+ R2 独立复审，均落盘；结论 ready
- **已知残留（跟进）**: chat 链接无稳定 file_id（回退 Blob 兜底）；progress 字段 UI 展示；API_BASE 分域拓扑 e2e；delivery service 会话路径 LIMIT（他线只读面）；批量包断连孤儿 tombstone；旧面板 lockstep 部署假设
