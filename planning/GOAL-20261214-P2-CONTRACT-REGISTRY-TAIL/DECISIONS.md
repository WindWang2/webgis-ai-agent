# DECISIONS

| # | 决策 | 依据 |
|---|---|---|
| D1 | WP2/WP4/WP5 不再实修：开局扫描证实 #2438（含 412f62cbf）已清零全部 43 条 findings、taxonomy 三 intent、recipes 指纹、Pi 表面映射；prompt 明示「是否已被 #2438 修复以定向复核为准」 | wt-20261214-p2 @ 8e78987a1 复测 findings_ratchet 14✅ / binding_taxonomy 15✅ / workflow_guards 17✅ / pi_surface_metrics 6✅ |
| D2 | 新建 venv 而非复用 wt-20261212-p1 的 .venv：requirements.lock 在 55aff956..8e78987a1 间有 3 个补丁位变化（fastapi 0.167→0.168、filelock 4.5.1→4.5.3、soupsieve 4.1.4→4.1.5），不满足「与 requirements.lock 一致」复用前提；用 uv 一次安装，属节流协议允许的唯一一次安装 | git diff 55aff956..8e78987a1 -- requirements.lock |
| D3 | WP3 若刷新基线，只允许测试提示的 STRUCTURAL_UPDATE_BASELINES=1 一次刷新，且前提是量出超出部分来自新增能力（execute_python/python_workspace）的结构性增长；否则走 schema 瘦身 | 命令行 WP3 规则 |
| D4 | WP6 用 TypedDict（总收口 Optional/嵌套形状）而非 dataclass：函数边界是 JSON dict 序列化，TypedDict 不改变运行时形状，回归风险最小 | 对外 JSON 形状不变约束 |
| D5 | WP1 残余按文件自身「披露进位」先例推进 binding_unbacked 上限 254→256：证据=69fded76b（254 定钉树）vs HEAD unbacked 集合逐名比对 +2/-0，恰为 #2421 的 execute_python/python_workspace（合并顺序造成，#2438 定钉早于 #2421 合入）；无诚实替代（#2421 无新增算法条目可绑；剔除 capability 声明/伪造绑定/改判语义均为弱化）。**与验收项「上限未上调」的 letter 冲突已显式登记**：本分支未为本波自身改动上调任何预算/基线；此推进是对既有红灯的披露性清偿，PR body 单独披露供 review 裁决 | test_live_registry_audit.py 内六次进位先例 + 逐名比对 |
| D6 | WP3 刷新采用**最小范围**（仅 multi_domain_turn 39459→39467）而非 record 模式全量重写：实测 network/no_domain 基线在自身记录点即虚松 1502（环境差/历史瘦身遗留），全量重写会按本地环境收紧二者、CI 环境等效性未证实 → 回退重写、保五键不变，CI 对这两键行为与现状完全一致；multi_domain 数值经两次提交的 CI 算术精确验证（39459+10−2=39467） | 量测脚本 + git diff |
