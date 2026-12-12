# LEDGER — GOAL-20261210-P5-PI-OBSERVABILITY-CACHE-SCHEMA-SLIMMING

格式：轮次 | 改动 | 验证 | 判定 | 下一步

R1 | W0 环境搭建：worktree(6c8d87af5) + vendor v1.8.0 构建 + pi_doctor 六域基线 + .venv | build EXIT=0；pi_doctor 六域 PASS（strict_ratio=637/672=94.8%，无 cache_hit_rate/provider_switch_count）；BASELINE.md 落盘 | 通过 | 开局三读+subagent 审计
R2 | WP6 新增 scripts/model_catalog_drift_check.py + .github/workflows/model-catalog-refresh.yml | YAML safe_load OK（cron 17 3 * * 1）；本地报告式命令 EXIT=0（key 3f775249b6724b8b 两端一致 NO DRIFT）；负路径（伪造 baseline-key）EXIT=2 DRIFT | 通过 | 等哨兵/审计结果后进 WP3/WP1
R3 | 哨兵三跑：--to main（ddae3d4d0=v1.9.1-177 未发布）+ --to v1.9.0 + --to v1.9.1 三份报告落盘 | 全部 EXIT=0；隔离构建 PASS；契约 23 passed；四栏裁决=不升 pin | 通过 | WP7 文档节后置
R4 | WP3 后端：usage_ledger.cache_hit_rate_view + session/project 汇总加性视图 + doctor surface 域 cache_hit_rate(DB 实测)/provider_switch_count(JSONL 扫描) + routing.record_provider_switch 披露记录器 | 新测试 6 passed；既有 usage 三套件 30 passed | 通过 | WP1 端点
R5 | WP1 前端：pi-observability-panel.tsx（原生 SVG + 键盘可达）+ chat.json 两语种 piObservability 块 + chat-tab 挂载 + vitest 6 用例 | vitest 6/6 passed（含 continuation 回调共 13）；key-completeness 12 passed | 通过 | WP4
R6 | WP2 chaos：routing.record_provider_switch 披露记录器 + resolve_config 切换/回切检测 + chaos 6 用例（切换/三面披露/回切/kill-switch/capability_mismatch 不切换/session 绑定） | chaos 6/6 + 端点 7/7 + strict chaos 回归 22 passed；修了 background=True 误进构造器与 failback from_model 语义 | 通过 | WP5
R7 | WP5：portable_session 决策摘要改分页全量扫描（PAGE=256×16 页上界 + truncated 如实披露 + recent 兼容面） | 新测试 4/4 + portable_session 回归 12/12 = 16 passed | 通过 | WP4 瘦身
R8 | WP4-R8 修粘性域非确定性（sorted(fresh) tie-break） | 三种子（0/7/12345）实测完全一致：34800/43, 56884/62, 57318/64 =清洁前基线 | 通过 | L1
R9 | WP4-R9 L1 投影层剥 pydantic title/default 注解键（ADR-0237 minimal 先例同纪律） | no_domain 30592(-12.1%) network 49268 multi 49884；titles 残留=2 | 通过 | L4
R10 | WP4-R10 L4 降档 11 件 tier1→2（query_local_poi/create_thematic_map/spatial_aggregate/webgis_user_decision/inspect_dataset_readiness/query_local_osm/webgis_visual_evidence_read/spatial_join/buffer_analysis/overlay_analysis/spatial_stats）+ 新增 poi/spatial_ops 紧词表激活域 | no_domain 18316/32(-47.4%/-25.6%) network 36992/51 multi 37608/53 | 通过 | L3
R11 | WP4-R11 L3 预算 22→18KB（防 L1 瘦身被预算回填吃掉）；预算排序测试显式钉 24KB（合成 20000B 假尺寸按旧默认标定，与默认值解耦） | no_domain 18316/32 network 33876/48(-40.4%/-22.6%) multi 34331/50(-40.1%/-21.9%)；目录不变量测试 33/34（唯一失败=test_statistics_domain_activates_count_phrasings 前越权损坏——pristine 基线复现失败，与 L1/L3/L4 全部无关，双重复现） | 通过 | L6
R12 | WP4-R12 L6 list_available_tools domain 枚举/描述重复去重 + 基线重锚（只降）+ 门测两遍 | 重锚后 17988/32, 33548/48, 34003/50（vs 旧基线 chars -41.4%~-51.5%、count -30.4%~-34.7%）；门测两遍 8 passed | 通过 | 文档
R13 | WP7/WP8 文档：SENTINEL §7（v1.9.0/v1.9.1 六步评估）+ 矩阵 C20 第七波补记 + §4.10（H15-H21）+ ADR-0339 + CONTRACT §20.1-20.4 | 文档落盘；C20 行修复 cell 结构（7 cells 与原行一致） | 通过 | 收尾
R14 | 注册回归修复：local_osm/semantic_tools/visual_context_tools 三处既有 tier= kwarg 撞批量插入（keyword argument repeated → 整模块加载失败丢 8 件）→ 改为替换既有 tier=1 合并 domains | 工具数 685（pristine=685）/doctor 672、strict 637/672 (94.8%) 恢复基线；结构门重测=重锚值逐字节一致（17988/32, 33548/48, 34003/50）；test_pi_native_surface 15 passed（manifest 双闸未漂移） | 通过 | 收尾
R15 | 端点测试污染修复（provider_switch 用例补 decision_log._LOG_PATH 补丁）+ 清理误写 logs/tool_decisions.jsonl + doctor 实测路径演示（种子 sqlite：cache_hit_rate=0.5263 (1000/1900 tokens; turns=2)） | 端点测试 7 passed；doctor 六域 PASS + provider_switch_count=0 | 通过 | 收尾
R16 | 对抗 review 返回（P0×0/P1×5/P2×9）→ R16 清偿：披露状态机重构（挂点下沉 route() 变更检测覆盖 turn_strategy 直调路径[P1-3]；failback 三闸：角色自属 from_model/主模型降级码抑制/不归属观察会话[P1-1]；持续故障去重[P2-1]；进程级锁[P2-2]）+ 端点严格会话过滤[P1-2] + 摘要保尾截断[P1-4] + 两件交互工具回退 tier1[P1-5] + workflow label 兜底/issue 去重 + drift 脚本 typed exit 3[P2-7] | chaos 12 + 端点 7 + 摘要 4 + portable 12 + 严格 chaos 9 + runtime view 全绿（50 passed）；首版实现两处测试前提交正（比较基准 prefer 调整、no_capable 场景前提） | 通过 | 终验
R17 | R19 重测重锚：20195/34、35755/50、36210/52（vs 提交前基线 chars -37.5%~-45.5%、count -27.5%~-30.6% 双指标全 ≥20%；vs 本波清洁实测 chars -42.0%/-37.1%/-36.8%）+ 门测两遍 7 passed + ADR/矩阵/CONTRACT 数字与挂点措辞同步 | 门测两遍一致 | 通过 | 终验
R18 | REVIEW.md + P2 处置（5 修 4 披露）+ CacheBar 钳制 + ruff 清零 | vitest 6/6；ruff All checks passed；drift 脚本 typed 3 实测 | 通过 | 终验
R19' | 测试防污染结构化：两测试文件 autouse 重定向 _LOG_PATH + teardown 前后台队列排空（异步补写打回真实路径的竞态根因） | 16 passed + 真实 logs/tool_decisions.jsonl 零创建；doctor provider_switch_count=0 | 通过 | 收尾
R20' | 终验：新 pytest 子集两遍完全一致（141 passed + 1 pre-existing failed + 1 skipped）；ruff/lint/typecheck/vitest 全绿；refresh --check 全 fresh（含 RR 自指环不动点收敛）；边界 diff 零违例；pin v1.8.0 未动 | FINAL1/FINAL2 逐字节同结果 | 通过 | 收尾
完结 | 3 commits（8a0f492d1 feat / 0407c8990 fix(review) / docs 回填）推 origin；PR #2412 已创建未合并（https://github.com/WindWang2/webgis-ai-agent/pull/2412）；不等待线上 CI。未产出面板截图（无 armed 后端会话；面板以 vitest DOM/SVG 断言为结构证据，浏览器级证据归属既有 quality-e2e 车道） | PR 链接 + 全部验收命令结果见 PR_BODY.md | 完成 | —
