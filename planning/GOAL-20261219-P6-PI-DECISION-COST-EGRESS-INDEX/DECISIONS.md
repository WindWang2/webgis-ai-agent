# DECISIONS — GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX

1. **D1（WP1）**：“规则无法裁决”的可操作定义收敛为 `(specificity, span)` 前两元最高键由至少两个不同任务并列；只用候选数 ≥2 会把规则已胜出的查询误送进真实分类。第三位 `-order` 只是确定性 tie-break，不构成实质裁决。
2. **D2（WP1）**：结果缓存键必须包含完整出题上下文 sha256，而不能只用 request_id；request_id 不覆盖 state。缓存命中不消耗预算。传输异常不缓存，真实返回即使验证拒绝也可缓存。
3. **D3（WP1）**：预算在传输前计入；失败调用同样已经发生成本。非 turn 上下文保守使用 `session\x1fno-turn`，绝不因上下文缺失放宽上限。
4. **D4（WP2）**：provider pinning 放在池化 httpx client request hook，而不是路由层字符串断言；这样 stream/non-stream/connectivity probe 与显式 redirect follow 都走同一强制点。运维配置 base_url 是受信锚点，但云元数据端点例外 fail-closed。
5. **D5（WP2）**：不跟随 redirect 是默认形态；显式 follow 时跨 origin redirect 也必须由 hook 拒绝，不能只靠 `follow_redirects=False` 的默认值。
6. **D6（WP3）**：无锁读无法数学上消除返回后的外部并发；正确目标是返回前最后读取做强复核，把窗口压缩到返回动作本身，并保证失配方向保守。sha256 是 correctness-first 成本，仍避免 JSON 解析/投影重建。
7. **D7（WP4）**：产物 merged 计数是保存后事实，不是诊断结果；诊断异常只能降低诊断完整性披露，不能改写事实计数。
8. **D8（WP5）**：JSON 模式不删除人类诊断，只改道 stderr；机器消费形状保持 ADR-0353 的合并文档。
9. **D9（WP6）**：上游哨兵的 `main` 必须优先解析 `origin/main`。首次复跑因本地 stale main 被判定为非 canonical 并废弃；修正后以 c7b378863 重跑，保证报告不造假。
