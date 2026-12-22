# BASELINE — GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS

- 基线头部：`origin/master @ 345d3c4aa`（Merge PR #2484 python-workbench v3，2026-12-20T15:04:52Z 入队；2026-12-21 开局 fetch 实测无前移）
- 开局核查：open PR = 0，open issues = 0（gh 实测）
- worktree：`../wt-20261220-p2`，分支 `zcode/p2-head-green-derived-readiness-20261220-345d3c4a`
- 执行环境：主仓 `.venv`（Python 3.12.15）+ worktree 代码按 cwd 导入；uv 0.13.1（与 CI pin 同版）；ruff 本机 0.17.6（CI pin 0.16.8，常量差异见 DECISIONS D7 同型披露）
- 勘误（12-21 续轮）：任务书步骤 1 的 `pip install -r requirements-dev.txt -c requirements.lock` 对系统 Python 3.14 实际**失败**（`error: externally-managed-environment`，PEP 668，真实退出码 1，零包装入）；首版误记为 exit 0（误读管道末尾 `tail` 的退出码），详见 DECISIONS D2

## 开局漂移实测（2026-12-21，纯净头部）

`python scripts/refresh_derived_artifacts.py --check`（venv 环境）初见 **4 项漂移**：

1. `docs/integration/RELEASE_READINESS.json`（过期，须显式重生成）
2. `docs/quality/QUALITY_MANIFEST.md` + `quality-manifest.json`（生成器自检漂移）
3. `execution-catalog-docs`（#2478 新增 3 工具）
4. `lockfile-freshness`（soupsieve 4.1.5 → 4.1.6）

注：任务书记的 8 项为上一波分支环境时点快照；本头部实测仅 4 项（api-docs / endpoint-scope-matrix / field-contract / realtime-contract / openapi-snapshot / mypy-allowlist 在当前头部均 fresh——#2478 已自带其面再生）。

## 锁文件新鲜度（WP2 开局核对）

本地等价口径（与流水线同命令）：

```
python -m uv pip compile requirements.txt --python-version 3.12 -o <临时目标>
diff -I '^#' requirements.lock <临时目标>
```

差异恰 1 行：`soupsieve==4.1.5 → soupsieve==4.1.6`（补丁级新鲜度差异，逐行核对无其他）。
（注：首测误加 `--universal` 旗标带出环境标记噪声 ~120 行，改用流水线同口径后收敛为 1 行。）

## 债务基线（WP3 开局读数，`debt_ratchet.py measure`）

| 规则 | 基线 | 实测 |
|---|---|---|
| frontend_explicit_any | 382 | 335 |
| except_silent | 352 | 352 |
| assertless_tests | 58 | 57 |
| unannotated_defs | 1866 | 1866 |
| unannotated_defs_pct | 6.97 | 6.93 |
| dict_str_any | 9474 | 9474 |
| god_modules | 19 文件 | 19 文件 |

两个残余测试在当前头部的实况（开局三读勘误）：日期断言已由 `346ee5136`（#2478 携带）改时钟无关写法；债务棘轮由 #2486（classify 参数注解）回绿——两测试在纯净头部已可过，本波补基线收紧与双遍验证。

## 四项静态检查退出码（WP7，2026-12-21 实测）

| 检查 | 命令 | 退出码 | 备注 |
|---|---|---|---|
| Ruff | `python -m ruff check app/ tests/ scripts/ main.py manage.py` | **0**（All checks passed!） | 本机 ruff 0.17.6 |
| Mypy allowlist 棘轮 | `python -m mypy` | **0**（Success: no issues found in 41 source files） | 本机 mypy 2.4.1（CI pin 2.3.1，常量差异） |
| pnpm lockfile-only | `corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend/ 下） | **0**（Done in 427ms, pnpm 10.34.9；零文件改动） | |
| Debt Ratchet | `python scripts/debt_ratchet.py check` | **0**（基线收紧后 `debt ratchet OK`） | 前后值见 LEDGER |

## 头部运行开局状态（WP5 第 1 次读取 2026-12-21T00:23Z）

三条（`345d3c4aa`）全部 queued：Pipeline 50641360559（14 job queued + 2 skipped）、contract 50641360657（2 job queued）、triage 50641360529（guarded queued + report skipped）。入队 9h19m 无执行器。已落盘 MASTER_CI_STATUS.md。

## 锁文件新鲜度续轮（2026-12-21T10:0xZ，PR 创建后复验）

终态复验时 lockfile-freshness 转红（非网络）：按流水线同口径重编译，差异恰 1 行
`pyarrow==26.0.1 → 27.0.0`。溯源（PyPI JSON API）：27.0.0 首个文件上传于
**2026-12-21T09:57:24Z**——01:05Z 的终态绿灯当时成立，漂移由该上游发布引起。
`requirements.txt:135` 原为无上界 `pyarrow>=26.0.1`。处置见 DECISIONS D14。

| 命令 | 退出码 | 结果 |
|---|---|---|
| `python scripts/refresh_derived_artifacts.py --lock` | **0** | `[lock] requirements.lock 已与 requirements.txt 声明窗口对齐`；lock 相对 HEAD 零 diff，`pyarrow==26.0.1` 不变 |
| `python scripts/check_dependency_consistency.py` | **0** | 55 个需求全部被钉版满足 |
| `python scripts/check_dependency_bounds.py` | **0** | `[dependency-bounds] OK` |
| 依赖闸 6 文件 `pytest`（bounds / consistency / runtime_compatibility / ci_locked_install_contract / pypdf_lock / brotli_security_floor） | **0** | 62 passed |
| `python scripts/refresh_derived_artifacts.py --check`（加上界后） | **0** | 全部派生文件 fresh ✓ |
| `python scripts/check_generated_staleness.py --check` | **0** | input fingerprints match |
