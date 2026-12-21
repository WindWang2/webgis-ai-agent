# DEDUP_MATRIX — GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS

| 潜在重叠项 | 在飞/既有工作 | 本波处置 | 结论 |
|---|---|---|---|
| 派生文件重生成 | 12-19 P1 (#2479 已合并) 曾是派生面所有者；并行 P1 占 production.yml/ci-queue-triage/守卫脚本 | 本波为新头部派生漂移的唯一清偿者（任务书授权「派生文件与其生成脚本」所有权） | 无重叠 |
| requirements.lock | 12-19 P1 已重编译至其头部 | 本头部新鲜度差异 soupsieve 4.1.6 由本波重编译（补丁级，1 行实测）；续轮 pyarrow 27.0.0 大版本漂移**不吃进**（见下行） | 无重叠 |
| requirements.txt（pyarrow 上界 `<27`） | 无在飞所有者；不在任务书所有权清单、不在任何并行波占用面（守卫脚本 `check_dependency_bounds.py` 属 P1，未动） | 续轮唯一非派生、非文档改动：1 行上界 + 2 行注释，lock 零变化；依据 CHANGELOG 0.1.15 约定与 12-15 波先例（DECISIONS D14）；reviewer 定性「已披露的保守判断」 | 已披露的边界判断，单行可逆 |
| debt_ratchet 基线 | #2486 已修 classify 注解（收敛新增债务） | 本波只做基线收紧 min(基线,实测)，对其零回调；不触碰 `scripts/check_merged_prs_on_master.py` | 无重叠 |
| 日期断言 | #2478 已携带 346ee5136 修复 | 本波只验证 + 终态落盘，测试文件零改动 | 无重叠 |
| RELEASE_READINESS | 无在飞所有者；NOT-READY 是提交物规定语义 | 按脚本头注重生成；水位簿记 1 行就地清偿；车道证据不伪造 | 无重叠 |
| findings 棘轮 2 违例 | #2478 引入（fetch_external_json / geodesy_overlay 缺 capabilities）；P3 占 app/tools/** | 留红归属（DECISIONS D4），不上调基线、不加 waiver、不越界修 | 有意留红，归属清楚 |
| MASTER_CI_STATUS / SHARD_RED_LIST | 12-19 P1/P2 曾写历史节 | 只追加新波次节 / 只更新授权的两行 | 无重叠 |
| CHANGELOG / 台账 | #2479 写过 0.1.18；上一补账节写过 12-18 波 | 0.1.19 新节（区间不重叠）；台账纯追加 | 无重叠 |
| P1/P3/P4/P5 并行占用面 | production.yml、app/tools+GIS+storymap、python_exec+工作台、通知投递/面板 | `git diff --name-only origin/master...HEAD` 机检不含（收尾验收项） | 零触碰 |
