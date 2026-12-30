# REVIEW — GOAL-20261230-P-PI-V112-INTEGRATION

## 自检记录（主 agent，提交前）

- 零改动红线复核：`git diff --name-only` 全变更面无 requirements* /
  frontend/package.json / pnpm-lock.yaml / .github/workflows/** /
  scripts/ci-local.sh / CHANGELOG.md（ci-local lint 债清偿触及
  `tests/unit/test_ui_actions_channel.py` 等 11 文件 = 测试文件/app 代码，
  不属零改动清单）。
- vendor 构建计数：实跑 **1 次**（升级构建，上限 2）。回退验证构建未
  实跑——结构性不可行（cap=2 内先建 v1.11.0 会覆盖 v1.12.0 构建产物，
  尾建需第 3 次超上限），改由 `tests/test_build_vendor_pi_script.py`
  行为锁承载（legacy 无 SOURCE 拒绝 / SOURCE 匹配迁移命中 / 键同 pin
  异拒绝，11 passed）；真实回退口径见 DECISIONS D3（review P1-② 修正
  后版本：legacy 条目无 SOURCE → typed 拒绝 → 在线构建或 tarball
  重播种）。
- 预算字段一致性：升级前后 `pi_doctor --json` 14 项 facts 逐键全等
  （脚本比对输出在执行记录）；budget CLI `--check --report --json`
  exit 0 双读。
- 禁用词自检：任务书词表六个禁用词在执行记录 / PR body / 新增文档正文
  零命中（grep 扫描，本文件此行除外——故本行不落词面）。

## 独立对抗 review（提交 PR 前，只读 subagent）

- **执行**：2026-12-31 只读 subagent（零文件改动；审查对象 = 分支头
  `4c97e918c`，提交集 5 个与 git log 核对一致；四维 = 对齐 / 证据诚实 /
  质量 / 文档纪律；核心声明抽查 + 本机复跑 46 项新测试）。
- **结论**：**ACCEPT-AFTER-FIXES**——P0=0 / P1=3 / P2=3 / P3=8；核心
  交付（升级证据链 / 预算分层 / 自愈观测 / 迁移 / ratchet 对齐 / 测试面）
  经实证为真且质量合格；三条 P1 全部为证据链/文档诚实性问题。
- **已验证为真**（review 实证）：gitlink `145f6b3a1f`/mode 160000、doctor
  33 项 surface facts 全 EQ（14 项预算 facts 全等成立）、b1 前后对照真实、
  迁移 0134（down=0131 单头、CHECK 七词与 `_KINDS` 逐词全等、6 列 3 索引）、
  ADR 首行/Status、registry j101/j102 锚点、ratchet 基线 8/8 抽样 = master
  真值（bridge 5260 属实）且 gate exit=0、零改动清单零触碰、lint 债计数
  与 diff 吻合、新测试非恒真且本机全绿、j101/j102 断言真实、PR body 含
  「未使用 CI」声明。

### 逐条清偿（P0/P1 当场修完并复跑证据命令；P2/P3 当场清偿）

| # | 发现 | 清偿 |
|---|---|---|
| P1-① | `scripts/pi_decision_assist_eval.py` 被 `.gitignore /scripts/*` 吞掉未入库，而 ADR/PR_BODY/LEDGER 声称其为交付物 | `.gitignore` 增 `!/scripts/pi_decision_assist_eval.py`（按仓库逐脚本例外惯例）+ `git add`；全波新文件逐一 `git ls-files` 核验仅此一个漏网 |
| P1-② | D3「回填 SOURCE + 回退验证构建 2/2」与 REVIEW「行为测试替代」矛盾，磁盘两 checkout 缓存均无 SOURCE/复合目录，PR body 回滚路径不可复现 | D3/REVIEW/PR body 三处按磁盘实况改写（真实构建先于复合键代码 → legacy 条目无 SOURCE；回填 SOURCE 未执行——事后无法机器验证彼时来源，冒写即伪造出处；回退验证构建结构性不可行）；回滚口径改为「typed 拒绝 → 在线构建或 tarball 重播种」（D3 修正版） |
| P1-③ | f383 复跑日志无 pytest 头尾且尾行 EXIT=0 被管道吞没，与 4 failed 矛盾 | 日志重生成（临时文件法直取真实退出码 EXIT=1 + 头部 D9 定性标注）并入库；PR body 叙事已在 D9 修正（基线既有红，基线 worktree 同败实证） |
| P2-① | 空 settle 只要有工具活动就硬称「回合预算耗尽」（b1-after 实证 elapsed 355ms/budget 300s 亦走此文案） | `empty_settle_error_payload` 按 elapsed/budget 事实分档：未达预算 → 中性表述（error_class=empty_result，不夸称耗尽）；已达 → typed 预算耗尽；审计 kind 按档位取封闭词表；测试拆成两档用例（5 passed）并重取 b1-repro-after.log |
| P2-② | error_class 三处硬编码字面量绕过 `error_class_for_turn_failure` 单一事实源 | 三处全部改走 taxonomy 映射（pi_turn_budget→turn_timeout / pi_stall→provider_error / empty_result→empty_result），与桥内 pi_process_died 同口径 |
| P2-③ | 收尾链占位入档（ci-local 终值 / F383 终判 / review 结论待回填） | 本节即回填；ci-local 六段终值与 F383 定性已在 PR body / DECISIONS D8-D11 入档后才开 PR |
| P3×8 | ① 审计脱敏只扫顶层键 ② audit_path 无调用方传入 ③ 非流式 drain-timeout 不落审计 ④ 禁用词自指引用 ⑤ ledger 测试 E714 清偿引入弱断言 ⑥ 交错测试近恒真断言 ⑦ ADR 引用不存在的 `docs/PI_UPGRADE_*` ⑧ 预算 CLI「双读」缺 after 对应物 | ① `_sanitize_detail` 递归化（dict/list 逐层键扫描+红划，深度有界）+ 新增嵌套脱敏测试 ② 桥两处调用传 `audit_path="stream"`、surface empty_settle 传 `path="empty_settle"`、drain 传 `"non_stream_drain"` ③ drain-timeout 路径补 `audit_turn_terminal`（import 同步） ④ 已于自检改写不落词面 ⑤ 删弱断言行留直白断言 ⑥ 删恒真行（wire 级无裸 agent_end 字串，序断言已有两行锁定） ⑦ 改引真实文件路径 ⑧ 补 `budget.after.json`（第二遍实跑输出） |

- **清偿后复跑**：B 组受影响测试 + 新增用例 **21 passed**（budget 5 /
  interleaving 4 / ledger 6 / heal+sanitize 6）；ruff 对全部改动文件
  All checks passed。P0=0、P1 全清、P2 全清、P3 全清。
