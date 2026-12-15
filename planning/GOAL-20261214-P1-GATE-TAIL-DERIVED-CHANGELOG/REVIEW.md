# REVIEW — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

- Reviewer：独立只读对抗 review subagent（general-purpose，与实现者隔离；实测复跑测试与双端账本比对）
- 裁决：**ACCEPT**（无 P0 / 无 P1）
- 计数：P0 ×0 / P1 ×0 / P2 ×1 / P3 ×3

## 逐项结论（reviewer 实测）

1. **Schemathesis 夹具**：monkeypatch 自动还原 ✓；函数级 autouse 无串测试面；`record_login_failure` patch 点位正确（auth.py:25 按值导入、:286 唯一调用点、桩委托真函数保记账）；豁免路径元组与 `app/main.py:1068` 逐字相等且中间件 :1084 在 `get_rate_limiter()`（:1092）前短路；单例早退机制（rate_limiter.py:259-260）成立；延迟数学属实（`_DELAY_BASE_S=0.5/_DELAY_CAP_S=8`，30 例和 ≈191.5s > timeout=180）；reviewer 实证复跑 `6 passed, 27.12s`。契约检查未弱化（not_a_server_error / status_code_conformance / allowlist 防腐化 / test_main.py:26 中间件注册契约全数保留）。
2. **边界合规**：app/main.py、app/core/rate_limiter.py、requirements.lock diff 为空；无 OpenAPI/端点/迁移改动；9 文件全在本目标所有权；P2–P5 占用面零命中。
3. **CHANGELOG 0.1.14**：条目数 3 = `git log --merges --first-parent 029fc4c79..origin/master | wc -l` ✓；三条 bullet 与 gh pr view 逐字一致 ✓；格式与 0.1.13 同构 ✓；范围边界 = #2437（0.1.13 末条）✓；merge 时间 2026-12-14 00:40–00:45Z 归属正确 ✓。
4. **总账补行**：diff 仅追加 12 行、无既有行改写 ✓；节格式与 1469 行先例同构 ✓；merge 日期 2026-12-14 精确 ✓。
5. **账本 bless**：reviewer 双端实证——master 账本跑 `find_stale` 8 产物 stale / hand-edit 0；HEAD 处 `check_generated_staleness.py` exit 0；成因链 = fcd1b8883 扩 `_CERTIFICATION_INPUTS`（inputs 2→10 项逐项吻合）+ 其它上游输入变更；CHANGELOG 不在任何 inputs（程序化确认）。`--update` 语义忠实执行。
6. **提交信息**：全部可核验声明属实，无夸大或虚假陈述。

## 缺陷与清偿

| 级别 | 位置 | 缺陷 | 清偿 |
|------|------|------|------|
| P2 | test_schemathesis.py:83,140-145 | `denials==0` 断言结构性恒真（桩无拒绝路径、`denials` 无递增点），永不失败却呈现为守护 | ✅ 已清偿：删除 `denials` 字段与断言，「限流器未被触发」语义落到唯一有证据力的 `consults>0`（类注释改为「结构性不变量」声明）；清偿后重跑验收（见 LEDGER 第 15 轮）。提交信息 e23cd8242 中「denials==0（全路径）」的表述随本清偿作废，以本文件与本清偿提交为准（历史提交不改写） |
| P3 | .goal-loop-ledger.md 新补账节 | 缺 12-07/12-09 先例节都有的「补账核验」尾行 | ✅ 已清偿：补「补账核验」行（含 grep 实测口径） |
| P3 | .goal-loop-ledger.md 行数公式 | 「行数 1 = 无记录 GOAL 目录数」缺口径限定（自身目录无完结行） | ✅ 已清偿：核验行内写死口径（任务书验收固定 1 行；本波自身完结行让步不记、待下一波补记） |
| P3 | 语义层面 | 模糊面不再观测中间件 429 行为；真实缺口（中间件 429 未对 GET /api/v1/version 声明）以测试侧桩规避而非解决 | ✅ 已记录不清偿（本任务「OpenAPI 零改动」约束所致，测试注释已如实披露）；归属：后续波次收敛（与 lockfile-freshness 漂移同入下一波候选） |

## 未清偿项

无 P0/P1。P3-4 为记录性条目（见上表归属列）。
