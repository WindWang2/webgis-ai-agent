# LEDGER — GOAL-20261215-P2-SHARD-REDLIST-FINAL

格式：`轮次 | 改动 | 验证 | 判定 | 下一步`（goal-loop 单一改动纪律；验证命令均在本 worktree，
`--no-cov -p no:cacheprovider`，单命令 ≤10 分钟帽）

- R1 | worktree + uv venv(3.12, lock) + frontend pnpm | 安装 exit 0 | ✅ | 开局三读
- R2 | 无改动；三读（0 open PR/issue；production.yml:435-436 确认分片命令） | — | ✅ | WP2 定向复跑
- R3 | 无改动；live_registry+structural 定向 | 6+7 passed / 1 failed（multi_domain 39940>39467） | live_registry✅ structural 归属中 | debt_ratchet + golden
- R4 | 无改动；debt_ratchet check | 4 类违规明细取回 | ✅（记录面） | 违规 git 归属
- R5 | 无改动；golden 单跑 | 6 passed（间歇不复现） | ✅ | 污染源定位
- R6 | 无改动；探针 v1（tool_metrics error 毒化） | finalize_display 仍可达 → 假设排除 | ❌换假设 | 代码审读
- R7 | 无改动；CI 历史 log 取回（shard6 gw3） | 失败形状固定（surface 前 8 名恰缺 finalize_display） | ✅ | 结构键审读
- R8 | 无改动；临时 worktree @60cdbfe14 环境等效 + 逐工具字节差 | 旧树恰 39467；+473=switch_base_layer+389/update_layer_appearance+84 | ✅ structural 归属闭环 | golden 探针 v2
- R9 | 探针 v2（status 突变→毒快照缓存→干净 registry 命中） | B2 finalize_display 不可达（= CI 形状） | ✅ 根因实锤 | 夹具修复
- R10 | test_pi_surface_metrics.py：autouse 失效夹具 + 2 回归守卫 | 首跑守卫例红（毒 descriptor 缓存自毒化） | ❌ | 毒例缓存自愈
- R11 | 毒例自愈 `_descriptor_cache` | 8 passed；单跑/整文件均绿 | ✅ | 两遍复跑
- R12 | 无改动；删除探针文件；文件两遍 | 8 passed ×2 | ✅ | WP4
- R13 | test_pypdf_lock_compatibility.py 下限重钉 | 14 passed（与 dateutil 合跑） | ✅ | dateutil 闸
- R14 | test_dependency_runtime_compatibility.py 契约重钉 | 同上 14 passed | ✅ | osmium/pypdf 抽样
- R15 | 无改动；osmium + pypdf 抽样 | 16 passed / 18 passed | ✅ | WP3
- R16 | 无改动；#2442+#2445 测试面 9 文件 | 119 passed + 1 skip | ✅ | #2446 面
- R17 | 无改动；#2446 测试面 13 文件 | 287 passed | ✅ | WP1 剩余面
- R18 | 无改动；WP1 批1（10 文件） | 90 passed | ✅ | 批2
- R19 | 无改动；WP1 批2（7 文件） | 128 passed | ✅ | 批3a
- R20 | 无改动；WP1 批3a（9 文件） | 158 passed / 2 failed（派生 staleness：manifest + frontend-behavior） | ❌ | 派生刷新
- R21 | 刷新链（三生成器 + refresh + staleness） | 新缺陷：behavior 再生成 0 behaviors（提交版 2）；readiness 自指环；lock 被重写 | ❌ | 上限修复
- R22 | gen_frontend_behavior.py 上限 800→1600 | behavior_count=2 恢复 | ✅ | 收敛链
- R23 | 更账本→生成→更账本→生成→check；lock 还原 | readiness --check ok（NOT-READY=master 预期）；staleness fresh；lock 零 diff | ✅ | 四闸复跑
- R24 | 无改动；四闸复跑 | 65 passed | ✅ | WP1 批3b
- R25 | 无改动；WP1 批3b（4 文件） | 104 passed + 1 skip（既有 pyarrow 环境型） | ✅ | WP1 记账
- R26 | BASELINE.md 落盘（52 项对账 + 残余终态） | — | ✅ | ruff
- R27 | ruff 存量清偿（REPO 笔误 + F401×4） | ruff 0.16.8 exit 0；4 文件 39 passed | ✅ | 提交
- R28 | 提交 84cc20bd0（单一改动集） | 边界自检（占用面零触碰） | ✅ | WP6 六分片
- R29 | 六分片串行链（-n 2 loadfile，40 分钟帽/分片，串行一遍） | 分片 1/2/5/6 完成（失败集见下表）；分片 3/4 帽到 exit 124（97%，已观测 F 标记 1/4，具体用例未知） | ✅（如实标注） | 新失败分诊
- R30 | 无改动；三新失败单文件复跑（ws_collab+chaos 合跑、scale 单跑） | 10 passed / 4 passed → 负载型间歇三例 | ✅ | 验收 Oracle
- R31 | 无改动；Oracle 两件套 | 59 passed | ✅ | WP8
- R32 | 无改动；WP8 第二遍（依赖两文件 + ruff 四文件） | 14 passed / 39 passed，两遍一致 | ✅ | WP7
- R33 | SHARD_RED_LIST.md 重写（314a441fa 实测版头 + 12-14 版存档）；BASELINE 绝对路径转述 | test_docs_no_absolute_file_links 2 passed；账本仍 fresh | ✅ | review

## WP6 六分片结果表（收尾前各一遍；314a441fa + 84cc20bd0）

（分片跑完后填写：每分片 失败数 / 失败集 / 超时标注）

| 分片 | 结果 | 失败集 |
|---|---|---|
| 1 | 完成 27:04（exit 1） | 1 failed：test_ws_collab_reauth::test_disabled_account_closes_on_periodic_reauth（worker gw1 崩溃；单跑绿 → 负载型间歇）；golden 门 8 例全绿 |
| 2 | 完成 31:58（exit 0） | **0 failed**（5287 passed） |
| 3 | **未跑完**（40 分钟帽 exit 124，进度 97%） | 已观测 1 个 F 标记，summary 未及打印、具体用例未知 — 如实标注 |
| 4 | **未跑完**（40 分钟帽 exit 124，进度 97%） | 已观测 4 个 F 标记，同上 |
| 5 | 完成 26:31（exit 1） | 2 failed：test_debt_ratchet（P1 残余）+ test_f6_cancel_mid_wave（to_thread 残留竞态；单跑绿 → 负载型间歇） |
| 6 | 完成 35:01（exit 1） | 2 failed：test_context_schema_bytes_gate[multi_domain_turn]（#2446 归属）+ test_scale_20k（worker 段错误 Fatal；单跑 4 passed → 负载型间歇） |

## WP8 两遍一致性（本波修改的测试文件）

| 文件 | 第 1 遍 | 第 2 遍 | 一致 |
|---|---|---|---|
| tests/unit/test_pi_surface_metrics.py | 8 passed（R11） | 8 passed（R12） | ✅ |
| tests/test_pypdf_lock_compatibility.py + tests/test_dependency_runtime_compatibility.py | 14 passed（R13/14） | 14 passed | ✅ |
| ruff 修复面 4 文件（39 passed，R27） | 39 passed | 39 passed | ✅ |
- R34 | review 清偿：P1-1 红灯清单双口径、P2-1 dateutil 表述收窄、P2-2 顺序耦合登记、P2-3 fp 缓存同步清、P3 计数/引用/改名/分桶加注 | pi_surface 8 passed ×2（编辑后状态）、gen_frontend_behavior 再生成字节一致（diff 0）、docs 链接闸 2 passed、绝对路径 rg 0 命中、ruff 复绿 | ✅ | 提交全集 + PR
- 完结 | PR #2460 已创建未合并（https://github.com/WindWang2/webgis-ai-agent/pull/2460）；worktree 保留 | 验收清单逐条达成（分片 3/4 未跑完已标注除外） | ✅ | 合并由人工裁决
