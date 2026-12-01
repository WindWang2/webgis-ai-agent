# TESTS — GOAL-20261130-01 实测记录

环境：worktree `/home/kevin/projects/webgis/webgis-pi-capability-epoch-20261130T154817Z`，
Python 3.12.15（uv venv），node v24.21.0，vendor build pin `fb0fe8235`
（`.build-manifest.json` entry sha16 `ca5b56e35be1e586`）。
统一 env：`JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development
LLM_API_KEY=test-key-not-real OMP_NUM_THREADS=2`。

## 新增测试（全部绿）

| 文件 | 数量 | 覆盖 |
|---|---|---|
| tests/unit/test_pi_capability_epoch.py | 14（含 R1 修复后确定性 blocked 分支重写） | D1 anchored refresh（red→green：修复前 generation 逐位相同 `3706…==3706…`）、无锚 no-op、编译中非阻塞、D2 同名 schema/权限翻 generation（red→green：v4 断言 `4==5` 失败）、kill switch、状态词表矩阵、ring 有界/隐私、diff 分桶、worker 防御式 unknown、池不构建、digest 段、refresh_evidence |
| tests/unit/test_pi_capability_epoch_workers.py | 4 | WP3 A/B/C（不误杀/不误报/安全换代/同代不重复回收）、回收失败保留 worker + honest unavailable、旧 receipt/grant 不跨 turn + 容量逐出 typed EVICTED、撤销工具 typed UNKNOWN_TOOL |
| tests/unit/test_pi_capability_epoch_lifecycle.py | 1 | 扩展激活/停用 → generation 位移 + ring 证据（extension:<id>.<event>，added/removed） |
| tests/unit/workflow_runtime/test_package_deprecate.py | 4 | D6 弃用契约（弃用后 require_published 显式版本不可得——red→green、不可逆/仅 published、新版本绕行、service typed + 幂等） |
| tests/integration/test_pi_capability_epoch_journey.py | 1 | 真实进程全链（PI_JOURNEY_E2E=1）：真实 G1→真实技能→G2→dump v2 指纹同源→旧代调用错误终态→新代真实 dispatch 返回 `{"x":1}` + receipt 缓存 |
| tests/benchmarks/test_pi_capability_epoch_perf.py | 1 (perf) | 1k 合成 descriptors：anchored 重编译 ≤2.5s 实测 ~1.5s；编译期间 generation 读 p95 ≤50ms 实测 <1ms |
| frontend/…/pi-capability-epoch-card.test.tsx | 3 | worker 状态渲染、诚实空态、错误态；指纹不渲染 |

## 修改的既有测试（对齐新契约）

- test_pi_cancellation_unified.py：两层真相断言升级为 mode 四态（refreshed=False 事实保持）。
- test_session_runtime_view.py：capability_epoch 块（用户级两状态词、无指纹）。
- test_capability_binding_conformance.py / test_scientific_contracts_vnext.py：MANIFEST_VERSION 4→5 + v5 投影覆盖。

## 关键门禁结果（2026-11-30/12-01 实测）

- vendor 构建：`bash scripts/build-vendor-pi.sh` exit 0；rpc-entry `--version` = 1.7.0；**pi_doctor 六域全 PASS**（vendor pin/floor/manifest、build、extension loads+2 tools、surface 643 tools native 7/7 direct=7 deferred=636、真实 rpc handshake/turn/settled、env）。
- ruff（CI pin 0.16.8，repo 全量）：**25 findings，全部为 master baseline**（rs_cube E741×5、既有测试 F401 等；clean master 同命令同数；本线边际 = 0）。
- mypy（repo 车道）：1 error @ app/core/tenancy.py:149 —— **baseline**（文件不在本线 diff；最后 touched by 45393a075）。
- pytest 精选车道：
  - `tests/unit/test_pi_capability_epoch*.py` + lifecycle + perf + surface_refresh + tool_spec + dynamic_surface + cancellation_unified + session_runtime_view + test_config_routes + skill_lock_quarantine + test_skills + test_skill_sandbox + gis/test_capability_binding_conformance + gis/test_scientific_contracts_vnext（含 1 baseline 失败见下）+ workflow_runtime + model_authoring（556 passed）+ extensions_platform（36 passed）
  - Pi 家族大批（`tests/unit -k pi`，ad-hoc 批非 CI 车道）：2484 passed / 12 failed —— 其中 **master 同批 11 failed**（见 baseline 清单）；差异集见下方"批污染对照"。
- 前端：typecheck 本线文件 0 error（j28 journey 3 errors = #2303 baseline，clean HEAD 同）；eslint 本线文件 0；vitest 定向 5 passed（新卡 3 + runtime-badge 2）。
- 契约/快照：`API_SNAPSHOT_UPDATE=1` + `API_CONTRACT_FIELDS_UPDATE=1` + `python scripts/gen_api_docs.py` 后，api-docs drift 3 passed、field contract passed、api compatibility 14 passed。

## baseline 失败清单（master 同环境复现，非本线回归）

| 测试 | master 证据 | 根因归属 |
|---|---|---|
| tests/unit/gis/test_scientific_contracts_vnext.py::TestDescriptorVNextValidation::test_seed_vnext_fields_clean | clean HEAD 同失败 | #2300 时变网络算法元数据（method `delling2009time` 不在词表等 11 项） |
| tests/unit/api_contract/test_response_model_coverage.py::test_all_json_endpoints_have_response_model | clean HEAD 同失败 | diagram-symbols/publications 端点缺 response_model（#2287/#2294 系） |
| tests/unit/test_pi_abi_adversarial.py::test_kill_switch_dump_and_surface_match_master | 基线树同失败 | kill-switch 等价钉死面随 #2300-#2310 工具集漂移 |
| tests/unit/test_tier_guardrail_678.py::test_schema_count_and_token_bound_for_typical_query | 基线树同失败 | schema 计数 pin 随新增工具漂移 |
| tests/unit/test_mapspec_store.py::test_validate_and_compile | 基线树同失败 | #2302/#2294 制图面 |
| tests/unit/test_brief_tools.py::TestPiAdapterChain::test_dispatch_via_pi_http_callback_adapter | 基线树同失败 | dispatch 适配面 |
| evaluation corpus pins ×2、methodology corpus pins ×2、test_algo_conformance_v2 ingest rejection | 大批内失败（污染敏感） | pinned corpus/registry 单例污染（master 同批同败） |
| frontend j28-query-views.journey.ts TS errors ×3 | clean HEAD 同 | #2303 journey 类型漂移 |

批污染对照（`tests/unit -k pi` ad-hoc 大批）：master 11 failed / 本线 12 failed；
失败集高度重叠（bridge_leak 在两侧不同 param 上失败、corpus pins 两侧同败），
属全局单例（manifest cache/registry 注入/corpus registry）的既有批序敏感；
单文件/单测运行全部通过（含 runtime_v2_manifest solo pass、本线全部测试 solo pass）。
本线已将恢复语义统一为"saved=None 亦重置注入点（manifest 惰性重建默认态）+
ring 重置"，未加重污染。

## 额外基线门禁（与 master 输出逐字相同 → 非本线）

- `python scripts/debt_ratchet.py check`：god_modules registry.py
  2101→2243 / remote_sensing.py 2675→2731 超 slack —— master 基线树
  同输出（ratchet 基线需随 #2300-#2310 更新，非本线义务）。
- `python scripts/check_dependency_bounds.py`：FAIL 5 处（含 pypdf
  lock 7.1.1 vs 约束 >=7.2.0 漂移——#2310 dependabot 改约束未同步
  lock），master 基线树同输出。

## R2 交叉验收（2026-12-01）

- R2 核心单测 584 passed；epoch journey 1 passed；card+system-health
  vitest 13 passed；12 项反例攻击全部 PASS。
- G30 真实技能作业旅程：1 passed（R2 独立运行，26.81s）。
- user model 真实旅程：初跑暴露本线新增 deprecate 工具后 fixture 仍钉死
  8 个工具的回归；修复为必需 9 工具集合，并补 publish→run→deprecate→
  explicit-version instantiate typed MODEL_NOT_PUBLISHED→catalog deprecated。
  主 Agent 与 R2 分别实跑 1 passed（8.20s / 8.32s）。
- cube window 真实旅程：**baseline FAIL（非本线回归）**。缺 zarr 时 driver
  快速失败但残留进程导致外层超时；补 CI 依赖 zarr 与 finally 清理后，
  warmup=true、cube describe 及后续=false；master 基线同一 driver 得到
  完全相同 verdict。第二栅格域由 G39 真实旅程满足。
- 真实浏览器 journey j51：mock 档 1 skipped（exit 0）；真实隔离 FastAPI +
  Pi pool + Chromium **1 passed（48.4s）**，覆盖 digest 对账/键盘/暗色/390px。
- 成都小学/地图 stub-LLM journey：**1 passed（30.03s）**。
- G39 raster sampling：安装 CI 所需 zarr/pyarrow，启动真实 redislite
  Redis + Celery worker（隔离端口/DB/queue）后 **1 passed（61.26s）**。

## R1 修复后复验（2026-12-01，commit 25033607d）

- 受影响车道 3251 passed / 1 skipped（capability epoch 全家 +
  cancellation_unified + workflow_runtime + model_authoring +
  extensions_platform + session_runtime_view + surface_refresh + perf）。
- journey（PI_JOURNEY_E2E=1）1 passed；vitest（epoch 卡）3 passed。
- 新增断言：blocked 分支确定性钉死 requires/note；bridge=None 的
  capability_epoch 诚实降级；deprecate 并发幂等回读。

## 真实/fixture/mock 边界

- 真实：vendor rpc-entry 子进程、webgis-tools 扩展、/pi-tools/execute（真实
  bridge secret 常量时比较 + 真实 HMAC turn token + 真实 live-turn 登记 +
  真实 ToolDispatchService）、uvicorn、真实 FastAPI、ExtensionHost 状态机、
  PackageRegistry（SQLite 真行）、stub LLM（确定性 node 脚本）。
- fixture/合成：技能文件（tmp + 真实 skills-lock 批准流）、合成 descriptors
  （benchmark）、duck-typed registry（D6 service 语义单测）、fake rpc（多
  worker 回收时序）。
- 未跑：真实 LLM（无凭据——stub 车道为仓库既定替代）、Playwright 浏览器
  journey（本线无新增浏览器面；既有 j15/j23 车道未触碰）、全量 pytest
  （22k+ 用例的完整仓库车道未整跑，按 lane 精选；差异已用 master 对照法归属）。


## 最终门禁（提交前）

- 变更 Python 文件 ruff（CI pin 0.16.8）：All checks passed。
- `git diff --check 316d8d159...HEAD`：exit 0。
- 后端核心+契约最终集：**3255 passed**（211.89s）。
- 前端最终集（card + system-health + settings）：**15 passed**；eslint 0。
- 真实浏览器 j51：**1 passed / 48.4s**。
- R2 最终裁决：**ready**（无新 P0/P1/P2）。
