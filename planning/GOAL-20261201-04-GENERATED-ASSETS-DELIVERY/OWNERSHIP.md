# OWNERSHIP — 本线主权与共享边界

## 本线主权（可改）

- `app/services/generated_files/`（catalog/detail/tickets/batch/preview/evidence/media_types + 新增 producer adapter 模块）
- `app/api/routes/generated_files.py`（v2 端点扩展，additive）
- `app/schemas/generated_files_schema.py`（additive 字段/模型）
- `app/schemas/chat_schema.py`（GeneratedFileItem 仅 additive 可选字段）
- `app/tools/generated_files_tools.py`（Agent refs-only 工具族扩展）
- `frontend/components/chat/generated-files-panel.tsx` + `frontend/lib/api/generated-files.ts`
- `frontend/components/sidebar/project/artifact-center.tsx`（目录/版本/成员展示扩展）
- i18n：`frontend/messages/{zh-CN,en-US}/generatedFiles.json`（key 集合一致）
- 测试：`tests/test_generated_files_*.py`、`tests/test_session_generated_files.py`、E2E journey
- OpenAPI/字段契约快照（仓内生成器再生）
- `docs/` 帮助/契约文档

## 共享文件（最小 append/接线，先查 concurrent diff）

- `app/main.py`（router include —— 已存在，不新增）
- `app/tools/__init__.py`（注册表项 —— 已存在）
- OpenAPI 快照 / api-docs（生成器再生）
- 无 DB migration（纯投影设计；若确需加性迁移按 A3 纪律单头）

## 回避（其他线主权）

- #2314 属性表全文件集（见 DEDUP_MATRIX.md avoid-list）
- producer 内部计算/渲染/批次编排逻辑（atlas executor、temporal runner、batch production —— 只读消费其权威）
- print-layout（#2315 制图线）、Pi host（01 线）、工程包（#2293 exchange）
- `vendor/pi`（pin 不动）
- 其他线 worktree / 分支（只读自己的 worktree）
