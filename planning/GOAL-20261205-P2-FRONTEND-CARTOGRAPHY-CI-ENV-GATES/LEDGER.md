# LEDGER — GOAL-20261205-P2

Oracle：任务书验收清单逐条（PR body「验收命令与结果」同构）。迭代上限 15 轮。

| 轮 | 改动 | 验证结果 | 通过否 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-20261205-p2`（分支 zcode/p2-frontend-cartography-ci-env-gates-20261205-fdb208fb）+ pnpm frozen install + 开局三读（master 零漂移、open PR=0、contract run 47531752689 failure/P1 面、ledger 格式） | 基线事实逐条实测；2 只读 subagent 审计（制图门根因 / CI 环境 SSRF）返回 | 通过 | 逐包修复 |
| 1 | WP2：REVIEW.md 守卫 oracle 自述行去 file 协议绝对链接字面量（改「file 冒号 + 三条斜线形态」表述） | 守卫 pytest 2 passed；file 协议绝对链接 grep（docs+planning）0 命中 | 通过 | WP1 |
| 2 | WP1 定位：两红灯单跑均绿→全量 test:ci 首跑（7094+ tests）退出码 0（任务书 CI 证据取自 f1ae2449 非本基线；i18n 缺键已被 7095f4c9e 修）；但 NaN 用例实测 flake ~1/6 → 根因 = useDialogFocus 50ms 延迟初始聚焦抢焦点（键盘事件落关闭按钮） | 全量绿 ×1；flake 复现 2/12；根因实锤 | 通过 | WP1 修复 |
| 3 | WP1 修复：use-dialog-focus 焦点守卫（产品缺陷）+ fake-timers 回归 + delivery-dialog 参数化 5 形态用例（逐键过滤语义：'-3'→'3'，NaN/Infinity/字母全拒） | 两文件 17 passed；delivery-dialog 连续 6 遍 12 passed（flake 清零） | 通过 | WP3 |
| 4 | WP3 四处：生成器脚注同步 docs 真值（不盲跑再生成）→ 再生成 5 doc 零漂移；+3 模板条目（default/category/range 三变体全缺）；v4 计数 24+注释；corpus 排除集 +scale_portrayal_cases（G27 语料共目录事实） | catalog_docs/v3/v4/corpus/parity 40 passed；component-catalog.md 生成更新合法（113 模板行） | 通过 | WP4 |
| 5 | WP4：production.yml 四处 apt 扩三包；PostGIS 用例 profile allow_private=True（无 env 开关，代码为准）；temporal_media fixture 角色 editor（scope matrix 收紧的第二层红灯） | YAML ×3 OK；ruff 0；环境型 164 passed/1 skipped；SSRF 安全 74 passed（1 既有基线红）；SSRF 两态机制实证（默认拦/放行） | 通过 | WP5 |
| 6 | WP5 取证：dev-only 诊断柄；行主序误算纠正后 anchorNdc x=0/y=-5.61 → 眼位反解 z=-0.0014（地下 48km）→ 根因 = cloud 兜底 DEM 空转劫持 mainMatrix（terrainRttPosMatrix32f）+ 桥默认 easeTo 覆盖 fly_to bearing；修复：applySpecTerrain3D 三态 + scene-camera-bridge 决策面 + settle 补帧（defense-in-depth）+ 两态取证断言（retries 保持 0） | vitest scene3d/terrain 135 passed（+9 新回归）；j9 ×2 绿（7.9s/7.2s）；修复后 anchorNdc=[0,0]、眼位 +908m、网格 6/7 命中；smoke ×2 见第 8 轮 | 通过 | WP6 |
| 7 | WP6：台账补账 40 行（PR 号经 gh merged 权威映射，修「首个 # 号」误取） | +52 行纯插入；40=40 核验；零改写 | 通过 | 终验 |
| 8 | 终验：lint/typecheck/test:ci ×2/build/pytest 全口径/smoke ×2（smoke 第一遍 19 passed/2 skipped 已完成；j9 修复后比基线多 1 条） | 见 PR body 验收清单实测记录 | 进行中 | review → PR |
| 9 | 终验落地：lint 0；typecheck 0；test:ci ×2 = 765 files / 7132 passed + 1 expected fail（双遍一致）；build 0；制图全套 4429 passed / 3 failed（净基线 stash 实证 = 既有红：label_authoring + memory_governance×2）；golden 605 passed（GOLDEN_CORPUS_UPDATE=1 入库 3 快照，零改写既有）；环境型 164 passed / 1 skipped；smoke ×2 = 19 passed / 2 skipped；守卫 2 passed + grep 0（自家 planning 文档一度写回字面量被守卫抓到，已清） | 全部 Oracle 命令实测通过 | 通过 | review |
| 10 | 独立对抗 review：**ACCEPT**（0 P0 / 0 P1 / 1 P2 / 5 P3）；当场清偿 2 项——j9 态 B 判据 JSON 键序正则 → JSON.parse 结构化判据（P3）+ 台账补账节措辞精确化（P3）；P2（cloud 兜底收窄 follow-up 登记）与余下 P3（诊断柄单槽/settle 跳过优化/门控口径统一/sceneActive helper）登记 REVIEW.md 清偿表为后续打磨 | j9 smoke 复验 ×2 = 19 passed / 2 skipped；map 套件 576 passed；lint/tsc 复跑 0 | 通过 | 提交 PR |
