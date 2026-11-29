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

## 2026-11-29 门禁与提交（Phase 2/3 完成）

- [x] venv 纠正安装完成（`uv pip install -c requirements.lock -r requirements-dev.txt`；根因=缺 `-c` 约束时按 ranges 重解析重下 CUDA 轮子 + 首轮 lock 安装与 ENOSPC 竞争致半安装）
- [x] pi_doctor 六域 PASS（vendor 域 WARN=gitlink 提交前预期 drift；**rpc 域 C25 探针 modelsJsonWarning=true**；surface 619 tools=含他线集成工具）
- [x] 契约 19/19 + golden 2/2 PASS；stub journeys PASS（133.8s）；g37 strict=0 下 PASS（baseline boot 阻塞甄别见 acceptance.md）；ruff All checks passed；新增单测 54/54
- [x] 表面纯净测试修复（允许集补 webgis_cartography_status）后绿
- [x] 语义提交 ×5：f985f52cf（gitlink+矩阵+ADR+runbook+watermark）→ dc6a8f186（能力快照）→ ffe1b268f（C25 投影+doctor 探针+契约文档）→ dc2fa7a30（契约车道+env 白名单）→ c1ddc45f4（planning 台账）
- [x] 提交后活体哨兵 24/24 绿（gitlink fb0fe8235 落库）
- [ ] J6 clean clone（后台：clone+github submodule fetch+build+doctor）
- [ ] Review C 两轮（Round 1 进行中）

## 2026-11-29 J6 与漂移收口

- [x] J6 clean clone 全链 PASS：clone（本线分支）→ submodule init（github canonical URL）→ build（BUILD_EXIT=0；clean-clone entry sha16 6c59868f≠主 worktree 180309a8=已知 esbuild 非字节级复现，矩阵已记观测性 WARN 不影响 pin）→ doctor **六域全 PASS 零 WARN**（vendor: pin ok v1.7.0-0-gfb0fe8235 / manifest consistent / capabilities 16/16）
- [x] api-docs 漂移：test_api_docs_drift 在集成 master 上本就红（#2290 runtime 端点、#2292 trajectory ×4、#2294 publications 段合并后未重新生成目录）→ 按 gen_api_docs.py 纪律原地刷新（813→831 operations，生成器原文输出）→ 3/3 绿（commit 08ebb8f6d）
- [x] g37 strict-manifest 基线修复提交（486da5a6a，g40/g44 同款惯例）；无外部 env 复跑绿
- [ ] Review C Round 1 → 修复 → Round 2

## 2026-11-29 独立审查 Round 1 处置（C：PASS-with-fixes，P0=0 / P1=1 / P2=1 / P3=6）

| 发现 | 处置 | 证据 |
|---|---|---|
| R1-P1-1 `vendor_diagnostics` 把 worker 级 stderr 环原始行投影给任意 owned 会话 | **改为 typed-only 投影**（未按字面加绑定门控——邻接路径取证表明门控不够，详见 acceptance「R1-P1-1 处置」）：`typed_projection()` 只出封闭词表结果（配置诊断块 + 计数）；原始行与 provider 状态码不出进程；不设会话绑定门控（进程级配置诊断，与 `provider_health` 同类） | `test_pi_stderr_diagnostics.py`（原始行/状态码/模型 id 不出投影）+ `test_session_runtime_view.py`（非绑定/绑定会话、桥缺席、环不可读）；ruff + import-boundaries OK |
| R1-P2-1 J6 clean clone 未跑 | 已跑：clone→submodule→build→doctor 六域全 PASS 零 WARN | acceptance.md「供应链」节；矩阵 §4.6 升级证据 |
| R1-P3-1 契约 §13 表面纯净集漏 webgis_cartography_status | 补齐，注明以测试允许集为准 | `docs/PI_RUNTIME_CONTRACT.md` §13 |
| R1-P3-2 文档计数/行号漂移 ×4 | runbook「14 项」→16；ADR「16+2」→16+3；矩阵 C30 `types.ts:490`→`packages/ai/src/types.ts:495`；「零 diff（仅版本 bump）」→「源码零 diff，仅 CHANGELOG 与版本元数据 bump」（主 Agent 复核：schema/agent 仅 CHANGELOG.md + package.json 变化）；矩阵 C20 加注「引入时 14 项；ADR-0307 扩至 16 项」 | 各文件 |
| R1-P3-3 PLAN diff 规模不可复现 | 改为可复现口径：coding-agent 整包 62 files +1497/−234（src 28 files +372/−135） | PLAN.md |
| R1-P3-4 doctor 探针 8s 预算偏紧 | 常量 `_MODELS_JSON_PROBE_BUDGET_S = 15.0`（watchdog + deadline 同值）；FAIL 文案提示重载机重跑 | `scripts/pi_doctor.py`；doctor 六域 PASS |
| R1-P3-5 哨兵在 PI_VENDOR_DIR override 下假红 | 先复现（v1.6.1 override → `'1.6.1' == '1.7.0'` 红）→ gitlink 断言保留，override 生效时带原因 skip | 复跑：1 skipped |
| R1-P3-6 ownership.json 丢 EOF 换行 | 补回；diff 仅剩 watermark 一行 | `git diff origin/master -- docs/integration/ownership.json` |

C 的上游声明抽查与本线一致（零冲突）；C 的 P3-6 后半（vendor 侧 `.build-manifest.json` 未入子模块 ignore）按 C 裁定不改——属上游仓库，超出「vendor 只动 gitlink」边界。
