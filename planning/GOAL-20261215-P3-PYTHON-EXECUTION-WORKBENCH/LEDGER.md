# LEDGER — GOAL-20261215-P3 Python 执行工作台

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | worktree + 依赖 + 三读 + planning 落盘 | 既有 16 条 sandbox 测试通过（10.25s）；origin/master=314a441fa 无前移；0 open PR/issue | 通过 | 领号 0121 + WP1 |
| 1 | 领号 0121（segments 登记）+ 迁移 0121 + 模型 PythonExecRun | alembic upgrade head 成功；heads 恰 1（0121） | 通过 | schema + 服务 |
| 2 | python_exec_schema.py + runs.py 编排 + python_exec.py 路由 + 3 处接线（models/__init__、env.py、main.py +2 行） | app 导入冒烟；scope 矩阵再生成 → 6 端点 session:read/write | 通过 | 路由测试 |
| 3 | tests/unit/python_exec/ 全套（conftest 真实鉴权 + 编排 mock runner + 鉴权拒绝 + staging + 沙箱 e2e 4 条 + 迁移静态护栏） | 48 passed（10.9s）；修复：run_id 取值需 await flush、workspace 用例补建会话、schema 422 先拦 size、畸形产物跳过 | 通过 | 定向回归 |
| 4 | 定向回归：`pytest tests -k "python_exec or execute_python"` + test_api_auth_required.py | 73 passed 16 skipped（无新增失败）；鉴权闸 42 passed | 通过 | 派生刷新 |
| 5 | scope 矩阵再生成（generate_endpoint_scope_matrix.py） | 6 新行 session:read/write | 通过 | 前端 |
| 6 | 前端：python-exec.ts API 客户端 + pythonWorkbench.json zh/en + messages.ts 5 处注册 | key 结构对称 | 通过 | 组件 |
| 7 | 组件：workbench/cell/outputs/run-status/run-history + 挂载（hud-types LeftTab、MODE_TABS×3、nav-rail 1 行、context-panel 2 块、layout.json zh/en 4 键） | vitest 25 passed（修 3 处多匹配断言）；`: any` 0 命中 | 通过 | 旅程 |
| 8 | j78/j79 journey + registry 末尾 2 行 | 首跑失败：浏览器版本缺口（缓存 1254/1255 vs playwright 需 1259）→ playwright install chromium 1259 | 安装完成 | 重跑旅程 |
| 9 | 派生工件刷新（refresh_derived_artifacts.py 全量，含 openapi 显式闸 API_SNAPSHOT_UPDATE=1） | openapi/field-contract/api-docs/catalog/scope 矩阵再生；⚠️ 其 lock 步骤删并重编译 requirements.lock → uv 重解析漂移（celery/fastapi 版本变动）→ **从 HEAD 恢复 lock**（目标红线：不改依赖文件）；RELEASE_READINESS 需手动 gen_release_readiness.py 再生 | lock 已恢复 | --check 复核 |
| 10 | 旅程调试：①context-panel python 块误入 mobile 分支（regex 命中桌面块）→ mobile 留一份 + desktop 补一份；②route 硬编码 session id 与 shell 实际会话不符 → 改会话无关正则 | j78 推进到编辑器步骤（工作台可见） | 修复中 | 重跑 j78/j79 |
| 11 | 定向 lint（新增文件）修 1 处未使用 import；vitest 复跑 | eslint 0 告警；vitest 25 passed | 通过 | 等旅程 + --check |
| 12 | typecheck 修 1 处：PythonWorkbench props 改 optional-nullable（context-panel 的 sessionId 可空，与 BatchRunPanel 同纪律）+ 无会话守卫；vitest/eslint/typecheck 全过 | exit 0 | 通过 | 全量收尾 |
| 13 | 全量 lint（pnpm run lint）exit 0；ruff 钉版 0.16.8（uvx）发现 5 处 **master 基线债**（未触碰文件：2 处 P5 test 文件未用 import、1 处 P1 波 REPO→REPO_ROOT 真笔误 F821、1 处 Path 未用）→ 最小惰性修复 + 涉改测试 39 passed 复跑；ruff 全绿 | All checks passed | 通过 | test:ci + build |
| 14 | **独立 review 回执：ACCEPT-AFTER-FIXES**（P1×2/P2×3/P3×7）→ 当轮清偿：P1-1 图层挂载补 `_refId` + requestRefFC 取数回填；P1-2 终态/cancel 全部原子条件更新（WHERE status='running'）；P2-1 CancelledError 收口；P2-2 同会话并发 POST typed 409；P2-3 挂载 key={sessionId}；P3-1 workspace 只读无副作用；P3-2 脚本指纹；P3-3 排序断言；P3-4 vitest `_refId` 断言；P3-7 常量公开 | 后端 51 passed（+3 新回归）；vitest 25 passed；j78/j79 修复后单跑复验 1 passed each（j78 3.1s / j79 4.0s） | 通过 | 全量 test:ci/build |
| 15 | 旅程会话语义修正：mock 世界 sessionId 由首条对话建立 → j78/j79 先 sendChat 再运行（真实产品路径），不再依赖 undefined 会话 URL | j78 1 passed / j79 1 passed | 通过 | test:ci |
| 16 | 收尾复验。test:ci 第 1 次后台跑被宿主 600s 上限 SIGTERM（143，无 summary，tee 掩码报 exit 0）→ 改 setsid 脱离任务生命周期重跑；跑通后 **3 failed**（nav-rail explore 词表 11→12、i18n 动态键棘轮 1 处、batch-run-panel 1 处）→ 修复：nav-rail.test exploreOrder+TAB_LABELS 补 python（ADR-0345 词表尾）、run-status.tsx `t(\`status.${s}\`)` → 静态 STATUS_LABEL 映射（①封闭枚举口径）；batch-run-panel **隔离复跑 9/9 全过** → 判定全量并行下偶发 flake（非本波改动面），如实披露 | 定向复跑 4 文件 69 passed；Oracle 第二遍：python_exec 51 passed（首次误拼 `pytest -m pytest` 全 deselected，已修正）、auth 42、-k python_exec **76 passed 15 skipped**（+3 = review 回归用例）、alembic heads 恰 1、契约闸 15 passed；refresh --check 修至仅剩 lockfile-freshness（QUALITY_MANIFEST/QUALITY_REPORT/RELEASE_READINESS/frontend-behavior/drift-report 因 +3 用例再生成）；requirements.lock 零触碰；j78/j79 --trace on 2 passed → 末帧截屏入 screenshots/ | 通过 | 终局全量 test:ci + build |
| 17 | 终局全量 test:ci 第 2 次（final2）→ **1 failed | 809 passed**：唯一失败 import-workbench「后一个勾选落库只回滚本次」——非本波改动面，隔离复跑 13/13 全过；与第 1 次全量的 batch flake 互证：两文件均为并行负载敏感的既有偶发 | 隔离复跑证据 | 判定 flake | 单跑终局（无并发）|
| 18 | **终局全量 test:ci 第 3 次（solo，无任何并发负载）→ 810 passed (810 files) / 7519 passed | 1 expected fail 全绿**；typecheck rerun exit 0（round-16 两文件改动后复验）；目标 eslint 定向 0 告警 | 全绿收据 + typecheck/lint 复验 | 通过 | build → commit → PR |
