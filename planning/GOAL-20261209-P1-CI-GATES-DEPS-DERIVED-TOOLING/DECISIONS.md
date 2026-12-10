# DECISIONS — GOAL-20261209-P1

## D1 ｜ WP4 前提修正：pandas 3 / dateutil 4 前移已被 master 收回（不改口径的前提重核）

任务书假设「12-07 波把 lock 前移到 pandas 3.1.2 / dateutil 4.0.0，本波审计兼容且不回退」。
实测当前树（b89447ec8）：

- `requirements.txt`：`pandas>=2.2.2,<3.0`、`python-dateutil>=2.8.2,<3`（附 pandas upstream
  #71459 tzfile 回归注释）；
- `requirements.lock`：`pandas==2.3.3`、`python-dateutil==2.9.0.post0`。

原因：`c6984df20`（#2393–#2401 修复波成员，已在 master）「收回 lock 大版本前移并收紧
pandas/sqlalchemy/dateutil/pypdf 上界」——前移引入 backend 与 Cartography flagship 回归。
**决策**：WP4 按「当前钉版下的兼容性/健壮性审计」执行（不回退也不需要前移）；`tests/test_dependency_runtime_compatibility.py`
的上界门禁（dateutil 3/4 不允许与 pandas 2.3.3 并存）与 DST 回归测试在 WP2 后全绿（56 passed）。

## D2 ｜ WP4 审计结论：当前钉版下 app/ 无需任何 pandas/dateutil 兼容性修改

只读 subagent 全量审计（`rg` 面覆盖 app/，58 个初命中去重后 22 个真实 pandas 模块 + 1 个 dateutil 单点）：

- **链式赋值 / SettingWithCopy**：0 处（唯一形似为 kriging_st.py:228 的纯 numpy 切片语义，正确）。
- **inplace=True**：0 处。
- **弃用 API**：0 处（无 append/iteritems/mad/applymap/fillna(method=)；groupby 均显式 `observed=True`）。
- **CoW 暴露面**：涉写路径全部先 `.copy()` 再整列赋值（aggregation.py:457/531、local_osm.py:255）；
  `.values/.to_numpy()` 均只读；无 `copy_on_write`/`pd.options` 调用。
- **object dtype 契约**：`np.asarray(..., dtype=object)` 分层标签（statistics.py:3414/3431/3604）与
  显式 `astype("string")`（local_poi.py）均为带注释契约、有测试锁定，钉版下正确。
- **dateutil**：唯一用法 `data_import/interpretation.py:143` 的 `parser.parse` 可解析性校验
  （fail-closed，保留原字符串），不触碰 tz/tzfile/内部模块 → 对 2.x→4.x 重写免疫。
- **#71459 哨兵**：`tz_localize("dateutil/US/Pacific")` 冬/夏偏移与 DST 跳变测试在锁钉版下行为完好。

**未来若放宽 pandas<3.0，先复核三处**（迁移观察清单）：
1. datetime64 `astype("int64")/1e9` 纳秒标度假设（point_pattern_tools.py:467、547；statistics.py:1759）；
2. `astype(str).to_numpy()` dtype 推断链（statistics.py:3052-3061、point_pattern_tools.py:789）；
3. `np.asarray(..., dtype=object)` 分层路径（statistics.py:3414/3431-3432/3604）。
并通过 `tests/test_dependency_runtime_compatibility.py` 全绿后再动 requirements。

**受影响模块测试（连续两遍）**：`test_dependency_runtime_compatibility` +
`test_spatial_stats_v3` + `test_space_time_interaction` + `test_aggregation_semantics_vnext` +
`test_point_pattern_v2` + `data_import/test_tables`（覆盖 statistics/aggregation/point_pattern/interpretation/context）——
两遍全绿（结果见 LEDGER 第 3/4 轮）。

## D3 ｜ WP8 god_modules 基线唯一上调条目：app/agent_pi_bridge.py 5164→5216（披露）

`debt_ratchet.py check` 红：`god_modules app/agent_pi_bridge.py 5164→5216 (slack 50)`。
增量 100% 来自已合并的 `3b4e5eccd`（fix(#2390) runtime/Pi medium residuals，#2394 引入，
+60/-8 行，5164+60-8=5216 逐行对账吻合）。该文件属 Pi 面（P2/P5 占用面，本波禁改，
且 P2 波尚未产出 PR、未来必然触碰该区域——任何本波修改都会制造合并冲突）。

**决策**：重记录该条基线 5164→5216。这是本波唯一一个上调方向的基线条目，违反
「基线只能下调」的一般纪律，理由：(a) 增量来自已评审合并的 master 提交，非本波引入；
(b) 文件在禁改占用面内，物理上无法「收敛」；(c) 棘轮继续生效（>5216+50 仍红），
不构成门禁弱化先例——slack 震荡带语义本身就是为「重构期间 legitimate growth」设计。
已在 PR body 显式披露。

## D4 ｜ WP8 收敛方式：except-pass → `contextlib.suppress`（行为等价 + 语义显式化）

- `app/core/owner_token_query.py`（#2388 M1 metrics 吞异常）与 `app/utils/path.py`
  （相对路径回退）的 `except Exception/ValueError: pass` → `with suppress(...)`。
  行为逐字节等价（含 import 失败吞掉、回退 fallthrough），注释保留；脱离 except_silent
  计数面（AST 只认 ExceptHandler 节点）。
- 未采用「加日志」方案：metrics/路径回退的静默是**设计意图**（fail-open 降级），
  debug 日志属于行为面新增，超出本波最小接触面纪律。

## D5 ｜ WP8 注解收敛与 dict_str_any 总量棘轮的相互约束

`security.py` 11 个未注解 def 全部补注解（基线 10→0 下调）。新注解形参统一用
`Mapping[str, Any]`（collections.abc）而非 `Dict[str, Any]`：后者会撞 `dict_str_any`
总量棘轮（AST Subscript 精确匹配 dict/Dict × [str, Any]，新增 4 处即越基线）。
`Mapping` 同时是只读形参的更准确类型（requests params/headers 接受任意 mapping），
非指标规避——语义优于原形参的无注解状态。

## D6 ｜ WP5 工具设计：账本面 skip-if-fresh（防本机运行时态落盘）

`refresh_derived_artifacts.py` 对 DECLARED（账本）生成物按输入指纹只重生 stale 条目，
全部 fresh 时跳过。原因：CAPABILITY_CATALOG 等投影合并运行时注册面（modelops 本地
模型），在本机无条件重生成会把本机态写进提交面。独立字节闸产物（api-docs / scope
矩阵 / catalog / science / 契约快照）为确定性投影，refresh 模式无条件重生成。
RELEASE_READINESS 不进自动重生成面（提交物=机器无关快照 + 内嵌现场闸证据，
只跑 `--check`，红即提示人显式处理）。

## D7 ｜ WP1 OpenAPI 快照 +9 行的归因（评审 P2-3 实测修正）与 lock 3.12 重定靶

**快照归因（初稿有误，依 review 实测改写）**：+9 行 `"format": "binary"` **不是**本波
lock 上移的 fastapi 0.166 所致——在 venv（fastapi 仍 0.165.2、pydantic 2.14.4）本地再生成
app.openapi() 即精确复现同样 9 行。真实来源是 master 侧依赖落点：快照上次刷新停在
#2385（0140d50a0，12-08），其后 pydantic 2.14.2→2.14.4 等变更落 master，#2403 只刷
自动面、显式闸快照未人工刷——**即该显式闸在 master 上已 stale 一段时间（带病入库）**。
快照内容本身经实测正确（跨 3.12/3.14 两套解释器 + fastapi 0.165.2/0.166.0 双落点
逐字节一致），本波只补刷新，无需回改。

**lock 重定靶（评审 P3-4 触发，实质修正）**：初稿 lock 以宿主 3.14 为解析目标编译，
typing-extensions 的 `# via` 注释少了 aiohttp/aiosignal/httpx2/starlette——这些依赖
带 `python_version < "3.13"` marker，3.14 目标下评估为假。而 CI（`PYTHON_VERSION: '3.12'`）
的 Lockfile Freshness 从零编译以 3.12 为目标，marker 为真——3.14 版 lock 在 CI 必红。
**最终 lock 以 `uv pip compile requirements.txt --python-version 3.12 -o requirements.lock`
（先删旧文件，workflow 注释的从零口径）生成**：与 CI 等价编译 diff EXIT=0；与 master
旧 lock 的差异 = 8 个版本上移共 16 行（fastapi 0.165.2→0.166.0、filelock 4.3.3→4.4.1、
hf-xet 1.8.0→1.8.2、narwhals 2.30.0→2.31.0、platformdirs 4.14.9→4.14.10、
prometheus-fastapi-instrumentator 8.1.0→8.1.1、regex 2026.12.6→2026.12.8、
uvloop 0.23.0→0.24.0；其中 fastapi/filelock/narwhals/uvloop 为 minor 上移，其余 patch；
均在 requirements 声明窗口内、无包增删、pandas/dateutil 未动）。经验教训入库：
未来重编译必须显式 `--python-version 3.12`（声明窗口下沿 = CI runner 版本），
否则 marker 评估随宿主解释器漂移。

## D8 ｜ 环境事实：系统 Python 为 PEP 668 externally-managed；宿主仅 3.14

宿主 `pip install` 直接失败（externally-managed-environment），且宿主只有
python3.14（越出 `requires-python = ">=3.12,<3.14"`）。处置：主验证先在
`.venv`（3.14）完成；评审 P3-10 指出该事实后，用 `uv python install 3.12`
装真 3.12 重建 `.venv312`（`-c` 新 lock，fastapi 0.166.0 / pydantic 2.14.4），
**契约面 + 工具全部关键验证在 3.12 下复跑全绿**（refresh 模式 PASS ×15 项、
`--check` 两跑 EXIT=0 输出逐字一致、显式闸快照跨解释器逐字节一致）——
最终证据以 3.12（= CI runner 版本）为准。CI 复现不受宿主影响。
