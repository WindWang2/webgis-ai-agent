# PLAN — GOAL-20261209-P5（ADR-0337，基线 `b89447ec8`，pin v1.8.0 不变）

## 工作包执行序（每轮单一改动 → 亲自验证 → 记账）

- **P0 环境**（已完成）：worktree `../wt-20261209-p5`；uv sync --frozen + requirements-dev；build-vendor-pi EXIT=0；pi_doctor 基线 `585/672 (0.871)`、`optout=52`、`precision=unavailable`、`host_fork_unwired`。
- **WP2 回落精度实测**（已完成）：`fallback_signal_corpus.py`（五类×3 例，宿主单源分类器 `classify_status_failure`）+ pi_doctor surface 接线（线上空 → chaos 实测 + `sample_source` 披露）+ 10 用例。实测 `1.0 (15/15)`。
- **WP5 精确成本三态**（已完成）：三态×双通道单测 15 例 + F4 wire 探针第三形态（vendor 无形状校验按引用保留 → 宿主严判 estimated）；`cost_source` 词表不变。
- **WP6 哨兵**（后台跑批）：`--from v1.8.0 --to main` 复跑 → SENTINEL_REPORT.md → docs 新节 §6。上游 tag 仍 v1.8.0（无 v1.9.0）→ 无六步评估义务；pin `867444aa6` / floor `v1.5.1` 不动。
- **WP1 optout 安全化**（subagent A 分诊中）：52 = 50 根位 `DictArg`（`strict_schema_types.py:136` 单值裸对象）+ 2 深层（`propose_plan`/`save_plan_as_workflow` 的 `steps.items.properties.args[_template]`）。同款单元素 type 数组投影（ADR-0335 D3 先例）→ 目标 ≥30 翻转（上界 52 全翻 → 637/672）；manifest 重生成；锚点测试更新。
- **WP3 restore 三入口**（subagent B 审计中）：
  1. 工具动作：`webgis_continuation_inspect` 加 `action ∈ {inspect(缺省), restore}` + `source_session_id`；restore 走 `restore_continuation(target=本会话, source)`，返回 typed 四态 + `alias_inherited=false` 披露；只读语义不变（服务层无写副作用）。
  2. runtime：`GET /chat/sessions/{id}/runtime?restore=1&source=<id>` → `continuation["restore"]` 加性字段（Dict 零漂移）；source 会话 owner 校验。
  3. 面板：`ContinuationPanel` 增 `restoreSourceSessionId` prop +「从检查点恢复」按钮 + 四态文案（i18n 键进 `frontend/messages/{zh-CN,en-US}/chat.json`，不动 messages.ts 注册）。
  4. `continuation_restore_residuals()` 与 pi_doctor `check_continuation_restore` 翻转为 wired 态（`host_fork_unwired` residual 清偿）。
- **WP4 portable session**（待 B 边界结论）：`app/services/chat/portable_session.py`：`export_session`（Checkpoint + 用量摘要 + 决策日志摘要 + 版本号元数据；token/内网地址/用户标识脱敏）+ `import_session(bundle, conflict_policy∈{skip,rename,overwrite})`；端点 `GET /chat/sessions/{id}/export` + `POST /chat/sessions/import`（response_model + 守卫 + 体积上限）；往返指纹一致 ≥8 用例。
- **WP7 doctor/文档**：pi_doctor `restore_seam`（supported/unavailable）+ `export_import_check`（ok/mismatch）；矩阵只改 C20 行 + 新增 §4.9；ADR-0337；PI_RUNTIME_CONTRACT 补 §19（恢复入口 / 会话包 / 精确成本）。
- **WP8 收尾**：新增 pytest 子集 ≥30 两遍通过；契约快照重生成（字段契约 + OpenAPI，BREAKING=0）；ruff；`git diff` 禁区 grep 零命中；独立 review（subagent C）→ PR_BODY → PR。

## 所有权澄清（DECISIONS D2 记录）
任务书所有权行写 `app/services/chat/session_model_views.py`——该路径不存在；runtime 端点实际住 `app/api/routes/session_model_views.py`（`/chat/sessions/{id}/runtime` 唯一定义点）。按意图持有后者。

## 已核对事实（补充开局三读）
- 上游 tag `--sort=-creatordate | head -1` = v1.8.0（2026-12-10 实测，无 v1.9.0）。
- `gh secret list` = 空 → nightly real-provider 未 armed → WP2 标 `sample_source=chaos`。
- open PR 仅 #2404（P1：lock/CHANGELOG/派生文件，与本波禁区一致）；issues 0。
- vendor `appendUsage`（session-manager.ts L1283）无形状校验、按引用存储 → 畸形标志 wire 级保留。
- vendor `Usage.cost`（ai/types.ts L501-513）：`totalFromProvider?: boolean`；combineUsage（usage-totals.ts L54）取 AND。
