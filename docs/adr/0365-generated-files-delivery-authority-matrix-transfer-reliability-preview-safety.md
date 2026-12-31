# ADR-0365：生成文件交付全链路——9 权威覆盖矩阵、下载传输可靠性与预览安全闭合（#qa25 组 D/E/F）

**Date:** 2026-12-31
**Status:** 已实现（覆盖矩阵/显式截断/证据语义/传输可靠性与预览安全契约全部落地并带定向测试证据）
**Branch:** `zcode/a-20261230-b2494b95b`
**Baselines:** origin/master `b2494b95b` · 前置：ADR-0320（只读投影层）· ops 文档 `docs/features/generated-files-delivery-ops.md`

## Context

ADR-0320 建立生成文件只读投影层后的已知边界：atlas manifest（stem 含点号）投影未证、temporal 截断为 `len>=50` 启发式（假阳性）、下载链八路径无系统性契约面、票据 sig 的 access-log 泄漏面、损坏字节判定格式间不一致、二进制地理格式无预览语义。本 ADR 逐项闭合，零新 GC/删除通道、零新增 mutating 端点、零新依赖。

## 决策

### 1. 9 权威覆盖矩阵（组 D）

矩阵落 ops 文档（9 类 File ID kind × 生命周期推导 × 证据等级 × 授权链）。atlas manifest 边界闭合：`_EXPORT_NAME_RE` stem 字符族不含点号是台账边界（保持），manifest 的权威投影面 = `atlas:{job}:manifest` 成员行——目录行铸 legacy URL（owner sidecar 在场）、focused detail 供票据链（≤64MB 全量 sha256 证据），全链契约测试钉死（`tests/test_generated_files_qa25_closure.py`）。

### 2. temporal 显式截断标志（组 D3）

`len>=50` 启发式撤除：producer 层以 store 公开导出面（`media_root`/`owner_key`/`read_json`，均在 `__all__`）精确计数全部可读 job 状态，`总数 > 50` 才 truncated——恰好 50 个 job 不再假阳性；`meta.truncated_sources` 披露语义不变。探针失败退回窗口长度（不因探针故障谎报截断）。store 自身不改（temporal 线所有权边界，ops 文档注记同步撤除）。

### 3. 证据分级不升格（组 D4）

超 64MiB 预算：sha256=None（诚实未知）+ `attestation=stat_only`；version 锚退化 `size:{n}` 仍 fail-closed。无 producer 锚的 focused member：`verified_outcome=None` 严禁升格 match（契约测试锁定）；digest 锚在而字节替换 → `mismatch`（mint 前 409）。`corrupt` 不在 `DOWNLOADABLE_STATUSES`。

### 4. 下载传输可靠性（组 E）

- 八条路径契约面：登录/匿名铸发、Range/206/416/ETag（FileResponse 继承）、401 刷新回退、过期、owner rotate、跨主体重放、批包一次性兑换——既有测试矩阵复核全绿（versions 12 / journeys 11 / session 22）。
- typed 409/410 与一键重铸：字节身份变化 → typed 409（既有）；**过期票保持 404 fail-closed**（#2311/J3 对抗矩阵钉死的安全姿态——410 会泄漏票据状态；见 DECISIONS）。前端面板：409/410 → typed 通知 + 一键重铸按钮（重新铸票，TTL/签名域不变），i18n zh/en 文案。
- sig 零日志：`TransportQueryFilter`（uvicorn access/error 整段剥 query）+ 契约测试钉住 `/files/download`/`batch-download` 的 sig/binding 永不出现在渲染日志。
- 批量收取：逐项授权/去重/typed skip 契约复核（2GiB/1GiB/50 帽与一次性语义不变）。

### 5. 预览安全（组 F）

- `INLINE_MEDIA_TYPES` 仅位图族（png/jpeg/apng/gif）；svg/html 恒 attachment——mint `inline_downgraded` typed 披露 + 兑换头 `attachment; nosniff; CSP sandbox` 契约测试。
- 损坏字节 typed：GeoJSON/manifest 解析失败 → `parse=failed` + 截断文本回退；超预算 → `skipped_budget`；零 warning 升格 ok/ready（F355 不变式推广）。
- 二进制地理格式（gpkg/tiff/flatgeobuf/parquet）：无 preview kind → typed 仅下载（content=None），零新依赖。
- Agent 工具面新增 `check_download_eligibility`（refs-only）：下载资格/阻断原因/verified_outcome/逐权威保留语义——不返回 URL/票据/路径/字节；工具名完整性测试零新增失败。

### 6. 表达治理审计（迁移 0133）

加性单表 `product_expression_audit`（append-only）：密度 opt-in 跳过、聚类语义压制热图、浮层闭合事件由 `webgis_map_product` 组装链 best-effort 写入（失败不阻断组装）。SQLite 启动水位按 F210 纪律上抬至 0133（钉子测试同步更新）。upgrade/downgrade 实跑 + `alembic heads` 单头。

## 后果

- 9 权威的投影/证据/授权语义全部有契约测试锚；边界注记撤陈更新。
- 下载故障的用户恢复路径闭合（typed + 一键重铸）；sig 日志面零泄漏。
- 预览面格式矩阵显式（可预览集/仅下载集）；损坏字节判定格式间一致。
- 零新端点/零新依赖/零 GC 通道——ownership.json 无需新登记。

## 证据

`tests/test_generated_files_qa25_closure.py`（14 passed：D2/D3/D4/D5/F1/F2/F3）、`tests/test_generated_files_*` 全量 73 passed（零回归）、`tests/test_root_logging_installed.py` 17 passed（sig 脱敏）、`tests/test_generated_files_tools.py` 5 passed（F4 refs-only）、迁移实跑输出（upgrade/downgrade/heads 单头）、面板测试 13 passed（重铸闭环）。
