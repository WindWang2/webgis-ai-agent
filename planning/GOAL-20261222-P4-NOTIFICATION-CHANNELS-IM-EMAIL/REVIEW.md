# REVIEW — 独立对抗 review 结论与清偿

第三个只读 subagent 对全量 staged diff 做对抗 review（实证式：临时库迁移复现、150 例实跑、独立签名复算）。结论：**P0=0、P1=2、P2=6**。全部 P1 与可修 P2 已在后续提交清偿；逐条处置如下。

## P1（2 条）——已清偿

| # | 问题 | 修法 | 回归测试 |
|---|---|---|---|
| P1-1 | IM 主机白名单可经 update target_url 绕过（创建面强制、更新面失守） | ① update 的 target_url 分支按渠道调 `adapter.validate_target`（email 显式传空=no-op、非空 typed 拒收）；② **消费面兜底**：deliver_one 发送前对 IM 渠道再过白名单（创建/更新/重投/自愈全路径同门），命中 → `url_rejected` 永久失败 | `test_review_p11_update_target_whitelist_enforced`（update evil host → TARGET_URL_REJECTED；webhook 更新任意主机仍放行=既有语义）+ `test_review_p11_consume_side_gate`（历史脏行 → url_rejected 终态） |
| P1-2 | deliver_one 异常兜底把非 Timeout/Connection 命名的传输异常（SSL/代理/分块等瞬态族）判永久——破坏 webhook「行为零变化」 | 构造面与传输面拆 try：`build_request` 异常 → channel_permanent；`post`/smtplib 异常 → 既有 Timeout/else→connection_error **可重试**分类（email 的 DeliveryError 脏配置 → 永久，smtplib 传输族 → 可重试） | `test_review_p12_transport_exception_stays_retryable`（SSLError → retry/connection_error）+ `test_review_p12_build_error_is_permanent`（历史缺配行 → channel_permanent） |

## P2（6 条）——5 修 1 披露

| # | 问题 | 处置 |
|---|---|---|
| P2-1 | webhook 渠道接受任意 channel_config 键入库 | 修：config 词表校验覆盖全部渠道（webhook config_keys=() → 任何键 422）；`test_review_p21_webhook_rejects_unknown_config_keys` |
| P2-2 | wecom 创建面落无用途明文 sign_key | 修：setdefault 条件改为 `"sign_key" in adapter.config_keys()`（wecom 空 → 不落）；`test_review_p22_wecom_stores_no_plaintext_sign_key` |
| P2-3 | IM rotate_secret 不同步 channel_config.sign_key | 修：rotate 时同步替换 sign_key（视图掩码照常）；`test_review_p23_rotate_syncs_sign_key` |
| P2-4 | subject_prefix 含 CR/LF 放行 → 每事件永久失败 | 修：validate_email_config 拒 CR/LF（422，源头堵 header 注入面）；`test_review_p24_subject_prefix_rejects_newline` |
| P2-5 | 重试链自愈「迟到活任务」双发窗口 docstring 过度承诺 | 修 docstring 如实化（执行期互斥由认领门保证；broker 延迟>自愈窗且首执行失败时存在同事件二次出站窗口，有界：预算≤3，接受并披露） |
| P2-6 | 恒真断言 + 挂名不实用例 + P1 零覆盖 | 修：`or True` 删除改真断言（HTML 载荷列补齐使转义真实可断言）；email 空 URL 用例改真（update 面 TARGET_URL_INVALID）；P1 两面补 4 例回归 |

P3 级（未修，如实登记）：`emailNote` 死键保留（任务约束「workflowSchedule.json 仅新增键」禁删）；前端渠道切换字段回显残留（可见无隐藏误提交，观感项）。

## 已查无发现的面（review 原文结论）

URL 白名单解析全部变形 fail-closed；sign_key 泄漏面（视图/日志/异常/422）干净；迁移 0129 双方言实证可靠且 downgrade 对称；webhook 空串创建正确 422；状态机其余分支/清扫器竞态不变量未被破坏；自愈谓词真不相交、预算语义正确；SMTP 桩与生产同注入面、To 注入不可行；既有纪律（ownership 水位单字段、i18n 仅新增、conftest 钉扎、pyproject 一条豁免、零新增公开 mutating 端点）全部守住。

## 清偿后验证

- `pytest tests/unit/workflow_runtime/` → **880 passed**（872 + 8 review 回归）
- `pytest tests/security/test_owner_isolation_matrix.py tests/test_api_auth_required.py tests/unit/workflow_runtime/test_v6_notification_subscription_routes.py` → 75 passed
- v8 文件关键验证跑两遍：60 passed ×2
- ruff/mypy All checks passed；debt ratchet 增量与本波前一致（1874=pristine 同值）
