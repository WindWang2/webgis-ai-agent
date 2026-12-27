# DECISIONS — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

## D1 WP2「白名单外主机被拒」按目标语义补实现（不是只补测试）

审计发现 `fetch_external_json` 并无白名单门（`_PUBLIC_DATA_HOSTS_BUILTIN`
只喂 fake-ip 豁免谓词），而目标把「内置主机白名单可由环境变量扩展」当作
既成事实并要求测试钉住四类边界。决策：在工具缝**补上白名单门**（kernel
`public_data_hosts()` 单一事实源，env 扩展通道保留），测试按目标四类逐项
钉住。这与工具自我描述（免 Key 公开接口专用）一致，也使「白名单扩大必须
同时改测试」成为可执行纪律（清单逐项相等断言）。替代方案（只写"任意公
网 https 放行"的测试）与目标文本及 PR #2478 正文（"五大主机白名单"）直
接矛盾，放弃。

## D2 重定向门走 opt-in 参数线程，不在共享层改默认语义

`tracked_provider_get` / `cached_get_json` 是多工具共享面。决策：新增
`redirect_gate` / `max_bytes` 两个可选参数，缺省 None = 既有行为（显式
`allow_redirects=True` 与 aiohttp 默认逐字节一致）；仅 fetch 工具缝传入
严格门。public_source_status 的既有测试替身（不含新参数的 fake）通过
「仅非 None 才传参」保持兼容。不做的事：不给全部消费方强制收紧（超出本
波语义边界且破坏字节稳定红线）。

## D3 页题空格修复 = JP/KR 面优先字体族（非 NBSP、非 xml:space、非全局
weasyprint 补丁）

实验结论：空格字形从不被 weasyprint 绘制（draw/text.py:90 跳过纯空白
框），提取依赖 pypdf 面相关的宽度表推断；SC 面给 U+00B7 全宽 advance 使
推断失配（12-20「单一 CJK 字体栈不能恢复」的精确机理）。JP/KR 面给比例
宽 → 双 fontconfig 环境全过。放弃的替代：NBSP/全角空格（提取非规范字
符，页号先例已否决）；`xml:space="preserve"`（不触绘制层跳过，实测 CI
仍丢）；全局 patch `draw_first_line`（影响全部共享 PDF 输出的字节稳定
性红线）；HTML 层注入页题（触及 publication_export 共享面）。页号既有
SC-first 路径与其测试锁定**不动**。

## D4 j94 一个旅程文件承载三段冒烟（registry 只加 1 行）

WP3/WP4/WP6 各要求一条冒烟旅程，但 registry 只允许末尾追加 1 行（验收
条款）。决策：j94 文件 = 三个 test（导览主链 + 剖面冒烟 + 图例冒烟），
registry 一行注册、`@smoke` 进冒烟门。放弃：两个未注册旅程文件（CI 永
不运行，死代码）。

## D5 recharts v3 字符串索引修复（越出原清单的一处源码修复）

j94 真浏览器实证：tooltip 命中（"value : 650"）而 store 恒空 ——
recharts v3 的 `activeTooltipIndex` 是 `TooltipIndex = string | null`，
`extractHoveredPoint` 只认 number → **#2478 的剖面↔光标联动在生产路径
静默失效**（既有单测 mock 掉 recharts，从未测真实事件形状）。决策：修
`chart-core.tsx`（接受 number/纯数字字符串），补 v3 形状回归用例。该文
件不在此波唯一所有权清单内，但（a）无任何并行波次占用它；（b）本波的
使命就是给 #2478 能力补上真实回归——修好才算数；（c）PR body 显式披
露。替代方案（只改 journey 断言绕过）= 把死功能钉成"验收通过"，放弃。

## D6 owner_isolation_matrix 补 python_exec publish 真实标注

master 上 `test_matrix_covers_every_resource_endpoint` 即红（#2484 漏标
publish 端点）。决策：按端点真实接线（require_owned_session 依赖级守卫）
补 `(python_exec, POST, .../publish): ("session", ())` 并注明来源。stash
实证 master 同红——这是对现状的真实记录，不是本波回归；P4 后续改接线
会被矩阵拦下（棘轮设计本意）。

## D7 派生文件漂移甄别：自有 2 项按命令刷新，其余归属 P2

`refresh_derived_artifacts.py --check` 本分支 6 项 vs master 4 项：
- 新增 2 项属本波输入变更 → 按命令刷新：openapi-snapshot（`API_SNAPSHOT_
  UPDATE=1`，显式闸，PR 说明 breaking=0 additive=1——scope 标注）；generated-
  artifacts.json 账本（`check_generated_staleness.py --update`，refresh 脚
  本自带命令）。
- master 存量 4 项（RELEASE_READINESS / QUALITY_MANIFEST / execution-catalog
  -docs / lockfile-freshness）+ 4 份 stale 质量内容文档（CONTRACT_DRIFT_
  REPORT.md / QUALITY_MANIFEST.md / contract-drift-report.json / quality-
  manifest.json——内容再生成须跑 P2 占用的 gen 脚本、写 P2 占用的派生文
  件）→ **归属 P2**，PR body 写明。

## D8 lint 三处清零（两处 master 存量 + 一处自引入）

`--max-warnings 0` 下 master 本身红（#2478 带入：legend-authored-items
未用 `screen`、profile-cursor-overlay `require()` 风格违规）。决策：一并
清零（删未用导入、vi.mock 工厂改 async import；行为零变化，受影响测试
定向复验过）。lint 退出码 0 是本波验收条款。

## D9 pi_doctor 首跑 build FAIL = 环境缺构建物，补构建后复跑记录终态

新 worktree 无 vendor/pi 构建物（`scripts/build-vendor-pi.sh` 产物
gitignored）。首跑 1 FAIL 为环境问题非代码回归；初始化 submodule + 构建
后复跑：七域全 PASS（surface 686 工具）。两次运行都记录在 LEDGER。
