# PR 正文草稿 · feat(geocompute): exact partition semantics and evidence-driven incremental reuse (GOAL-20261128-05)

## 用户旅程
1. **Pi/Agent**：`execute_execution_plan` 工具提交含 `partition` 声明的节点 → 算子契约静态裁决（不可证明 → typed `PARTITION_UNSUPPORTED`，或 `fallback_full: true` 显式回退全量 + 证据）→ 可证明算子空间 fan-out → 返回**有界证据**（tiles/实际 reused/recomputed/偏斜/回退原因），绝无载荷内联。
2. **REST**：`POST /api/v1/geocompute/plans/validate` 先行校验分区资格（422 + `data.details.reason`）；`POST /plans/execute` 真实执行，run 证据 `output_summary` 携带 `partition_tiles / partition_reused_tiles / partition_recomputed_tiles / partition_pre_skew_ratio / partition_fallback_reason`。
3. **增量更新**：同会话重跑仅输入局部变化的分区节点 → 未受影响 tile 命中缓存（checksum/ref 双验证）→ 合并 oracle 仍全量执行 → 增量结果 ≡ 全量（J4 实测 3/4 tile 复用）。

## 基线与上游裁决
- 基线 `origin/master = c8d27ebb2`（#2290–#2294 integration）；V8 Phase D 分区（ADR-0133 §4）既有 fan-out/合并/节点级复用全部复用，未建第二 runtime/registry/store。
- 排重：open PR 仅 #2295（他线）；并行 20261128 分支 geocompute 零重叠（overlap.md）。

## 实现清单（文件 → 变更）
- `app/services/geocompute/partition_contract.py`（新）：每算子等价类契约（ELEMENTWISE / NEIGHBORHOOD / GLOBAL_SECONDARY / GLOBAL）+ `fallback_full` 显式回退政策 + 输出身份政策（派生输出 id = 位置 artifact）。
- `partitioning.py`：半开 owner cell（边界确定性、判定局部化）；owner-only 切片/合并（**真实重复要素保留**——旧内容指纹去重塌缩缺陷拆除）；`estimate_partition_skew`（派发前）。
- `ops.py`：主输入按 `node.inputs[0]` owner 切片（worker payloads 按 src 排序，dict 顺序不可信）；clip/overlay 第二输入**整域**传入（halo 残缺 mask 是 P0）；双输入 raster_calculator 同窗裁剪 B（此前被丢弃 = 静默错误结果，P0）。
- `partition_cache.py`（新）+ `reuse_index.py`：tile 级缓存复用 `geocompute_node_results` 表，`pt` 命名空间隔离，内容绑定 tile 指纹（vector 切片 canonical fp / raster 文件 sha256+窗口），命名空间分桶 LRU（tile 256/owner，不挤占节点 64/owner）。
- `executor.py`：契约门 + fallback 委托 + tile 缓存 lookup/record + 回执；栅格 A/B 对齐硬门（`PARTITION_INPUT_MISALIGNED`）；重切接受准则 = 峰值负载下降；派发失败原因透出。
- `graph.py`：分区资格**校验期**静态门（PLAN_INVALID[PARTITION_UNSUPPORTED]；fallback_full 放行）。
- `api.py`/`routes`/`schema`/`tools`：partition 字段三入口接线（此前被静默丢弃）。

## 测试命令与退出码（2026-11-28 实测）
| 套件 | 命令（worktree 内） | 结果 |
|---|---|---|
| 本线核心 | `pytest tests/unit/test_geocompute_v8_partition.py tests/unit/test_partition_exact_semantics.py tests/unit/test_partition_entries.py -q -p no:cacheprovider --no-cov` | **56 passed**（exit 0；终态计数，含 R0/R1 审查修复回归） |
| 基准 | `pytest tests/benchmarks/test_partition_benchmark.py -m perf -q --no-cov -s` | **4 passed**（exit 0） |
| 邻接面 | geocompute routes/authz/governance×3/v8 acceptance/exchange/1718/1724/behavioral tools/driver recompute/refresh routes | 见 progress.md 实跑记录 |
| Ruff | `ruff check app/services/geocompute/ app/schemas/... tests/...` | All checks passed |

## E2E 证据
- J1 真实重复+halo：分区 ≡ 全量 multiset（三连同内容要素全保留）。
- J2 clip/overlay 跨格长要素 oracle 相等；dissolve 校验面 typed 拒绝 + fallback 全量证据。
- J3 栅格 halo 0/2/3 × tile 2/4 ≡ 全幅；双输入 A+B 精确；错位网格 typed 拒绝。
- J4 局部变更 3/4 tile 复用且增量 ≡ 全量；J5 移动要素两端失效、参数变化全失效。
- J6 缓存往返 + checksum 漂移/缺失未命中；J7 anonymous 拒写、跨 owner 不可见。
- J9 Pi 工具真实 dispatch（registry → GeoCompute → 有界证据）；REST validate/execute 双旅程。
- （补：Phase 3 实跑退出码回填）

## 性能对照（eager、sqlite、单线程 BLAS；3 次中位；无伪造提升%）
- uniform/duplicates/long_lines：分区 ≈ 全量（eager 串行派发开销抵消小负载收益；并行收益需真实 broker worker —— 诚实披露）。
- overlap：全量 0.132s vs 分区 0.098s。
- partial_update：冷 0.497s → 局部变更 0.338s（3/4 tile 命中）。
- raster multi-tile：oracle 精确（merged == A*2）。
- 详见 `planning/GOAL-20261128-05-EXACT-PARTITION-COMPUTE/benchmark_results.json`。

## 基线既有失败（非本线引入，同 SHA 复现）
`test_geocompute_execution.py::TestExecutor::test_reuse_and_invalidation`、`test_geocompute_executor_v4.py::TestCheckpointAndPartialRerun::` ×3 —— 在 detached /tmp worktree @ c8d27ebb2 复现（同 venv 同命令），本线未触碰其路径。

## Review 记录
- R1（C 独立审查）：见 review.md（回填）。
- R2（C 复审）：见 review.md（回填）。

## 兼容与已知限制
- 分区语义变化（去重拆除/owner 唯一）改变分区节点输出 metadata 形状（`partition_merge.dedup_removed` 恒 0，新增 `dropped_nonowner`）—— 无持久化消费方依赖旧形状（grep 验证）。
- 向量 NEIGHBORHOOD 契约类已声明但 fail-closed（需要素级 provenance 管道，未接线不猜）。
- raster tile 指纹含源文件流式 sha256 —— 大栅格 planning 期一次 IO 成本（诚实；无 mtime/ETag 伪装 exact）。
- 线上 CI 未等待（本地全绿为交付依据）。
