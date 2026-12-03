# OWNERSHIP — 本线写范围（01 线唯一主责）

## 本线独占（将修改）

| 文件/区域 | 变更性质 |
|---|---|
| `app/lib/gis/runtime_manifest.py` | 加性：`refresh_runtime_manifest_if_anchored()`、`_project_tool` 增 descriptor_fingerprint、MANIFEST_VERSION 4→5、有界 transition ring |
| `app/tools/skills.py` | `load_skills` 末尾 best-effort anchored refresh（单点） |
| `app/tools/skill_surface_refresh.py` | 报告升级：真实 per-worker 代际状态（pending/up_to_date/unknown/blocked） |
| `app/services/chat/pi_capability_epoch.py` | **新建**：闭词表状态 + worker/pool 投影 + 有界 transition ring（只读投影，非第二事实源） |
| `app/api/routes/metrics.py` | digest 加 `pi_capability_epoch` 段（additive，缺席不破坏） |
| `app/api/routes/session_model_views.py` + `app/schemas/session_context_views_schema.py` | runtime 响应加 `capability_epoch` 有界块（extra=allow 模型，additive） |
| `app/api/routes/config.py` | 技能上传/刷新响应加 epoch 证据字段（additive） |
| `app/services/workflow_runtime/registry.py` | 最小 `deprecate()` 方法（append-only，复用 PKG_DEPRECATED 词表） |
| `app/services/model_authoring/service.py` + `app/tools/model_authoring_tools.py` | deprecate 服务入口 + `webgis_model_deprecate` 工具（对齐 publish 模式） |
| `app/services/chat/pi_tool_spec.py` | 仅在需要时 minor（期望零改） |
| `scripts/pi_doctor.py` | facts 增 expected surface generation（若成本可控） |
| 测试 | `tests/unit/test_pi_capability_epoch*.py`、`test_pi_surface_refresh.py` 增补、`tests/integration/test_pi_*epoch*`、`tests/unit/workflow_runtime/` 增补、前端 vitest |
| 前端 | `frontend/components/chat/session-model-selector.tsx`（最小状态徽标）或 `ops/system-health-panel.tsx`（admin 卡片，实现时取最小侵入者）；`frontend/messages/{zh-CN,en-US}/` 成对新增键 |
| 文档 | `docs/agent-runtime/tool-surface.md`（代际 runbook 节）、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（2026-11-30 复核注）、`docs/api-docs.md`（生成区再生成） |

## 共享文件（append-only / 最小接线纪律）

- `app/tools/__init__.py`：不动（load_skills 调用已在 init 内，刷新由 load_skills 单点负责）。
- OpenAPI 快照与 api-docs 生成区：由生成器再生成，不手改。
- 不动：`agent_pi_bridge.py` 回收骨架（除非测试暴露真实缺陷——预计零改）、chat-tab.tsx（必要时单行插槽）、`frontend/lib/api/chat.ts` SSE union（无新 SSE 事件则不动）。

## 其他线边界（只读消费）

- 02（generated-files/下载/成果 UI）、03（属性表/字段）、04（print-layout）、05（批量父层）：零接触。
- 对 #2300-#2310 已合内容零回滚；遇共享文件冲突保双方已验证内容。
