# DECISIONS — GOAL-20261215-P3

| # | 决策 | 理由 | 日期 |
|---|---|---|---|
| D1 | 迁移号取 0121，段位 `zcode/p3-python-execution-workbench-20261215-314a441f`，down=0120_yearbook_local_cartography | 0120 为当前唯一 head 且无子；领号纪律 | 2026-12-16 |
| D2 | POST /runs 同步等待完成（≤120s），不做异步 job 轮询 | 沙箱上限 120s；避免第二状态机；前端工作台交互为「点运行→等结果」 | 2026-12-16 |
| D3 | cancel 为状态收口：running 记录尽力标记 cancelled；进程已结束 → 409 | 同步模型下无法中断进行中的 HTTP handler；诚实披露语义 | 2026-12-16 |
| D4 | 运行摘要列存脱敏后文本（`_sanitize_public_error` 同源），原始代码只存 sha256 指纹 + 字节数 | 不泄秘密、不泄路径；代码原文留在工作区文件/调用方 | 2026-12-16 |
| D5 | 复用 `sessions` 域 scope 规则（GET session:read / POST session:write），不新增 DOMAIN_RULES | generate_endpoint_scope_matrix.py:159 已有；避免词表膨胀 | 2026-12-16 |
| D6 | 前端不新增依赖；代码编辑用 textarea + 既有 code-highlight 组件做高亮预览 | 目标硬约束 | 2026-12-16 |
