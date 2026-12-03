# DECISIONS — P1 基线门禁收口与真相回填

## D1 基线前移，以实测为准
任务书基线 `bf00e4a10` 已前移至 `ca20baee6`（#2314/#2316/#2318/#2343/#2344/#2345/#2346 全部合并，开放 PR 清零）。全部「已核对事实」按新基线重验后执行：manifest 已 fatal=0（#2316 于 12-02 重生成）→ WP1 的重生成变为「验证可复现 + 吸收 #2314 新工具面（tool 669→681）」；strict 逃生从 3 处扩散为 28 处 → 按验收标准（rg 0 命中）全量摘除；xfail 33→11 → 台账按实际 11 条建账；#2345 已合并 → ruff 直接全绿，PR body 无失败清单。

## D2 守门 job 安装口径：contract 车道同款 lock 约束安装
任务书括注「只装 pydantic + pyyaml + requests」与「运行 conformance 测试」矛盾：干净 venv 实测 conformance 经 `app.models.db_model` 拖入 sqlalchemy（ModuleNotFoundError）。采用 `pip install -c requirements.lock -r requirements-dev.txt httpx coverage==7.17.1`（与 test-backend 完全同款，contract.yml 亦为 lock 约束安装）。

## D3 CHANGELOG 的 Unreleased 段折叠
`## [Unreleased] - GOAL-20261130-05` 段（ADR-0313 有界批次，随 #2312 入库）与 0.1.5 的 #2312 条目重复 → 移除 Unreleased 段，其内容由 #2312 一行条目承载（详情留 PR/ADR）。0.1.5 节严格 159 条 `- PR #N` 行。

## D4 主题分组规则（确定性、可复核）
优先级：override 显式裁定（14 条）→ `chore(deps`/`fix(deps)` → 依赖机器人；`docs` → 文档；Pi 关键词（\bPi\b/pi-gis/(pi)/会话模型/ChatEngine/goal_repair）→ Pi 原生运行时；制图关键词 → 制图与出版；数据关键词 → GIS 数据与语义；场景关键词 → 场景与时空；模型关键词 → 模型与技能演化；兜底 → 评审修复。fix 类按其领域词归组（如 fix(data) → 数据），无领域词的修复波（CI/e2e/frontend/迁移/整合合并）归评审修复。subagent 核对采纳的 2 处修正：#2126 → Pi 原生运行时（turn 回执 ADR-0295）；#2288 → 评审修复（整合合并统一口径，与 #2281/#2322 一致）。保留 2 处弱嫌疑并记录：#2090（任务验收与有限修复闭环 → 主题即验收修复）、#2289（会话文件面板 → 与 #2311 文件生命周期同主题）。

## D5 check_dependency_consistency 纯标准库（不用 packaging）
contract.yml 的调用在 `pip install` **之前**，不能假设第三方包在场 → 全程 stdlib：PEP 503 包名规范化 + 简化 PEP 440 排序键（release 尾零弹出、final > rc/beta > dev、postN 计正、`~=` 用未弹零的原始 release 前缀）。真实文件口径（54 需求全部被钉版满足，rc=0）只记 BASELINE，不进测试断言。

## D6 xfail 棘轮的首例摘标
`test_python_twin_evaluates_case_expression` XPASS 3/3 稳定且代码已修（mapspec_to_svg.py `_resolve_paint_value` 表达式求值，#1726 项 2）→ 摘除 xfail、测试保留为常规通过（台账 11→10，只减不增首次兑现）。h02 另两处 strict=False 按任务书要求补写摘标条件。`tests/unit/test_pi_native_surface.py` 归 P5，只在台账标注、不改文件。

## D7 runtime 产品代码里的 GIS_MANIFEST_STRICT 文案不在本 PR 范围
`app/lib/gis/runtime_manifest.py`（docstring/报错文案，:782 降级开关本体）保留：验收 oracle 只要求 tests/ 零命中；「彻底移除运行时降级开关」是行为变更，超出本 PR 边界，留后续决策。

## D8 既有本地环境失败：survey_api_routes::test_frame_and_survey_flow_via_rest
401（`/survey/create` 会话归属校验）。stash A/B 证明 master 原版在本机同点同错（本地 Redis 16379 拒连 + 无 .env；CI 环境变量同样失败）；CI shard 6 覆盖该文件，以线上为准。本地验收子集对该用例做 deselect 并在 PR body 披露。

## D9 旅程测试未在本地运行
25 个改动测试文件中的 22 个 Pi 旅程文件受 heavy/node/vendor 门控，本地按既有 skip 规则跳过（审计确认 skip 只依赖 PI_JOURNEY_E2E / node / vendor 三条件，与本次摘除的 env 无关）；py_compile + pytest --co 保证导入面完整；PR body 写明「旅程本体未在本地运行」。
