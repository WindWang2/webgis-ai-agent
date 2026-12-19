# LEDGER — GOAL-20261218-P6-PI-V1-10-UPGRADE

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

- 第1轮 | worktree + submodule v1.8.0 + 拉标签（v1.10.0=23b38e60d，main=60ec8f044 无新 tag）+ 开局三读（master=fe917e044 含 #2471；open PR/issue=0；矩阵/哨兵/契约文档+构建脚本+上波 PR_BODY 已读）+ 2 个只读 subagent（上游接口梳理 / 宿主消费点清单）| describe=v1.8.0、pin=867444aa 实测；上游结论：协议四文档+rpc 源码+appendUsage+fork/get_tree+事件词表+constrained-sampling 全零 diff；扩展 API 纯新增；1.10.0 有 registerPendingNamespace | 通过 | WP2 gitlink 切换
- 第2轮 | v1.8.0 基线构建（缓存命中 3f775249b6724b8b，model_data=cache）| build EXIT=0，bundle+dist 生成，manifest pin 867444aa6 | 通过 | pi_doctor 基线
- 第3轮 | pi_doctor 升级前基线（主仓 venv 解释器，worktree venv 安装慢未完成）| 8 域全 PASS：683 tools、strict 639/683、tier2 headroom=1522、surface headroom=1372、capabilities 17/17 | 通过 | 预算/gates 基线
- 第4轮 | 预算基线（network tier2 headroom=1522 / dynamic 1372 / multi tier2 1038 / no_domain dynamic 1119）+ structural gates 基线（7 passed, 1 skipped）| 两基线落盘 | 通过 | WP2① gitlink 切 v1.10.0
- 第5轮 | WP2①②：gitlink 867444aa→23b38e60d（v1.10.0 标签提交，mode 160000）+ 在线构建（缓存键 843110b7616ae3bb miss→在线 1 次，收割缓存）| build EXIT=0，manifest pin 23b38e60d entry sha16 4b1b16518f3704fe；describe=v1.10.0；floor v1.5.1 不动 | 通过 | doctor
- 第6轮 | WP2③④⑤：pi_doctor（无 FAIL，vendor WARN=提交前预期；tier2 headroom=1522/surface 1372 与基线逐字节一致）+ 契约 23 passed（golden 零变化）+ PI_JOURNEY_E2E 1 passed（36.78s）| 三验证全绿 | 通过 | C项复核+WP3
- 第7轮 | WP2⑥+WP3：C 项本机 diff 复核（四文档/rpc/constrained-sampling 零 diff；扩展 API 纯新增；reachesTools Breaking 宿主零消费）+ 钉版测试 v1.8.0→v1.10.0 + 升级唯一提交（gitlink+钉版适配）+ 单测子集 32 passed | 提交 66d752b6e 后钉版哨兵转绿 | 通过 | WP4
- 第8轮 | WP4 registerPendingNamespace 受控实验（3 轮内迭代：pi.events.on→pi.on、new_session 触发 session_start、getAllTools→fixture 本地计数）| 1 passed（8.90s）；时序契约+命名契约+声明面逐名一致；eager 1413ms / pending 1508ms；预算余量增加=0 → 不保留生产开关 | 通过 | WP5
- 第9轮 | WP5：评估测试（3 轮内迭代：TaskDecision 形状/真实任务字面量/分桶修正）+ 阈值全绿（回归0/一致1.0/健康回落0.0/注入1.0/p95=31.7ms）+ 缺省翻转（未设=启用，=0 强制关闭）+ 相邻消费面 56 passed | 决策辅助全相关 71 passed | 通过 | WP6
- 第10轮 | WP6 四项实现+用例（6 轮内迭代：walk 早退 continue、additionalProperties 误嵌套、boom store 钩错方法、stub 不完整）| 三文件 41 passed；预算余量 1522/1372/1038/1119 与基线逐字节一致；gates 9 passed 1 skipped | 通过 | WP7 哨兵
- 第11轮 | WP7 哨兵复跑 --from v1.10.0 --to main（隔离克隆）| main=1d5e811fe（2829 领先，无新 tag）：四文档零 diff + 隔离构建 PASS（缓存 843110b7616ae3bb 播种）+ doctor 全 PASS + 契约 23 passed；报告落盘 + 哨兵 §13.2 | 通过 | WP8
- 第12轮 | WP8：ADR-0353 + 矩阵（头部/§3 六步记录/§4.15 H43-H48/§5 pin 表）+ 哨兵 §13 + 契约 §15.2/15.2.1 + DECISIONS WP5/WP6/WP7 节 | 文档提交 | 通过 | 验收
- 第13轮 | 验收：ruff（本波 13 py 全清；master 既有 DTZ001=P2 文件如实披露）+ 边界 diff 30 文件无越界 + diff --check 通过 + 新增子集连跑两遍各 147 passed + doctor 终态 vendor PASS pin ok v1.10.0 | 全绿 | 通过 | review
- 第14轮 | review 前置自查：组合关键字分支（anyOf/oneOf/allOf）补入嵌套护栏 + fork-merge HTTP 消费方形状兼容确认（session_fork.py .get() 透传）+ decision_log append-only 注释自证 | 生产面 8/0 不变、16 passed | 通过 | 独立 review 回填
- 第15轮 | 独立 review 返回（无 P0 / P1×5 / P2×7）→ 全部清偿（P1-1/2/5 代码修、P1-3 口径、P1-4 已在库+补测试、P2-1/2/3 代码修、P2-4~7 记录）+ PR_BODY 回填 + REVIEW.md 落盘 | 子集 149 passed；ruff 本波文件全清 | 通过 | PR
