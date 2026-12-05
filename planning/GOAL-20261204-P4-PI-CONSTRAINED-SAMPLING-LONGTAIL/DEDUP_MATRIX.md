# DEDUP_MATRIX — GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL

| 对象 | 状态 | 重叠核查 | 处置 |
|---|---|---|---|
| #2354（support-transform，open） | open，39 文件 | 占 `app/tools/__init__.py`、`app/tools/support_transform_tools.py`、`app/lib/gis/algorithms/interpolation.py`、`app/lib/gis/method_references.py` | 本波 0 接触（`git status` 核实）；分桶时 4 文件排除 |
| #2355（p2 图集网格分幅，open） | open | P2 面在 frontend/atlas_batch/矩阵 QA 门 | 无文件级交集 |
| #2356（p1 门禁回绿，open） | open | 触 docs/api-docs、endpoint-scope-matrix、CHANGELOG、README、既有 ADR 重编号（占 0320–0322） | 本波不动这些文件；ADR 编号取 0325（占用则顺延——实测 0325 空闲，`ls docs/adr` 核实） |
| P5 vendor pin v1.8.0（**PR 未开**） | 未开工 | 预留 `index.mjs` import/register 区 ≤5 行 + manifest 再生成权 | 本波 index.mjs 只动 loadStrictCleanSet helper + factory 1 行 + 循环 3 行，import 区 0 改动；合并顺序：本 PR 先合，P5 拥有下一次 manifest 再生成（其 CI 闸①强制） |
| P5 已合并工作（#2350：strict 第一波） | merged | 谓词/别名库/前门白名单/pi_doctor strict_ratio 都是其产物 | 本波纯增量：新别名追加、白名单不动、`test_strict_hygiene_longtail_disclosure` 的 `any(bare)` 断言在剩余族仍有 bare 的现状下继续成立（实测通过，无需改） |
| ADR 编号 | 0325 | `ls docs/adr | grep 032` 仅 0318 | 已写 `docs/adr/0325-pi-constrained-sampling-opt-in-and-longtail-annotations.md` |
| quality-manifest / QUALITY_MANIFEST.md | master 上 committed-manifest 闸**已红**（干净树 stash 对照：test_committed_manifest_is_current 在 origin/master 同样失败） | 本波工具编辑会合法改变其指纹，但该闸 master 既有红 | 不扩大范围：不提交再生成的 quality-manifest.json/QUALITY_MANIFEST.md（归属 P1 门禁回绿）；只提交本波必需的 generated-artifacts.json 登记 |
| data_fabric optimizer/security 29 失败 + ingest typed_payload 1 失败 | master 既有 | 干净树 stash 对照逐个复现 | 非本波回归，PR body 如实记录 |
