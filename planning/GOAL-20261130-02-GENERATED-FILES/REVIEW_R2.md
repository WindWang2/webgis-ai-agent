# REVIEW_R2 — GOAL-20261130-02（独立复审人，未参与实现与 R1）

复审对象：`git log origin/master..HEAD`（R1-fixes 后），期间实现者继续追加 docs/snapshot commit（无代码逻辑变更），最终 HEAD 复跑确认。

## R1 修复复审（全部通过）

- **mint session_id hint 通道**：s: 路径三重覆写（redeem 表达式 → resolver → _detail_georef 内断言），query hint 无扩权面；u: 路径必过真实属主链。
- **`_delivery_view_by_row`**：唯一调用点 = authorized_session 分支（只能由 HMAC 验签票据产生）；先序严格（断言→构图）；自建 sync session + to_thread，与请求 AsyncSession 无交集；download_url 不铸。
- **batch 注册表并发**：sweep→insert→驱逐全同步（事件循环内原子）；竞态统一 typed 404；POSIX unlink-while-open 安全。
- **evidence digest-only 缓存**：映射完整（too_large/missing/error/match），`test_evidence_cache_detects_same_stat_replacement` 精确覆盖污染场景。
- **前端**：API_BASE 两态 URL 解析安全；异源 throw；blob 回退保 abort 语义；prune effect 无循环/stale closure。

## R2 发现与处置

| # | severity | 摘要 | 处置 |
|---|---|---|---|
| F-1 | P3 | mint 端点不可达重复构建块 | **已修**（删除） |
| F-2 | P2 | georef hint 前端未接线（P1 通道 server-only 死通道） | **已修**：requestDownloadTicket 透传 sessionId；panel 从条目 download_url 提取 session_id；前端测试断言同步更新 |
| F-3 | P3 | export 元数据 probe 可被外来 hint 窄探测（仅元数据） | **已修**：probe_session 强制用授权链派生会话 |
| F-4 | P3 | 兑换后断连可能孤儿 zip（注册表已 pop，BackgroundTask 跳过） | **deferred**：低概率 + 进程重启自愈；tombstone 补偿列为跟进 |
| F-5 | P3 | 58 个环境 skills symlink 被卷入 R1-fix commit | **已修**：从分支移除（仅 git rm --cached，工作区保留） |
| F-6 | P3-doc | 测试计数口径不一致 | **已修**：PR 正文按命令标注真实计数 |

## R2 实跑结果（退出码 0）

- `pytest tests/test_session_generated_files.py tests/test_generated_files_journeys.py tests/test_generated_files_tools.py tests/test_generated_files_scale.py -q --no-cov` → **29 passed**
- `pnpm vitest run components/chat/generated-files-panel.test.tsx lib/api/authenticated-download.test.ts lib/api/generated-files.test.ts` → **43 passed**
- `pnpm exec playwright test --grep journey-52` → **1 passed**（真实 chromium）
- `pytest tests/unit/api_contract/test_field_contract.py` → passed（快照再生后）

## 跨线冲突检查

105 文件 diff 全部落在 generated-files 面 + planning/ADR-0313/snapshots；`git fetch origin --prune` 后远端其他线分支均已合入 master（merge-base diff 为空）→ **零文件重叠**；无 open PR；本分支未推送（无远端冲突）。

## 最终判断

**可合入（ready）**。R1 修复未引入新 P0/P1；遗留降级为 F-1~F-6 且全部处置（1 项 deferred 有理由）。

### 冻结终验（HEAD 9738ee055，实现者复跑）

- 后端四套件 29 passed + 邻接面（delivery 全量/导出鉴权/存储边界/契约快照/字段契约）120 passed
- 前端 3 文件 43 passed；journey-52 连续 2 次通过（此前一次失败为 next dev 冷启动重编译期间的渲染抖动，非产品缺陷——连续绿确认）
