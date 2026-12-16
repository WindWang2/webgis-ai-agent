# REVIEW — GOAL-20261214-P3-SHARD-RESIDUAL-TAIL

- Reviewer：独立只读 subagent（Explore；与实现者不同上下文，未共享中间状态；只返回结论不落盘）。
- 范围：`git diff origin/master...HEAD`（工作树全量，11 个已跟踪文件 + planning/ 新目录）对照任务书验收清单与边界。
- 结论：**ACCEPT**（P0 ×0 / P1 ×0 / P2 ×0 / P3 ×4）。

## 逐项核验（无发现项）

- **A 响应形状**：路由响应模型逐字段对照构造点与 DB 列可空性（`actor`/`title`/`status` 不可空且写入侧 `str(actor or "")` 兜底；`batch_job_id` Optional[int] = nullable BigInteger）；构造 dict 键集与模型键集精确一致（无额外键丢弃）；`object` 字段在 pydantic 2.14.4 下等价 Any（openapi `"items": {}`）；测试钉死值 `approval == {"approval_status": "draft", "events": []}` 序列化一致。JSON 输出逐键不变。
- **B 字体度量**：无递归；完全覆盖文本仍走未改动的打包快路径（golden 宽度零回归）；字距仍逐字素；多候选 CJK 目录只放宽可用性（首存在者生效，本机首候选不变）。
- **C codec probe 消费方**：仅 `probe_capabilities`（`video.get("formats") or {}` 双态兼容）与 test_jobs（只断言 `deployment_enabled`/`ffmpeg` 值域）——三条返回形状均满足；全仓无 `codecs` 键消费方。
- **D 测试口径**：比值断言仍守住原退化面（特性数二次化 → 比值爆；环数超帽 → `rings_skipped_over_cap == 0`）；5.5MB = CI 观测 + ~21% 余量、理由在注释；`retained ≤ 5` 主守卫原样。
- **E 边界**：diff 恰为 11 个文件；P1/P2/P4/P5 占用文件零接触；无 Schemathesis 测试改动；`requirements.lock` 不在 diff；零新增 skip/xfail，仅两处任务书授权的口径改动（比值 + 阈值）。
- **F 红灯清单自洽**：分片 3/4/5/14/7/19 = 52；逐分片归属列合计 9/39/4；WP 拆分与逐行一致；残余描述与失败文本一致。
- **G 债务**：`rg "dict[str, Any]|Dict[str, Any]"` 三文件 0 命中；`_atomic_write` 静默清理链已改披露后 re-raise。
- **H planning 文档**：无三斜杠字面（见 P3-1）。

## P3 备注（4 条，无需修复的行动项）

1. DECISIONS.md:29 在 review 开始时含禁写字面，review 期间已同步改为转述——终态提交保持转述形态即可（已满足）。
2. `_grapheme_advance_pt` 与 `_advance_em` 的两处有意差异（无 keycap 早退、单码位缺字借兜底真实 advance）只影响非默认字体或门控失配文本，被未改动的 t33/t08 钉定。
3. `measure_text_pt` 覆盖门控每次调用 O(n) 扫码位（`_font_metrics` lru_cache 背书、无递归），可接受。
4. 观察项：`YearbookEventView.actor: str` 依赖写入侧非空保证（当前两处写入均兜底）——后续新增事件写入方需维持该约定（登记于本文件即可）。
