# REVIEW — GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES

- Reviewer：独立只读对抗 subagent（独立上下文；95 次工具调用，含全语料 720 行 tier 对账脚本、
  新旧基线逐条 diff、内存复现 master 棘轮水位等实测）。
- 结论：**ACCEPT-AFTER-FIXES**。计数：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×8。
- 八条 WP 主张全部实测成立；未发现伪装、凑数或门禁弱化。

## 主张验证摘要（reviewer 实测）

| 主张 | 结论 | 关键证据 |
|---|---|---|
| WP1 快照 +178/−0 纯加性 | 成立 | numstat 178/0；语义 leaf-diff 55 增/0 删/0 改；openapi()==snapshot 逐字节相等；新端点来自 12-06 波已入基线的 atlas_jobs.py（本 PR 零改动） |
| WP2 api-docs 926→928 | 成立 | 改动全在生成区 marker 内；operations=928 实测；drift 3 passed |
| WP3 五基线 ≤ ×0.9 | 成立 | check exit 0；geoparquet 5→6 经内存复现为 master 上本就红的陈旧水位（6>5），非本 PR 引入 |
| WP4 lock 新鲜度+filelock | 成立 | 188→188 包、0 降级、via 注释自洽；requirements.txt 未动 |
| WP5 四条门 | 成立（强验证） | 720 行 tier 对账 0 mismatch；门恰好触发 1 行；quality_corpus.py 零改动；planner 第二调用点零改动 |
| WP6 STRICT 0 命中 | 成立 | rg 0；fatal 无条件 RuntimeError；docs 无残留矛盾 |
| WP7 nightly 接线 | 成立 | YAML OK；asgi-lifespan 受 lock 约束；summary 只会往保守方向错报（无误报 ran 通路） |
| WP8 CHANGELOG 14 条 | 成立 | 与 git log 实测一致；#2370 "6bd9ab4→6bd9ab4" 为 dependabot 原题 |
| 边界 | 成立 | 无 P2/P3 硬禁区文件；P4/P5 面逐行核对纯注解（L580 收窄为边界契约明文允许项） |
| 全局 | 成立 | ruff exit 0；debt_ratchet.py 未改；无门禁弱化；.venv 未入库 |

## P2 逐条清偿

- **P2-1** schedules.py L580 收窄与 WP3(d)「异常类型未动」表述矛盾 → **保留收窄**（任务书 WP3.1
  明文指定「收窄为具体异常并记日志」；try 体异常面全部为 SQLAlchemy 异常族；调用方循环级
  catch 兜底、下轮 tick 自愈）+ 代码注释成文收窄理由（schedules.py:581-586）+ PR body 拆分
  口径（82 处批量不动类型 / 1 处指定收窄）。验证：test_p4_schedules 18 passed。
- **P2-2** planning 工件暂存不完整（终版 LEDGER/DECISIONS/DEDUP/PR_BODY 未入库）→ 全部
  `git add` 入库，消除 BASELINE 对 DECISIONS D2 的悬空引用。
- **P2-3** session_redis_shared.py 越面修复未在 PR 级显式披露 → PR body「残余风险与显式豁免」
  条目（fix 本身正确且 master-red，reviewer 建议保留）。

## P3 处置（8 项，均无需代码回退）

1. 快照 9 处 `format: binary` 为 fastapi 0.162→0.165.2（WP4 重锁）再生成产物 → PR body
   WP1 措辞已补口径说明（快照反映当前锁环境 = 字节闸本意）。
2. lock 头部命令行痕迹（-o /tmp/...）→ 保留（CI freshness 以 `-I '^#'` 忽略注释行；
   下轮重生成自然规整；按 #1734 教训不得对已存在 -o 目标做「清理式」重编译）。
3. 工具版本取证 → 本波实际使用 `.venv/bin/uv` == 0.13.1（编译输出行「uv 0.13.1
   (x86_64-unknown-linux-gnu)」为证；reviewer 的 0.13.5 是系统 PATH 的 uv）；pip-audit
   2.10.1（CI 同版）已运行，输出「No known vulnerabilities found」在 LEDGER 第 4 轮。
4. lock 大版本跳变 → PR body 已披露（pandas 3.1.2 等），一致性由 consistency 测试互锁。
5. 弱断言刻画 → 5 处 `is None`/`==[]` 为返回契约钉（逐一核实签名后落笔）、4 处实质值断言、
   1 处计数器口径修正；reviewer 确认无 assert True 凑数。PR body 已如实刻画。
6. dict 替换 52 文件口径 → PR body 数字本就是 52/1257，无出入。
7. 82 处统一日志文案沿用 12-06 波先例（grep 可统一检索）；原位点注释未删除（只替换 pass 行）。
8. asgi-lifespan 钉版 → 已改为 `asgi-lifespan==2.1.0`（2026-12-07 解析的最新版，TEST-10
   同款纪律），YAML 复验 OK。

## 未清偿项

无 P0/P1。P3-2/P3-7 为风格性保留项（理由如上），不影响合并。
