# p4: 工作流通知渠道扩展——渠道适配层 + 钉钉/飞书/企业微信 + 邮件摘要落地 + 重试链行自愈（ADR-0361，迁移 0129）

**未使用 CI，验收全部来自本地命令。** 本 PR 创建后不合并；本回合内不读取任何 PR 检查状态。

基线 `5b4e8b45b`（origin/master，2026-12-22）。ADR：`docs/adr/0361-workflow-notification-channels-im-email.md`（Status: 已实现）。规划目录：`planning/GOAL-20261222-P4-NOTIFICATION-CHANNELS-IM-EMAIL/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）。

## 改动摘要

- **WP3 渠道适配层**：新包 `app/services/workflow_runtime/notification_channels/`——每渠道两动作（构造请求/判定响应）+ `CHANNEL_ADAPTERS` 注册表；适配器零网络 IO，出站统一经既有 `http_post_signed`（`make_safe_session(allow_private=False)`，SSRF/egress 只消费不修改）；webhook 渠道搬运为 `WebhookAdapter` 行为零变化（既有 156 例通知测试原样通过）。
- **WP4 三家 IM**：钉钉（`oapi.dingtalk.com` 白名单 + HMAC(key=secret, msg=毫秒ts+\n+secret)→Base64→urlencode→query + markdown）、飞书（`open.feishu.cn` 白名单 + HMAC(key=秒ts+\n+secret, msg=空串)→Base64→body 顶层 timestamp/sign + text——官方无 markdown 机器人消息）、企业微信（`qyapi.weixin.qq.com` 白名单 + 无加签 + markdown）；平台返回码判定 ok/重试/永久（`channel_permanent` + 平台原始码落 last_error）；固定签名向量可手算；正文 commonmark 反斜杠转义。
- **WP5 邮件摘要落地**：标准库（smtplib + EmailMessage multipart/alternative 纯文本+转义 HTML）；daily/weekly 正文窗口（无 beat——非定时任务）；收件人逐个校验 ≤10；SMTP env `GIS_SMTP_*`（.env.example + conftest `_ENV_BASELINE` 钉空串）；未配置订阅面 `CHANNEL_NOT_CONFIGURED`、发送面永久失败 `channel_not_configured`；进程内 SMTP 桩收信断言。
- **WP6 重试链行自愈**：`requeue_expired_retry_deliveries`——retrying ∧ next_attempt_at 过期（60s 窗）∧ 预算未耗尽 → 扣 `self_heal_count` 重入队；next_attempt_at 推进防重复烧预算；失败证据不改写；清扫任务体增第三分支 + `healed_retry` 返回键。
- **WP7 前端**：渠道选择器按渠道渲染字段（IM=URL+可选加签密钥；email=收件人/节奏/主题前缀）；行与健康视图渠道徽标 + `channel_config_masked` 掩码投影（sign_key 只回显 `SEC****abcd`，任何接口不回显明文）；零新增端点 → PUBLIC_MUTATING_ALLOWLIST 零新增。
- **数据面**：迁移 0129 `channel_config` 可空 JSON 列 + 渠道词表 CheckConstraint 扩五渠道（SQLite batch_alter_table / PG ALTER）；`docs/integration/ownership.json` `migration_watermark` 128→129（仅此一字段）。

## 迁移说明

- 领号协议：`migrations/.alloc.json` 登记段位 `zcode/p4-notification-channels-im-email-20261222-5b4e8b45: [0129, 0130]`（0130 预留）→ `python scripts/alloc_migration.py --alloc 0129 --branch … --revision 0129_notification_channel_config --down 0128_notification_delivery_self_heal` → 水位推进 129 → 写迁移文件。
- 真库验证：临时 SQLite `alembic upgrade head` → `channel_config` 列存在、CHECK 含 wecom；`alembic downgrade -1` 对称删除。additive 幂等 DDL（0128 同款守卫）。

## 各平台文档对照情况（2026-12-22 抓取，全部官方域名原文）

| 平台 | 文档 | 加签 | 判定 |
|---|---|---|---|
| 钉钉 | open.dingtalk.com《自定义机器人安全设置》《自定义机器人发送群聊消息》（SPA 正文经其官方静态源 icms-document.oss-cn-beijing.aliyuncs.com 抓取） | HMAC-SHA256(key=secret, msg=毫秒ts+"\n"+secret)→Base64→urlencode→query | errcode==0 ok；310000/400013/400101/400102/400105/400106/4301xx permanent；410100/-1 retry |
| 飞书 | open.feishu.cn/document/client-docs/bot-v3/add-custom-bot | HMAC-SHA256(key=秒ts+"\n"+secret, msg=空串)→Base64→body timestamp/sign | code==0 ok；19022/19024/9499 permanent；19021 retry（官方对策=重签重试，本实现每次重签） |
| 企业微信 | developer.work.weixin.qq.com/document/path/91770 + 90313 | 无加签（key 即在 URL） | errcode==0 ok；93000/93001/45002 permanent；45009 retry |

**无「未对照官方文档」项。** 固定签名向量：钉钉 `ts=1700000000000, secret="SECtest1234567890"` → `OlY4D3DeSyEApeL6Jt0WKSv4Ba33VsvixmcZAoyTGGM%3D`；飞书 `ts=1700000000, secret="FEISHUsecret01"` → `e1XpxjQQAg+d82U9UxZ/j6HohcCVtMjycl5Ivh0TCy0=`（tests 钉扎）。

## 验收命令与结果（全部本地）

| 验收项 | 命令 | 结果 |
|---|---|---|
| 单头 | `.venv/bin/alembic heads` | `0129_notification_channel_config (head)` 恰 1 个 |
| 领号 | `python scripts/alloc_migration.py --check` | `OK: 119 个迁移通过领号/唯一性/单头检查`，rc=0 |
| 集成预检 | `.venv/bin/python scripts/check_integration_preflight.py` | 其余 7 检查全绿；`[RED] generated_staleness` = 本波「派生文件归 P1、合并后统一再生成」纪律的预期分支态（见下节漂移清单），非遗漏 |
| 归属/认证 | `pytest tests/security/test_owner_isolation_matrix.py tests/test_api_auth_required.py -q` | 51 passed；PUBLIC_MUTATING_ALLOWLIST 零新增 |
| 环境钉扎 | conftest `_ENV_BASELINE` 增 `GIS_SMTP_*` 六键（setdefault 空串/0）；email 用例 monkeypatch 自行开启 | 通知套件含钉扎语义断言全过 |
| 既有 webhook 投递测试 | 通知 6 文件前后对照 | 前 156 例 → 后 156 例全过（其中 4 例钉扎按本波新语义更新：CHANNEL_NOT_IMPLEMENTED→CHANNEL_NOT_CONFIGURED、webhook-only 匹配→全渠道、清扫 dict 增 healed_retry×2——均为本波明示的语义变更） |
| 新增后端用例 | `pytest tests/unit/workflow_runtime/test_v8_notification_channels.py` | **60 passed（≥44）**：适配层 7｜钉钉 8｜飞书 7｜企业微信 6｜邮件 11｜自愈 8｜端点守卫 6｜review 清偿回归 8；关键验证跑两遍均 60 passed |
| 全量回归 | `pytest tests/unit/workflow_runtime/ -q` | 880 passed（872 既有面 + 8 review 回归） |
| 前端 vitest | `pnpm vitest run components/workflow/notifications` | 47 passed（新增 **15 ≥14**） |
| 旅程 | `playwright test --project=journeys --workers=1 e2e/journeys/j92… j93…` | 2 passed（j92/j93 零改动） |
| i18n 键集 | workflowSchedule/workflowEditor zh-CN vs en-US | 两命名空间键集完全一致（仅新增键） |
| `: any` | `rg -n ": any"` 对本波新增/修改前端文件 | 0 命中 |
| lint/type | ruff（改动面）All checks passed；mypy 41 files no issues；`pnpm typecheck` rc=0 | 通过 |
| 构建 | `pnpm run build`（仅 1 次） | rc=0（Compiled successfully + TypeScript finished） |
| 接口取证 | `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` 后 `git checkout` 还原快照 | 新增 0 / 删除 0 / **BREAKING 0**（`diff_openapi` 口径）；快照已还原（git status 干净） |

### ci-local --fast 与 debt ratchet（如实披露）

`bash scripts/ci-local.sh --fast` 在 debt ratchet 步中断（该步先于 eslint/vitest/contract tier），后续步骤已逐条补跑全绿：`check_dependency_bounds.py` rc=0、`eslint . --max-warnings 0` rc=0、`pnpm typecheck` rc=0、`pnpm vitest test:ci` 全量 rc=0、contract tier 8 文件 101 passed rc=0、`check_import_boundaries.py` rc=0、`verify_skills_lock.py` rc=0、`check_source_registry.py` rc=0。debt ratchet 失败但**本波增量为零**：对 pristine origin/master worktree 同口径运行，失败集完全一致（assertless_tests +2、unannotated_defs +8、dict_str_any +3——全部位于 `tests/unit/python_exec/`、`app/services/python_exec/`（P2 既有面）与 `notification_delivery._writeback`（0128 既有函数））。本波将自带的 9 处新函数全部补齐注解清偿为 0。残余为既有基线漂移/本机 Python 3.14 vs CI 3.13 的测量差异，不在本波所有权内，不代 P2 清偿。其余步骤（ruff/mypy/eslint/typecheck/vitest/contract tier）rc=0。

### 派生文件漂移清单（未重生成——本波派生面归 P1，合并后统一再生成）

`python scripts/refresh_derived_artifacts.py --check`（分支）：
- `docs/integration/RELEASE_READINESS.json`（含 ADR/迁移计数——本波 ADR-0361+迁移 0129 所致）
- `docs/quality/CONTRACT_DRIFT_REPORT.md` + `contract-drift-report.json`（inputs 含 `app/api/routes`——本波 schema additive 扩展所致）
- `lockfile-freshness`（本机缺 `uv` 的环境限制；pristine master 同样 FAIL）
- `openapi-snapshot`（显式闸——additive 变化按协议由人显式刷新；本波 BREAKING=0）

pristine master 对照：仅 `lockfile-freshness` 一项 → 其余 3 项均为本波预期漂移，统一收尾步骤（P1）再生成。

## 同波合并模拟

```
p2 zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45 → "ok": true（各轴 clear）
p3 zcode/p3-storymap-tour-editor-20261222-5b4e8b45          → "ok": true（各轴 clear）
```

## CHANGELOG 条目草稿（不改 CHANGELOG.md——P1 所有者）

```md
### Added
- 工作流通知出站渠道扩展（ADR-0361，迁移 0129）：渠道适配层（构造请求/判定响应/注册表）；钉钉、飞书、企业微信机器人渠道（官方主机白名单 + 平台加签 + markdown/text 渲染 + 返回码三态判定）；邮件摘要渠道落地（标准库 SMTP、daily/weekly 正文窗口、纯文本+HTML 双正文、未配置 typed 拒收）；重试链行自愈（retrying 且下次尝试已过期行的有界自动重入队）；订阅界面按渠道渲染字段、健康视图按渠道展示、密钥只回显掩码。
```

## 边界自查

`git diff --name-only origin/master...HEAD` 不含 `requirements.txt`/`requirements.lock`/`frontend/package.json`/`pnpm-lock.yaml`/`eslint.config.mjs`/`playwright.config.ts`/`.github/workflows/**`/`frontend/e2e/helpers/registry.ts`/P1·P2·P3·P5 占用文件；`docs/integration/ownership.json` 仅改 `migration_watermark` 一字段。不合并 PR。

## 截图

无 UI 截图（本波为面板字段扩展；交互证据为 Playwright j92/j93 通过 + vitest 15 新例）。

## 独立 review（第三个只读 subagent，对抗式）

P0=0；P1=2 已清偿（① IM 白名单 update 面失守→update 渠道门 + deliver_one 发送前消费面兜底（url_rejected 永久）；② 异常兜底把瞬态传输错判永久→构造/传输拆 try，传输族保持既有可重试分类）；P2=6（5 修 1 披露：webhook config 词表、wecom 不落无用途明文 sign_key、rotate 同步 sign_key、subject_prefix 拒 CR/LF、自愈 docstring 如实化；测试恒真/挂名项修复）。逐条处置见 `planning/…/REVIEW.md`。清偿后 880 例回归全过。
