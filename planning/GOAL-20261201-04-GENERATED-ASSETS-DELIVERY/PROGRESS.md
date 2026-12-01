# PROGRESS

## 2026-12-01

- A1 基线完成：origin/master=bdda4a03c、worktree+branch 创建、vendor/pi pin 初始化、
  uv venv（3.12）依赖安装（requirements.lock 与 dev pypdf 冲突 → requirements.txt 全新解析）。
- 基线测试：generated-files 四文件 29 passed（与 #2311 报告一致）。
- 核心层 recon 完成（detail/catalog/tickets/batch/preview/evidence/schema/routes/tools 逐文件读）。
- 前端 recon（agent）完成：panel/artifact-center/api-client/authenticated-download/j52 journey/
  i18n（chat.json generatedFiles 键）/设计系统（in-house shared primitives）。关键事实：
  - 前端只调 v1 列表端点；v2 cursor/detail/preview 零调用（扩展面）。
  - E2E 实际编号 j52-generated-files.journey.ts（goal 中 j31 有误；j31 是 cube-live-window）。
  - GeneratedFile.source 前端 union 含 'chat'；新 source 需补 i18n label + SOURCE_ICONS。
- 本机 encoder：ffmpeg n9.1 + PIL 13.0 → temporal media 真实生产可行。
- 契约再生机制：`API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py`；
  快照 `tests/quality/snapshots/api_contract_fields.json`。

## 待办（按 PLAN 顺序）

- [ ] agent A 生产者 recon（atlas/temporal/batch/registry/revision/lifecycle/promotion）
- [ ] WP01 清单 + WP02 adapter 实现
