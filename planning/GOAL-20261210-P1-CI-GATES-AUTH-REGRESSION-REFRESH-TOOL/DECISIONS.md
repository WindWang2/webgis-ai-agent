# DECISIONS ｜ GOAL-20261210-P1-CI-GATES-AUTH-REGRESSION-REFRESH-TOOL

## D1 ｜ 基线前移：`19c9039c5` → `6c8d87af5`（重核后开工）

origin/master 在原目标核对后前移 2 个合并（#2408、#2409）+ 1 次直接 push。按执行协议先重核已核对事实（见 BASELINE.md 差异表），再从新 master 建 worktree。分支名后缀相应改为 `20261212-6c8d87af`。CHANGELOG 0.1.11 收录范围相应扩大到 #2404–#2409（6 合并）。

## D2 ｜ WP1 守卫形态：`get_current_user_optional` → `get_current_user`（依赖层 401）

三个路由的归属模型与守卫选型：

- **create/delete_atlas_template**：模板无 session_id，`require_owned_session` / `verify_session_owner` 不适用；BODY_OWNERSHIP_CHECKS 词表也没有模板归属谓词。同文件先例（apply 匿名→401 typed、submit「产物下载走属主通道」→ 401）均已要求认证用户；测试（test_atlas_templates.py 全部走 `as_user` 认证身份）与 frontend（`atlas/templates` 零引用）均无「匿名+owner_token 建模板」依赖路径。选 `get_current_user`（AUTH_ENFORCING_DEPS 成员，AST 扫描直接识别），`_template_owner` 内 401 分支保留为 fail-closed 双保险（正常流不可达），owner-scoped 谓词（#2406 `owner_predicate`）不变 → 非属主删除仍 404。
- **import_session_endpoint**：目标明文「必须经 get_current_user 并绑定导入者归属，不得匿名可写」。换依赖后匿名在依赖层 401；服务层 #1109/SEC-08（匿名必须带 owner_token，否则 refuse）保留给内部调用面；overwrite 越权仍 ValueError→404。`owner_token` 参数保留 → OpenAPI 面零变化（加性纪律）。
- **PUBLIC_MUTATING_ALLOWLIST 零新增**；不删除/弱化任何门禁断言。

## D3 ｜ 测试 fixture 随动（P4/P5 引入文件的最小触碰）

`tpl_env`（test_atlas_templates.py）与 `_client`（test_portable_session.py）原本只 override `get_current_user_optional`；守卫换依赖后必须补 `get_current_user` override（同一身份），否则既有用例全 401。属守卫修复的机械随动，不改任何测试断言语义；DEDUP_MATRIX 已登记，PR body 披露。

## D4 ｜ WP7 债务收敛的占用面例外（WP 专项授权）

debt ratchet 实测 7 项新增债务散布在 P4/P5 引入文件（atlas_templates.py、portable_session.py、continuation_tools.py、renderer.test.ts）与 `app/agent_pi_bridge.py`（god_modules 5216）。一般边界是「不改 P2/P4/P5 面」，但 WP7 明文「12-09 波合并后新增的债务一并收敛」且 debt_ratchet_baseline.json 是本波所有物。处置：**行为保持的最小修复**（类型注解、except 分支加 logger、测试文件显式类型、Pi 文件删冗余代码），逐文件登记 DEDUP_MATRIX，PR body 逐条披露。基线只在收敛后用 `baseline` 命令下调。

## D5 ｜ Lockfile 新鲜度根因：上游 PyPI 发版（时间耦合闸），非仓库漂移

**根因**（subagent 只读审计 + 本地复现双证）：12-09 修复（`11e8bd9d5`，17:55 UTC 重编译）执行无误；`git log 11e8bd9d5..HEAD -- requirements*.txt requirements.lock` 为空——#2405–#2409 与直接 push 均未触碰 requirements 面。红灯来自上游发版时间线：lock 定格后 2 分钟（12-09 17:57:48）scikit-learn 1.10.0 上线，随后 48h 内 osmium 4.4.0、huggingface-hub 2.7.0、fastapi 0.167.0、regex 2026.12.10、idna 3.22、filelock 4.5.0、transformers 5.27.1 陆续发布。该步骤「`uv pip compile requirements.txt -o /tmp/requirements.lock.fresh`（从零解析窗口内最新版）+ `diff -I '^#' -q`」是**时间耦合检查**：任何传递依赖发新版必红，与仓库活动无关。uv 版本（0.13.1 pin）与 python 版本（CI 3.12 == 编译口径 3.12）均已排除漂移。

**修复（已实测 EXIT=0）**：
```bash
.venv/bin/python -m pip install uv==0.13.1        # CI 同版
rm requirements.lock                               # 必须：uv 对已存在 -o 目标复用旧钉版（#1734 坑）
.venv/bin/uv pip compile requirements.txt --python-version 3.12 -o requirements.lock
# CI 等价验证（worktree 根执行，uv 需发现 .venv 的 3.12）：
.venv/bin/uv pip compile requirements.txt -o /tmp/requirements.lock.fresh
diff -I '^#' -q requirements.lock /tmp/requirements.lock.fresh   # EXIT=0
```
预期 diff：8 包 16 行（fastapi 0.166.0→0.167.0、filelock 4.4.1→4.5.0、huggingface-hub 2.6.0→2.7.0、idna 3.21→3.22、osmium 4.3.2→4.4.0、regex 2026.12.8→2026.12.10、scikit-learn 1.9.1→1.10.0、transformers 5.27.0→5.27.1），全部在 requirements.txt 声明窗口内，无包增删、pandas/dateutil/sqlalchemy 不动。显式 `--python-version 3.12` 与 CI 无参编译（发现 3.12）的正文已实测逐字节一致。

**口径固化**：等价命令进 `scripts/refresh_derived_artifacts.py`（check 步 + `--lock` 子命令），`--lock` 必须先删旧 lock 且显式 `--python-version 3.12`。结构性残余：仅重编译能绿到下一次上游发版；治本（定时 auto-refresh PR）超出本波授权，PR body 披露。

## D6 ｜ Mypy 棘轮修复面：2 文件 3 错误，行内精确码放行（前 3 → 后 0）

CI 等价环境（独立 venv：mypy==2.3.1 + sqlalchemy<2.1 + aiohttp==3.14.5 +
pydantic==2.13.5 + fastapi==0.156.4 + httpx==0.28.1 + PyJWT==2.15.1，与
production.yml「Mypy Check (allowlist ratchet)」逐字同面）复现 3 错误：

1. `app/core/ssrf_http.py:106` ×2（valid-type + misc）：函数体内惰性
   `import aiohttp` 使 mypy 将 `aiohttp.resolver.DefaultResolver` 视为运行
   时变量，不可作基类。运行时类定义与 DNS 钉语义不受影响 → 行内
   `# type: ignore[valid-type,misc]`（惰性 import 模式保留，避免模块级
   强依赖 aiohttp）。
2. `app/core/signing.py:102`（call-overload）：`token_version: object`（不可
   信输入面签名）使 `int(token_version or 0)` 无匹配重载。提局部变量 +
   行内 `# type: ignore[call-overload]`，运行时逐字节等价。

修复后：CI 等价 mypy 2.3.1 → `Success: no issues found in 41 source files`
EXIT=0；dev mypy 2.4.1（requirements-dev 面，刷新工具 `python -m mypy` 实际
调用面）同绿。allowlist（`[tool.mypy] files`）条目数：**7 → 7（不变，零新增）**。
错误数：**3 → 0**。

## D7 ｜ capabilities 富化缺口（143 项）的清偿方式

subagent 审计结论：143 = capabilities 为空的可执行工具数（`check_tool_descriptor_coverage.py` 实测 `capabilities 79% (missing 143) FAIL`）。合法来源只有两个：register 显式声明 / AlgorithmRegistry 反查派生；**无 docstring 自动富化**（红线「富化必须来自代码事实或既有 registry 引用，绝不虚构」）。

清偿路径：
1. 逐族在 `app/tools/*.py` 的 `register(...)` 补 `capabilities=[<已有 id>]`（多数族已有贴合 id：modelops→model_* 八件套、coordop→coordinate_operations、nearest_facility→closest_facility 等）；
2. 无现成 id 的族（topology_*、print_layout_*、map_series_*、temporal_media_*、project_exchange_*、symbol_*、georef_* 等）按 **planned 先例**（map_design、field_compute、refresh_*、frame_product_* 同款）在 `app/lib/gis/capabilities/` 域包新增 `CapabilityDescriptor(status="planned")` 再声明——planned 豁免 CAPABILITY_NO_PRODUCER/NO_CONFORMANCE finding，不会打红 findings 棘轮；
3. 硬约束：悬空 id = `capability_id_dangling` **fatal**；`suspected_misdeclaration` 棘轮上限 17、当前 16（**仅 +1 余量**）——声明前核对同能力既有 provider 的 output_semantic_type，避免新簇冲突；
4. 重生成：`python -m app.lib.gis.execution_catalog_docs` → `python scripts/gen_quality_manifest.py` →（或一键 `refresh_derived_artifacts.py`）；
5. 重钉 2 处披露态断言：`tests/quality/test_quality_manifest_gate.py` 的 `test_gate_report_contract` 与 `test_legacy_descriptor_gate_script_import_face` 从 `gate==1`/`failing==["capabilities"]` 回钉 `gate==0`/`failing==[]`（12-10 重钉的披露态随本波清偿解除）。

边界披露：register kwarg 与能力词表新增均为**元数据登记**（不改任何工具行为/签名语义）；涉足 P2/P4/P5 引入的工具文件仅限 capabilities kwarg 一行，逐文件登记 DEDUP_MATRIX。findings 棘轮与本债无关的 3 项违规（ALGO_HEAVY_NO_VARIANTS 4>1、ARTIFACT_TYPE_UNTESTED 1>0、TOOL_UNTESTED 27>8）不在本波授权面（P2/P3 测试债），PR body 披露。

## D8 ｜ 环境事实

- 宿主 Python 3.14（PEP 668 externally-managed）；worktree 独立 venv 用主仓 `.venv` 的 3.12.15 解释器创建（`python -m venv .venv`），依赖按 `requirements-dev.txt -c requirements.lock` 安装 —— 与 12-09 P1 D8 同款处置。
- CI 等价命令一律在 worktree venv 内跑；mypy 棘轮命令需按 production.yml 钉版补装 mypy==2.3.1 与带类型依赖。
