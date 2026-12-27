"""Issue #476: Alembic 必须真正接进部署路径。

审计结论：仓库有 16 个迁移 revision，Dockerfile.prod 也拷贝了 alembic.ini +
migrations/，但任何部署路径（compose / k8s / entrypoint）都不执行
`alembic upgrade head`。应用启动只走 init_db() → create_all，对**已存在**的
Postgres 不加列/索引 —— 存量生产库 schema 停留在首次创建状态，新特性上线即
"column does not exist"，且只在生产暴露（测试全部从全新 create_all 起步）。

本文件是结构守卫（与 test_critical_infra_hardening.py 的 I4/I7/I9 同款）：
  1. 镜像 entrypoint 在启动应用前执行 alembic upgrade head（可跳过）；
  2. Dockerfile.prod 装了该 entrypoint 并挂在 ENTRYPOINT 上；
  3. 两个生产 compose：api 跑迁移、celery-worker 跳过（单一迁移所有者，
     避免两个容器并发 upgrade 竞争 alembic_version）；
  4. k8s api Deployment 用 initContainer 跑迁移（k8s 的 command: 覆盖镜像
     ENTRYPOINT，entrypoint 方案在 k8s 不生效，必须显式 initContainer）；
  5. 迁移链产出与模型元数据一致（drift check；CI 的 db-migrations lane
     会把它指到真实 PostGIS）；
  6. Dev 容器同样迁移并以非 root runner 运行；直接 uvicorn 开发仍走原生命周期。
"""
from pathlib import Path

import pytest
import yaml

import os
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = REPO_ROOT / "deploy" / "docker-entrypoint.sh"

# entrypoint 是 POSIX shell 脚本。Windows 本机没有 /bin/sh（Git Bash 的 sh
# 不是该路径）：经 shutil.which 解析 sh.exe 的绝对路径；sh/bash 皆不可解析
# 时（未装 Git Bash/WSL 的纯 Windows），行为测试 skip —— 脚本语义无法在纯
# Windows shell 下验证。CI 仅 ubuntu runner，不受影响。
SH = shutil.which("sh") or shutil.which("bash")
requires_posix_sh = pytest.mark.skipif(
    SH is None and sys.platform == "win32",
    reason="Windows 无 sh（未安装 Git Bash/WSL）—— entrypoint 行为测试仅在 "
    "POSIX shell 下运行（CI: ubuntu-only）",
)


# ── 1. entrypoint 脚本 ───────────────────────────────────────────────────


def test_entrypoint_script_exists_and_is_executable_intent():
    assert ENTRYPOINT.exists(), "deploy/docker-entrypoint.sh 不存在"


def test_entrypoint_runs_alembic_before_exec():
    source = ENTRYPOINT.read_text(encoding="utf-8")
    assert "alembic upgrade head" in source, "entrypoint 必须执行 alembic upgrade head"
    assert 'exec "$@"' in source, "entrypoint 必须以 exec \"$@\" 启动原 CMD"
    # exec 必须在迁移之后（迁移失败不允许带旧 schema 起服务）
    assert source.index("alembic upgrade head") < source.index('exec "$@"')


def test_entrypoint_honors_skip_env_and_retries_transient_failures():
    source = ENTRYPOINT.read_text(encoding="utf-8")
    assert "SKIP_DB_MIGRATIONS" in source, "entrypoint 必须支持 SKIP_DB_MIGRATIONS 跳过"
    assert "DATABASE_URL" in source, "迁移失败信息必须能定位目标 DATABASE_URL（脱敏）"


# ── 1b. entrypoint 行为（真实执行脚本，桩掉 alembic）────────────────────


@pytest.fixture
def alembic_stub(tmp_path, monkeypatch):
    """PATH 上放一个记录调用的假 alembic；真实 alembic 一次都不该跑（慢且会改库）。"""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    calls_file = tmp_path / "alembic-calls.log"

    (stub_dir / "alembic").write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$ALEMBIC_CALLS_LOG"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (stub_dir / "alembic").chmod(0o755)
    # entrypoint 的 _db_state 探针调用 python3；Windows venv 只有 python.exe
    # （没有 python3.exe）—— 放一个 exec 当前解释器的 shim（正斜杠路径，
    # Git Bash 的 sh 可直接 exec；Linux 上 venv 的 python3 即同一解释器，
    # 探针逻辑仍真实执行，不被 mock）。
    (stub_dir / "python3").write_text(
        f'#!/bin/sh\nexec "{sys.executable.replace("\\", "/")}" "$@"\n',
        encoding="utf-8",
    )
    (stub_dir / "python3").chmod(0o755)
    return stub_dir, calls_file


def _run_entrypoint(tmp_path, stub_dir, calls_file, extra_env):
    env = {
        **os.environ,  # 继承 DATABASE_URL（monkeypatch.setenv 设在父进程）
        # PATH 用 os.pathsep：Windows 上分隔符是 ";"（Git Bash 的 sh 按
        # Windows 语义解析），POSIX 才是 ":"。解释器目录仍在 PATH 上，
        # 与 python3 shim 双保险。
        "PATH": os.pathsep.join(
            [str(stub_dir), os.path.dirname(sys.executable), os.environ.get("PATH", "")]
        ),
        "ALEMBIC_CALLS_LOG": str(calls_file),
        "SKIP_DB_MIGRATIONS": "false",
        # PLT-04：显式 false，不继承宿主环境（防本地 export 污染两态断言）。
        "ADOPT_LEGACY_SCHEMA": "false",
        **extra_env,
    }
    return subprocess.run(
        [SH or "/bin/sh", str(ENTRYPOINT), "echo", "app-started"],
        env=env,
        capture_output=True,
        # entrypoint 的日志是 UTF-8（含 — 等字符）；text=True 默认按 locale
        # 解码，Windows 中文机（GBK）会在读取线程里 UnicodeDecodeError →
        # result.stderr 变 None。显式 UTF-8 + replace 保证确定性。
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=str(REPO_ROOT),
    )


def _calls(calls_file):
    if not calls_file.exists():
        return []
    return [line for line in calls_file.read_text(encoding="utf-8").splitlines() if line.strip()]


@requires_posix_sh
def test_entrypoint_fresh_db_runs_upgrade_only(tmp_path, alembic_stub, monkeypatch):
    """全新库（无表）：直接 upgrade head，不做 stamp。"""
    stub_dir, calls_file = alembic_stub
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/fresh.db")
    result = _run_entrypoint(tmp_path, stub_dir, calls_file, {})
    assert result.returncode == 0, result.stderr
    assert _calls(calls_file) == ["upgrade head"]
    assert "app-started" in result.stdout


@requires_posix_sh
def test_entrypoint_legacy_db_refuses_stamp_without_optin(tmp_path, alembic_stub, monkeypatch):
    """PLT-04：存量 create_all 库默认拒绝收编 —— stamp head 会静默跳过全部
    revision；未显式 opt-in 时容器必须失败退出，且一次 alembic 都不执行。"""
    import sqlite3

    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY)")
        conn.commit()

    stub_dir, calls_file = alembic_stub
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    result = _run_entrypoint(tmp_path, stub_dir, calls_file, {})
    assert result.returncode == 1, (
        f"legacy 库未 opt-in 时必须拒绝启动: rc={result.returncode}\n{result.stderr}"
    )
    assert _calls(calls_file) == [], _calls(calls_file)
    assert "ADOPT_LEGACY_SCHEMA" in result.stderr, result.stderr
    assert "refusing" in result.stderr.lower(), result.stderr


@requires_posix_sh
def test_entrypoint_legacy_db_stamps_then_upgrades_when_opted_in(
    tmp_path, alembic_stub, monkeypatch
):
    """显式 ADOPT_LEGACY_SCHEMA=true 时才收编：stamp head → upgrade head。"""
    import sqlite3

    db_path = tmp_path / "legacy-optin.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY)")
        conn.commit()

    stub_dir, calls_file = alembic_stub
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    result = _run_entrypoint(
        tmp_path, stub_dir, calls_file, {"ADOPT_LEGACY_SCHEMA": "true"}
    )
    assert result.returncode == 0, result.stderr
    calls = _calls(calls_file)
    assert calls == ["stamp head", "upgrade head"], calls
    assert "adopting legacy" in result.stderr


@requires_posix_sh
def test_entrypoint_managed_db_runs_upgrade_only(tmp_path, alembic_stub, monkeypatch):
    """已有 alembic_version 的库：不 stamp，只 upgrade（幂等）。"""
    import sqlite3

    db_path = tmp_path / "managed.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32))")
        conn.commit()

    stub_dir, calls_file = alembic_stub
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    result = _run_entrypoint(tmp_path, stub_dir, calls_file, {})
    assert result.returncode == 0, result.stderr
    assert _calls(calls_file) == ["upgrade head"]


@requires_posix_sh
def test_entrypoint_skip_env_runs_nothing(tmp_path, alembic_stub, monkeypatch):
    stub_dir, calls_file = alembic_stub
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/skip.db")
    result = _run_entrypoint(
        tmp_path, stub_dir, calls_file, {"SKIP_DB_MIGRATIONS": "true"}
    )
    assert result.returncode == 0, result.stderr
    assert _calls(calls_file) == []
    assert "app-started" in result.stdout


@requires_posix_sh
def test_entrypoint_fails_after_bounded_retries(tmp_path, alembic_stub, monkeypatch):
    """迁移持续失败：有界重试后拒绝起服务（不带旧 schema 上线）。"""
    stub_dir, calls_file = alembic_stub
    (stub_dir / "alembic").write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$ALEMBIC_CALLS_LOG"\n'
        "exit 1\n",
        encoding="utf-8",
    )
    (stub_dir / "alembic").chmod(0o755)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/fail.db")
    result = _run_entrypoint(
        tmp_path, stub_dir, calls_file, {"DB_MIGRATION_RETRIES": "2"}
    )
    assert result.returncode == 1
    assert len(_calls(calls_file)) == 2, "重试次数必须遵守 DB_MIGRATION_RETRIES"
    assert "refusing to start" in result.stderr


# ── 2. Dockerfile.prod ──────────────────────────────────────────────────


def test_dockerfile_prod_installs_and_uses_entrypoint():
    df = (REPO_ROOT / "Dockerfile.prod").read_text(encoding="utf-8")
    assert "deploy/docker-entrypoint.sh" in df, "Dockerfile.prod 必须拷贝 entrypoint"
    assert "docker-entrypoint.sh" in df.split("ENTRYPOINT")[1], (
        "ENTRYPOINT 必须经由 docker-entrypoint.sh（tini 之下）再启动 CMD"
    )
    # Both services are supervised; any child exit terminates the container.
    assert 'CMD ["python", "-m", "app.lib.runtime.service_supervisor"]' in df


# ── 3. 生产 compose：单一迁移所有者 ─────────────────────────────────────


def _compose_services(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["services"]


def _env_entries(env) -> list[str]:
    """Normalize compose environment (list-form or mapping-form) to KEY=VALUE strings."""
    if not env:
        return []
    if isinstance(env, dict):
        return [f"{k}={v}" for k, v in env.items()]
    return [str(e) for e in env]


def test_prod_compose_api_runs_migrations_celery_skips():
    for name in ("docker-compose.prod.yml", "docker-compose.prod.secure.yml"):
        services = _compose_services(REPO_ROOT / name)
        api_env = _env_entries(services["api"].get("environment"))
        celery_env = _env_entries(services["celery-worker"].get("environment"))
        assert not any(
            e.split("=", 1)[0].strip() == "SKIP_DB_MIGRATIONS" for e in api_env
        ), f"{name}: api 必须运行迁移（不得设 SKIP_DB_MIGRATIONS）"
        assert any(
            e.split("=", 1)[0].strip() == "SKIP_DB_MIGRATIONS"
            and e.split("=", 1)[-1].strip().lower() == "true"
            for e in celery_env
        ), f"{name}: celery-worker 必须设 SKIP_DB_MIGRATIONS=true（api 是唯一迁移所有者）"


# ── 4. k8s：initContainer 跑迁移 ────────────────────────────────────────


def _k8s_api_deployment() -> dict:
    docs = list(
        yaml.safe_load_all(
            (REPO_ROOT / "deploy" / "k8s" / "02-api-deployment.yaml").read_text(encoding="utf-8")
        )
    )
    return next(d for d in docs if d and d.get("kind") == "Deployment")


def test_k8s_api_has_migration_init_container():
    dep = _k8s_api_deployment()
    pod = dep["spec"]["template"]["spec"]
    inits = pod.get("initContainers", [])
    assert any(
        "docker-entrypoint.sh" in " ".join(c.get("command", []) + c.get("args", []))
        for c in inits
    ), (
        "api Deployment initContainer 必须走 docker-entrypoint.sh "
        "（legacy stamp + alembic upgrade head），不能裸跑 alembic"
    )


def test_k8s_migration_init_container_gets_env_and_writable_tmp():
    dep = _k8s_api_deployment()
    pod = dep["spec"]["template"]["spec"]
    init = next(
        c
        for c in pod.get("initContainers", [])
        if "docker-entrypoint.sh" in " ".join(c.get("command", []) + c.get("args", []))
        or "alembic" in " ".join(c.get("command", []) + c.get("args", []))
    )
    env_from = init.get("envFrom", [])
    kinds = [
        key for ef in env_from for key in ("configMapRef", "secretRef") if key in ef
    ]
    assert "secretRef" in kinds, (
        "initContainer 必须能读到 DATABASE_URL（envFrom secretRef/configMapRef，与应用容器一致）"
    )
    # readOnlyRootFilesystem 下 SQLAlchemy/psycopg 需要可写 /tmp
    mounts = {m["name"]: m["mountPath"] for m in init.get("volumeMounts", [])}
    assert "/tmp" in mounts.values(), "initContainer 需要可写 /tmp（rootfs 只读）"
    volumes = {v["name"]: v for v in pod.get("volumes", [])}
    assert volumes[mounts_reverse(mounts, "/tmp")].get("emptyDir") is not None, (
        "/tmp 挂载必须来自 emptyDir 卷"
    )


def mounts_reverse(mounts: dict, mount_path: str) -> str:
    for name, path in mounts.items():
        if path == mount_path:
            return name
    raise AssertionError(f"no volume mounted at {mount_path}")


def test_k8s_celery_has_no_migration_init_container():
    """迁移所有者是 api —— celery 不重复跑（并发 upgrade 会竞争 alembic_version）。"""
    docs = list(
        yaml.safe_load_all(
            (REPO_ROOT / "deploy" / "k8s" / "03-celery-deployment.yaml").read_text(encoding="utf-8")
        )
    )
    dep = next(d for d in docs if d and d.get("kind") == "Deployment")
    inits = dep["spec"]["template"]["spec"].get("initContainers", [])
    assert not any(
        "alembic" in joined or "docker-entrypoint.sh" in joined
        for c in inits
        for joined in [" ".join(c.get("command", []) + c.get("args", []))]
    ), "celery Deployment 不应带 alembic / entrypoint initContainer"


def test_k8s_migration_init_container_uses_entrypoint_not_bare_alembic():
    """#618-33: 裸 alembic upgrade head 不会 stamp 收编 legacy create_all 库。"""
    dep = _k8s_api_deployment()
    init = next(
        c
        for c in dep["spec"]["template"]["spec"].get("initContainers", [])
        if "docker-entrypoint.sh" in " ".join(c.get("command", []) + c.get("args", []))
    )
    cmdline = " ".join(init.get("command", []) + init.get("args", []))
    assert "docker-entrypoint.sh" in cmdline
    assert cmdline.strip().endswith("true") or "true" in init.get("args", [])
    entry = ENTRYPOINT.read_text(encoding="utf-8")
    assert "alembic stamp head" in entry
    assert "legacy" in entry


# ── 6. 迁移链产出 vs 模型元数据（drift check，#476 验收项）──────────────
#
# 默认在隔离的临时 SQLite 上跑 alembic upgrade head 再比对（hermetic，
# 不碰 CI 的共享 DATABASE_URL）。CI 的 db-migrations lane 会对真实
# PostGIS 先 `alembic upgrade head`，再设 MIGRATION_DRIFT_DB_URL 让本测试
# 比对真实 PG schema —— 模型与迁移的漂移因此在两条路径都被拦下。
#
# PG 路径的排除集由数据库自述（pg_depend），不硬编码扩展/表名：CI 镜像
# postgis/postgis:15-3.4 的 initdb-postgis.sh 会在 $POSTGRES_DB 里安装
# postgis / postgis_topology / fuzzystrmatch / postgis_tiger_geocoder，
# 后两者的安装脚本还会 ALTER DATABASE ... SET search_path 把 tiger/topology
# 加进搜索路径 —— SQLAlchemy 反射（pg_table_is_visible）于是能看到这些
# 扩展表（本地 PG 不装 tiger 扩展就不存在该现象：#547 的 CI-only 差异，
# 具体表如 addr/county/zip_lookup_base 等）。它们不是迁移链产物，一律排除；
# 将来镜像多装扩展也自动覆盖。


def _extension_owned_table_names(conn) -> set[str]:
    """PG 专属：pg_depend 中所有「扩展持有的基表」名（跨 schema）。

    排除规则必须是"属于某个扩展"，而不是"任何 unknown 表"——迁移独立新建、
    模型又没有、且不属任何扩展的表仍要报漂移（见
    test_drift_check_still_flags_migration_only_table）。
    """
    from sqlalchemy import text

    rows = conn.execute(
        text(
            "SELECT c.relname "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_catalog.pg_depend d "
            "  ON d.classid = 'pg_catalog.pg_class'::regclass "
            " AND d.objid = c.oid "
            " AND d.refclassid = 'pg_catalog.pg_extension'::regclass "
            " AND d.deptype = 'e' "
            "WHERE c.relkind IN ('r', 'p')"
        )
    ).scalars().all()
    return set(rows)


def _drift_report(migrated_tables, columns_of, index_cols_of, model_tables,
                  checks_of=None, raw_index_names=None) -> list[str]:
    """逐表比对模型↔迁移产物，返回漂移描述列表（空 = 无漂移）。

    ``raw_index_names``: {table: set[index name]} —— 方言原生目录
    （sqlite_master / pg_indexes）里的索引名旁证，**只对含表达式的索引**
    生效（review P2-1）：SQLAlchemy 反射会整体跳过表达式索引（SAWarning
    "Skipped unsupported reflection of expression-based index"，如
    lifecycle_policies 的 COALESCE 唯一索引，#2209），名字在场即认定迁移
    链已建；普通列索引不受旁路，列元组仍须精确匹配（防同名不同列漂移）。
    """
    from sqlalchemy import Column

    raw_index_names = raw_index_names or {}
    from app.core.database import Base

    import app.models.data_lifecycle  # noqa: F401  (registers V9 lifecycle tables)
    import app.models.data_quality  # noqa: F401  (registers V9 quality tables)
    import app.models.db_model  # noqa: F401  (registers tables)
    import app.models.report  # noqa: F401
    import app.models.template_version  # noqa: F401  (registers V9 template_versions)
    import app.models.cartography_quality  # noqa: F401  (AC-10/ADR-0159: registers CartographyQualityRun/Metric/Baseline/Waiver)
    import app.models.upload  # noqa: F401
    import app.models.ads_fabric  # noqa: F401  (ads-v1 账本镜像：0070/0071 的模型面)
    import app.models.gis_context  # noqa: F401  (ADR-0206: registers gis_working_contexts)
    import app.models.harness_journal  # noqa: F401  (H04/ADR-0268: registers turn_events 账本)

    drift = []
    for t in sorted(model_tables - migrated_tables):
        drift.append(f"模型有表但迁移链没建: {t}")
    for t in sorted(migrated_tables - model_tables):
        drift.append(f"迁移链建了表但模型没有: {t}")
    for t in sorted(model_tables & migrated_tables):
        mig_cols = columns_of(t)
        model_cols = {c.name for c in Base.metadata.tables[t].columns}
        if mig_cols != model_cols:
            drift.append(
                f"{t}: 迁移列={sorted(mig_cols)} 模型列={sorted(model_cols)}"
            )
        # 索引按列元组比对（create_all 与迁移的索引命名不同）。只断言
        # "模型声明的索引迁移链必须建出"这一方向 —— 迁移多建的历史索引
        # 不构成运行期漂移。
        mig_idx = index_cols_of(t)
        table_raw_names = raw_index_names.get(t, set())
        for model_idx in Base.metadata.tables[t].indexes:
            cols = tuple(c.name for c in model_idx.columns)
            is_expression_idx = any(
                not isinstance(expr, Column) for expr in model_idx.expressions)
            if cols not in mig_idx and not (
                    is_expression_idx and model_idx.name in table_raw_names):
                drift.append(f"{t}: 模型索引 {model_idx.name}{cols} 未被迁移链创建")
        # DATA-06：CHECK 约束按名字比对（同样只断言模型→迁移方向）。
        if checks_of is not None:
            mig_checks = checks_of(t)
            model_checks = {
                c.name
                for c in Base.metadata.tables[t].constraints
                if c.__class__.__name__ == "CheckConstraint" and c.name
            }
            for name in sorted(model_checks - mig_checks):
                drift.append(f"{t}: 模型 CHECK {name} 未被迁移链创建")
    return drift


def test_migrated_schema_matches_models(tmp_path):
    import os
    import sqlite3
    import subprocess

    # alembic 的书签表不属于 Base.metadata —— 任何方言都排除；PG 的扩展表
    # 由 _extension_owned_table_names 从库内派生（SQLite 链不建扩展表）。
    EXCLUDED_MIGRATED_TABLES = {"alembic_version"}

    override = os.environ.get("MIGRATION_DRIFT_DB_URL")
    if override:
        from sqlalchemy import create_engine, inspect

        from app.core.database import _to_sync_url

        # #1592：2.1.x 裸 postgresql:// 默认方言改走 psycopg v3（lock 只有
        # psycopg2-binary）——与 get_engine()/alembic env.py 同源同纪律。
        engine = create_engine(_to_sync_url(override))
        insp = inspect(engine)
        try:
            with engine.connect() as conn:
                extension_tables = _extension_owned_table_names(conn)
                # pg_indexes 查询必须在同一个 with 块内执行——此前放在块外，
                # conn 已被 with 关闭，PG 分支必然 ResourceClosedError
                # （#2362 上抬迁移水位时引入，CI DB Migration Gate 现场复现）。
                from sqlalchemy import text as _text

                raw_index_names = {}
                for tbl, idx_name in conn.execute(_text(
                    "SELECT tablename, indexname FROM pg_indexes "
                    "WHERE schemaname = current_schema()"
                )):
                    raw_index_names.setdefault(tbl, set()).add(idx_name)
            migrated_tables = (
                set(insp.get_table_names())
                - EXCLUDED_MIGRATED_TABLES
                - extension_tables
            )
            columns_of = lambda t: {c["name"] for c in insp.get_columns(t)}  # noqa: E731
            index_cols_of = lambda t: {tuple(c["column_names"]) for c in insp.get_indexes(t)}  # noqa: E731
            checks_of = lambda t: {  # noqa: E731
                c["name"] for c in insp.get_check_constraints(t) if c["name"]
            }
        finally:
            engine.dispose()
    else:
        db_path = tmp_path / "drift.db"
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(REPO_ROOT),
            env={
                **os.environ,  # 继承 SYSTEMROOT 等平台变量（Windows 的 _overlapped 需要）
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "DATABASE_URL": f"sqlite:///{db_path}",
                "JWT_SECRET_KEY": "test-secret-migration-32-chars-okay",
                "USE_REDIS": "false",
                "HOME": str(Path.home()),
            },
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert result.returncode == 0, f"upgrade head 失败:\n{result.stdout}\n{result.stderr}"
        conn = sqlite3.connect(db_path)
        migrated_tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } - EXCLUDED_MIGRATED_TABLES
        raw_index_names = {}
        for tbl, idx_name in conn.execute(
            "SELECT tbl_name, name FROM sqlite_master "
            "WHERE type='index' AND name NOT LIKE 'sqlite_autoindex%'"
        ):
            raw_index_names.setdefault(tbl, set()).add(idx_name)
        conn.close()
        from sqlalchemy import create_engine, inspect

        engine = create_engine(f"sqlite:///{db_path}")
        insp = inspect(engine)
        columns_of = lambda t: {c["name"] for c in insp.get_columns(t)}  # noqa: E731
        index_cols_of = lambda t: {tuple(c["column_names"]) for c in insp.get_indexes(t)}  # noqa: E731
        checks_of = lambda t: {  # noqa: E731
            c["name"] for c in insp.get_check_constraints(t) if c["name"]
        }
        engine.dispose()

    from app.core.database import Base

    import app.models.data_lifecycle  # noqa: F401  (registers V9 lifecycle tables)
    import app.models.data_quality  # noqa: F401  (registers V9 quality tables)
    import app.models.db_model  # noqa: F401  (registers tables)
    import app.models.report  # noqa: F401
    import app.models.template_version  # noqa: F401  (registers V9 template_versions)
    import app.models.cartography_quality  # noqa: F401  (AC-10/ADR-0159: registers CartographyQualityRun/Metric/Baseline/Waiver)
    import app.models.upload  # noqa: F401
    import app.models.ads_fabric  # noqa: F401  (ads-v1 账本镜像：0070/0071 的模型面)
    import app.models.gis_context  # noqa: F401  (ADR-0206: registers gis_working_contexts)
    import app.models.harness_journal  # noqa: F401  (H04/ADR-0268: registers turn_events 账本)

    model_tables = set(Base.metadata.tables.keys())

    drift = _drift_report(migrated_tables, columns_of, index_cols_of, model_tables,
                          checks_of=checks_of,
                          raw_index_names=raw_index_names)
    assert not drift, "模型与迁移 schema 漂移:\n" + "\n".join(drift)


def test_drift_check_still_flags_migration_only_table():
    """排除必须限定在"扩展持有的表"，而不是放过任何 unknown 表——否则 gate
    形同虚设。模拟一个迁移独立建出、模型没有、不属任何扩展的表（如误加的表），
    _drift_report 必须把它报为漂移。"""
    from app.core.database import Base

    import app.models.data_lifecycle  # noqa: F401  (registers V9 lifecycle tables)
    import app.models.data_quality  # noqa: F401  (registers V9 quality tables)
    import app.models.db_model  # noqa: F401  (registers tables)
    import app.models.report  # noqa: F401
    import app.models.template_version  # noqa: F401  (registers V9 template_versions)
    import app.models.cartography_quality  # noqa: F401  (AC-10/ADR-0159: registers CartographyQualityRun/Metric/Baseline/Waiver)
    import app.models.upload  # noqa: F401
    import app.models.ads_fabric  # noqa: F401  (ads-v1 账本镜像：0070/0071 的模型面)
    import app.models.gis_context  # noqa: F401  (ADR-0206: registers gis_working_contexts)
    import app.models.harness_journal  # noqa: F401  (H04/ADR-0268: registers turn_events 账本)

    marker = "migration_orphan_table_marker"
    model_tables = set(Base.metadata.tables)

    def columns_of(t):
        if t == marker:
            return {"id"}
        return {c.name for c in Base.metadata.tables[t].columns}

    def index_cols_of(t):
        if t not in Base.metadata.tables:
            return set()
        return {
            tuple(c.name for c in ix.columns)
            for ix in Base.metadata.tables[t].indexes
        }

    drift = _drift_report(
        model_tables | {marker},
        columns_of,
        index_cols_of,
        model_tables,
    )
    assert any(marker in d for d in drift), drift


# ── 6b. CI：db-migrations lane（对真实 PostGIS 执行迁移链）─────────────


def _workflow_jobs() -> dict:
    doc = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "production.yml").read_text(encoding="utf-8")
    )
    return doc["jobs"]


def test_ci_has_db_migration_gate_against_postgis():
    # WP2 2026-12-18：原独立 db-migrations job 并入 perf-budget-gate 合并 job。
    # 2026-12-20（P1 提速 WP3）：迁移门再迁入 real-services-smoke（复用其
    # postgis service container，每条 run 少拉一次 PostGIS），本断言随之改在
    # 新承载 job 上验证同一契约（步骤/env 逐字保留，见 production.yml）。
    jobs = _workflow_jobs()
    assert "real-services-smoke" in jobs, "CI 必须有对真实 PostGIS 执行 alembic 的 lane"
    job = jobs["real-services-smoke"]
    services = job.get("services", {})
    assert any(
        "postgis" in str(s.get("image", "")) for s in services.values()
    ), "迁移门承载 job 必须用 postgis service container（0011 迁移只在 PostGIS 上可验证）"
    run_text = "\n".join(
        str(s.get("run", "")) + "\n" + "\n".join(f"{k}={v}" for k, v in s.get("env", {}).items())
        for s in job.get("steps", [])
    )
    assert "alembic upgrade head" in run_text, "lane 必须执行 alembic upgrade head"
    assert "MIGRATION_DRIFT_DB_URL" in run_text, (
        "lane 必须跑模型 vs 迁移 drift check（test_migrated_schema_matches_models）"
    )


def test_ci_db_migration_gate_is_release_blocking():
    jobs = _workflow_jobs()
    needs = jobs["release-gate"]["needs"]
    assert "real-services-smoke" in needs, "承载 DB 迁移门的 job 必须进入 release DAG"
    # 迁移步骤在承载 job 内不得被放行：迁移失败必须让承载 job 失败。
    for step in jobs["real-services-smoke"]["steps"]:
        if step.get("run") == "alembic upgrade head":
            assert not step.get("continue-on-error")
            assert not step.get("if")
            break
    else:
        raise AssertionError("承载 job 内必须保留 alembic upgrade head 步骤")


# ── 7. 本地 dev 不受影响 ─────────────────────────────────────────────────


def test_dev_container_uses_migrations_and_nonroot_runner():
    """Container API owns migrations; worker waits and never migrates twice."""
    df = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "docker-entrypoint.sh" in df
    assert "USER appuser" in df
    services = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())["services"]
    assert services["api"]["build"]["target"] == "runner"
    assert "SKIP_DB_MIGRATIONS=true" in services["celery-worker"]["environment"]
    assert services["celery-worker"]["depends_on"]["api"]["condition"] == "service_healthy"


def test_dev_dockerfile_copies_vendor_for_pi_bridge():
    """#618-37: backend-builder (compose api target) 必须 COPY vendor/，
    否则 Pi 找不到 PI_RPC_ENTRY 并无法拉起（fail-closed）。runner 从该阶段拷 /app。"""
    df = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    # ISSUE-036：FROM 已 pin digest（python:3.12-slim@sha256:…）——按阶段名切分
    builder, _, rest = df.partition(" AS backend-builder")
    assert rest, "Dockerfile 必须有 backend-builder 阶段"
    runner_split = rest.split(" AS runner", 1)
    builder_stage = runner_split[0]
    assert "COPY vendor/" in builder_stage, (
        "backend-builder 必须 COPY vendor/（PI_RPC_ENTRY + Pi dist）"
    )
    # ADR-0282（review P2）：compose api 以 backend-builder 为 target ——
    # 自包含 bundle 也必须进入该阶段，否则开发栈保留 #400 静默回退。
    assert "COPY --from=pi-builder" in builder_stage, (
        "backend-builder 必须 COPY --from=pi-builder 的 dist/bundle"
    )
    # 生产镜像同理（runner 阶段）。
    prod_df = (REPO_ROOT / "Dockerfile.prod").read_text(encoding="utf-8")
    prod_runner = prod_df.split(" AS runner", 1)[-1]
    assert "COPY --from=pi-builder" in prod_runner, (
        "Dockerfile.prod runner 必须 COPY --from=pi-builder 的 dist/bundle"
    )


# ── 7. create_all 自举库上的迁移幂等（#476/#2207 同源）──────────────────
#
# init_db() → Base.metadata.create_all 自举的存量库，其 schema 由**模型**
# 产出；迁移链切过去时每个迁移都必须在「列/索引/约束已由 create_all 建出」
# 的库上收敛，而不是 duplicate column / duplicate index / TypeError。
# 0041 之前的修复只覆盖了部分迁移，这里把三个漏网的钉住。

#: create_all 前必须注册的模型模块（与 _drift_report 同清单 + knowledge_base）。
_MODEL_MODULES = (
    "app.models.data_lifecycle",
    "app.models.data_quality",
    "app.models.db_model",
    "app.models.report",
    "app.models.template_version",
    "app.models.upload",
    "app.models.ads_fabric",
    "app.models.gis_context",
    "app.models.harness_journal",
    "app.models.cartography_quality",
    "app.models.knowledge_base",
)


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _create_all_db(db_url: str) -> None:
    """init_db() 的产物：Base.metadata.create_all 自举一个库。"""
    import importlib

    from sqlalchemy import create_engine

    from app.core.database import Base

    for name in _MODEL_MODULES:
        importlib.import_module(name)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()


def test_0016_upgrade_on_create_all_db_skips_existing_columns(tmp_path, monkeypatch):
    """0016 头注释承诺「幂等：存量列/索引已存在时跳过」。

    create_all 自举的库（模型早已声明 org_id/creator_id + 索引 + FK，正是
    #476 drift 修复所针对的存量形态）上，SQLite 分支裸
    add_column/create_index/create_foreign_key 即 duplicate column /
    duplicate index 失败 —— 修复必须先能在自己针对的库形态上跑通。
    """
    import sqlite3

    from alembic import command

    db_path = tmp_path / "createall.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    _create_all_db(db_url)
    cfg = _alembic_config(db_url)
    command.stamp(cfg, "0015_uploads_session_upload_index")
    command.upgrade(cfg, "0016_knowledge_documents_owner")

    conn = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(knowledge_documents)")}
        assert {"id", "title", "org_id", "creator_id"} <= cols
        indexes = {r[1] for r in conn.execute("PRAGMA index_list(knowledge_documents)")}
        assert "idx_document_org" in indexes
        referred = {r[2] for r in conn.execute("PRAGMA foreign_key_list(knowledge_documents)")}
        assert {"organizations", "users"} <= referred
    finally:
        conn.close()


def test_0033_upgrade_adds_checks_to_pre_existing_tables(tmp_path, monkeypatch):
    """0033 的 SQLite 分支：batch 形 ``create_check_constraint(name, condition)``
    不收表名位置参 —— 多传一个就把表名吃成 condition、表达式吃成
    table_name → TypeError。触发条件：三张表已由 create_all（旧模型，无
    CHECK）自举在场，0033 只能走 batch 补约束。
    """
    from sqlalchemy import create_engine, inspect

    from alembic import command
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.core.database import Base
    from app.models.db_model import (
        GeoComputeClusterRun,
        GeoComputeClusterWorker,
        GeoComputeResourceUsage,
    )

    db_url = f"sqlite:///{tmp_path / 'gc33.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    cfg = _alembic_config(db_url)
    command.upgrade(cfg, "0032_harness_v5_resume_anchors")

    # 旧模型 create_all：三张表在场但没有 CHECK 约束（词表是后加的）。
    engine = create_engine(db_url)
    Base.metadata.create_all(engine, tables=[
        GeoComputeClusterRun.__table__,
        GeoComputeClusterWorker.__table__,
        GeoComputeResourceUsage.__table__,
    ])
    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        for table, names in (
            (GeoComputeClusterRun, ("ck_gc_run_status", "ck_gc_run_priority")),
            (GeoComputeClusterWorker, ("ck_gc_worker_role",)),
        ):
            with ops.batch_alter_table(table.__tablename__) as batch:
                for name in names:
                    batch.drop_constraint(name, type_="check")
    engine.dispose()

    command.upgrade(cfg, "0033_geocompute_v6_cluster")

    engine = create_engine(db_url)
    try:
        insp = inspect(engine)
        run_checks = {c["name"] for c in insp.get_check_constraints("geocompute_runs")}
        assert {"ck_gc_run_status", "ck_gc_run_priority"} <= run_checks
        worker_checks = {
            c["name"] for c in insp.get_check_constraints("geocompute_workers")
        }
        assert "ck_gc_worker_role" in worker_checks
    finally:
        engine.dispose()


def test_0090_upgrade_skips_indexes_create_all_already_built(tmp_path, monkeypatch):
    """0090 专治 create_all 漂移，而 create_all 自举的库早已按模型
    ``index=True`` 建出同名索引 —— ``op.create_index`` 无存在性守卫即
    DuplicateObject（两方言皆无）。"""
    from sqlalchemy import create_engine, inspect, text

    from alembic import command

    db_url = f"sqlite:///{tmp_path / 'idx90.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    cfg = _alembic_config(db_url)
    command.upgrade(cfg, "0080_gis_spatial_memories")

    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE INDEX ix_gis_spatial_memories_status"
            " ON gis_spatial_memories (status)"
        ))
        conn.execute(text(
            "CREATE INDEX ix_carto_feedback_signals_target"
            " ON carto_feedback_signals (target)"
        ))
    engine.dispose()

    command.upgrade(cfg, "0090_close_model_index_drift")

    engine = create_engine(db_url)
    try:
        insp = inspect(engine)
        assert "ix_gis_spatial_memories_status" in {
            i["name"] for i in insp.get_indexes("gis_spatial_memories")
        }
        assert "ix_carto_feedback_signals_target" in {
            i["name"] for i in insp.get_indexes("carto_feedback_signals")
        }
    finally:
        engine.dispose()


_LIFECYCLE_INSERT = (
    "INSERT INTO lifecycle_policies (id, org_id, name, kind, action, enabled) "
    "VALUES (:id, :org_id, :name, 'artifact_cache', 'observe', 0)"
)


def _lifecycle_policy_insert(engine, pid: str, org_id, name: str) -> None:
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(_LIFECYCLE_INSERT),
                     {"id": pid, "org_id": org_id, "name": name})


def _seed_old_0106_constraint(engine) -> None:
    """commit d3695d42a 的旧版 0106 落库形态：朴素 UniqueConstraint(org_id, name)。"""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        with ops.batch_alter_table("lifecycle_policies") as batch:
            batch.create_unique_constraint(
                "uq_lifecycle_policy_org_name", ["org_id", "name"]
            )


def test_0106_upgrade_replaces_constraint_backed_unique(tmp_path, monkeypatch):
    """旧版 0106 建的朴素 UniqueConstraint(org_id, name) 上，#2209 的
    COALESCE 修复必须落得了地。

    SQLite 上该约束是表级 UNIQUE（``get_indexes`` 看不见它），旧实现因此
    整段跳过 —— 约束留着、表达式索引建不出来，「全局默认名全局唯一」静默
    失效（同名全局行可插入多行）。
    """
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.exc import IntegrityError

    from alembic import command

    db_url = f"sqlite:///{tmp_path / 'lc106.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    cfg = _alembic_config(db_url)
    command.upgrade(cfg, "e6fe5ade5010")
    engine = create_engine(db_url)
    _seed_old_0106_constraint(engine)
    engine.dispose()

    command.upgrade(cfg, "0106_lifecycle_policy_org_unique")

    engine = create_engine(db_url)
    try:
        assert not any(
            uq.get("name") == "uq_lifecycle_policy_org_name"
            for uq in inspect(engine).get_unique_constraints("lifecycle_policies")
        ), "朴素 (org_id, name) 唯一约束应已被替换"
        _lifecycle_policy_insert(engine, "a", None, "global")
        with pytest.raises(IntegrityError):
            _lifecycle_policy_insert(engine, "b", None, "global")
        _lifecycle_policy_insert(engine, "c", 7, "global")
    finally:
        engine.dispose()


def test_0106_upgrade_drops_constraint_not_index_on_pg_reflection(
    tmp_path, monkeypatch
):
    """PG 反射把 UniqueConstraint 的支撑索引也报进 ``get_indexes``（PG 方言
    只过滤 indisprimary）—— ``_index_columns`` 于是返回 "org_id,name"，旧
    实现走 ``batch.drop_index(_NEW)``，PG 以 DEPENDENCY_INTERNAL 拒绝
    （"cannot drop index ... because constraint ... requires it"），
    upgrade 硬失败、COALESCE 修复永远落不了地。

    本地无 PG：用一个把「约束存在即报出同名支撑索引」的反射包装模拟 PG
    方言行为（真实 SQLite 库里该约束是表级 UNIQUE）。
    """
    import importlib

    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    db_url = f"sqlite:///{tmp_path / 'lc106pg.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE lifecycle_policies ("
            " id VARCHAR(36) PRIMARY KEY, org_id INTEGER, name VARCHAR(64),"
            " kind VARCHAR(32), action VARCHAR(16), enabled BOOLEAN,"
            " CONSTRAINT ck_lifecycle_policy_kind CHECK (kind IN ('artifact_cache')),"
            " CONSTRAINT uq_lifecycle_policy_org_name UNIQUE (org_id, name))"
        ))

    module = importlib.import_module(
        "migrations.versions.0106_lifecycle_policy_org_unique"
    )
    real_inspect = inspect

    class _PgDialectInspector:
        """PG 方言：UNIQUE 约束的支撑索引同样出现在 get_indexes 里。"""

        def __init__(self, inner):
            object.__setattr__(self, "_inner", inner)

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def get_indexes(self, table):
            indexes = list(self._inner.get_indexes(table))
            if any(
                uq.get("name") == "uq_lifecycle_policy_org_name"
                for uq in self._inner.get_unique_constraints(table)
            ):
                indexes.append({
                    "name": "uq_lifecycle_policy_org_name",
                    "column_names": ["org_id", "name"],
                    "unique": True,
                })
            return indexes

    monkeypatch.setattr(
        module.sa, "inspect",
        lambda bind: _PgDialectInspector(real_inspect(bind)),
    )
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()

    engine2 = create_engine(db_url)
    try:
        assert not any(
            uq.get("name") == "uq_lifecycle_policy_org_name"
            for uq in real_inspect(engine2).get_unique_constraints("lifecycle_policies")
        )
        _lifecycle_policy_insert(engine2, "a", None, "global")
        with pytest.raises(IntegrityError):
            _lifecycle_policy_insert(engine2, "b", None, "global")
    finally:
        engine2.dispose()
