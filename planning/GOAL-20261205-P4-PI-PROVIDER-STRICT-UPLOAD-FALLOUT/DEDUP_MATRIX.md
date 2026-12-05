# DEDUP_MATRIX — GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT

基线：origin/master `fdb208fb4`（2026-12-06 实测未前移）。

## 并行波次占用面核对

| 波次 | 占用面 | 本目标触碰？ | 冲突结论 |
|---|---|---|---|
| P1 | `app/api/**`、`migrations/**`、`CHANGELOG.md` | 否 | 零交集 |
| P2 | `frontend/**`、workflows | 否 | 零交集 |
| P3 | `atlas_jobs.py`、atlas 前端（open PR #2360 实测 diff 文件清单核对） | 否 | 零交集；P3 先合，本 PR rebase |
| P5 | `model_runtime/usage_ledger.py`、`pi_usage_ledger.py`、`pi_decision_assist_transport.py`、`pi_event_mapper.py`、`session_model_views.py` | 否 | 零交集 |

## 边界外触碰申报

| 文件 | 触碰理由 | 风险评估 |
|---|---|---|
| `app/services/chat/pi_rpc_client.py` | models.json `compat` 块合并 `strict_compat_overrides()`（provider strict 上送的唯一生产挂点） | pi_rpc_client 不在 P1/P2/P3/P5 任一占用清单；改动为单点函数调用（compat dict 字面量合并），不触碰 spawn 池/事件语义。P5 的 usage 文件不经过此代码路径。 |
| `.env.example` | 登记 `PI_PROVIDER_STRICT_TOOLS` 键（既有 PI_* 键同区惯例） | 纯文档性模板行，无代码消费冲突。 |
| `app/extensions/webgis-tools/strict-tool-manifest.json` | 生成文件重生成（本目标所有权清单内） | 无。 |

## ADR 编号

- 当前树内最大 0326；open PR #2360（P3）用 0327；本目标用 **0328**。若合并顺序导致 0327 先落，无冲突（编号不重复）；若 P3 改号，本 ADR 不受影响。

## 契约测试共享面

- `tests/unit/test_pi_native_surface.py`（本目标所有权）：WP2 注解后**前门白名单两工具不变**（query_local_poi / webgis_component_update 均为真实开放语义，本波不注解），长尾披露不锁数字 → 与既往波次无断言冲突。
- `tests/unit/test_strict_tool_manifest.py`：字节闸逻辑不变，仅 manifest 内容随重生成更新 —— 既有闸语义就是为本波次设计。
