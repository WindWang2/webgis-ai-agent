# REVIEW — P3 Python 执行工作台 v2

> 独立只读 review 记录（实现者自审 + subagent 对抗 review）。

## 实现者自审（已清偿）

| 编号 | 严重度 | 问题 | 修复 | 证据 |
|---|---|---|---|---|
| SELF-1 | P1 | executor 延迟导入漏写导致 `_drain_session` NameError | 函数内延迟 import run_store（runs↔executor 环） | `test_runs_async.py` 8 用例 |
| SELF-2 | P1 | cancel 轮询复用 identity map 的 running 快照，永远看不到执行体 cancelled → 409 | 改 `select(PythonExecRun.status)` 列选择绕过 identity map | `test_runs_interrupt.py` 7 用例 |
| SELF-3 | P1 | 取消与自然完成竞态时把 succeeded/failed/timeout 误报 cancelled | 只认 `cancelled`；其他终态返回 already_finished → 409 | `test_cancel_racing_natural_completion_returns_409` |
| SELF-4 | P1 | `compile_fingerprint` 直接吃 dict（属性访问崩溃）；AsyncSession 被丢进 to_thread 调同步 ORM | 先转 WorkflowStepSpec；路由改同步 get_db；同步 Session 同线程 save | `test_save_flow_builds_workflow_specs_and_fingerprint` |
| SELF-5 | P1 | Notebook HTTP 面缺 2 MiB 帽（纯函数有帽但请求体先解析） | 路由序列化测字节 + typed 413 | `test_notebook_import_route_rejects_oversized_payload` |
| SELF-6 | P2 | 前端 queued 状态映射缺项 / 缓存 kind 展开重复 | 补三张 closed-map + `{...c, kind: c.kind ?? 'code'}` | `pnpm run typecheck` 退出码 0 |
| SELF-7 | P2 | j83 漏 sendChat / filechooser / mock 行切分 / 路由注册顺序 | 补齐真实对话链路与真往返；bootstrap 先于专用路由 | Playwright j83 passed (8.3s) |
| SELF-8 | P2 | ruff 6 条（5 新增 + 1 v1 测试 naive datetime） | 全部清理 | `ruff check app/ tests/ main.py manage.py` All checks passed |
| SELF-9 | P1 | 异步 detail 缺 RESULT/预览图，异步输出弱于同步 | 0123 增 result_data/result_images JSON 列；detail/轮询同形 | `test_async_detail_preserves_structured_result_and_preview_images` |
| SELF-10 | P1 | 队列填充竞态漏 QueueFullError → 500 + 孤儿 queued 行 | 统一翻译 RunBusyError→409，未受理行立即 failed | `test_enqueue_race_is_typed_409_not_500` |
| SELF-11 | P1 | 状态内省 isinstance 放行用户子类，可能调用自定义 __len__ | 改精确内置类型；真实沙箱反例 | `test_state_introspection_never_calls_user_len` |
| SELF-12 | P2 | Notebook 导出缺 2 MiB 响应帽 | 导出序列化测字节 + typed 413 | `test_notebook_export_route_rejects_oversized_result` |
| SELF-13 | P2 | 全量 i18n 棘轮：asyncToggle 缺键 + 动态 status 模板键 | 补双语键；复用 run-status 静态 closed-map | `key-completeness.test.ts` 12/12 |

## 独立 subagent review

- Reviewer：general-purpose 独立对抗 reviewer（只读，100 tool uses）；初结论 FIX-FIRST，P0=0 / P1=10 / P2=7 / P3=1。
- 正向核对：迁移单 head 0123、新 mutating 端点 auth、PUBLIC_MUTATING_ALLOWLIST 未改、i18n zh/en 同键集、sync/async union 未串形。

### P1 清偿

| 编号 | 问题 | 修复 | 证据 |
|---|---|---|---|
| P1-1 | popleft→claim 间隙被 orphan sweep 误杀 | `_INFLIGHT` 认领中白名单 + `tracked_run_ids` | `test_sweep_keeps_inflight_claimed_row` |
| P1-2 | 并发异步 POST 不保证 FIFO | 会话 `_SUBMIT_LOCKS` 提交临界区 | `test_concurrent_async_submissions_follow_submission_lock_order` |
| P1-3 | queued cancel 与 claim 竞态假 409 | 翻转零行后重读并进入 running 取消分支 | `test_queued_cancel_claim_race_falls_through_to_running_cancel` |
| P1-4 | 注册/锁等待边界取消后仍写副作用 | 同步先 register 再让行可见；runner 拿锁后/save_as/staging/spawn 前检查取消 | `test_cancel_before_lock_side_effects_performs_no_writes` |
| P1-5 | UNREAPED/fallback/best-effort 响应不诚实 | 独立 reason_code + DB error_code + 文案 | `test_cancel_unreaped_boundary_persists_typed_code` / fallback 测试 |
| P1-6 | setsid 逃逸后代未被终止/复核 | Linux /proc 后代快照 + 逐个补杀 + 回收复核 | 真实沙箱取消用例断言 escaped child 消失 |
| P1-7 | 重启后 running 行永久 busy | `lease_until` 租约 + 读/列表/提交路径清扫 | `test_stale_running_lease_is_recovered_and_active_row_is_protected` |
| P1-8 | getsizeof/metaclass/非字符串 key 执行用户代码 | 精确内置类型才取大小；type.__getattribute__ 绕过 metaclass；严格 str key | 真实沙箱状态安全用例（len/sizeof/meta/non-string key） |
| P1-9 | >64 步静默截断 | typed `WORKFLOW_TOO_MANY_STEPS` 拒绝 | `test_more_than_64_code_cells_is_typed_rejected` |
| P1-10 | input_bindings 展开为 execute_python 未知参数 | 变量绑定移入 `input_roles` 元数据，运行期 input_bindings={} | `test_generated_dependency_metadata_does_not_pollute_runtime_tool_args` |

### P2/P3 处置

- 已修：Notebook 大单元格 typed 拒绝、异步轮询预算 1200s、瞬时 GET 重试、取消 queued payload 释放队列帽、missing_packages 只信公开错误（P3）。
- 保留为后续 P2（不改本波工具契约/前端缓存架构）：异步 staged_inputs/created_files/modified_files 投影、异步脚本指纹执行时复核、同步模式取消按钮 UX、tab 重挂恢复在途轮询。
- 复-review（第 2 轮）：P0=0 / P1=5 / P2=8 / P3=0；10 条初评 P1 中 7 条完全闭合，#2/#6/#8 部分闭合，并发现 1 条新 P1。
- 第 2 轮 P1 清偿：
  - dispatcher 空队列删除竞态 → `remove_queued` 保留 deque + finally 身份校验/接力；`test_cancel_last_queued_then_new_submit_is_not_dropped`；
  - sync/async 提交临界区 → 同步路径复用 `_SUBMIT_LOCKS`；`test_sync_and_async_submission_share_critical_section`；
  - finalize 前注销取消句柄 → 外层 finally 保持到终态落库；`test_cancel_during_sync_finalize_cannot_overwrite_success`；
  - /proc 只扫主线程 → 全线程 children 快照；真实沙箱改工作线程 setsid；ADR 明确 best-effort containment 边界（强 cgroup 隔离不在本波）；
  - isinstance 触发 `__class__` → 改 `type(value) is type(sys)` + sys.modules/stdlib 精确容器；真实沙箱 `CLASS_HOOK_CALLED` 反例。
- 第 2 轮 P2 顺修：Notebook 纯函数导出单元/字节帽、missing_packages 要求结构化 `error_type=ModuleNotFoundError`、并发 cancel reason 映射、`_SUBMIT_LOCKS` 弱引用清理。
- 最终复-review：**ACCEPT，P0=0 / P1=0**。唯一非阻塞 P2 测试债（EvilEq raise 被吞）已改为工作区标记文件副作用并断言不存在；对应真实沙箱用例通过。

## 结论

**ACCEPT — P0=0 / P1=0，无未处理 P0/P1。** 保留 P2 边界已在 ADR-0348 与本文件披露。
