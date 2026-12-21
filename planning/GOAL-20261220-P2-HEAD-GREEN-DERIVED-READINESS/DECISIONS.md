# DECISIONS — GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS

## D1 漂移清单收缩：8 项（任务书快照）→ 实际 4 项
任务书记 8 项是上一波通知出站分支（P7）的时点快照（其分支 app 改动机械引起）。
该波已合并（#2482），且 #2478/#2479/#2484 各自携带了自身面的派生再生——本头部
实测 `--check` 仅 4 项：RELEASE_READINESS、QUALITY_MANIFEST、execution-catalog-docs、
lockfile-freshness。按实况收敛，不虚构漂移。

## D2 执行环境用主仓 `.venv`（Python 3.12.15）跨 worktree 运行
worktree 无 `.venv`；系统 python 3.14 缺依赖（首次 check 因此误报 12 项）。
venv 只提供解释器 + site-packages，代码按 cwd 导入 worktree——`--check`/生成器
/定向 pytest 全部以主仓 venv 解释器 + worktree cwd 执行，零安装面改动。
任务书步骤 1 的 `pip install -r requirements-dev.txt -c requirements.lock` 对系统
Python 3.14 **执行失败**：`error: externally-managed-environment`（PEP 668，本机
Arch 系 Python 拒绝系统级安装），真实退出码 1，零包装入系统解释器；本波全部
验证在主仓 venv 下完成。

**勘误（2026-12-21 续轮）**：首版此处记为「执行过（exit 0）」、开局播报
「依赖安装完成（exit 0）」，均为误读——那个 0 是命令管道末尾 `tail -5` 的
退出码，不是 pip 的。续轮以 `pip install --dry-run …`（同样被 PEP 668 即时
拒绝，无副作用）取到真实退出码 1 后更正。验收结论不受此误报影响。

## D3 锁文件重编译口径：必须与流水线逐字同命令
首测误加 `--universal`，产出带环境标记的 ~120 行噪声 diff；改用流水线精确口径
（`uv pip compile requirements.txt --python-version 3.12`，无 --universal）后
差异恰 1 行：`soupsieve 4.1.5 → 4.1.6`（beautifulsoup4 的 CSS 选择器依赖，
补丁级）。逐行核对确认为纯新鲜度差异后由 refresh 重编译入库（uv 0.13.1 与
CI 同版；refresh 先删旧 lock 再编译的纪律由编排器保证）。

## D4 QUALITY_MANIFEST 再生揭露 findings 棘轮 2 例真实违例：留红归属，不越界修复
再生后 tools 696→699（#2478 新增 fetch_external_json / geodesy_overlay /
storymap_author）；前两者缺 `capabilities` 描述符字段 →
`TOOL_DESCRIPTOR_INCOMPLETE 2 > 基线 0` → findings 棘轮 FAIL。
- 修复落在 `app/tools/**`（P3 并行占用面，本波禁触）→ 不修，如实留红归属
  #2478 引入 / P3 面清偿（12-19 P2 波「禁触留红归属」同型先例）。
- findings-baseline.json「只许下降」、waiver 目标态是「无需任何 waiver」——
  上调基线 0→2 或加 waiver 都是对棘轮语义的破坏，拒绝。
- `test_findings_ratchet_gate::test_ratchet_passes_against_committed_baseline`
  在纯净 `345d3c4aa` 上同样失败（其测量活 registry，与提交物无关）——非本波
  引入；未列入本波 Oracle。已写入 PR body 残余风险与红灯归属。
- 目录 conformance warning +1（capability_binding_unbacked 270→271）同源同归属。

## D5 migration_watermark 123→126：RELEASE_READINESS 的 preflight 红项就地清偿
RR 的 4 个现场闸中 integration_preflight 红于「0124/0126 两个已合并迁移超过
高水位 123」——#2482/#2484 分配迁移号后未推进 `docs/integration/ownership.json`
的簿记水位（报错信息自带的处方）。推进水位为纯簿记（1 行 diff、零行为）、
文件不在任何并行波占用清单 → 就地清偿。此举使 preflight fail→pass。
水位为高水位语义（非连续性检查）：0125 空号合法（目录实测无 0125 文件），
preflight 迁移单头检查 heads=[0126] 通过。

## D6 RELEASE_READINESS 逐项结论（WP4 核心记录）
再生后 verdict 维持 **NOT-READY**，四闸 + 车道逐项：
- `quality_manifest`: **pass**（再生后生成器自检一致；内嵌 findings 棘轮 FAIL
  的诚实披露见 D4——该 FAIL 是 manifest 内容的事实记录，不是 manifest 闸本身；
  manifest 闸 = 字节一致性，已过）
- `contract_drift`: **pass**
- `integration_preflight`: **pass**（D5 水位清偿后；ownership/ADR watermark/
  migration 单头 0126/生成物 staleness 18 项/手改检测全绿）
- `frontend_behavior`: **pass**（2 behaviors）
- 车道 10 条全部 **not-run**（quick/backend 为发布政策必验车道）——「本地面
  未跑车道」的诚实报红，非真实未就绪项：本波不伪造 runner 证据，READY 判定
  留给本地带 `--runner-report` 的合并前运行或 CI release DAG（生成脚本头注
  语义）。
- violations 从 3 → 2：移除「gate integration_preflight 未通过」，保留两条
  lane not-run。known_gaps 两条（real-lane opt-in、browser-e2e）原样保留。

## D7 工具版本差披露（同型 12-19 P1 D7）
ruff 本机 0.17.6 vs CI pin 0.16.8、mypy 本机 2.4.1 vs CI pin 2.3.1、uv 同
0.13.1、pnpm 10.34.9。差异为常量（master 与本分支同受影响）；四项检查在本机
均 exit 0，CI 侧以真实 lane 为准（不等待）。

## D8 债务基线收紧 = `min(基线, 实测)` 逐键（含 0 值死键清除）
frontend_explicit_any 382→335（1 键下调 + 3 键归零删除）、assertless_tests
58→57（1 键删除）、unannotated_defs_pct 6.97→6.93、god_modules 仅
semantic_checks.py 2608→2575（其余 11 个高于基线的文件处于 ±50 slack 带内，
**不上调**）；except_silent/unannotated_defs/dict_str_any 无空间不动。
0 值死键删除不弱化棘轮：gate 对缺失路径按 0 处理（`base_map.get(path, 0)`），
未来该路径新增债务即违规。未用 `baseline` 子命令重生成（会把 11 个 god 条目
上调违反只减不增）。#2486 的 annotate 修复（+1 unannotated 回归）已由其 PR
自清，本波基线对其零回调。

## D9 日期断言：无需再改（头部已含修复），本波职责 = 验证 + 落盘
`346ee5136`（#2478 携带）已把 `startswith("2026-12-1")` 改为
`fromisoformat(...).tzinfo is not None` 的时钟无关断言，并保留「按
original_ts 排序 + 逐条 source_session_id 来源标注」双重验证（不弱化）。
本波定向 `pytest tests/unit/test_debt_ratchet.py tests/unit/test_session_fork_merge.py`
87 passed（两遍），SHARD_RED_LIST 两行更新为终态。

## D10 头部运行读取纪律
单次 `gh run view` ×2 批次（00:14Z / 00:23Z），无 --watch、无后台监视；
两批结论一致（全部 queued、0 job 开始）。MASTER_CI_STATUS 只追加新波次节，
不改写历史记录。

## D11 台账补账口径
12-19 波七个目录 = P1/P2/P3(流水线闸门)/P4/P5/P6/P7；`GOAL-20261219-P3-TRUST-BOUNDARY-CLOSEOUT`
不在本节口径（属 12-18 波合并列车，上一补账节已记 #2475）。追加 7 完结行 +
1 核验行，diff 纯追加（0 删除实测）。

## D12 CHANGELOG 0.1.19 区间与分组
区间 `d8cd41025..origin/master`（0.1.18 收录终点之后）＝ 9 merges
（#2478–#2486）。分组：12-19 规划波次 7 条 + 公开 API 高阶场景 1 条 + 质量修复
1 条；条目数 9 = `git log --merges --first-parent d8cd41025..origin/master | wc -l`。
首稿漏 #2484 被条目数对账（8≠9）拦截后补正。

## D13 续轮（2026-12-21T10:00Z，PR #2488 创建后）：第 2 次读取、#2489 核对与勘误
- **第 2 次读取**：头部未变（`345d3c4aa`）；三条 push 运行入队 18h55m 仍 0 个 job
  执行；同次读取全仓 queued 15 条 / in_progress 0 条——执行器未在消费队列。
  按纪律只做单次读取并追加 MASTER_CI_STATUS；不监视、不代做队列治理
  （取消/强制取消运行是 P1 面的运维动作，本波无授权）。`--status success`
  最近一条为 2026-11-04：落盘为「按 GitHub 运行历史」的读数，不外推原因。
- **#2489 核对**：`capabilities` 直取各工具注册元数据（`manifest.py` 的
  `getattr(d, "capabilities", ())`，`GATE_FIELDS` 之一）；#2489 当前 diff 未补
  该字段 → findings 2 例不会随其合并自愈。判断基于 diff 文本、未在其分支
  实跑，已在 PR body 标注不确定性。
- **勘误**：见 D2（pip 真实退出码 1）。本波自用教训：管道命令的 `$?` 是末段
  命令的——`cmd | tail` 后读到的不是 `cmd` 的退出码。已回看其余验证命令
  （refresh --check、staleness、gen_release_readiness、preflight、ruff、mypy、
  pnpm、debt_ratchet、锁文件 diff）全部是「重定向到文件后直接取 `$?`」或
  无管道写法；pytest 各遍按输出行 `N passed` 判读——均不受此问题影响。

## D14 pyarrow 27.0.0 新鲜度漂移：加上界 `<27`，不接受未经评审的大版本前移
续轮终态复验（2026-12-21T10:0xZ）lockfile-freshness 转红，差异恰 1 行
`pyarrow 26.0.1 → 27.0.0`；27.0.0 于 2026-12-21T09:57:24Z 才上传 PyPI（复验前
7 分钟），01:05Z 的绿灯当时成立。
- **不直接吃进**：发布当日的大版本，按仓库既有约定须走显式升级评审
  （CHANGELOG 0.1.15 节「依赖大版本前移仍须走显式升级评审」；12-19 P1 D2
  「全部补丁/次位级，无大版本跳变」）。本波构建节流下不能跑后端全量测试，
  以「新鲜度」名义拉入等于一次未验证的大版本升级。
- **处置**：`requirements.txt` 的 pyarrow 加上界 `>=26.0.1,<27`（同 12-15 波
  「恢复上界并重编译 lock」先例，同文件内 pandas `<3.0` / sqlalchemy `<2.1`
  写法）；`refresh_derived_artifacts.py --lock` 重编译后 lock 与 HEAD 零 diff
  ——**零依赖变化**，纯声明窗口收口；升 27 时放开上界即可（单行可逆）。
- **边界披露**：`requirements.txt` 不在任务书列举的所有权清单内，也不在任何
  并行波占用面（守卫脚本 `check_dependency_bounds.py` 属 P1，未动）。取
  「让锁文件新鲜度验收成立且零依赖变化」的保守解；维护者若选择直接升 27，
  回退该行 + 重编译即可。
- 旁证：lock 内 pyarrow 仅被 `-r requirements.txt` 直接引用（无传递依赖方）；
  `check_dependency_consistency` / `check_dependency_bounds` / 依赖闸 6 文件
  62 passed / 两项验收命令均 exit 0。
