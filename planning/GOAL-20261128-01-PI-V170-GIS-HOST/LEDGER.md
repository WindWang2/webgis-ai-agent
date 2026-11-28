# Progress（阶段流水账）

## 2026-11-28 Phase 0 完成
- [x] remote 核实（WindWang2/webgis-ai-agent）；status/worktree/branch 快照取证
- [x] `git fetch origin --prune`；origin/master c8d27ebb2；vendor/pi gitlink 160000 ef4a1cfc
- [x] PR 排重：open 0 条；merged 近 60 条审阅；无 v1.7.0 升级在途线
- [x] worktree `/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128`（分支 zcode/goal-pi-v170-gis-host-20261128 = origin/master c8d27ebb2）
- [x] planning 目录 + task_plan/findings/overlap/progress/acceptance/review 六件套
- [x] 上游裁决双源核实：releases/latest + ls-remote → v1.7.0 fb0fe8235（lightweight，非 prerelease）
- [x] 协议文档 4 件 v1.6.1→v1.7.0 逐字节一致（零 wire 漂移）
- [x] vendor 子模块 checkout fb0fe8235
- [x] .venv（Python 3.12 + requirements.lock）建成
- [x] 子 Agent A（上游协议深查）/ B（宿主接线+构建基线）启动；重任务锁约定 /home/kevin/projects/webgis/.webgis-heavy.lock

## 进行中
- [x] A findings 回填 → 矩阵 §4.6 裁决已写入（C1–C24 零漂移 + C25–C32 逐条 + 能力快照 +2）
- [x] ADR 0307 落盘（allocator 分配；ownership watermark → 307）
- [x] pi_compat 能力快照 +2（MODELS_JSON_DIAGNOSTICS / AGENT_DIR_FLAG @v1.7.0）+ 单测边界 + 活体哨兵 v1.7.0
- [x] WP3 实现：`classify_stderr_diagnostic` 纯分类器 + snapshot typed 分桶 + SessionRuntimeResponse.vendor_diagnostics + 单测
- [x] doctor check_rpc 追加 C25 诊断探针（能力门控，免 stub 启动探针）
- [x] J1/C26 契约测试落盘（真实 v1.7.0 rpc-entry 手动实验先行：J1=警告3行+prompt诚实失败+零误执行；C26=无env纯flag全turn settle）
- [x] vendor v1.7.0 构建成功（manifest pin fb0fe8235 / entry 180309a8abcad75d；首跑 packages/ai generate-models 失败一次，重试过——J6 复现性观察项）
- [x] doctor extension 域 PASS（v1.7.0 vendor 上扩展干净加载注册 2 工具）
- [ ] 环境债：uv 全量重装中（ENOSPC 清缓存后重下 4.8G+）；装完重跑 doctor 六域 + 契约测试
- [ ] 旧 pin v1.6.1 对照环境（复用兄弟线已构建 v1.6.1 产物只读探测）
- [ ] WP2 恢复语义测试补强 / WP4 dump 负例与 fault-injection / WP5 旅程
