# REVIEW — GOAL-20261210-P3 独立对抗 review 与清偿

审查者：独立对抗 review subagent（只读，独立于实现者）。审查对象：`git diff origin/master` 全量
（11 个 tracked 修改 + `.gitignore` + 未跟踪 planning 目录与 `scripts/check_shard_order_independence.py`）。
审查者亲跑/复核：分片 4 清单 488 模块、`tac` 逆序清单、修复前 19/16/19 failed、修复后三遍与逆序
均为 5747 testcases / 5726 passed / 21 skipped / 0 failed、`--compare-only` OK、断言强度清单、
README 命令与 `quality-e2e.yml` 一致性、二进制资产回滚、新脚本 gitignore 白名单。

## 结论

**ACCEPT-AFTER-FIXES**。计数：**P0 × 0 / P1 × 1 / P2 × 6 / P3 × 7**（合计 14）。

## 逐条与清偿

| # | 级 | 发现 | 清偿 |
|---|---|---|---|
| 1 | P1 | `app/tools/ogc_service_tools.py` 产品修复越出本波可改面（P2 波曾占 `app/tools/**` 登记/descriptor 面），且 DECISIONS 称「非行为变更」不准确 | 保留最小 hunk（不修则该例无法以不弱化断言方式转绿）；PR body 顶部单列跨波同步请求（P2-F2 先例：行为修正 + 点名 owner + 可 revert 单 hunk）；DECISIONS D4.2 改「error_type 契约修正，旧字面量调用方需对齐」；DEDUP_MATRIX 登记 |
| 2 | P2 | `check_shard_order_independence.py` 只比失败集，worker crash/截断 junitxml 可静默漏报 | 退出码 ∉{0,1} 拒裁（返回 2）；testcase 计数一致校验；`--expected-modules` 须覆盖 manifest 模块数；复核 `testcases=5747/5747` + `ORDER-INDEPENDENCE OK` |
| 3 | P2 | `test_data_plane_boundaries` 收窄后任意函数内 import 均可豁免，绕过面过大；`app.api` 精确形态漏判 | 双层扫描：import-time 严格 + 函数体级显式 `FUNCTION_LAZY_API_IMPORT_ALLOWLIST`（唯一条目 chat/portable_session.py 附理由）；`_is_api_module` 覆盖 `app.api` 与 `app.api.*`；2 passed |
| 4 | P2 | SHARD_RED_LIST 总账把 12-07 数据混入「12-09 P2 终验」列，合计 181 非 P2 末值 | 总账改四列（12-06 基线 / 12-07 旧账 / 12-09 P2 终验 / 本波）逐格标源；删除混合合计；P2 未覆盖分片标「未覆盖/未复测」 |
| 5 | P2 | PR body/PLAN 的「六分片残余 0」夸大（仅分片 4 实测） | 口径改为「分片 4 残余 0；他片引用 P2/旧账标注 + 1 例新披露」；未复测分片如实标注 |
| 6 | P2 | PR body 中 test_georeferencing_api 401 状态自相矛盾（实测 4 passed，残余/Out of Scope 仍列 401） | 按实测统一：401 已在 master 清偿；两处残余表述删除 |
| 7 | P2 | Review 节占位符未填，REVIEW.md 不存在，改动清单漏守卫用例与 .gitignore | 本文件落盘；PR body Review 节回填；改动清单补齐 |
| 8 | P3 | 守卫只覆盖字面 `setitem`，`setattr(…, "dependency_overrides")` 等形态漏检 | 增加 setattr 模式 + 负向 fixture 两行点名；7 passed ×2 |
| 9 | P3 | `dataset_semantics` 的 `set_session_local_factory` 模块全局注入无恢复 | try/finally 复位 None；16 passed |
| 10 | P3 | 行号/证据引用过期（：150 先例→156、g48:216→220、逆序 xml 名、/tmp 历史证据） | 全部更新；/tmp 证据标注为执行机临时文件 |
| 11 | P3 | 「每分片 462–482 模块」与当前清单不符 | 更新为「分片 1 489、分片 2–6 各 488；testcase 5747 = 5726 + 21」 |
| 12 | P3 | 顺序独立性命令与「两遍」表述不准确（lint/typecheck 次数） | 证据与命令逐条对应；按实际次数如实列（lint 一次、typecheck 两次、ruff 多遍） |
| 13 | P3 | 「分片 1/5/6 测试零触碰」不实（守卫落分片 1 既有文件） | 改为「分片 4 清单不变；守卫落分片 1 既有文件并单独两遍验证；请 P2 owner 知悉」 |
| 14 | P3 | 脚本 `--root` 与 pytest cwd 不一致时 manifest 路径错位 | 非仓库根 `--root` 直接报错拒绝 |

## 未清偿项

无未处理 P0/P1。P1-1 的处置形态为「跨波同步请求 + 可 revert 单 hunk」（P2-F2 先例），已在 PR body
顶部与 DEDUP_MATRIX 登记。

## rebase 后增记（2026-12-12 晚）

独立 review 完成于 rebase 前树。提交前 origin/master 两度前移
（`6c8d87af5`→`ec60e6d24`，#2410–#2413，210 文件 +19k 行）——零冲突 rebase 后按本波既有
取证纪律对新增面自证：

1. **新清单翻转 7 例**（ABI profile×5、registry parity×1、workflow_guards manifest-stale×1）
   ——根因 = runtime manifest 进程级缓存跨文件残留（与 review 确认的 D6 同类：共享进程状态
   泄漏）；夹具级 hermetic 修复 + 探针/配对双证（DECISIONS D7）。
2. **稳定核 24 例**——纯净 `ec60e6d24` 同口径单跑复现（baseline 25 的同集），本波 diff 零新增；
   逐案 comm 比对留痕（本分支四轮并集 31 = 基线 25 + 翻转 6）。
3. **typecheck 基线红**（#2410 的 `renderer.test.ts` 52×TS2339）——纯净基线同样红；以跨波
   维护做最小类型表达修复（D8），renderer 45 passed，typecheck exit 0，PR body 点名可 revert。
4. 断言强度复核（本波新增夹具仅做缓存 invalidate；无断言增删）；边界：新增触及文件
   `renderer.test.ts`（#2410 合并带入，非 P1/P2/P4/P5 禁改面）与三个受害测试文件（均在新
   分片 4 清单内，属本波 lane），无其它越界。
