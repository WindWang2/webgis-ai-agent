# REVIEW — GOAL-20261209-P1

## Reviewer（独立对抗 review subagent，只读）

**结论：ACCEPT-AFTER-FIXES**（对 ee41a1b3a 初稿；P1/P2 全部清偿后为本 PR 最终态）。

计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×7。

### P1（合并前必须处理）

1. `refresh_derived_artifacts.py` 阶段 2→3 衔接：stale 集合只算一次，quality 链级联
   （manifest 再生成改变 quality-manifest.json 字节 → QUALITY_REPORT 的 DECLARED inputs
   随之 stale）在循环已过后被跳过，随后 `--update` 无条件重建账本指纹，把「输入已变
   但产物未再生成」登记为 fresh —— 比漏更生更糟（账本祝福 stale 产物）。
   **清偿**：再生成循环迭代到不动点（每轮重算 find_stale，上限 4 轮）+ `--update`
   前置校验（级联未收敛即 fail、不写账本）。3.12 venv 下 refresh 模式 15 项全 PASS 复验。

### P2（合并前必须处理）

2. planning 明细账（LEDGER/DEDUP_MATRIX/PR_BODY/REVIEW）untracked，DECISIONS 已提交
   引用悬空 → **清偿**：git add 全目录并 amend。
3. DECISIONS D7 把 openapi +9 归因 fastapi 0.166 —— review 在 venv（fastapi 仍
   0.165.2、pydantic 2.14.4）本地再生成即复现同样 9 行，证伪该归因；真实来源为
   master 侧 pydantic 2.14.2→2.14.4 落点晚于快照上次刷新（#2385，0140d50a0），
   显式闸在 master 上已 stale 一段时间（#2403 只刷自动面）→ **清偿**：D7/PR_BODY
   改写归因并披露「master 快照带病入库」事实；快照内容经 3.12/3.14 双解释器
   逐字节一致验证，无需回改。

### P3（披露即可 / 顺手处理）

4. typing-extensions via 注释差异的真实成因 = 其依赖带 `python_version < "3.13"`
   marker（解析目标 3.14 下为假）→ **顺手实质修正**：lock 以 `--python-version 3.12`
   （CI runner 版本）重编译，CI 等价 diff=0，并暴露 prometheus-fastapi-instrumentator
   8.1.0→8.1.1 一并纳入；初稿「7 包补丁上移」措辞亦修正（4 minor + 4 patch）。
5. 脚本 docstring「18 个 DECLARED 生成物只重生成 stale 条目」与 RELEASE_READINESS
   永不自动重生成矛盾 → **清偿**：docstring 措辞收敛。
6. science-catalog 无直接 --check（靠账本指纹 + 单测兜底）→ 代码注释 + D6 已披露，保持。
7. pytest exit 5（零收集）静默当非红 → **清偿**：显式 `[WARN]` 打印。
8. 确定性投影 refresh 后不跑复核 → **清偿**：api-docs/scope-matrix/execution-catalog
   refresh 后立即跑 post-refresh check。
9. 基线合规余量（except_silent -6、unannotated -14、dict_str_any -36、pct -0.13）
   未顺手下调 → 棘轮只禁增，披露即可，保持。
10. 验证 venv 为 Python 3.14.10（越出 requires-python <3.14）→ **清偿**：
    `uv python install 3.12` 重建 `.venv312`，契约面 + 工具全部关键验证在
    3.12（= CI runner 版本）下复跑全绿；DECISIONS D8 补披露。

### Reviewer 验证无问题的关键项（摘录）

suppress 转换逐点等价（含 import 失败与 ValueError 回退）；security.py 注解运行时
可解析（无 `__future__` annotations 下实测导入成功）；env.py 13 import 无循环依赖、
models 再导出 5 类名逐一存在；.env.example 假值与类型匹配；god_modules 基线重记录
经逐行对账正当且披露完备；CHANGELOG 16 条逐条吻合、台账纯追加；占用面 18 文件零越界。

## 实现者自检（对照任务书边界，逐条）

- [x] 不改六个分片的失败测试及其产品面（P2/P3）——`git diff --name-only` 核对，零接触
- [x] 不改 `SHARD_RED_LIST.md`、`frontend/**`、`quality-e2e.yml`（P3）——零接触
- [x] 不改 atlas、`workflow_runtime/**`、`messages.ts`（P4）——零接触
- [x] 不改 Pi 文件与 `index.mjs`（P5/P2）——代码零接触；唯一交叉为 ratchet 基线条目重记录（D3 披露）
- [x] 不删除或弱化任何门禁断言——无任何测试文件修改
- [x] 不回退 requirements.lock 的 pandas/dateutil 大版本——lock 未动 pandas/dateutil（2.3.3/2.9.0.post0 不变）
- [x] 不手改派生快照——openapi.json 经 `API_SNAPSHOT_UPDATE=1` 测试面刷新；其余派生文件全部经既有生成命令或新工具，且实测零 diff
- [x] Debt Ratchet 基线只下调——除 D3 披露的 god_modules 条目（重记录已合并现实，棘轮继续生效）
- [x] 不合并 PR、不等线上 CI
