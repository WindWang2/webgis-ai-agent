# REVIEW — 独立对抗审查与清偿

Reviewer：独立只读 adversarial review subagent（agent `6e093845`，与实现分离）；复审：同一 reviewer 对修复后的工作树做 follow-up 验证。

## 初审结论

- Verdict：**No P0**；P1 ×1 / P2 ×2 / P3 ×4。
- 初审要求：P1 与 TypedDict P2 必须在 PR 前修复；freshness P2 可修；其余作为残余披露。

## 发现与清偿

| 级别 | 发现 | 清偿 | 验证 |
|---|---|---|---|
| P1 | WP2 `explicit_tool_intent` 过宽：描述中的泛用英文词（data/list/compute 等）会被当成显式工具标识，英文 query 可重新消耗密集面 reserve | `_explicit_tool_identifier_hit` 只接受 query token 精确等于工具名；描述技术词 `_explicit_match_count` 继续只服务既有 rank，不授权激活 | `test_generic_english_description_tokens_do_not_activate`；复审确认 FIXED |
| P2 | `MergeSourceReport` TypedDict 未声明 WP4 三个新键 | 补 `artifacts_skipped_conflicts` / `artifacts_failed` / `artifacts_failure_counts` | ruff 通过；复审确认 FIXED |
| P2 | 索引 freshness 只看 size，同字节重写可误用旧索引 | freshness 升级为 `(size, mtime_ns)`；扫描时同一 fd `os.fstat` 取 mtime | `test_same_size_rewrite_invalidates_index_via_mtime`；复审确认 FIXED |
| P3 | `idx_entries_fork_source` 建了但未使用 | 新增 `indexed_fork_merge_entries`，热路径 SQL `WHERE session_id=? AND fork_merge_source=?`；rebuild fallback 同集合过滤 | `test_fork_merge_entries_use_source_projection_and_reuse_index`；复审确认 |
| P3 | artifact merge 整体 IO/异常返回空报告，无法与「无产物」区分 | 保留既有 never-raise 纪律；不作为三类血缘事实失败伪造分型，PR_BODY 残余披露 | 未改语义 |
| P3 | WP1 只覆盖 schema 顶层参数描述，嵌套对象字段描述仍是同类旁路残余 | 顶层参数口径与任务书一致；嵌套对象形状说明作为残余披露，不扩大本波 schema 遍历语义 | PR_BODY 残余披露 |
| P3 | `--json` 无 flag 时会输出两段 JSON 文档 | 保留显式 `--report --json` / `--check --json` 为机器消费口径；无 flag 默认面向人工验收输出文本 | PR_BODY 残余披露 |
| P3 | stat→SELECT 微秒级 TOCTOU 与粗 mtime 粒度残余 | append-only 正常路径由 size 保证；同字节重写已收紧。残余不阻断 | PR_BODY 残余披露 |

## 复审结论

同一 reviewer 复审：**P1 与两个 P2 均已修复，无新增 P0/P1**。因此本波终态为：**独立 review 无未处理 P0/P1**。

## 边界复核（主 agent 实测）

- `git diff --name-only origin/master...HEAD` 不含 `index.mjs`、`pi_turn_closing*`、`pi_post_dispatch.py`、`prompt.py`、`context_assembly/**`、`python_exec`、评估文件、`CHANGELOG.md`、结构性能基线值文件。
- `vendor/pi` gitlink 无 diff，仍为 `867444aa6` / v1.8.0；`scripts/build-vendor-pi.sh` 无 diff。
- 矩阵 diff 实测只落在 C20 行与新增 §4.14。
- ruff 全目标唯一失败是干净 master 同口径复现的 `tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001；该文件属 P3/python_exec 禁改面，按 DECISIONS D9 不越界修复。
