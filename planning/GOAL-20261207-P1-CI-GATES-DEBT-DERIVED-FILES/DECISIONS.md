# DECISIONS — GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES

## D1 WP5 hotspot 回退：按触发条件求值已声明回退（四条门）

实现 = `workflow_compiler.py` 阶段 14 预筛门 + `fallback_v3.resolve_fallback_tier` 新增
optional 参数 `declared_degraded_disclosure`（默认空串 = 既有调用方逐字节不变，planner
第二调用点不动）。升档（minimal→degraded）仅当四条同时满足：

1. 资格面无可执行角色（natural outcome = minimal 的前置）；
2. 无 method/data 阻断（blocked 优先级不动）；
3. 所选 workflow 是本体主任务的原生 workflow（`ontology_task_id` 尾段 == `workflow_family`）
   —— 两族 line 失配会选中同一 getis recipe，但 spatial-regression 本体的 degraded 档
   条件是样本量临界，密度近似不回答回归面 → 只有 hotspot 族升档；
4. 声明了 degraded 级、不阻断完成、目标为「可执行近似产物」（白名单
   `_DECLARED_FALLBACK_EXECUTABLE_TARGETS = {"visual_density": (kde_density, hotspot, grid_binning)}`）
   的回退，且目标生产能力已在计划 `analysis_steps` 内。

白名单外目标（descriptive_summary / summary / dem_view / raster_view）与 blocks 策略
一律不升档。只读 subagent B 在 720 条参考场景上仿真：完整门恰好只翻转目标 1 行
（`QS-hotspot-significance-geometry_line` minimal→degraded），其余 113 条冻结 minimal 行
（slope/hillshade/twi/contour/watershed/stream/sar/rs-cube/flood/insar/viewshed/
autocorr×2/regression）逐位不变。本地实测：三切片
（science_/basemap_/data_）+ 性能门 131 passed 全绿。

## D2 WP3「五类」口径：后端可达五类；frontend_any 与 god 维持基线并披露

任务书边界「不改 frontend/**（P3，越界即不合格）」为硬约束（本波任务书无 12-06 波
「frontend 测试文件类型化」豁免条款），god_modules 10% LOC = 5563 行拆分超出单波范围
（12-06 P1 REVIEW P2-2 已披露「进一步拆分留后续波次」）。故本轮五类 =
except_silent / unannotated_defs / unannotated_defs_pct / dict_str_any / assertless_tests，
全部落在所有权内；frontend_explicit_any（383）与 god_modules（19/55630 行）基线维持原值，
在逐类前后表中如实标注 KEEP。五类全部 ≤ 12-06 重锚值 × 0.9（见 PR_BODY 表）。

## D3 debt_ratchet 收敛手法与计数器口径

- except_silent：计数器只看 handler body（pass/... 即静默），收窄异常类型不脱离计数；
  故 82 处补 `logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)`
  （12-06 波 61 处先例同款文案），异常类型一律不动、运行时行为零变化（debug 缺省不可见）。
  例外恰 1 处：workflow_runtime/schedules.py L580（P4 面）= 收窄为 `SQLAlchemyError` +
  debug 日志——这是任务书 WP3.1 的明文指定动作（「收窄为具体异常并记日志」），不是批量
  口径的一部分；try 体异常面全部为 SQLAlchemy 异常族，收窄理由已在代码注释成文
  （review P2-1 处置：保留收窄、修正表述矛盾）。
- unannotated_defs −303：Tier-A 路由 282 处（镜像 decorator `response_model=` 实参为返回
  注解——FastAPI 显式 response_model 优先于返回注解，OpenAPI 零变化；快照 diff 纯加性
  为证）+ P4/P5 新增 17 处逐个精注解（workflow_hooks ×5 / workflow_schedules ×9 /
  usage_ledger ×5 / schedules L65 / webhooks L73，其中两个 `__init__ -> None`）。
  不产出任何新 `Any`（口径上 `-> Any` 算已注解，但属债移形）。
- dict_str_any −1256：52 文件批替换 `dict[str, Any]→dict[str, object]`（含孤儿 `Any`
  import 清理，ruff F401 全绿）。排除面：data_fabric / workflow_runtime / routes-workflow_*
  / model_runtime / pi_* / app/tools / app/schemas（pydantic-OpenAPI 契约面）/
  含 pydantic 或 APIRouter 的文件。12-06 波 1422 处先例同口径。
- assertless_tests −10：10 个 test 函数补真实断言（np.testing.assert_raises→pytest.raises、
  返回值 None/形状/空清单断言），断言全部锚定已核实的函数返回契约（mark_step_done→
  Optional[int] 等），无凑数断言。

## D4 基线唯一例外：data_fabric geoparquet except_silent 5→6

`app/services/data_fabric/adapters/geoparquet_adapter.py` 实测 6 > 旧基线 5，该文件归 P2
（本波禁改）。基线重生成后该 per-file 条目 6，为全表唯一上调条目，任务书验收条款已明文
豁免（「data_fabric 的 except_silent 6 处除外」）。其余 4 个计数类别的全部 per-file 条目
程序化核验 0 回归。总量 361 仍满足 ≤397.8。

## D5 session_redis_shared 冷调用 NameError 修复（1 行，越灾修复）

`_get_ref_fetch_flight` 的 `global _ref_fetch_flight` 绑定本模块命名空间，但拆分
（12-06 P1 WP7e）把模块级 `_ref_fetch_flight = None` 初始化留在了
`app/services/session_data_redis.py` → 本函数任何进程内冷调用必 NameError
（tests/unit/test_issue_1626_session_infra_residual.py::test_get_shared_injected_backend_
still_resolves 实测红）。stash A/B 证明干净 master 同样失败（与本波改动无关的确定性
master 缺陷）。文件不在任何并行波占用面（12-06 P1 已完结），补 1 行初始化 + 注释，
行为恢复性质。已向 PR body 披露。

## D6 WP7 nightly 接线超出任务书字面的部分

任务书字面 = 一步骤 + env；为使「secret 存在时真正可运行」补：(a) setup-node@钉版SHA
node-version 22（vendor 构建需要 node≥22.19，runner 默认版本不足）；(b) armed 时
`git submodule update --init vendor/pi` + `build-vendor-pi.sh`（与 quality-e2e 的 Pi
vendor lane 同款前置，测试自身对未构建 vendor 诚实 skip）；(c) job 安装行加
`asgi-lifespan`（测试专用依赖，与 order-randomization lane 加 psycopg2-binary 同款
「lane 级测试 extras」先例，不进 lock 不影响 freshness 口径）；(d) 作业摘要 not_run
透传（secret 缺省 + pytest skip 计数两种检测，双保险诚实）。

## D7 lock 重编译采用纯解析器输出，无手工钉版

filelock 4.2.8→4.3.3 由 uv 0.13.1（CI 同版）从零解析自然带出（requirements.txt 无
filelock 显式行，传递依赖取最新允许版）——未手工编辑任何钉版行，lock 与 freshness
重编译逐字节一致（diff -I '^#' exit 0）。77 行版本前移 = dependabot #2374-#2377 扩窗
（pandas<4.0 / sqlalchemy<2.2 / dateutil<5 / pyarrow≥26.0.1）后的必然最大版解析；
移除 pytz（pandas 3 弃用）/six（dateutil 4 不再依赖），新增 kernels/tomlkit（transformers
生态）。pip-audit 全锁 0 known vulnerabilities。

## D8 派生文件顺序：代码面先动、派生面最后

WP3 的注解/替换先行（Tier-A 只镜像既有 response_model，理论上 schema 零变化），WP1/WP2
在全部代码改动之后执行，快照 diff = +178/−0 纯加性（两个 12-06 波 atlas 端点）即为
「注解未扰动 schema」的实证；api-docs 由 gen_api_docs.py 重生成（+2 端点，926→928，
与 openapi operations 实测一致）。
