# BASELINE — GOAL-20261201-04 GENERATED-ASSETS-DELIVERY

- 基线 SHA：`origin/master = bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`（含 #2311/#2312/#2313/#2315 merge）
- Pi pin：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，vendor 不改动）
- 分支：`zcode/goal-generated-assets-delivery-20261201-20261201T162629Z`
- worktree：`/home/kevin/projects/webgis/webgis-generated-assets-delivery-20261201T162629Z`
- 远端：`https://github.com/WindWang2/webgis-ai-agent.git`（默认分支 master，已核实）
- 环境事实：uv venv（python 3.12）；`requirements.lock` 与 `requirements-dev.txt` 的 pypdf 冲突
  （#2310 后 lock 仍是 7.1.1）→ 本地按 `requirements.txt` 全新解析安装（contract.yml 注释认可的后备路径）。
  基线测试 `pytest tests/test_session_generated_files.py tests/test_generated_files_journeys.py
  tests/test_generated_files_tools.py tests/test_generated_files_scale.py -q --no-cov` = **29 passed**（与 #2311 报告一致）。

## 开放 PR（排重面，2026-12-01 快照）

- #2314（open）03｜属性表 workbench — 文件集见 DEDUP_MATRIX.md；本线全部回避其文件（尤其
  `frontend/components/table/*`、`frontend/components/data-delivery/delivery-dialog.tsx`、j53 journey）。
- #2311（merged 2026-12-01）02｜生成文件目录生命周期 —— 本线的直接基座（非重做对象）。
- #2312/#2313/#2315（merged 2026-12-01）批量分析 / Pi 能力代际 / 制图直接交互 —— 只读消费其成果 ref。

## #2311 已交付（深化基础，不重建）

file:symbol 权威（detail.py / catalog.py 等）：
- `app/services/generated_files/detail.py:51` `parse_file_id` 白名单 = `ref|report|delivery|georef|brief`
  （无 atlas/temporal/batch —— WP02 的接入面）。
- `detail.py:699` `resolve_file_detail`：`authorized_session` 票据能力路径（s: 绑定 → 资源归属断言）。
- `app/services/generated_files/catalog.py:465` `list_session_files` 聚合五源；
  `catalog.py:49` `_MAX_PER_SOURCE=2000`、`catalog.py:54` `_MAX_PENDING_DELIVERIES=100` 子帽；
  `catalog.py:97` `paginate` keyset cursor。
- `app/services/generated_files/tickets.py:31` HMAC 域 `webgis:download-ticket:v1`，
  TTL 600s（60–3600），签名输入 `{file_id}|{disposition}|{binding}|{exp}`（长度前缀加固）。
  **无版本/字节身份 claim**（WP03 缺口）；`s:{digest}:{sid}` 的 digest 在兑换时不复核
  （owner rotate 残留 —— WP04 缺口，#2311 正文已披露）。
- `app/api/routes/generated_files.py:109/183/286/375/416/455`：v2 目录 / detail / 铸票 / 兑换 /
  批量收取 / 整包下载 / 预览 / 项目范围目录。
- `app/services/generated_files/batch.py:36-40`：2GiB 总帽 / 1GiB 成员帽 / 2 并发；
  `routes/generated_files.py:355` 进程内整包登记（帽 8 / TTL 30min / 一次性兑换）。
- `app/services/generated_files/preview.py`：bounded text/geojson 画像 + inline 白名单（64MiB 预算）。
- `app/services/generated_files/evidence.py:31` `deep_verify`（64MiB 预算 + (path,mtime,size) LRU 缓存）。
- `app/tools/generated_files_tools.py`：`list_generated_files` / `get_generated_file` /
  `check_batch_collection`（refs-only）。
- 旧端点 `app/services/session_generated_files.py`（#2289，字节兼容面）。
- E2E：`frontend/e2e/journeys/j31-generated-files.journey.ts`（#2311 实际编号；j52 编号待复核）。

## #2311 明示残留（本线主权内深化）

1. atlas manifest 因 stem 含点号未接 lineage/file-id（正文明示）。
2. 时序动画沿用任务中心分发，未接目录（正文明示）。
3. 匿名票据 TTL 内可重放（同级披露）；owner rotate 后未过期票据仍可兑换（WP04）。
4. `_MAX_PER_SOURCE=2000` 子帽可能造成 total_estimate 误导（WP02）。
5. 票据无 revision 绑定：同 file_id 字节变化后旧票继续出**当前**字节（WP03）。
