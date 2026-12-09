# REVIEW — GOAL-20261209-P5（独立对抗 review，subagent C，只读）

- **Reviewer**：subagent C（9 维实证：边界 / WP1 投影无损性活体复算 / WP3 三入口语义 / WP4 DB 纪律 / WP2 语料实测 / WP5 vendor 语义 / 契约面 / 测试有效性 / i18n 前端）
- **总裁决**：**ACCEPT-AFTER-FIXES**
- **计数**：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×6
- **边界复核**：37 文件零禁区命中；vendor/pi gitlink 未动；scope 矩阵 `--check` 字节闸 ok；manifest committed==live 复算 True。

## 逐条清偿

| # | 级别 | 发现 | 清偿 |
|---|---|---|---|
| R1 | **P1** | staged `portable_session.py` 匿名导入可造 legacy NULL/NULL Conversation 行（#1109 陷阱）："anonymous" sentinel 被 user 位过滤但 owner_token 位用原始 user_id 判断 → token 被丢弃；无 identity 时无条件造行 →「导入成功却永远打不开」 | **已清偿**（review 返回前自查同款先行修复）：`_effective_user` 前置闸 + `if _effective_user is None and not owner_token: raise ValueError`（端点 422）+ 两处一致使用 + 新增 `test_import_without_identity_refused`（12 passed） |
| R2 | **P2** | `scripts/pi_doctor.py` continuation 域 `if wired and not isinstance(entries, list) or (wired and not entries):` and/or 混用（逻辑四组合验证正确，但属易错 precedence 模式） | **已清偿**：重构为显式早退两段（`if not wired` → WARN unavailable；`if not isinstance(entries, list) or not entries` → WARN）；六域复跑 PASS |
| R3 | **P2** | `continuation_checkpoint.py` `restore_continuation` docstring 残留 ADR-0335 口径（「wired=false + residual=host_fork_unwired」）与同函数实现（wired=True + entries）自相矛盾 | **已清偿**：docstring 改 wired/entries 口径（HOST_FORK_ENTRIES 单一事实源表述） |
| R4 | P3 | `_same_owner_source` 无直测（DB 探针/自恢复短路/生成器清理不可验证——「P1 会静默上船」的根因之一） | **已清偿**：新增 `test_same_owner_source_production_predicate`（sqlite 假库驱动生产函数本体，9 断言：同 user / 他人 / 缺席 / 匿名 token 匹配与不匹配 / 匿名不可读 user 会话 / legacy NULL-NULL / target 缺席 / 自恢复短路）。**直测立刻抓到真 bug（见 R5）** |
| R5 | **P1 级真 bug（R4 直测捕获，超出 review staged 清单）** | `_same_owner_source` 把 target 加载的 `OwnerTokenDigest` 传给 `get_session_meta` 的 `owner_token` 位——而 `owner_token_matches` 对 presented 位为 digest **设计上恒 False**（auth.py L135-136：digest 不是可呈交 raw token）→ **匿名 owner 的 restore 在工具层恒 refused** | **已清偿**：重写为两行元数据对位比较（user 绑定 → user 相等；匿名 → 双 token 非空 + `hmac.compare_digest` 常量时间 digest 相等；NULL/NULL fail-closed）——与 `_authorize` 语义逐条对齐；14 passed |
| R6 | P3 | `_decision_summary_projection` 只捕 OSError——`UnicodeDecodeError`（ValueError 子类）逃逸 → export 500 | **已清偿**：`except (OSError, ValueError)` + 注释（非 UTF-8 行 → 摘要缺席如实降级） |
| R7 | P3 | `validate_bundle` 对 `source_session_id` 空串无闸（照样导入 `Imported session ()`） | **已清偿**：非空闸（ValueError → 422） |
| R8 | P3 | runtime 入口 `verify_session_owner` stub 忽略 identity 实参（传错身份测试不红） | **已清偿**：stub 加 `assert user_id == "u1"` / `owner_token is None`（route 传错身份即红） |
| R9 | P3 | db 自建路径只 `db.close()` 不驱动生成器（清理分支不走） | **已清偿**：`_usage_summary_projection` / `import_session` / `_same_owner_source` 三处统一 brief_tools 同款 `gen.__anext__()` 驱动清理 |
| R10 | P3 | `"not owned"` 子串分类（ValueError → 404 分型靠子串匹配） | **保留披露**（不阻塞）：子串仅在自家 raise 点产出，语义封闭；typed 错误类属后续重构面 |

## 清偿后复验

- `pytest tests/unit/test_pi_restore_entry_points.py tests/unit/test_pi_continuation_tools.py --no-cov -q` → **14 passed**（含 R5 修复 + R4/R8 新用例）
- `pytest tests/unit/test_portable_session.py --no-cov -q` → **12 passed**（R1/R6/R7/R9）
- `ruff check app/ tests/ scripts/ main.py manage.py` → **All checks passed!**
- pi_doctor `--offline` 六域 PASS 不变（`restore seam supported (entries: 3); export_import_check=ok`）

## Review 方法论披露

subagent C 严格按 staged 快照判定并明示「工作区已有修复未 staged」项（R1/R2/R9 的修复与 review 并行发生）；R4 直测在清偿 R5 前先失败、修复后全绿——测试有效性闭环实证。
