# LEDGER — P1 master 门禁回绿与文档真相收口

| 轮 | 动作 | 验证 | 结果 |
|---|---|---|---|
| 0 | worktree `../wt-20261204-p1`（基线 d73b0d47d）+ 开局三读（PR 清单仅 #2354；contract run 47340223546 红）+ planning 目录建立 | `git log origin/master -1` | 与任务书零漂移 |
| 1 | venv：系统 python3.14 违反 requires-python → `uv venv --python 3.12` + lock 安装 | `python --version` | 3.12.15 ✓ |
| 2 | WP1 基线复现：字段契约闸红，端点新增恰 9 条 | pytest | 复现 ✓ |
| 3 | WP1 刷新快照（`API_CONTRACT_FIELDS_UPDATE=1`）→ 复跑绿；diff 67 insertions/0 deletions 纯新增 | pytest + `git diff --stat` | 绿 ✓ |
| 4 | WP1 TS 镜像核对：8/9 已有；补 `diffModelDocuments` + 类型（model-authoring.ts）；`pnpm run typecheck` 绿；compat 闸 15 passed | tsc + pytest | 绿 ✓ |
| 5 | 前端依赖安装 + WP2 本地复现 run1：17 passed/1 failed（j9 60s 超时，canvas.click 被准星命中点拦截 78+ 次） | playwright | 复现 CI 签名 ✓ |
| 6 | 只读 subagent ×2：ADR 引用消歧审计（裁决 11:9 / 13:2 / 29:19 → 0320/0321/0322）+ e2e 失败定位审计（j55 import 已修；j9 几何碰撞 + 射线 miss） | — | 报告采纳 |
| 7 | WP3：`git mv` ×3 + 四篇标题改号/统一 + 27 处引用精确改写（断言脚本全中） | `rg "^# ADR-03(13|14|17)"` 各恰 1 | ✓ |
| 8 | WP2 修复：j9 偏移 +16px 点击（确定性缺陷=几何碰撞）；产品代码零改动 | run2/run3 | 点击落地，拾取仍 miss |
| 9 | WP2 深挖：临时诊断旅程取证——资产 mounted、相机 bearing 20（fly_to 0 未应用）、四偏移点 hit:null、pitch 0 探针同 miss → 判环境型；诊断旅程删除，正式 journey 加失败取证输出（不改断言） | run4 | 取证生效 ✓ |
| 10 | WP3 收尾：`tests/test_adr_numbering.py` 棘轮（108 篇存量豁免）+ contract 测试号段扩展 + RENUMBERING_MAP 增补 + RELEASE_READINESS 双文件移除消亡条目；棘轮首运行抓到 0316 标题写 0315 → 修正 | pytest | 5 passed ✓ |
| 11 | WP4：26 行 file 协议绝对链接清零（22 链接 + 4 栈帧/字面量）；守卫测试新增 | 验收 grep（file 协议三斜线模式）docs+planning = 0；pytest 2 passed | ✓ |
| 12 | WP4：README Phase 6 ✅ + 承载模块；技术方案说明书同步；CHANGELOG 0.1.6（14 条=合并数） | grep oracle + 数字比对 | ✓ |
| 13 | WP5：lakehouse_schema 30 处 min_items/max_items → min_length/max_length + 等价测试 6 条；contract 告警 45→13（残留全在 cube_window_schema，边界外） | pytest 16 passed（契约闸不回退） | ✓ |
| 14 | 终验 A：ruff（0.17.6）全绿；新增 pytest 子集连续两遍 13 passed；边界自查（唯一让步 PI_UPSTREAM_SENTINEL 4 链接，D9） | ruff + pytest ×2 | ✓ |
| 15 | 终验 B：独立 review subagent → 结论 FIX-FIRST（P0×1 自败守卫 / P1×2 死链+记账 / P2×3） | review 报告 | 见 REVIEW.md |
| 16 | 清偿:P0-1 planning 9 行字面量改写;P1-1 21 处链接按深度补 `../`(逐链接 exists 断言+全量复核 NONE);P2-1 0322 编号注记;P2-2 豁免清单冻结断言(len==108);P2-3 空文件防护;P3 lakehouse 静态检查改 `__file__` 相对 | 链接解析复核 dead:NONE | ✓ |
| 17 | 复跑记账(P1-2):新增子集 **14 passed**(+1 冻结断言);字段闸+compat **16 passed**;ruff 全绿;typecheck 退出码 0;守卫 planning 目录 0 命中 | pytest/ruff/tsc | ✓ ACCEPT |
| 18 | 收尾:commit 73ca412bb(基线 d73b0d47d 上,未 rebase 漂移)→ 快照复核 1 passed → push → **PR #2356** 创建(未合并、未等线上 CI);worktree 保留 | PR https://github.com/WindWang2/webgis-ai-agent/pull/2356 | ✓ 完结 |
