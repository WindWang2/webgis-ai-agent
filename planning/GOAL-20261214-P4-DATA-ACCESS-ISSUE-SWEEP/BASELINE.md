# BASELINE — P4 数据访问分页与缓存一致性(2026-12-14)

- 基线:`origin/master 8e78987a1`(Merge PR #2438),实测 `git log --first-parent` 一致。
- worktree:`/home/kevin/projects/webgis/wt-20261214-p4`,分支 `zcode/p4-data-access-issue-sweep-20261214-8e78987a`。
- 依赖(构建节流):主仓 venv 有 fastapi 0.167.0 vs lock 0.168.0 漂移 → 按「无一 Lock 一致 venv 则装一次」在工作树新装 `.venv`(uv,Python 3.12.15,requirements-dev.txt -c requirements.lock,导入 faiss/fastapi/rasterio/pyproj 验证通过);frontend `pnpm install --frozen-lockfile` 一次(warm store,2s,vitest 4.1.12 可用)。
- master CI @8e78987a:CI/CD Pipeline run 49187163706 pending、contract run 49187163645 queued(15h+,不等);更早 #2439/#2440 的 run 被 cancel(被 #2438 的合并覆盖)。
- open PR:#2441(P1)、#2442(P3)——非本目标 issue,占用面不冲突;无 PR 关联本目标 11 个 issue。
- issue 实测(gh issue list):#2422–#2434 共 13 个全 open、无关闭、无 PR 关联;本目标 11 个 = #2422/#2423/#2424/#2425/#2426/#2427/#2430/#2431/#2432/#2433/#2434;P5 = #2428/#2429。正文行号与「已核对事实」一致(#2430 的 384–388、#2431 的 :811、#2432 的 185–197、#2433 的 244–248/294/296 均核对)。
- ADR 编号:docs/adr 现最大 0342(git grep 核对待 ADR 落盘前复核),本目标取 0343。

## 关键审计结论(2 个只读 subagent,详见 LEDGER 第 0 轮)

1. **契约现状**(subagent-1):QueryResult 未知总数的既定表示是 `None`(GeoPackage bbox 路径、FlatGeobuf truncated、WFS/STAC 本地余项均在用);`total_matching` schema 默认 0 是历史包袱,消费方 `materialization_service._honest_truncation` 把 `None or ==0` 都当 unknown。WFS/FlatGeobuf/STAC 走 `normalize_query_spec`,`raw_limit = ... or 100` → limit=0 变 100,legacy 本地适配器(local_file/GeoPackage)才会看到 limit=0。STAC 是 truncation 正确参照(远端口径先算 truncated、本地过滤后 matched 置 None + remote_scoped_matched 披露)。
2. **scale 内存**(subagent-2):`test_scale_300k_csv_bounded_memory_honest_counts` 走 **data_import** 路径(DataImportService → interpret_table),**与 local_file_adapter 不同源**(后者不支持 CSV)。#2438 已修量具基线,1840.2MB 是真实增量:活数据 ~343MB(rows 全量物化 +205MB、records 二代共存 +100MB、payload +30MB、pandas 惰性导入 +105MB)× 线程 arena/小对象 churn 放大 2–5x。档位 1200MB 不改。
