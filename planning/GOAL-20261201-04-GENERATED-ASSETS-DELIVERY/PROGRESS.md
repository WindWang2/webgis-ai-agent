# PROGRESS（goal-loop 账本）

- 轮次口径：每轮 = 一个可验证检查点（测试命令/退出码）。

## 2026-12-01

1. **A1 基线** ✅：origin/master=bdda4a03c、worktree+branch、vendor/pi pin fb0fe823、
   uv venv 3.12（requirements.txt 解析 + pyarrow）、基线 29 passed。
2. **核心 recon** ✅：detail/catalog/tickets/batch/preview/evidence/schema/routes/tools 逐文件；
   前端 recon（panel/artifact-center/api client/j52/i18n）；生产者 recon（atlas/temporal/batch/
   publication/series/exchange）。
3. **WP03+WP04** ✅（commit 1d4dc3d01）：版本锚签名段 + 兑换 owner 权威复核；
   `pytest tests/test_generated_files_versions.py` 10 passed；全套 39 passed。
4. **WP02** ✅（commit 3499e6db9）：atlas/temporal/batch adapters + 目录接线 + 子帽披露；
   56-test 面中 producers 8 passed。
5. **WP05+WP06** ✅（commit 28c03642d）：组展开收取/ZIP manifest 版本/去重 + manifest 预览；
   组 ZIP stdlib 对账通过。
6. **WP08 前端** ✅（commit 82711ed64）：组展开/成员下载/版本/i18n；vitest 45 passed；
   eslint 0。
7. **WP07+WP10** ✅（commit ccad867ed）：项目范围 atlas/batch 行 + 混合源 10k 规模/结构测试；
   scale 7 passed。
8. **WP11** ✅（commit 12c037427）：ADR-0314 + watermark 314 + 快照再生（0 breaking）+
   ops 文档；field/api-compat 20 passed。
9. **WP09 E2E** ✅（commit 4f2130fb9）：j52 扩展（组展开/版本 r2/失败成员/选择性收取/
   ticket-only 铸票）；playwright 1 passed。
10. **杂项** ✅（commit d98619971）：ruff 0；WP01 清单/TESTS 矩阵；mypy 白名单门禁仅
    基线 tenancy.py 1 error（非本线）。
11. **R1 独立审查**（进行中）：全 diff 只读审查 + 7 个对抗问题。
12. 待办：R1 修复 → R2 复核 → 最终全量门禁 → PR。

## 基线遗留（复现记录，按纪律不修）

- `test_adr_numbers_are_unique` 0313 撞号（master 双文件）。
- `test_all_json_endpoints_have_response_model`（print-layout/publications/cube-window/
  diagram-symbols 缺 response_model）。
- `test_pdf_export_auth_before_rendering[*-vector-pdf]`（stub 缺 constraint_layout；
  #2311 worktree 同命令复现）。
- 前端 `typecheck` j28（#2314 修复面）。
- mypy `app/core/tenancy.py:149`（当前 master；#2311 旧基线下绿）。
- `requirements.lock` pypdf 冲突（#2310 后未再生）。
