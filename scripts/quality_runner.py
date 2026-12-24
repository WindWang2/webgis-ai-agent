#!/usr/bin/env python
"""Quality Runner（ADR-0245 Wave 19）——本地一键质量车道。

不引入新 build system；车道 = 既有 pytest marker/目录 + 前端 npm scripts 的
受控封装。资源纪律：默认车道串行（避免全量并发 OOM），pytest 自带 timeout
兜底；frontend lane 受 pnpm 自身并发控制。backend 车道显式启用
`--backend-sharded` 时按仓库既有口径使用 `-n 2 --dist loadfile` 逐片执行
（六片串行，片内两 worker），不改变默认行为。

用法：
    python scripts/quality_runner.py quick                 # 快反馈（quality 闸 + 漂移）
    python scripts/quality_runner.py backend               # 后端主车道（--cov）
    python scripts/quality_runner.py backend --backend-sharded  # 六分片模式（见下）
    python scripts/quality_runner.py backend --backend-sharded --backend-resume
                                                             # 中断恢复（核验后复用）
    python scripts/quality_runner.py frontend              # vitest + typecheck
    python scripts/quality_runner.py science               # 科学 oracle replay
    python scripts/quality_runner.py cartography           # 制图闭环闸
    python scripts/quality_runner.py data                  # 数据面
    python scripts/quality_runner.py security              # 安全回归
    python scripts/quality_runner.py quality               # tests/quality 全部红线
    python scripts/quality_runner.py quick,backend         # 只跑指定车道子集（同一报告）
    python scripts/quality_runner.py full                  # 以上全部（串行）
    python scripts/quality_runner.py full --retry-failed   # 失败车道重试（--lf）

Quality V2 profiles（分层；报告与 flake 统计写 .agent-work/quality-v2/）：
    python scripts/quality_runner.py changed              # git diff 驱动的受影响面 + 顺序轮换
    python scripts/quality_runner.py full-local           # 全量本地验收（含顺序 seed 轮换；perf 隔离）

backend 分片模式（--backend-sharded，默认关闭、行为不变）：与 production.yml
六分片同口径 —— 按 backend_test_shards.py 的六个清单逐片运行
`pytest -n 2 --dist loadfile --cov=app --cov-report=xml --junitxml=<每片一个>
--timeout=180 --timeout-method=thread -m "not perf and not cartography and
not real_services"`，每片用 combine_backend_coverage.py record 登记，六片
跑完 combine 合并并套用 75% 下限；车道 ok = 六片全部退出码 0 且覆盖率下限
通过（缺片/超时/工件缺失/覆盖率门未运行均 fail-closed）。分片工件写
.agent-work/quality-v2/backend-shards/backend-coverage-<N>/，junit 写
.agent-work/quality-v2/junit-shard-<N>.xml。

输出：
    .agent-work/quality-v2/runner-report.json   机器可读
    .agent-work/quality-v2/runner-report.md     人可读
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REPORT_DIR = REPO / ".agent-work" / "quality-v2"
PYTEST = [sys.executable, "-m", "pytest"]

#: 非 pytest 步骤（证书生成/预检/pnpm 等）的子进程兜底超时，防挂起永久卡死
NON_PYTEST_STEP_TIMEOUT_S = 1800

# ---------------------------------------------------------------------------
# backend 车道分片模式（GOAL-20261222-P1）：与 production.yml 六分片同口径
# ---------------------------------------------------------------------------
#: 分片数 —— 与 scripts/backend_test_shards.py 的 SHARD_COUNT 恒等（6）
BACKEND_SHARD_COUNT = 6
#: 单片子进程帽（90 分钟；超时即该片 timeout，车道失败）
BACKEND_SHARD_TIMEOUT_S = 90 * 60
#: 分片 marker 过滤 —— 与 production.yml / 红灯清单取数说明同口径
BACKEND_SHARD_MARKERS = "not perf and not cartography and not real_services"
#: 合并覆盖率下限（与 combine_backend_coverage.py combine 默认值一致）
BACKEND_COVERAGE_FLOOR = 75
#: 仓库分片执行口径：pytest -n 2 --dist loadfile
BACKEND_SHARD_XDIST_ARGS = ["-n", "2", "--dist", "loadfile"]
#: 分片 artifacts 目录名（combine 要求其下恰为 backend-coverage-<N> 集合）
BACKEND_SHARDS_DIRNAME = "backend-shards"
#: 断点恢复状态文件（与 artifacts 目录分离，避免污染 combine 的严格集合）
BACKEND_SHARD_STATE_FILE = "backend-shard-state.json"


def backend_sharded_requested() -> bool:
    """分片模式开关：`--backend-sharded` 置 QUALITY_BACKEND_SHARDED=1 后生效；
    默认（无开关）走原串行车道，行为不变。"""
    return os.environ.get("QUALITY_BACKEND_SHARDED") == "1"


def backend_resume_requested() -> bool:
    """`--backend-resume`：复用状态文件中已核验的分片，只跑缺失/失败片。"""
    return os.environ.get("QUALITY_BACKEND_RESUME") == "1"


def backend_rerun_shards() -> set[int]:
    """`--backend-rerun-shards 3,4`：在 resume 模式下强制重跑指定分片。"""
    raw = os.environ.get("QUALITY_BACKEND_RERUN_SHARDS", "")
    return {int(part.strip()) for part in raw.split(",") if part.strip()}


def _perf_lane_files() -> list:
    """R1 review MINOR：perf 车道清单单一来源化 —— 扫描 perf 标记文件，
    与 CI 契约测试（test_every_perf_marked_file_is_wired_into_a_lane）
    同一判定口径，本地与 CI 不漂移。"""
    # nightly 专属文件（event-loop lag / 大规模 MapSpec）排除 —— 与
    # test_ci_perf_coverage_contract 的 NIGHTLY_ONLY_PERF_FILES 口径一致，
    # 本地 perf 车道不跑会撞 180s 预算的墙钟子集。
    nightly_only = {"test_perf_harness_v2.py", "test_perf_mapspec_e2e.py"}
    files = []
    for pattern_dir in ("tests/benchmarks", "tests/perf"):
        for p in sorted((REPO / pattern_dir).glob("test_*.py")):
            if p.name in nightly_only:
                continue
            src = p.read_text(encoding="utf-8")
            if "pytestmark = pytest.mark.perf" in src or "@pytest.mark.perf" in src:
                files.append(str(p.relative_to(REPO)))
    return files


LANES: dict[str, dict] = {
    "quick": {
        "title": "quick（质量红线 + 漂移 + 生成物一致性）",
        "commands": [
            PYTEST + ["tests/quality/", "--no-cov", "-q", "--timeout=60",
                      "--timeout-method=thread", "-p", "no:cacheprovider"],
            # R2-M2 去重：manifest/drift 字节闸由 readiness --check 内部
            # 执行（LIVE_GATES），不再直接挂载（省 ~9s 双跑）；readiness
            # 渲染含各闸状态，任一闸漂移即 --check 红，强制力等价。
            [sys.executable, "scripts/gen_trace_certification.py", "--check"],
            [sys.executable, "scripts/gen_resource_certification.py", "--check"],
            [sys.executable, "scripts/gen_determinism_certification.py", "--check"],
            [sys.executable, "scripts/gen_quality_report.py", "--check"],
            [sys.executable, "scripts/check_generated_staleness.py"],
            # Quality V3（Epic 10）：协调闸强制点（ADR watermark / migration
            # 多头 / ownership parity / 生成物 staleness 聚合报告）
            [sys.executable, "scripts/check_integration_preflight.py"],
            # Quality V3 W14：前端行为证据索引字节闸（@behavior 标签漂移即红）
            [sys.executable, "scripts/gen_frontend_behavior.py", "--check"],
            # Quality V3 W15/R1-C1：release readiness 字节闸（内容性状态
            # 锁定；commit 身份字段归一；内含 manifest/drift/preflight/
            # frontend-behavior 四闸执行）
            [sys.executable, "scripts/gen_release_readiness.py", "--check"],
        ],
    },
    "backend": {
        "title": "backend（后端主车道，--cov 门；与 production.yml test-backend 同口径）",
        "commands": [
            PYTEST + ["-m", "not perf and not cartography and not real_services",
                      "--cov=app", "--cov-report=term-missing", "--cov-fail-under=75",
                      "--timeout=180", "--timeout-method=thread", "-q"],
        ],
    },
    "frontend": {
        "title": "frontend（vitest + typecheck）",
        "commands": [
            ["pnpm", "--dir", "frontend", "test"],
            ["pnpm", "--dir", "frontend", "typecheck"],
        ],
    },
    "science": {
        "title": "science（科学 oracle replay + GIS 单测）",
        "commands": [
            PYTEST + ["tests/science_oracles/", "tests/unit/lib/",
                      "--no-cov", "-q", "--timeout=120", "--timeout-method=thread",
                      "-p", "no:cacheprovider"],
        ],
    },
    "cartography": {
        "title": "cartography（制图闭环 + golden）",
        "commands": [
            PYTEST + ["-m", "cartography", "--no-cov", "-q",
                      "--timeout=120", "--timeout-method=thread", "-p", "no:cacheprovider"],
        ],
    },
    "data": {
        "title": "data（数据面 + fabric）",
        "commands": [
            PYTEST + ["tests/data/",
                      "tests/unit/test_data_fabric_adapters.py",
                      "tests/unit/test_data_fabric_contract.py",
                      "tests/unit/test_data_fabric_registry.py",
                      "tests/unit/test_data_fabric_routes.py",
                      "tests/unit/test_data_fabric_resource_guards.py",
                      "tests/unit/test_data_fabric_reliability.py",
                      "tests/unit/test_data_fabric_fault_injection.py",
                      "--no-cov", "-q", "--timeout=120", "--timeout-method=thread",
                      "-p", "no:cacheprovider"],
        ],
    },
    "security": {
        "title": "security（安全回归 + auth）",
        "commands": [
            PYTEST + ["tests/quality/test_security_regression.py",
                      "tests/test_auth.py", "tests/test_api_auth_required.py",
                      "tests/test_auth_bypass.py", "tests/test_api_path_traversal.py",
                      "--no-cov", "-q", "--timeout=120", "--timeout-method=thread",
                      "-p", "no:cacheprovider"],
        ],
    },
    "quality": {
        "title": "quality（tests/quality 红线全量）",
        "commands": [
            PYTEST + ["tests/quality/", "--no-cov", "-q", "--timeout=60",
                      "--timeout-method=thread", "-p", "no:cacheprovider"],
        ],
    },
    "perf": {
        "title": "perf（结构+墙钟基线车道；隔离执行，勿与全量混跑）",
        "commands": [
            PYTEST + _perf_lane_files() + [
                "-m", "perf", "--no-cov", "-q",
                "--timeout=180", "--timeout-method=thread", "-p", "no:cacheprovider"],
        ],
    },
}

FULL_ORDER = ["quick", "science", "cartography", "data", "security",
              "quality", "backend", "frontend"]  # perf 单独跑（隔离策略 #664）


def _changed_py_targets() -> list:
    """git diff（工作区 + 最近一次 merge-base 与 origin/master）驱动的
    受影响测试目标：改动 app/ 下某目录 → 对应 tests 目录 + tests/quality
    红线恒跑；改动 tests/ → 原样跑。返回 pytest 路径参数列表（有界）。"""
    import subprocess

    def _git(args: list) -> str:
        proc = subprocess.run(["git"] + args, cwd=REPO, capture_output=True,
                              text=True, timeout=30)
        if proc.returncode != 0:
            # git 失败（如 origin/master 缺失）时 stdout 为空：不得静默把
            # changed lane 退化成 base-only，至少向 stderr 披露。
            print(f"WARN: git {' '.join(args)} 失败（exit={proc.returncode}）："
                  f"{(getattr(proc, 'stderr', '') or '').strip()[:200]}",
                  file=sys.stderr)
        return proc.stdout

    files = set(_git(["diff", "--name-only", "HEAD"]).splitlines())
    files |= set(_git(["diff", "--name-only", "origin/master...HEAD"]
                      ).splitlines())
    targets: list = []
    # #1216（audit3 D-5）：前缀匹配（按特异性降序）—— 此前
    # `"/".join(parts[:3])` 对两段键（app/tools、app/services、app/api、
    # app/core）永不匹配，主应用面的改动在 changed lane 静默失去测试映射。
    prefix_map = [
        ("app/lib/gis", "tests/unit/gis"),
        ("app/lib/quality", "tests/quality"),
        ("app/tools", "tests/unit/tools"),
        ("app/services", "tests/unit"),
        ("app/api", "tests"),
        ("app/core", "tests"),
    ]
    for f in sorted(files):
        if f.startswith("tests/") and f.endswith(".py"):
            targets.append(f)
        elif f.startswith("app/"):
            for prefix, mapped in prefix_map:
                if f == prefix or f.startswith(prefix + "/"):
                    if (REPO / mapped).is_dir():
                        targets.append(mapped)
                    break
    # 顺序污染轮换：changed profile 恒定启用（Quality V2 W10）
    os.environ.setdefault("QUALITY_ORDER_SEED", str(int(time.time()) % 100000))
    # 红线闸恒跑 + 去重有界
    base = ["tests/quality/", "tests/unit/tools/"]
    seen: set = set()
    ordered = []
    for t in [*base, *targets]:
        if t not in seen:
            seen.add(t)
            ordered.append(t)
    if len(ordered) > 40:
        dropped = ordered[40:]
        preview = ", ".join(dropped[:10]) + (" …" if len(dropped) > 10 else "")
        print(f"WARN: changed 目标 {len(ordered)} 个超过上界 40，"
              f"截断 {len(dropped)} 个（未执行）：{preview}", file=sys.stderr)
    return ordered[:40]


# ---------------------------------------------------------------------------
# backend 分片模式实现（默认关闭；开关见 backend_sharded_requested）
# ---------------------------------------------------------------------------
def _git_head_commit() -> str:
    proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                          capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(
            f"git rev-parse HEAD 失败（exit={proc.returncode}）："
            f"{(proc.stderr or '').strip()[:200]}")
    return proc.stdout.strip()


def _run_subprocess_step(cmd: list, cwd: Path, timeout_s: float,
                         env: dict | None = None) -> dict:
    """分片模式的共用步骤执行器：子进程组 + 兜底超时 → step dict。

    超时不仅终止 pytest 父进程，还终止同一进程组的 xdist worker，避免
    失败分片残留 worker 污染后续分片。timeout=True 仅在兜底超时终止时出现。"""
    t0 = time.monotonic()
    timed_out = False
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env, start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        exit_code = proc.returncode
        output = "\n".join(part for part in (stdout, stderr) if part)
        tail = "\n".join(output.splitlines()[-12:])
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            # 进程组已自行退出；无需终止（保持 timeout=True 语义）。
            timed_out = True
        proc.communicate()
        exit_code = 124
        tail = f"TIMEOUT：步骤超过 {timeout_s}s 未返回，已终止进程组（疑似挂起）"
    except BaseException:
        # Ctrl-C / SystemExit 等中断也必须回收整个子进程组，避免旧 worker
        # 继续写 coverage/JUnit 污染恢复轮。SIGKILL 不可捕获，不承诺处理。
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            # 进程组已自行退出；无需终止。
            timed_out = True
        proc.communicate()
        raise
    return {"command": " ".join(str(c) for c in cmd), "exit": exit_code,
            "timeout": timed_out,
            "elapsed_s": round(time.monotonic() - t0, 1), "tail": tail}


def parse_junit_summary(xml_path: Path) -> dict | None:
    """junitxml 顶层计数（tests/failures/errors/skipped/passed）。

    pytest 根节点为 <testsuites>（内含多 <testsuite>）或单 <testsuite>。
    文件缺失/不可解析 → None（fail-closed：计数不可得即不可信）。"""
    import xml.etree.ElementTree as ET

    if not xml_path.exists():
        return None
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        return None
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in totals:
            totals[key] += int(suite.get(key) or 0)
    totals["passed"] = (totals["tests"] - totals["failures"]
                        - totals["errors"] - totals["skipped"])
    return totals


def aggregate_backend_shards(
    shard_results: list[dict],
    coverage: dict | None,
    expected_shards: int = BACKEND_SHARD_COUNT,
    coverage_floor: int = BACKEND_COVERAGE_FLOOR,
) -> dict:
    """纯函数聚合：六分片结果 + 覆盖率门 → backend 车道判定（fail-closed）。

    车道 ok ⇔ 分片集合恰为 1..N（无缺片/重复）、每片退出码 0 且非超时、
    junit 工件可解析，且覆盖率门（combine --fail-under）通过。任一不满足
    即车道失败，原因逐条写入 reasons：
    - 缺片 / 重复登记
    - 单片失败（exit≠0）/ 单片超时
    - junit 工件缺失（计数不可得）
    - 覆盖率门未运行（combine 未执行）或不达标；缺片/重复登记下覆盖率门
      证据一律不可信（combine 只应在六片全 success 时执行）
    totals 为各片 junit 计数之和（junit 原生键名；工件缺失的片不计入）。"""
    reasons: list[str] = []
    seen: set = set()
    for r in shard_results:
        sid = r.get("shard")
        if sid in seen:
            reasons.append(f"分片 {sid} 重复登记")
        seen.add(sid)
    missing = [n for n in range(1, expected_shards + 1) if n not in seen]
    if missing:
        reasons.append(f"缺片：{missing}")
    for r in sorted(shard_results, key=lambda x: x.get("shard") or 0):
        sid = r.get("shard")
        if sid in missing:
            continue  # 缺片已单独披露，不重复计失败原因
        if r.get("timeout"):
            reasons.append(f"分片 {sid} 超时（帽 {BACKEND_SHARD_TIMEOUT_S}s）")
        elif r.get("exit") != 0:
            reasons.append(f"分片 {sid} 失败（exit={r.get('exit')}）")
        if r.get("junit_summary") is None and not r.get("timeout"):
            reasons.append(f"分片 {sid} junit 工件缺失（计数不可得）")
        if r.get("input_fingerprint") is None and not r.get("timeout"):
            reasons.append(f"分片 {sid} 输入指纹缺失或运行期间发生漂移")
    seen_exact = seen == set(range(1, expected_shards + 1))
    if coverage is None:
        reasons.append("覆盖率门未运行（存在失败/缺片分片，combine 未执行）——fail-closed")
    elif not seen_exact:
        reasons.append("覆盖率门证据不可信（存在缺片/重复登记，combine 不应在"
                       "该状态下执行）——fail-closed")
    elif not coverage.get("ok"):
        reasons.append(
            f"覆盖率下限未通过：combine exit={coverage.get('exit')}，"
            f"total={coverage.get('total')}%（要求 ≥{coverage_floor}%）")
    totals = {
        key: sum((r.get("junit_summary") or {}).get(key, 0)
                 for r in shard_results)
        for key in ("passed", "failures", "errors", "skipped")
    }
    return {"ok": not reasons, "reasons": reasons, "totals": totals}


def _run_combine_step(shards_dir: Path, commit: str, run_id: str,
                      run_attempt: int) -> dict:
    """combine 子命令：合并六片原始数据文件并套用 75% 下限（cwd=REPO，
    与 production.yml 同——.coveragerc / 合并产物落在仓库根）。"""
    cmd = [sys.executable, str(REPO / "scripts" / "combine_backend_coverage.py"),
           "combine", "--artifacts-dir", str(shards_dir),
           "--shards", *[str(n) for n in range(1, BACKEND_SHARD_COUNT + 1)],
           "--commit", commit, "--fail-under", str(BACKEND_COVERAGE_FLOOR),
           "--run-id", run_id, "--run-attempt", str(run_attempt)]
    step = _run_subprocess_step(cmd, cwd=REPO,
                                timeout_s=NON_PYTEST_STEP_TIMEOUT_S)
    total = None
    for line in step["tail"].splitlines():
        for marker in ("Combined backend coverage:",
                       "not reached:"):
            if marker in line:
                try:
                    total = float(line.split(marker)[1].split("%")[0].strip())
                except (IndexError, ValueError):
                    total = None
                break
        if total is not None:
            break
    step["ok"] = step["exit"] == 0
    step["total"] = total
    step["floor"] = BACKEND_COVERAGE_FLOOR
    return step


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as sink:
        for chunk in iter(lambda: sink.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _shard_input_fingerprint() -> str:
    """后端分片的保守全局输入指纹。

    遍历当前仓库全部相关文件（含未跟踪源码），仅排除运行时缓存、依赖安装目录、
    构建产物与非输入型证据工件。任何输入新增、删除或编辑都会使所有旧分片失效。
    """
    excluded_dirs = {
        ".git", ".venv", ".agent-work", ".zcode", ".mypy_cache",
        ".pytest_cache", ".ruff_cache", ".hypothesis", ".next", ".turbo",
        ".cache", "__pycache__", "node_modules", "htmlcov", "site",
        "storybook-static", "test-results", "playwright-report",
        "blob-report", ".pnpm-store",
    }
    excluded_root_dirs = {"coverage", "tmp", "data", "logs"}
    excluded_files = {
        ".coverage", ".coverage.*", "coverage.xml", ".DS_Store",
    }
    paths: set[Path] = set()
    for root, dirs, files in os.walk(REPO):
        root_path = Path(root)
        relative = root_path.relative_to(REPO)
        kept_dirs = []
        for name in dirs:
            if name in excluded_dirs:
                continue
            if not relative.parts and name in excluded_root_dirs:
                continue
            if name in {"dist", "build", "out"} and (
                    not relative.parts or relative.parts[0] == "frontend"):
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in files:
            if name in excluded_files or name.endswith((".pyc", ".pyo", ".tsbuildinfo")):
                continue
            if "planning" in relative.parts and "evidence" in relative.parts \
                    and Path(name).suffix != ".md":
                continue
            paths.add(root_path / name)

    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda item: str(item.relative_to(REPO))):
        digest.update(path.relative_to(REPO).as_posix().encode("utf-8"))
        digest.update(b"\0")
        try:
            digest.update(f"{path.stat().st_mode & 0o777:04o}".encode("ascii"))
            digest.update(b"\0")
            with path.open("rb") as sink:
                for chunk in iter(lambda: sink.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")

    index = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=REPO,
                           capture_output=True, timeout=30, check=True)
    digest.update(b"git-index\0")
    digest.update(index.stdout)
    digest.update(b"\0")

    excluded_env = {
        "QUALITY_BACKEND_SHARDED", "QUALITY_BACKEND_RESUME",
        "QUALITY_BACKEND_RERUN_SHARDS", "PWD", "OLDPWD", "SHLVL", "_",
        "TERM_SESSION_ID", "ZCODE_SESSION_ID", "ZCODE_TASK_ID",
        "ZCODE_PROJECT_DIR", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID",
        "CLAUDE_PROJECT_DIR", "ZCODE_PROCESS_LABEL", "XDG_SESSION_PATH",
        "SESSION_MANAGER",
        "SSH_AUTH_SOCK", "SSH_AGENT_PID", "GPG_AGENT_INFO",
        "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_ID",
        "DESKTOP_SESSION", "DISPLAY", "WAYLAND_DISPLAY", "COLORTERM",
        "TERM", "LINES", "COLUMNS", "PYTEST_CURRENT_TEST",
        "PYTEST_XDIST_WORKER",
    }
    env_identity = sorted((key, value) for key, value in os.environ.items()
                          if key not in excluded_env)
    digest.update(json.dumps(env_identity, ensure_ascii=False).encode("utf-8"))
    digest.update(b"\0")
    digest.update(str(Path(sys.executable).resolve()).encode("utf-8"))
    digest.update(sys.version.encode("utf-8"))
    digest.update(sys.prefix.encode("utf-8"))
    import importlib.metadata

    distributions = sorted(
        (dist.metadata.get("Name", ""), dist.version)
        for dist in importlib.metadata.distributions())
    digest.update(json.dumps(distributions, ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()


def _load_shard_state(path: Path, commit: str, run_id: str) -> dict[int, dict]:
    """读取断点状态；commit/run_id 不匹配即视为不可复用（fail-closed）。"""
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if payload.get("commit") != commit or payload.get("run_id") != run_id:
        return {}
    raw = payload.get("shards")
    if not isinstance(raw, dict):
        return {}
    return {int(k): v for k, v in raw.items()
            if str(k).isdigit() and isinstance(v, dict)}


def _save_shard_state(path: Path, commit: str, run_id: str,
                      shard_results: list[dict]) -> None:
    """每片完成后原子落盘，供中断恢复；状态文件不在 artifacts 严格集合内。"""
    payload = {"commit": commit, "run_id": run_id,
               "shards": {str(r["shard"]): r for r in shard_results}}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(path)


def _resumable_shard(shard_no: int, result: dict, shards_dir: Path,
                     commit: str, run_id: str, manifest_sha256: str,
                     input_fingerprint: str | None) -> bool:
    """复用前核验 manifest 身份/结果/digest + junit 计数 + 全局输入指纹。

    任何工件缺失、digest 不匹配、junit 不可解析、manifest 变化或相关源码/
    测试/配置编辑 → 不可复用，该片重跑（不会把陈旧工件当作完成证据）。
    """
    shard_dir = shards_dir / f"backend-coverage-{shard_no}"
    manifest_path = shard_dir / "coverage-manifest.json"
    data_path = shard_dir / ".coverage"
    junit_path = REPORT_DIR / f"junit-shard-{shard_no}.xml"
    if not all(p.exists() for p in (manifest_path, data_path, junit_path)):
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    expected_outcome = "success" if result.get("exit") == 0 else "failed"
    if any(manifest.get(key) != value for key, value in {
        "shard": shard_no, "commit": commit, "run_id": run_id,
        "test_outcome": expected_outcome,
    }.items()):
        return False
    if manifest.get("data_sha256") != _sha256_file(data_path):
        return False
    if result.get("manifest_sha256") != manifest_sha256:
        return False
    if input_fingerprint is None or result.get("input_fingerprint") != input_fingerprint:
        return False
    if result.get("pre_run_input_fingerprint") != input_fingerprint:
        return False
    summary = parse_junit_summary(junit_path)
    return summary is not None and summary == result.get("junit_summary")


def _ensure_deterministic_hash_seed() -> str:
    """为分片子进程固定有效 hash seed；显式数值 seed 原样保留。"""
    seed = os.environ.get("PYTHONHASHSEED", "")
    if not seed or seed == "random":
        seed = "0"
        os.environ["PYTHONHASHSEED"] = seed
    return seed


def _run_backend_sharded(retry_failed: bool) -> dict:
    """backend 车道分片模式：六个清单逐片 pytest -n 2 --dist loadfile +
    record 登记 + combine 合并（75% 下限）。车道判定口径见
    aggregate_backend_shards；报告含每片计数/用时与总覆盖率。

    `--backend-resume` 复用状态文件中已核验的分片，只跑缺失或输入/工件不可信片；
    `--backend-rerun-shards 3,4` 可强制重跑指定片（用于 WP4 定向清偿）。
    默认不启用恢复，行为与本模式首次实现一致。"""
    if retry_failed:
        print("WARN: --retry-failed 与 backend 分片模式不兼容，已忽略"
              "（判定按首次结果，不加 --lf）", file=sys.stderr)
    started = time.monotonic()
    _ensure_deterministic_hash_seed()
    commit = _git_head_commit()
    run_id = f"local-{commit[:12]}"
    shards_dir = REPORT_DIR / BACKEND_SHARDS_DIRNAME
    state_path = REPORT_DIR / BACKEND_SHARD_STATE_FILE
    resume = backend_resume_requested()
    rerun = backend_rerun_shards()
    previous = _load_shard_state(state_path, commit, run_id) if resume else {}
    try:
        run_input_fingerprint: str | None = _shard_input_fingerprint()
    except Exception as exc:  # noqa: BLE001 — 指纹不可计算则所有旧片不可复用
        run_input_fingerprint = None
        print(f"WARN: 分片输入指纹计算失败，拒绝复用旧分片：{exc}", file=sys.stderr)
    steps: list[dict] = []
    shard_results: list[dict] = []
    for shard_no in range(1, BACKEND_SHARD_COUNT + 1):
        shard_dir = shards_dir / f"backend-coverage-{shard_no}"
        junit_path = REPORT_DIR / f"junit-shard-{shard_no}.xml"
        # 1) 清单（backend_test_shards.py 动态发现；失败 → 该片 fail-closed）。
        #    清单文件放 REPORT_DIR 根而非 shards_dir：combine validate 要求
        #    artifacts 目录内容恰为 backend-coverage-<N> 集合（多一个文件即
        #    unexpected 拒绝）。恢复模式也重新生成清单，先核验选择面再决定复用。
        manifest_path = REPORT_DIR / f"shard-{shard_no}.manifest.txt"
        manifest_step = _run_subprocess_step(
            [sys.executable, str(REPO / "scripts" / "backend_test_shards.py"),
             "--shard", str(shard_no), "--output", str(manifest_path)],
            cwd=REPO, timeout_s=NON_PYTEST_STEP_TIMEOUT_S)
        if manifest_step["exit"] != 0:
            manifest_step["shard"] = shard_no
            steps.append(manifest_step)
            shard_results.append({"shard": shard_no,
                                  "exit": manifest_step["exit"],
                                  "timeout": bool(manifest_step.get("timeout")),
                                  "junit_summary": None,
                                  "modules": 0, "record_exit": 1,
                                  "elapsed_s": manifest_step["elapsed_s"],
                                  "manifest_sha256": None,
                                  "input_fingerprint": None,
                                  "reason": "清单生成失败"})
            _save_shard_state(state_path, commit, run_id, shard_results)
            continue
        modules = manifest_path.read_text(encoding="utf-8").split()
        if not modules:
            manifest_step.update({"exit": 1, "shard": shard_no,
                                  "tail": "EMPTY MANIFEST：拒绝 pytest 隐式全量回退"})
            steps.append(manifest_step)
            shard_results.append({"shard": shard_no, "exit": 1,
                                  "timeout": False, "junit_summary": None,
                                  "modules": 0, "record_exit": 1,
                                  "elapsed_s": manifest_step["elapsed_s"],
                                  "manifest_sha256": None,
                                  "input_fingerprint": None,
                                  "reason": "分片清单为空"})
            _save_shard_state(state_path, commit, run_id, shard_results)
            continue
        manifest_sha256 = _sha256_file(manifest_path)
        try:
            shard_start_input_fingerprint: str | None = _shard_input_fingerprint()
            shard_start_error = None
        except Exception as exc:  # noqa: BLE001 — 指纹不可计算则该片失败
            shard_start_input_fingerprint = None
            shard_start_error = str(exc)
        if shard_start_input_fingerprint != run_input_fingerprint:
            drift_step = dict(manifest_step)
            drift_step.update({
                "exit": 1,
                "tail": "INPUT DRIFT：分片启动指纹与本轮启动指纹不一致，拒绝混跑",
            })
            steps.append(drift_step)
            shard_results.append({
                "shard": shard_no, "exit": 1, "timeout": False,
                "junit_summary": None, "outcome": "failed", "record_exit": 1,
                "modules": len(modules), "elapsed_s": 0.0,
                "manifest_sha256": manifest_sha256,
                "input_fingerprint": None, "pre_run_input_fingerprint": None,
                "reason": shard_start_error or "分片间输入指纹漂移",
            })
            _save_shard_state(state_path, commit, run_id, shard_results)
            continue
        if (resume and shard_no not in rerun and shard_no in previous
                and _resumable_shard(shard_no, previous[shard_no], shards_dir,
                                     commit, run_id, manifest_sha256,
                                     run_input_fingerprint)):
            reused = previous[shard_no]
            shard_results.append(reused)
            steps.append({
                "command": f"resume shard {shard_no} (reused verified artifacts)",
                "exit": reused["exit"], "timeout": bool(reused.get("timeout")),
                "elapsed_s": reused.get("elapsed_s", 0.0),
                "tail": f"复用分片 {shard_no}：{reused.get('junit_summary')}",
            })
            print(f"  shard {shard_no}/{BACKEND_SHARD_COUNT}: reused "
                  f"exit={reused['exit']} ({reused.get('elapsed_s', 0.0)}s)",
                  flush=True)
            continue
        # 重跑前清空该片旧工件，避免失败/中断时沿用陈旧 coverage 或 junit。
        if shard_dir.exists():
            shutil.rmtree(shard_dir)
        shard_dir.mkdir(parents=True, exist_ok=True)
        junit_path.unlink(missing_ok=True)
        (REPO / "coverage.xml").unlink(missing_ok=True)
        (REPO / ".coverage").unlink(missing_ok=True)
        pre_run_input_fingerprint = shard_start_input_fingerprint
        pre_run_error = shard_start_error
        # 2) 分片 pytest（xdist loadfile + coverage + 每片一个 junitxml）
        cmd = PYTEST + [*BACKEND_SHARD_XDIST_ARGS,
                        "-m", BACKEND_SHARD_MARKERS,
                        "--cov=app", "--cov-report=xml",
                        f"--junitxml={junit_path}",
                        "--timeout=180", "--timeout-method=thread",
                        "-q", *modules]
        env = dict(os.environ)
        env["COVERAGE_FILE"] = str(shard_dir / ".coverage")
        env.setdefault("PYTHONFAULTHANDLER", "1")
        test_step = _run_subprocess_step(cmd, cwd=REPO,
                                         timeout_s=BACKEND_SHARD_TIMEOUT_S,
                                         env=env)
        if pre_run_error:
            test_step["fingerprint_error"] = pre_run_error
        # 3) 覆盖率原始数据归位（record 以 cwd 下的 .coverage 为准；xdist
        #    worker 数据已由 pytest-cov 在会话末合并进该单文件）
        if not (shard_dir / ".coverage").exists():
            fallback = REPO / ".coverage"
            if fallback.exists():
                shutil.move(str(fallback), str(shard_dir / ".coverage"))
        shard_xml = REPO / "coverage.xml"
        if shard_xml.exists():  # 每片 xml 归档进分片目录，避免下一片覆盖
            shutil.move(str(shard_xml), str(shard_dir / "coverage.xml"))
        # 4) record 登记（manifest + 数据文件 digest；准入由 combine 校验）
        outcome = "success" if test_step["exit"] == 0 else "failed"
        record_step = _run_subprocess_step(
            [sys.executable,
             str(REPO / "scripts" / "combine_backend_coverage.py"),
             "record", "--shard", str(shard_no), "--commit", commit,
             "--test-outcome", outcome, "--run-id", run_id,
             "--run-attempt", "1"],
            cwd=shard_dir, timeout_s=NON_PYTEST_STEP_TIMEOUT_S)
        try:
            if pre_run_error:
                input_fingerprint = None
            else:
                post_run_input_fingerprint = _shard_input_fingerprint()
                if post_run_input_fingerprint != run_input_fingerprint:
                    input_fingerprint = None
                    test_step["fingerprint_error"] = "分片运行期间输入文件发生变化"
                else:
                    input_fingerprint = post_run_input_fingerprint
        except Exception as exc:  # noqa: BLE001 — 指纹不可计算则拒绝后续复用
            input_fingerprint = None
            test_step["fingerprint_error"] = str(exc)
        test_step.update({
            "shard": shard_no,
            "modules": len(modules),
            "outcome": outcome,
            "junit_summary": parse_junit_summary(junit_path),
            "record_exit": record_step["exit"],
            "record_command": record_step["command"],
            "manifest_sha256": manifest_sha256,
            "input_fingerprint": input_fingerprint,
            "pre_run_input_fingerprint": pre_run_input_fingerprint,
        })
        if record_step["exit"] != 0:
            test_step["record_tail"] = record_step["tail"]
        steps.append(test_step)
        shard_results.append({
            "shard": shard_no, "exit": test_step["exit"],
            "timeout": bool(test_step.get("timeout")),
            "junit_summary": test_step["junit_summary"],
            "outcome": outcome, "record_exit": record_step["exit"],
            "modules": len(modules),
            "elapsed_s": test_step["elapsed_s"],
            "manifest_sha256": manifest_sha256,
            "input_fingerprint": input_fingerprint,
            "pre_run_input_fingerprint": pre_run_input_fingerprint,
        })
        _save_shard_state(state_path, commit, run_id, shard_results)
        print(f"  shard {shard_no}/{BACKEND_SHARD_COUNT}: "
              f"exit={test_step['exit']} ({test_step['elapsed_s']}s, "
              f"{len(modules)} modules, outcome={outcome})", flush=True)
    # 5) combine（仅六片全部 success 时执行；否则覆盖率门记为未运行，
    #    由 aggregate fail-closed 判失败——与 CI 侧 validate 语义一致）
    coverage: dict | None = None
    if (len(shard_results) == BACKEND_SHARD_COUNT
            and all(r["exit"] == 0 and r.get("record_exit") == 0
                    for r in shard_results)):
        coverage = _run_combine_step(shards_dir, commit, run_id, 1)
        steps.append(coverage)
    aggregate = aggregate_backend_shards(shard_results, coverage)
    return {
        "lane": "backend",
        "title": LANES["backend"]["title"] + "（分片模式 six-shard）",
        "ok": aggregate["ok"],
        "flake_recovered": 0,
        "steps": steps,
        "mode": "sharded",
        "resumed": resume,
        "run_commit": commit,
        "run_id": run_id,
        "shards": shard_results,
        "coverage": coverage,
        "aggregate": aggregate,
        "lane_elapsed_s": round(time.monotonic() - started, 1),
    }


def _run_lane(lane: str, retry_failed: bool) -> dict:
    if lane == "backend" and backend_sharded_requested():
        return _run_backend_sharded(retry_failed)
    spec = LANES[lane]
    results = []
    for cmd in spec["commands"]:
        is_pytest_step = cmd[0] == sys.executable and "pytest" in cmd[1:3]
        # 非 pytest 步骤（gen_*/preflight/pnpm）挂起时不得永久卡死；pytest
        # 步骤保持其自有 --timeout 语义，不加外部 subprocess 超时。
        timeout_s = None if is_pytest_step else NON_PYTEST_STEP_TIMEOUT_S
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                                  timeout=timeout_s)
            exit_code = proc.returncode
            tail = "\n".join((proc.stdout or "").splitlines()[-12:])
        except subprocess.TimeoutExpired:
            exit_code = 124
            tail = f"TIMEOUT：步骤超过 {timeout_s}s 未返回，已终止（疑似挂起）"
        elapsed = time.monotonic() - t0
        step = {
            "command": " ".join(str(c) for c in cmd),
            "exit": exit_code,
            "elapsed_s": round(elapsed, 1),
            "tail": tail,
        }
        # Quality V2 flake 统计：仅在显式 --retry-failed 时，失败的 pytest
        # 步骤用 --lf 重跑一次；重跑全绿 = 顺序/负载敏感的 flake 候选
        # （recovered=true 计入报告，不改变车道判定口径——ok 仍按首次）。
        if retry_failed and exit_code != 0 \
                and cmd[0] == sys.executable and "pytest" in cmd[1:3]:
            filtered = []
            skip_next = False
            for c in cmd:
                if skip_next:
                    skip_next = False
                    continue
                if c == "-p":
                    skip_next = True
                    continue
                filtered.append(c)
            retry_cmd = [*filtered, "--lf", "-q"]
            t1 = time.monotonic()
            retry_proc = subprocess.run(retry_cmd, cwd=REPO,
                                        capture_output=True, text=True)
            step["recovered"] = retry_proc.returncode == 0
            step["retry_tail"] = "\n".join(
                (retry_proc.stdout or "").splitlines()[-12:])
            step["retry_elapsed_s"] = round(time.monotonic() - t1, 1)
        results.append(step)
    ok = all(r["exit"] == 0 for r in results)
    flake_recovered = sum(1 for r in results if r.get("recovered"))
    return {"lane": lane, "title": spec["title"], "ok": ok,
            "flake_recovered": flake_recovered, "steps": results}


def _render_md(report: dict) -> str:
    lines = ["# Local Quality Run（runner 生成）", ""]
    lines.append(f"- 车道：{report['lanes_run']}")
    verdict = "PASS" if report["all_ok"] else "FAIL"
    lines.append(f"- 总判定：**{verdict}**（总耗时 {report['total_s']}s）")
    lines.append("")
    for lane in report["lanes"]:
        mark = "PASS" if lane["ok"] else "FAIL"
        lines.append(f"## {lane['lane']} — {mark}（{lane['title']}）")
        lines.append("")
        for step in lane["steps"]:
            lines.append(f"- `{' '.join(step['command'].split()[:6])} …` → "
                         f"exit={step['exit']}（{step['elapsed_s']}s）")
            if step["exit"] != 0:
                lines.append("")
                lines.append("```")
                lines.extend(step["tail"].splitlines()[-10:])
                lines.append("```")
        if lane.get("mode") == "sharded":
            aggregate = lane.get("aggregate") or {}
            coverage = lane.get("coverage") or {}
            if coverage:
                coverage_text = (f"{coverage.get('total')}%"
                                 f"（下限 {coverage.get('floor')}%）")
            else:
                coverage_text = "未运行（存在失败/缺片分片，combine 未执行）"
            lines.append(f"- 分片计数：{aggregate.get('totals')}；"
                         f"总覆盖率 {coverage_text}")
            for reason in aggregate.get("reasons", []):
                lines.append(f"- 失败原因：{reason}")
        lines.append("")
    return "\n".join(lines)


def _handle_sigterm(signum: int, frame: object) -> None:
    """让 SIGTERM 走与 Ctrl-C 相同的子进程组清理路径。"""
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", metavar="lane[,lane...]",
                        help="quick/backend/frontend/...、full、changed、"
                             "full-local、impact、integration、real；"
                             "基础车道可用逗号选择子集（同一报告）")
    parser.add_argument("--retry-failed", action="store_true",
                        help="失败车道用 pytest --lf 重试")
    parser.add_argument("--backend-sharded", action="store_true",
                        help="backend 车道用六分片模式（pytest -n 2 --dist "
                             "loadfile + record/combine 75%% 下限）；其余车道"
                             "不受影响，默认关闭")
    parser.add_argument("--backend-resume", action="store_true",
                        help="分片模式断点恢复：核验并复用已完成分片，只跑缺失片")
    parser.add_argument("--backend-rerun-shards", default="",
                        help="分片恢复模式下强制重跑指定片（逗号分隔，如 3,4）")
    parser.add_argument("--json", action="store_true", help="只打印 JSON 摘要")
    args = parser.parse_args()
    if args.backend_sharded:
        os.environ["QUALITY_BACKEND_SHARDED"] = "1"
    if args.backend_resume:
        os.environ["QUALITY_BACKEND_RESUME"] = "1"
    if args.backend_rerun_shards:
        os.environ["QUALITY_BACKEND_RERUN_SHARDS"] = args.backend_rerun_shards

    if args.lane == "impact":
        # Quality V3 W7/W9：import 图驱动的最小可靠测试面（完备性护栏；
        # 不替代 domain full tests —— 只用于高效集成复测）
        sys.path.insert(0, str(REPO))
        from app.lib.integration.impact import build_graph, select_tests
        from app.lib.integration.manifest import changed_files

        files = changed_files("HEAD", "origin/master", REPO,
                              include_worktree=True)
        app_files = [f for f in files if f.startswith("app/")]
        graph = build_graph(REPO, use_cache=True)
        result = select_tests(app_files, repo_root=REPO, graph=graph,
                              max_targets=80)
        if not result.complete:
            print("UNCOVERED（完备性护栏触发，--allow-uncovered 可豁免）:",
                  file=sys.stderr)
            for f in result.uncovered:
                print(f"  - {f}", file=sys.stderr)
            if not os.environ.get("ALLOW_UNCOVERED"):
                return 2
        targets = result.targets or ["tests/quality/"]
        LANES["impact"] = {
            "title": f"impact（import 闭包选择面 {len(targets)} 目标；"
                     f"映射兜底 {len(result.via_mapping)}；"
                     "改动的 tests/** 文件不在本选择面 —— 由 V2 changed/"
                     "full lane 兜底）",
            "commands": [
                PYTEST + targets + ["--no-cov", "-q", "--timeout=120",
                                    "--timeout-method=thread",
                                    "-p", "no:cacheprovider"],
            ],
        }
        lanes = ["impact"]
    elif args.lane == "integration":
        # Quality V3 W9：协调闸一条龙（preflight 已含在 quick；此 lane
        # 额外生成本分支 manifest，供 merge-sim / release readiness 消费）
        LANES["integration"] = {
            "title": "integration（协调闸 + 分支 manifest）",
            "commands": [
                [sys.executable, "scripts/check_integration_preflight.py"],
                [sys.executable, "scripts/gen_integration_manifest.py",
                 "--branch", "HEAD", "--include-worktree"],
            ],
        }
        lanes = ["integration"]
    elif args.lane == "real":
        # Quality V3 W12：real-services lane（opt-in）。REAL_SERVICES=1
        # 才武装 pytest 的 real_services marker；migration 生命周期
        # （SQLite 恒跑 + PG opt-in）+ 真实 Redis/PG 探测 + 多进程
        # harness（含 API 重启 chaos）。**不会**替你启动 docker 服务 ——
        # 服务由 compose/本机预先起好，本 lane 只做可达性探测后运行。
        if not os.environ.get("REAL_SERVICES") and \
                not os.environ.get("TEST_POSTGRES_URL"):
            print("real lane 需要 REAL_SERVICES=1 或 TEST_POSTGRES_URL "
                  "（opt-in 资源纪律）；默认 quick lane 不受影响。")
            return 2
        real_targets = ["tests/integration/test_migration_lifecycle.py",
                        "tests/integration/test_real_services_lane.py",
                        "tests/quality/test_storage_differential.py"]
        harness_cmd = [sys.executable, "scripts/integration_harness.py",
                       "--port", os.environ.get("HARNESS_PORT", "8901"),
                       "--workers", "2", "--chaos"]
        LANES["real"] = {
            "title": "real（opt-in：真实服务 + migration 生命周期 + 多进程 harness chaos）",
            "commands": [
                PYTEST + real_targets + ["--no-cov", "-q", "--timeout=300",
                                         "--timeout-method=thread",
                                         "-p", "no:cacheprovider"],
                harness_cmd,
            ],
        }
        lanes = ["real"]
    elif args.lane == "changed":
        # changed profile：受影响面 pytest + 红线再生成检查（顺序轮换已在
        # _changed_py_targets 内启用）
        targets = _changed_py_targets()
        LANES["changed"] = {
            "title": "changed（git diff 驱动受影响面 + 顺序轮换 "
                     f"QUALITY_ORDER_SEED={os.environ['QUALITY_ORDER_SEED']}）",
            "commands": [
                PYTEST + targets + ["--no-cov", "-q", "--timeout=120",
                                    "--timeout-method=thread",
                                    "-p", "no:cacheprovider"],
                [sys.executable, "scripts/gen_quality_manifest.py", "--check"],
            ],
        }
        lanes = ["changed"]
    elif args.lane == "full-local":
        # 全量本地验收：完整车道 + 顺序轮换 seed（每轮不同 → 连跑两轮
        # 不同序，暴露顺序污染）；perf 仍隔离。
        os.environ.setdefault("QUALITY_ORDER_SEED",
                              str(int(time.time()) % 100000))
        lanes = FULL_ORDER
    else:
        requested = [part.strip() for part in args.lane.split(",") if part.strip()]
        special = {"changed", "full-local", "impact", "integration", "real"}
        invalid = [name for name in requested
                   if name != "full" and name not in LANES]
        if not requested or invalid or any(name in special for name in requested):
            parser.error(
                "lane 必须是基础车道（quick/backend/frontend/science/"
                "cartography/data/security/quality/perf）之一，或用逗号组合；"
                "full/changed/full-local/impact/integration/real 不能组合")
        if "full" in requested:
            if len(requested) != 1:
                parser.error("full 不能与其他 lane 组合")
            lanes = FULL_ORDER
        else:
            lanes = requested
    started = time.monotonic()
    lane_reports = []
    for lane in lanes:
        report = _run_lane(lane, args.retry_failed)
        lane_reports.append(report)
        mark = "ok" if report["ok"] else "FAIL"
        print(f"[{mark}] {lane} ({report['steps'][0]['elapsed_s']}s+)", flush=True)
        if not report["ok"] and args.lane != "full":
            break  # 单车道模式遇错即停（full 会跑完出完整报告）
    total = round(time.monotonic() - started, 1)

    report = {
        "lane": args.lane,
        "lanes_run": [r["lane"] for r in lane_reports],
        "all_ok": all(r["ok"] for r in lane_reports),
        "total_s": total,
        "lanes": lane_reports,
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "runner-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (REPORT_DIR / "runner-report.md").write_text(_render_md(report), encoding="utf-8")
    if args.json:
        print(json.dumps({k: report[k] for k in ("lane", "all_ok", "total_s")},
                         ensure_ascii=False))
    else:
        print(f"report: {REPORT_DIR / 'runner-report.md'}")
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _handle_sigterm)
    sys.exit(main())
