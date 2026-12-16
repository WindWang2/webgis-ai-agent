# REVIEW — GOAL-20261215-P2-SHARD-REDLIST-FINAL

- Reviewer：独立只读 subagent（Explore，与实现者分离上下文）
- 范围：`git diff origin/master` 全集（已提交 84cc20bd0 + 工作区未提交 planning/红灯清单）
- 结论：**ACCEPT-AFTER-FIXES**（P1 两项已在本波收尾提交前清偿，见下）
- 计数：P0 ×0 / P1 ×2 / P2 ×3 / P3 ×4

## 逐项核验结论（A–G，均附现场证据）

- **A 边界 PASS**：app/、frontend/、requirements 三件、CHANGELOG、debt 基线、主账本 diff 为空；派生文件均为指纹/时间戳类再生成（catalog 计数未变、manifest 索引为滞后收敛），无手改掩盖。
- **B golden 夹具 PASS（两处表述瑕疵见 P2-2/P2-3）**：setup 前失效（承重半边）+ yield 后失效时机正确；毒例方向正确、非空守卫；`_descriptor_cache` 自愈必要且方向对；原 6 例断言一字未动。
- **C 依赖两闸**：pypdf 三面一致 PASS；运行时 tz/DST 探针逐字保留 PASS；dateutil 守卫的「等强」宣称不成立（P2-1，已改口径）。
- **D 扫描上限 PASS**：跟踪数 809 属实；迭代实为 811（2 个 .snap 占位），behavior 文件排序位 807 > 800 截断成立；产物与提交版逐字节相同，修复诚实（P3-1 注释口径已补）。
- **E ruff 存量 PASS**：REPO 笔误属实（必 NameError）；F401 删除经 grep 核对无误伤。
- **F 数字 PASS、头条口径 FAIL（P1-1，已修）**：分片读数与 `/tmp/p2final-shards/` 原始 xml/log 逐项吻合；52 项算术自洽；「无归属 = 0」头条与未跑完披露矛盾。
- **G 路径**：工作区 PASS；已提交版 BASELINE 含绝对路径（随 P1-2 一并提交工作区全集后消除）。

## 问题清单与清偿

| ID | 内容 | 处置 |
|---|---|---|
| P1-1 | 「无归属失败项 = 0」头条与分片 3/4 的 5 个未归属观测标记矛盾 | **已修**：红灯清单头条与归属统计改述为「已跑完四分片无归属 = 0；分片 3/4 共 5 个 F 标记未能归属」双口径（`SHARD_RED_LIST.md:13-15,79-80`） |
| P1-2 | 关键修正仅在工作区、HEAD 不达标（绝对路径 + 六件套未入库） | **已修**：本提交一次性纳入工作区全集（2 改 + 6 新）+ 红灯清单重写；提交前 rg 绝对路径零命中复核 |
| P2-1 | dateutil 闸「等强」宣称不成立（跨组合禁止退役后声明面单独解析可命中损坏组合） | **已修（改口径）**：红灯清单 §四与 PR body 改述为「跨组合禁止退役、单窗有界 + 锁定对探针承重、声明面组合风险由依赖波承担」；依赖声明本身归 P1，不回滚 |
| P2-2 | 幸存例「全新干净 registry」表述不实 + 顺序耦合未登记 | **已修**：docstring 改述为同一 module registry + 显式顺序耦合登记（须紧随毒例、单跑真空通过） |
| P2-3 | 毒例自愈不完整（`_descriptor_fp_cache` 未清、「逐位一致」过强） | **已修**：恢复分支同步 pop `_descriptor_fp_cache` 条目，注释收窄为本例触碰面还原并注明 register 路径先例 |
| P3-1 | 扫描计数 809 vs 迭代 811 口径差 | **已修**：`gen_frontend_behavior.py:29` 注释补「含 2 个 .snap 共 811、排序位 807」 |
| P3-2 | §三交叉引用错位 + 毒例名与断言相反 | **已修**：引用改 §二；毒例改名 `test_snapshot_poison_reproduces_unreachable` |
| P3-3 | requirements.txt 陈旧注释（pypdf <7.3 / pandas·dateutil <3 意图） | 记录移交 P1（依赖文件，本波正确避让；测试注释与 PR body 均已点名） |
| P3-4 | 「49 绿」分桶口径易误读 | **已修**：BASELINE 结论加注「49 为剩余桶，已清偿/已隔离两项当前亦绿」 |

## 未清偿项（均正确归属、留红，本波不越界）

1. 分片 3/4 的 5 个 F 标记待后续波补跑归属（红灯清单保留双口径计数）。
2. debt_ratchet 四类增量待 P1 重钉/清偿（逐 commit 归属见 BASELINE §二.1）。
3. structural_perf +473 待 #2446 域显式抬基线（本波基线不动正确）。
4. native 层间歇（worker 段错误/崩溃、取消收敛残留）待后续以 faulthandler 转储定位，本波归类披露。
5. 可用性快照结构键缺 status/lifecycle 的产品面根治待 P5 登记（本波仅受害文件夹具隔离）；依赖声明面组合风险与陈旧注释移交依赖所有者（P1）。

**复核**：P1 两项修复后重跑受影响验证（pi_surface_metrics 两遍、gen_frontend_behavior 再生成字节一致、docs 链接闸、绝对路径 rg）全过（见 LEDGER R34）。
