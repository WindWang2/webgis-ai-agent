# DECISIONS — GOAL-20261215-P2-SHARD-REDLIST-FINAL

## D1 structural_perf +473 的处置：逐字节归属记录，基线不动（不裁文本、不抬基线）

- 实测：314a441fa 上 `context_chars_multi_domain_turn` 39,940 > 基线 39,467（#2443 `2f44f0afe` 钉）。
- 环境等效：临时 worktree @`60cdbfe14` 同 venv 实测恰 39,467（与 committed 基线逐字节吻合）→ 漂移全部来自 60cdbfe14..314a441fa 的内容。
- 范围对账：该区间只有 4 个喂 schema 的文件变化（cartography/layer_manager/local_admin/map_plan_tools，全部 #2446）。
- 逐工具字节差（两侧各跑一次 selection dump 对比）：`switch_base_layer` 248→637（+389）、`update_layer_appearance` 742→826（+84），和 = +473 精确闭合；count 55 不变（计数闸绿）。
- 内容性质：BM25 可检索词（audit4 Case 1 修复）、何时用指引、available 如实披露、param_descriptions——#2446 评审通过的刻意文本，同文件注释明示 tier-2 18KB 与 Pi 32KB 预算已卡临界（finalize_display 注释「这段描述不许再长」）。
- 备选案否决：①裁文本补偿 = 撤销他波评审修复 + 破坏别处预算余量；②抬基线 = 违反本波「棘轮只减不增/基线只允许下调」。
- 终态：基线保持 39467，+473 归属 #2446 qa 视觉域，按闸章程由该域显式抬基线（红灯清单如实留红 + 归属，非无归属失败）。

## D2 golden_surface 根因：可用性快照缓存的结构键不盖 descriptor lifecycle

- 证据链：CI 原始日志（run 49074182547 shard6 job 150992635589 gw3）取回失败形状 →
  `app/lib/gis/capability_availability_cache.py::_structural_key` 代码审读（reg 指纹只盖 name+schema，
  `registry.py:1187-1198`）→ 探针两例确定性复现（B1 毒编译 → B2 干净 registry 同键命中 → finalize_display
  不可达，与 CI 失败形状逐位一致）→ 机制闭环（scores.pop + availability_suppressed → 重钉被
  `skip=avail_suppressed` 拦下，`pi_native_surface.py:946-951`）。
- 假设排除记录：tool_metrics error 残留（探针 A1：毒化后仍可达，排除）；语义检索注入（env 未设，排除）；
  lexical 索引 `_default_index`（键含全量 descriptor 指纹，且 lexicon 内容不含 status，排除）。
- 「与 registry 重型文件同批串跑显形、单跑/-n 2 绿」= 单跑无先序毒源；12-10/12-12/12-14 三波
  「不改、不隔离」的披露项在本波按任务书升级为根治。

## D3 golden_surface 修复形状：受害文件 autouse 失效夹具 + 两例回归守卫（只改测试）

- 同族先例：12-12 D7（runtime manifest 缓存残留 → 受害文件加 autouse invalidate 夹具）。
- 不选全局 conftest autouse 失效：快照编译是秒级全量对账，全局每例失效 = 全仓面计算性能退化。
- 守卫设计：毒编译例断言「不带夹具时缺陷真实复现」（防空守卫）；幸存例断言「夹具保护下必达」
  （移除夹具即红）。毒例自愈 descriptor 缓存（`_descriptor_cache` 放回原条目）——探针调试阶段发现
  compute 会把毒描述符写回缓存而 monkeypatch 只还原 `_metadata`，不缝合会自毒化。
- 验证：文件 8 passed ×2。

## D4 pypdf lock 闸：下限断言随 #2450 重钉（7.2.0→7.3.1）

- 根因：#2450（`6259da39e`）把 requirements.txt/dev 下限提到 `>=7.3.1,<7.4`，测试仍钉 7.2.0 ∈ specifier → 2 例红。
- 处置：断言改钉 7.3.1 ∈ / 7.3.0 ∉（保持「跟随 requirements 真实下限」的测试意图，等强）。
- 附带发现：requirements.txt L142-144 注释仍写「上界 <7.3」与现行矛盾——依赖文件归 P1，不动，
  PR body 向 P1 移交（注释修正建议）。

## D5 dateutil/pandas 元数据闸：按 #2449/#2451 放宽契约重钉

- 根因：#2449（dateutil <3→<5）+ #2451（pandas <3.0→<4.0）有意放宽两窗，旧 guard
  「不得同时放行 pandas 2.3.3 与 dateutil 3/4」与声明面契约冲突 → 4 例红。
- 处置：重钉为「窗口显式 + 有界（<5 / <4.0 上界仍在）+ 锁定对（dateutil 2.9.0.post0 / pandas 2.3.3）
  被放行 + 双 lock 联动一致」；运行时安全仍由文件内 tz/DST 探针（用锁定版本实测）守卫——
  原 guard 注释自述的退役条件（「future, validated pandas migration」）未达成，故保留锁定对探针不动。
- pandas/xdist 兼容面：全 tests/ 无 `DataFrame.append/iteritems/inplace` 等 deprecated 命中；
  xdist 3.9 无内部 API 引用；osmium 4.4 唯一接触面 `test_local_geodata_tools.py` 16 passed；
  pypdf 7.3.1 抽取抽样（`test_export_sample_pdf_text` + `test_g47_publication_readback`）18 passed。

## D6 WP3 三 PR 测试面复核：22 文件全绿

- #2442+#2445 的 9 个 py 测试文件合跑：119 passed + 1 skipped（schemathesis 环境型）。
- #2446 的 13 个测试文件合跑：287 passed。
- live_registry_audit / data_query_issue_regressions / pi_bridge_leak 两 PR 重叠面只计一次。
- 结论：三波自身测试面在 314a441fa + 本波 diff 上无回归。

## D7 派生链缺陷修复：gen_frontend_behavior 扫描上限弱化产物（既有缺陷，非本波引入）

- 发现路径：WP1 复跑 batch3a 两闸红（quality_manifest stale + quality_v3_release 列
  「frontend-behavior.json 过期（@behavior 标签漂移）」）→ 刷新时再生成写 **0 behaviors**
  （提交版 2 个）→ 根因：`_MAX_TEST_FILES = 800`，#2445/#2446 后 frontend `*.test.ts*` 达 809，
  字典序排尾的 `tests/behavioral/`（唯一 @behavior 打标）被截断。
- 纯净 314a441fa 上该闸即红（committed 2 vs 再生成 0 的字节闸失配）→ 属既有缺陷，本波按
  「不弱化产物」修复：上限 800→1600（现量 ~2× 余量，「不静默截断」守卫保留）→ behavior_count=2 恢复。
- 刷新链按 12-14 P3 先例执行；RELEASE_READINESS 的自指环（输出内嵌账本指纹差分 → 每次再生成
  内容漂移）以「更账本 → 再生成 → 再更账本」收敛；requirements.lock 被刷新链重写两次，
  均**还原**（P1 依赖文件，diff 零接触）。

## D8 ruff 存量 5 处清偿（master 既有，非本波引入）

- `test_model_catalog_drift_check.py:153` F821：`cwd=REPO` 笔误（模块只定义 REPO_ROOT）——
  潜伏 NameError（该测试首次在 HEAD 执行即崩；12-13 后 CI 无完整分片读数故未暴露）→ 改 REPO_ROOT。
- F401 ×4：session_fork_tree_endpoint / data_fabric_pagination_contract / pi_continuation_restore ×2
  （#2444/#2445 带入的未用 import）→ ruff --fix。
- 修复后 4 文件 39 passed；`ruff check app/ tests/ main.py manage.py`（0.16.8，CI 对齐版）exit 0。

## D9 WP6 分片证据与 WP7 重写

- 见 LEDGER 分片表与 `docs/quality/SHARD_RED_LIST.md` 新版（314a441fa 基线实测）。
