# REVIEW — P1 基线门禁收口与真相回填

三个独立 subagent（均只读、独立于实现者）+ 主 agent 验收复跑。

## 1. GIS_MANIFEST_STRICT 摘除安全审计（Explore subagent，2026-12-04）

28 处命中/25 文件逐条分类（A 单行删 / B 注释改写 / C monkeypatch 删 / D 子进程 env 删 / E 连带孤儿 import）：

- **无「自制 fatal fixture」风险**：逐文件确认没有任何测试自己构造会触发 fatal 的假 registry 并依赖 strict=0；`test_capability_binding_conformance.py` 走纯函数校验器，不读该 env。
- **强先证**：survey/raster_sampling 兄弟测试文件长期以 TestClient 全 app 启动且从未设该 env —— strict=1 默认启动路径已被既有绿测试覆盖。
- **skip 判定不受影响**：所有旅程 skip 只依赖 PI_JOURNEY_E2E / node / vendor build 三条件。
- **风险点交付**：g26/g37 注释自证历史 fatal 漂移（capability_id_dangling ×14），是复爆概率最高的旅程（本地 vendor 门控未跑，以线上为准）；map_comparison 无 E2E 门、vendor 在即随默认跑，暴露面最大。
- **范围外交付**：`app/lib/gis/runtime_manifest.py` 的降级开关与文案保留（DECISIONS D7）。

## 2. CHANGELOG 0.1.5 机械核对（Explore subagent，2026-12-04）

6/6 PASS：数量 159=159；PR 号集合 diff 空（无缺/多/重复）；24 个标题与 gh 逐字一致（含 #2290/#2291/#2292/#2312/#2344/#2345）；组内升序零违例、组小计 16/30/32/10/4/37/29/1=159；统计行 154+3+2=159。
错分建议 4 条 → 采纳 2（#2126→Pi 原生运行时；#2288→评审修复统一整合口径），保留 2（#2090 验收修复主题即评审修复；#2289 文件面板与 #2311 同主题）——理由记 DECISIONS D4。

## 3. 独立对抗 review（general-purpose subagent，2026-12-04）

结论：**ACCEPT-AFTER-FIXES**。计数 P0 ×1 / P1 ×0 / P2 ×1 / P3 ×8，全部当场清偿：

| 级别 | 发现 | 清偿 |
| --- | --- | --- |
| P0-1 | `.gitignore` 的 `/scripts/*` 规则把两个新脚本拦在暂存区外（`git add -A` 不生效）——不修则推送后 5 处 CI 接线与 2 个新测试文件全红 | `git add -f` force-add（同目录 85 个脚本先例），`git ls-files` 验证入库 |
| P2-1 | xfail 扫描器对裸装饰器 `@pytest.mark.xfail`（无括号）与别名形态漏报，棘轮会静默失明 | 扫描器增加裸 Attribute 匹配（`_match_bare_xfail_attr`）+ `_describe` 无参分支 + `_scan_file` 仓库外路径回退；新增 2 个回归测试（裸形态必须捕获 / 别名形态钉为披露边界）；docstring 诚实披露别名与 qualname 边界 |
| P3-1 | `test_missing_pin_fails` 断言优先级 `(A and B) or C` 架空包名断言 | 拆成两条独立 assert |
| P3-2 | 「默认 strict=True」政策口径与机制（缺省记 False）混述 | test_xfail_ledger / PLAN.md WP2.2 改为「机制按 pytest 语义缺省记 False；政策：新标显式 strict=True，strict=False 必须带摘标条件」 |
| P3-3 | 脚本 docstring 高估范围（requirements*.txt）；argv 多余参数静默忽略 | docstring 收窄为 requirements.txt vs lock（dev 需求不在比对面）+ 显式 usage 报错退出 2（附验证） |
| P3-4 | `==2.*` 通配钉版会被当精确版本误报 conflict | `_satisfies` 增加通配 `.*` 前缀分支（合成样本验证 2.3.3 vs ==2.* / ==2.3.* / 3.0.0） |
| P3-5 | 嵌套类 qualname / 非字面量位参 reason 的可读性局限 | docstring 披露边界（字节自比对不受影响，--check 照样拦截） |
| P3-6 | CHANGELOG 统计行时窗读法（本地 vs UTC）歧义 | 统计行注明「提交时窗按 UTC 口径，与 git log --since/--until 一致」 |
| P3-7 | PR_BODY/REVIEW 在盘未暂存 | 提交时一并 `git add` |
| P3-8 | gis-manifest-gate 注释「唯一真相」与 D7（runtime 降级开关保留）措辞张力 | 注释改写为「strict 门按默认真跑；runtime 降级开关仍保留，属产品行为边界」 |

reviewer 独立复跑交叉确认：conformance 13 passed（CI 同款 env）、25 文件 diff 零断言改动、`check_dependency_consistency` import 面纯 stdlib、lock 187 钉版 `_version_key` 零异常、YAML 合法且 heredoc 位置正确、CHANGELOG 159 条边界完整、docs 三处修正与代码事实一致（svg_marginalia 6 引用点 / chat.py fail-closed :1750 / README V8/V9）、越界清单零命中。


## 4. 主 agent 验收复跑（两遍一致）

| Oracle | 第一遍 | 第二遍 |
| --- | --- | --- |
| conformance 无逃生 env | 13 passed (8.35s) | 13 passed (8.45s) |
| `rg GIS_MANIFEST_STRICT tests/` | 0 命中 | 0 命中 |
| manifest fatal | 0 | 0 |
| `xfail_ledger.py --check` | rc=0（10 条） | rc=0（10 条） |
| 6 ADR `Status: Proposed` | 0 命中 | 0 命中 |
| 旧措辞四处检索 | 0 命中 | 0 命中 |
| CHANGELOG 条目=合并提交 | 159=159 | 159=159 |
| dep 一致性测试 + CI 命中 | 5 passed + 3 处 | 10 passed（含 ledger 5）+ 3 处 |
| `ruff check app/ tests/ main.py manage.py` | All checks passed | All checks passed |
| 新增/修改子集 ×2 | 53 passed/22 skipped/2 xfailed | 53 passed/22 skipped/2 xfailed |
| `git diff --check origin/master...HEAD` | 通过 | 通过 |

CI job 命令预演（CI env 同款）：`pytest conformance+ledger+dep -q --no-cov` → **23 passed**（58.42s）。
