#!/usr/bin/env python
"""派生文件一键刷新工具（终结「每波合并后派生文件过期」循环）。

一条命令按依赖顺序再生成全部派生文件；``--check`` 只检查漂移、零写入。

覆盖面（顺序即依赖序）：
  0. OpenAPI 字节一致快照 —— **显式闸**：本工具永不改写。漂移即打印
     ``API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py``
     并以非零退出（显式刷新由人决定，闸语义不进自动面）。
  1. 契约面：字段契约快照（``API_CONTRACT_FIELDS_UPDATE=1``）、realtime
     契约快照（``REALTIME_SNAPSHOT_UPDATE=1``）、docs/api-docs.md、
     docs/dev/endpoint-scope-matrix.csv（``--check`` + #1417 auth flags
     pytest 双闸）、docs/catalog/execution-catalog/**、
     docs/science/ALGORITHM_CATALOG.md —— 均为确定性投影，直接再生成。
  2. 门禁面（contract / Code Quality / Dependency CVE 三条 CI 车道的
     只读闸等价命令，2026-12-12 P1 WP3 起收编）：
     - Mypy allowlist 棘轮（production.yml「Mypy Check (allowlist
       ratchet)」等价命令 ``python -m mypy``；本工具不代装钉版依赖，
       环境准备见 workflow 注释）；
     - Lockfile 新鲜度（production.yml「Lockfile Freshness (Backend)」
       等价命令；refresh 面按 12-09 D7 口径显式 ``--python-version 3.12``
       且先删旧 lock，``--lock`` 子命令可单独执行）。
  3. 账本面：``app/lib/quality/artifact_graph.py`` DECLARED 的生成物
     （quality 链 / certifications / science 投影 / strict-tool-manifest /
     frontend-behavior）—— 只重生成账本报告 stale 的条目（输入指纹未变
     的产物跳过：CAPABILITY_CATALOG 等投影含运行时注册面，无变化不落盘
     以免本机态污染提交面）。**再生成循环迭代到不动点**：quality 链级联
     （manifest 再生成改变 quality-manifest.json 字节 → QUALITY_REPORT
     的输入随之变 stale）靠每轮重算 find_stale 收敛。RELEASE_READINESS
     不进自动重生成面（提交物=机器无关快照，只跑 --check 证据闸）。
  4. 生成物账本：``check_generated_staleness.py --update``（必须在 quality
     链收敛之后 —— QUALITY_REPORT 的输入是 manifest/drift 的 JSON）。
     --update 前先复核 find_stale：非空即 fail 且**不写账本**——账本只
     祝福已再生成面，绝不把「输入已变但产物未重生成」登记为 fresh。

用法：
    python scripts/refresh_derived_artifacts.py           # 再生成全部过期派生文件
    python scripts/refresh_derived_artifacts.py --check   # 只检查漂移（stale → exit 1）
    python scripts/refresh_derived_artifacts.py --lock    # 只重编译 requirements.lock
                                                          # （CI 等价复核收尾）

env：import app.main 的步骤需要 ``JWT_SECRET_KEY``（缺省按 CI contract lane
取 ``ci-contract-lane-secret``；显式导出优先）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PY = sys.executable

QUIET_PYTEST = ("-q", "--no-cov", "-p", "no:cacheprovider")


def _pytest(*args: str) -> list[str]:
    return [PY, "-m", "pytest", *args, *QUIET_PYTEST]


@dataclass
class Step:
    name: str
    # refresh=None 表示该步只在 check 模式跑（显式闸）。
    refresh: list[list[str]] = field(default_factory=list)
    refresh_env: dict[str, str] = field(default_factory=dict)
    check: list[list[str]] = field(default_factory=list)
    note: str = ""


# 显式闸的救生圈命令（漂移时打印给人执行）。
OPENAPI_REFRESH_CMD = (
    "API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py"
)

# ── Lockfile 新鲜度（production.yml「Lockfile Freshness (Backend)」等价）──
# TEST-10/#1657：uv 必须与 CI 同版 pin（解析器版本变化会改变选版结果）。
UV_PIN = "0.13.1"
_UV = f"{PY} -m uv"
# 12-09 P1 D7 口径：重编译必须显式 --python-version 3.12（声明窗口下沿 =
# CI runner 版本），否则 marker 评估随宿主解释器漂移（宿主仅 3.14 时
# typing-extensions via 注释重现漂移）。已实测显式口径与 CI 无参口径
# （runner 3.12 被发现时）正文逐字节一致。refresh 必须先删旧 lock：
# uv 对已存在 -o 目标复用旧钉版（#1734 实测坑），从零解析才等价 CI。
LOCKFILE_REFRESH_ARGS = [
    "bash", "-c",
    f"rm -f requirements.lock && {_UV} pip compile requirements.txt "
    f"--python-version 3.12 -o requirements.lock",
]
LOCKFILE_CHECK_ARGS = [
    "bash", "-c",
    f"rm -f /tmp/requirements.lock.fresh && "
    f"{_UV} pip compile requirements.txt --python-version 3.12 "
    f"-o /tmp/requirements.lock.fresh && "
    f"diff -I '^#' -q requirements.lock /tmp/requirements.lock.fresh",
]

STEPS: list[Step] = [
    Step(
        name="openapi-snapshot(显式闸)",
        check=[_pytest("tests/quality/test_api_compatibility.py")],
        note="字节一致快照只检查不刷新；漂移时人工执行 " + OPENAPI_REFRESH_CMD,
    ),
    Step(
        name="field-contract-snapshot",
        refresh=[_pytest("tests/unit/api_contract/test_field_contract.py"),
                 _pytest("tests/unit/api_contract/test_field_contract.py")],
        refresh_env={"API_CONTRACT_FIELDS_UPDATE": "1"},
        check=[_pytest("tests/unit/api_contract/test_field_contract.py")],
        note="UPDATE 面写快照后 skip，第二遍（无 env）验证真绿",
    ),
    Step(
        name="realtime-contract-snapshot",
        refresh=[_pytest("tests/quality/test_realtime_contract.py"),
                 _pytest("tests/quality/test_realtime_contract.py")],
        refresh_env={"REALTIME_SNAPSHOT_UPDATE": "1"},
        check=[_pytest("tests/quality/test_realtime_contract.py")],
        note="同上：写后 skip，重跑验证",
    ),
    Step(
        name="api-docs",
        refresh=[[PY, "scripts/gen_api_docs.py"]],
        check=[_pytest("tests/test_api_docs_drift.py")],
    ),
    Step(
        name="endpoint-scope-matrix",
        refresh=[[PY, "scripts/generate_endpoint_scope_matrix.py"]],
        # contract.yml #1417「Endpoint scope matrix --check + auth flags」双半面：
        # --check（字节闸）+ auth flags / 覆盖三重保证（pytest）。
        check=[[PY, "scripts/generate_endpoint_scope_matrix.py", "--check"],
               _pytest("tests/test_endpoint_scope_matrix.py")],
    ),
    Step(
        name="execution-catalog-docs",
        refresh=[[PY, "-m", "app.lib.gis.execution_catalog_docs"]],
        check=[[PY, "-m", "app.lib.gis.execution_catalog_docs", "--check"]],
    ),
    Step(
        name="science-catalog(ALGORITHM_CATALOG)",
        refresh=[[PY, "scripts/gen_science_catalog.py"]],
        check=[],  # 无 --check；漂移由 tests/unit/gis/test_foundation_v2_infra.py 兜底
    ),
    Step(
        name="mypy-allowlist-ratchet",
        # production.yml「Mypy Check (allowlist ratchet)」等价命令（只读闸，
        # 无刷新面——修复靠类型注解，白名单 [tool.mypy] files 只增不减）。
        # 本工具不代装钉版依赖：CI 在步骤内 pip install mypy==2.3.1 +
        # sqlalchemy<2.1 + aiohttp/pydantic/fastapi/httpx/PyJWT 钉版（lint
        # lane 快装面）；本地复现请按同清单装进当前解释器环境。
        check=[[PY, "-m", "mypy"]],
    ),
    Step(
        name="lockfile-freshness",
        # Step.refresh/check 是 list[list[str]]（每面可含多条命令）——
        # bash -c 链作为一个整体命令项包裹。
        refresh=[LOCKFILE_REFRESH_ARGS],
        check=[LOCKFILE_CHECK_ARGS],
        note=f"production.yml「Lockfile Freshness (Backend)」等价（uv {UV_PIN} "
             "pin + 显式 --python-version 3.12 + refresh 先删旧 lock）；"
             "可单独执行：--lock",
    ),
]

# DECLARED 生成物：name → 再生成命令（check 交给账本 find_stale / --check 面 DECLARED 脚本自带 --check）。
DECLARED_REFRESH: dict[str, list[str]] = {
    "docs/quality/QUALITY_MANIFEST.md": [PY, "scripts/gen_quality_manifest.py"],
    "docs/quality/quality-manifest.json": [PY, "scripts/gen_quality_manifest.py"],
    "docs/quality/CONTRACT_DRIFT_REPORT.md": [PY, "scripts/gen_drift_report.py"],
    "docs/quality/contract-drift-report.json": [PY, "scripts/gen_drift_report.py"],
    "docs/quality/QUALITY_REPORT.md": [PY, "scripts/gen_quality_report.py"],
    "docs/quality/quality-report.json": [PY, "scripts/gen_quality_report.py"],
    "docs/quality/certifications/SECURITY_CONTROLS.md": [PY, "scripts/gen_security_manifest.py"],
    "docs/quality/certifications/CANCELLATION_COVERAGE.md": [PY, "scripts/gen_resource_certification.py"],
    "docs/quality/certifications/RESOURCE_SAFETY.md": [PY, "scripts/gen_resource_certification.py"],
    "docs/quality/certifications/CHAOS_FAULT_REGISTRY.md": [PY, "scripts/gen_chaos_registry.py"],
    "docs/quality/certifications/DETERMINISM.md": [PY, "scripts/gen_determinism_certification.py"],
    "tests/quality/snapshots/realtime-contract.json": [],  # 由上方 realtime 契约步覆盖
    "docs/science/BENCHMARK_MANIFEST.md": [PY, "scripts/gen_science_benchmark_manifest.py"],
    "docs/science/CAPABILITY_CATALOG.md": [PY, "scripts/gen_capability_catalog.py"],
    "docs/integration/frontend-behavior.json": [PY, "scripts/gen_frontend_behavior.py"],
    # RELEASE_READINESS 不进自动重生成面：其提交物 = 机器无关快照
    # （inputs 仅自身脚本、几乎永不 stale），且内容内嵌现场闸证据 ——
    # 必须由人在账本 fresh 后显式重生成（--check 红即提示）。
    "app/extensions/webgis-tools/strict-tool-manifest.json": [
        PY, "-m", "app.services.chat.pi_strict_hygiene",
        "--dump-manifest", "app/extensions/webgis-tools/strict-tool-manifest.json"],
}

# quality 链内部顺序：manifest → drift → quality_report → certifications → 其余。
# RELEASE_READINESS 必须在账本 --update 之后（其闸证据要看到新鲜账本）。
DECLARED_ORDER = [
    "docs/quality/QUALITY_MANIFEST.md",
    "docs/quality/quality-manifest.json",
    "docs/quality/CONTRACT_DRIFT_REPORT.md",
    "docs/quality/contract-drift-report.json",
    "docs/quality/QUALITY_REPORT.md",
    "docs/quality/quality-report.json",
    "docs/quality/certifications/SECURITY_CONTROLS.md",
    "docs/quality/certifications/CANCELLATION_COVERAGE.md",
    "docs/quality/certifications/RESOURCE_SAFETY.md",
    "docs/quality/certifications/CHAOS_FAULT_REGISTRY.md",
    "docs/quality/certifications/DETERMINISM.md",
    "docs/science/BENCHMARK_MANIFEST.md",
    "docs/science/CAPABILITY_CATALOG.md",
    "docs/integration/frontend-behavior.json",
    "app/extensions/webgis-tools/strict-tool-manifest.json",
    "tests/quality/snapshots/realtime-contract.json",
    "docs/integration/RELEASE_READINESS.json",
    "docs/integration/RELEASE_READINESS.md",
]

# check 面的自带 --check 闸（DECLARED 内、零写入）。
DECLARED_CHECK: dict[str, list[str]] = {
    "docs/quality/QUALITY_MANIFEST.md": [PY, "scripts/gen_quality_manifest.py", "--check"],
    "docs/quality/CONTRACT_DRIFT_REPORT.md": [PY, "scripts/gen_drift_report.py", "--check"],
    "docs/quality/QUALITY_REPORT.md": [PY, "scripts/gen_quality_report.py", "--check"],
    "docs/quality/certifications/SECURITY_CONTROLS.md": [PY, "scripts/gen_security_manifest.py", "--check"],
    "docs/quality/certifications/CANCELLATION_COVERAGE.md": [PY, "scripts/gen_resource_certification.py", "--check"],
    "docs/quality/certifications/CHAOS_FAULT_REGISTRY.md": [PY, "scripts/gen_chaos_registry.py", "--check"],
    "docs/quality/certifications/DETERMINISM.md": [PY, "scripts/gen_determinism_certification.py", "--check"],
    "docs/integration/frontend-behavior.json": [PY, "scripts/gen_frontend_behavior.py", "--check"],
}


def _base_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("JWT_SECRET_KEY", "ci-contract-lane-secret")
    return env


def _run(argv: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = _base_env()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(argv, cwd=REPO, env=env,
                          capture_output=True, text=True)


def _report(step: str, ok: bool, proc: subprocess.CompletedProcess | None = None) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}")
    if not ok and proc is not None:
        out = (proc.stdout or "") + (proc.stderr or "")
        tail = out.strip().splitlines()[-40:]
        for line in tail:
            print(f"    {line}")
    return ok


def _stale_declared() -> list[str]:
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from app.lib.quality.artifact_graph import find_stale, load_recorded

    recorded = load_recorded()
    if not recorded:
        return list(DECLARED_ORDER)
    return [a for a in find_stale(recorded) if a in DECLARED_ORDER]


def _run_lockfile_only() -> int:
    """``--lock``：只重编译 requirements.lock 并按 CI 等价命令复核。

    12-09 P1 波后「Lockfile Freshness」反复红（上游 PyPI 发版即红的时间
    耦合闸，根因见 planning/GOAL-20261210-P1-*/DECISIONS.md D5）——把与
    CI 逐字等价的重编译口径固化为一条命令。
    """
    ver = _run([PY, "-m", "uv", "--version"])
    ver_out = (ver.stdout or "").strip()
    if ver.returncode != 0 or UV_PIN not in ver_out:
        print(f"[FAIL] uv 版本与 CI pin 不一致：期望 {UV_PIN}，实际 "
              f"{ver_out or 'uv 不可用'} —— 先 `.venv/bin/python -m pip "
              f"install uv=={UV_PIN}`（TEST-10 pin 纪律，解析器版本变化会"
              "改变选版结果）")
        return 1
    print(f"[lock] 重编译 requirements.lock（{_UV} pip compile "
          "--python-version 3.12，先删旧文件防 uv 复用旧钉版）")
    proc = _run(LOCKFILE_REFRESH_ARGS)
    if not _report("lockfile-freshness (refresh)", proc.returncode == 0, proc):
        return 1
    proc = _run(LOCKFILE_CHECK_ARGS)
    if not _report("lockfile-freshness (CI 等价复核)", proc.returncode == 0, proc):
        return 1
    print("[lock] requirements.lock 已与 requirements.txt 声明窗口对齐 ✓")
    return 0


def main() -> int:
    check_only = "--check" in sys.argv
    if "--lock" in sys.argv:
        if check_only:
            print("[FAIL] --lock 与 --check 互斥（--check 含同一只读闸）")
            return 2
        return _run_lockfile_only()
    failures: list[str] = []

    # ---- 阶段 0/1：契约面与独立投影 ----
    for step in STEPS:
        if check_only or not step.refresh:
            for argv in step.check:
                proc = _run(argv)
                if not _report(f"{step.name} (check)", proc.returncode == 0, proc):
                    failures.append(step.name)
            continue
        first = True
        failed = False
        for argv in step.refresh:
            proc = _run(argv, step.refresh_env if first else None)
            first = False
            # 快照 UPDATE 面写完即 skip → exit 0；5 = 无收集（多为路径
            # 打错），打印警示后不视为红，但绝不静默。
            if proc.returncode == 5 and "pytest" in argv:
                print(f"[WARN] {step.name}: pytest exit 5（零收集）——请核对测试路径")
                continue
            if proc.returncode != 0:
                failed = True
                if not _report(step.name, False, proc):
                    failures.append(step.name)
                break
        if not failed:
            _report(f"{step.name} (refresh)", True)
        # 确定性投影（refresh 面含 --check 的）再生成后立即复核字节闸。
        for argv in step.check:
            proc = _run(argv)
            if not _report(f"{step.name} (post-refresh check)", proc.returncode == 0, proc):
                failures.append(step.name)

    # ---- 阶段 2：DECLARED 生成物（stale 集合迭代到不动点）----
    if check_only:
        for art, argv in DECLARED_CHECK.items():
            proc = _run(argv)
            if not _report(f"{art} (--check)", proc.returncode == 0, proc):
                failures.append(art)
    else:
        # 2026-12-12 P1 修正：残余闸原以 input_fingerprint 判断「未再生成」，
        # 但该指纹只有 --update 记账后才刷新 —— 合法 regen 后必然仍然
        # input-stale（12-09 当时输入面恰好未变未暴露）。改为按「本轮是否
        # 成功再生成」判定；级联轮次内允许同一面因上游内容变化再次 stale
        # 并再生成（原 `not in refreshed` 过滤会跳过它）。
        regenerated: set[str] = set()
        for round_no in range(1, 5):  # 级联收敛上限；正常 1–2 轮
            stale = [a for a in _stale_declared() if a in DECLARED_REFRESH]
            if not stale:
                if round_no == 1:
                    print("账本全部 fresh：跳过 DECLARED 生成物（避免本机运行时态落盘）。")
                break
            print(f"账本 stale 第 {round_no} 轮（输入指纹不符），按依赖序再生成：")
            for art in stale:
                print(f"  - {art}")
            broke = False
            for art in DECLARED_ORDER:
                if art not in stale:
                    continue
                argv = DECLARED_REFRESH[art]
                proc = _run(argv)
                # 同一脚本可能产出多份产物（md + json）——一次通过即整组覆盖。
                group = {a for a, cmd in DECLARED_REFRESH.items() if cmd == argv}
                regenerated |= group
                if not _report(f"{art} (regen)", proc.returncode == 0, proc):
                    failures.append(art)
                    broke = True
                    break
            if broke:
                break

    # ---- 阶段 3：生成物账本 ----
    if check_only:
        proc = _run([PY, "scripts/check_generated_staleness.py"])
        if not _report("generated-artifacts.json (staleness)", proc.returncode == 0, proc):
            failures.append("generated-artifacts.json")
    else:
        # --update 前置校验：输入已变且本轮未成功再生成的面即 fail，不写
        # 账本 —— 账本只祝福已再生成面，绝不把「输入已变但产物未重生成」
        # 登记为 fresh（regen 后残留的 input-stale 由 --update 记账清账）。
        residual = [a for a in _stale_declared()
                    if a in DECLARED_REFRESH and a not in regenerated]
        if residual:
            print("[FAIL] 级联未收敛，拒绝刷新账本（输入已变但产物未再生成）：")
            for art in residual:
                print(f"  - {art}")
            failures.append("generated-artifacts.json")
        else:
            proc = _run([PY, "scripts/check_generated_staleness.py", "--update"])
            if not _report("generated-artifacts.json (--update)", proc.returncode == 0, proc):
                failures.append("generated-artifacts.json")
            else:
                proc = _run([PY, "scripts/check_generated_staleness.py"])
                if not _report("generated-artifacts.json (staleness 复核)", proc.returncode == 0, proc):
                    failures.append("generated-artifacts.json")

    # ---- 阶段 4：RELEASE_READINESS（机器无关快照：只跑 --check 证据闸，不重写）----
    proc = _run([PY, "scripts/gen_release_readiness.py", "--check"])
    if not _report("RELEASE_READINESS (--check)", proc.returncode == 0, proc):
        failures.append("docs/integration/RELEASE_READINESS.json")

    print()
    if failures:
        print(f"refresh_derived_artifacts: {len(failures)} 项漂移/失败 → {sorted(set(failures))}")
        if not check_only and any("openapi" in f for f in failures):
            print(f"OpenAPI 快照为显式闸，请人工执行：{OPENAPI_REFRESH_CMD}")
        return 1
    print("refresh_derived_artifacts: 全部派生文件 fresh ✓"
          + ("（--check：零写入）" if check_only else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
