#!/usr/bin/env python3
"""
WebGIS AI Agent 管理命令行工具 (V3.2 DevX Enhanced)

Usage:
    python manage.py init-db                  初始化数据库
    python manage.py create-admin <user> <email>  # hidden password prompt
                                             创建 admin 账号（公开注册关闭后的入口）
    python manage.py check                    基础设施诊断 (Agent CNS Health Check)
    python manage.py dev                      一键拉起全栈开发环境 (Backend + Worker + Frontend)
    python manage.py server                   启动 FastAPI 后端
    python manage.py worker                   启动 Celery Worker
"""
import sys
import os
import json
import argparse
import asyncio
import subprocess
import time
import uuid
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

# #663-A：env 加载归启动器所有。这里加载本地 .env 后，dev/server/worker
# 拉起的子进程（uvicorn / celery）经 os.environ 继承到同一份配置；app 代码
# 本身不再有 import 期副作用。
from dotenv import load_dotenv

load_dotenv()

# 仓内 Pi 扩展回调本进程 API。manage.py 把后端绑在 18000。
os.environ.setdefault("WEBGIS_API_BASE", "http://127.0.0.1:18000")

console = Console()

def cmd_init_db():
    """初始化数据库：创建所有表"""
    with console.status("[bold green]Initializing database..."):
        from app.core.database import init_db
        init_db()
    console.print("[bold green]✓[/bold green] Database initialized successfully.")


def _ensure_users_table() -> None:
    """create-admin 前置校验：users 表必须已存在（#1750）。

    init_db() 对非 sqlite 库故意跳过 create_all（schema 由 Alembic 管理，
    audit #839）—— 全新 Postgres 上 users 表不存在，直接查询会以裸
    ``relation "users" does not exist`` traceback 失败。这里预检表存在并
    输出「alembic upgrade head」指引；连接失败也转成可读错误而非 traceback。
    """
    from sqlalchemy import inspect as sa_inspect

    from app.core.config import settings
    from app.core.database import Engine

    try:
        tables = set(sa_inspect(Engine).get_table_names())
    except Exception as exc:
        console.print(f"[red]无法连接数据库进行预检: {exc}[/red]")
        sys.exit(2)
    if "users" in tables:
        return
    if str(settings.DATABASE_URL).startswith("sqlite"):
        console.print(
            "[red]users 表不存在 —— SQLite 库 schema 异常"
            "（init_db 应已 create_all；请检查数据目录是否可写）。[/red]"
        )
    else:
        console.print(
            "[red]users 表不存在 —— 数据库 schema 尚未初始化。[/red]\n"
            "非 sqlite 库上 init_db() 故意跳过 create_all（schema 由 Alembic "
            "管理，audit #839）。请先执行: [bold]alembic upgrade head[/bold]"
        )
    sys.exit(2)


def cmd_create_admin(username: str, email: str, password: str):
    """创建 admin 账号 —— 公开注册关闭后，运维用此命令创建初始 admin。

    会先 init_db 确保 users 表存在，再插入一条 role='admin' 的记录。
    密码用 scrypt 哈希；密码不打印到日志。
    """
    import re
    if not re.match(r"^[A-Za-z0-9_\-\.]{3,40}$", username):
        console.print("[red]非法 username：长度 3-40，允许字母/数字/_-. [/red]")
        sys.exit(2)
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        console.print("[red]非法 email 格式[/red]")
        sys.exit(2)
    # #2422：与注册路径同一策略（app/core/password_policy.py）—— 公开注册
    # 关闭后这条 CLI 是首个管理员的唯一入口，注册会拒绝的常见弱口令
    # （password123 等）不得从这里绕过策略成为生产凭证。
    from app.core.password_policy import PasswordPolicyError, validate_password_strength

    try:
        validate_password_strength(password)
    except PasswordPolicyError as e:
        console.print(f"[red]password 不满足策略：{e}[/red]")
        sys.exit(2)

    from app.core.database import init_db, SessionLocal
    from app.models.db_model import User
    from app.core.auth import hash_password
    from sqlalchemy import select, or_

    init_db()  # 幂等；非 sqlite 上是 no-op（schema 归 Alembic，audit #839）
    _ensure_users_table()  # #1750：全新库给出可行动指引，而不是裸 traceback

    with SessionLocal() as db:
        # 检查唯一性
        existing = db.execute(
            select(User).where(or_(User.username == username, User.email == email))
        ).scalar_one_or_none()
        if existing is not None:
            console.print(f"[red]username 或 email 已存在 (id={existing.id})[/red]")
            sys.exit(2)
        user = User(
            id=str(uuid.uuid4()),
            username=username,
            email=email,
            password_hash=hash_password(password),
            role="admin",
            is_active=True,
        )
        db.add(user)
        db.commit()
        # commit 后实例属性已过期、session 关闭即 detached —— 先在会话内
        # 取 id（此前在 with 块外访问 user.id 抛 DetachedInstanceError，
        # admin 已落库却以 traceback + rc=1 收场，#1750 回归测试钉住）。
        created_id = user.id
    console.print(f"[bold green]✓[/bold green] Admin 创建成功: username={username} email={email} id={created_id}")
    console.print("[dim]使用 POST /api/v1/auth/login 获取 JWT。[/dim]")

async def check_infrastructure():
    """基础设施诊断"""
    console.print(Panel.fit("[bold blue]Agent CNS Infrastructure Diagnostic[/bold blue]"))
    
    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("Component", style="dim")
    table.add_column("Status")
    table.add_column("Detail")

    # 1. Database Check
    try:
        from app.core.database import Engine
        from sqlalchemy import text
        with Engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        table.add_row("Database", "[green]Healthy[/green]", "SQLAlchemy connection OK")
    except Exception as e:
        table.add_row("Database", "[red]Failed[/red]", str(e))

    # 2. Redis Check
    try:
        from app.core.config import settings
        import redis
        r = redis.from_url(settings.REDIS_URL, socket_connect_timeout=2)
        r.ping()
        r.close()
        table.add_row("Redis", "[green]Healthy[/green]", f"Connected to {settings.REDIS_URL}")
    except Exception as e:
        table.add_row("Redis", "[red]Failed[/red]", f"Ensure redis-server is running. ({e})")

    # 3. LLM API Check
    try:
        from app.core.config import settings
        import httpx
        # 只检查连通性，不发送真实请求
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(settings.LLM_BASE_URL, follow_redirects=True)
            if resp.status_code in (200, 401, 404, 405): # 401/404/405 are often fine for base URL
                table.add_row("LLM API", "[green]Healthy[/green]", f"Endpoint {settings.LLM_BASE_URL} reachable")
            else:
                table.add_row("LLM API", "[yellow]Warning[/yellow]", f"Status {resp.status_code}")
    except Exception as e:
        table.add_row("LLM API", "[red]Failed[/red]", str(e))

    # 4. Celery Worker Check
    try:
        # 尝试通过 shell 命令检查 worker
        res = subprocess.run(
            ["celery", "-A", "app.services.task_queue.celery_app", "inspect", "ping"],
            capture_output=True, text=True, timeout=5
        )
        if "pong" in res.stdout.lower():
            table.add_row("Celery Worker", "[green]Online[/green]", "Worker is responsive")
        else:
            table.add_row("Celery Worker", "[yellow]Offline[/yellow]", "No active workers found. Run 'python manage.py worker'")
    except Exception:
        table.add_row("Celery Worker", "[yellow]Unknown[/yellow]", "Could not verify worker status")

    console.print(table)

def run_dev():
    """一键启动开发环境"""
    console.print("[bold cyan]Starting WebGIS AI Agent Dev Stack...[/bold cyan]")
    
    processes = []
    try:
        # 1. Start Redis check (not starting it, just warning)
        from app.core.config import settings
        import redis
        try:
            r = redis.from_url(settings.REDIS_URL, socket_connect_timeout=1)
            r.ping()
            r.close()
        except Exception:
            # Catch broad redis/network exceptions, but let KeyboardInterrupt/SystemExit
            # propagate so the user can ctrl-C a dev server start.
            console.print("[bold red]ERROR:[/bold red] Redis is not running. Please start redis-server first.")
            return

        # 2. Start Backend
        console.print("[dim]Launch: Backend Server (Port 18000)...[/dim]")
        p_server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18000", "--reload"])
        processes.append(p_server)

        # 3. Start Worker
        console.print("[dim]Launch: Celery Worker...[/dim]")
        p_worker = subprocess.Popen(["celery", "-A", "app.services.task_queue.celery_app", "worker", "--loglevel=info"])
        processes.append(p_worker)

        # 4. Start Frontend
        frontend_dir = os.path.join(os.getcwd(), "frontend")
        if os.path.exists(frontend_dir):
            console.print("[dim]Launch: Next.js Frontend (Port 3000)...[/dim]")
            # Use shell=True for npm on some systems, but try direct first
            p_frontend = subprocess.Popen(["npm", "run", "dev"], cwd=frontend_dir)
            processes.append(p_frontend)
        else:
            console.print("[yellow]Warning:[/yellow] frontend directory not found, skipping.")

        console.print("\n[bold green]Stack is up![/bold green] Press Ctrl+C to stop all services.\n")
        
        while True:
            time.sleep(1)
            # Check if any process died
            for p in processes:
                if p.poll() is not None:
                    console.print(f"[bold red]Process {p.pid} exited with code {p.returncode}[/bold red]")
                    raise KeyboardInterrupt

    except KeyboardInterrupt:
        console.print("\n[bold yellow]Shutting down...[/bold yellow]")
        for p in processes:
            p.terminate()
        for p in processes:
            p.wait()
        console.print("[bold green]All services stopped.[/bold green]")

def cmd_osm_ingest(pbf, themes, force, limit, flush_rows, idx):
    """一次性 OSM PBF → 主题 GPKG 预处理（本地资源查询的数据底座）。"""
    from pathlib import Path
    from app.services.local_osm import THEME_SPECS, default_pbf_path, ingest_pbf

    pbf_path = Path(pbf).expanduser() if pbf else default_pbf_path()
    if not pbf_path or not pbf_path.exists():
        console.print("[bold red]未找到 china-*.osm.pbf[/bold red] "
                      "（--pbf 指定路径，或将其放在 LOCAL_GEODATA_DIR 下）")
        sys.exit(1)
    theme_list = [t.strip() for t in themes.split(",") if t.strip()]
    unknown = [t for t in theme_list if t not in THEME_SPECS]
    if unknown:
        console.print(f"[bold red]未知主题: {unknown}（可选 {list(THEME_SPECS)}）[/bold red]")
        sys.exit(1)

    console.print(Panel.fit(
        f"[bold]OSM 预处理[/bold]\nPBF: {pbf_path}\n主题: {theme_list}"
        + (f"\n调试 limit: {limit}" if limit else ""),
        title="local-geodata"))
    from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn

    with Progress(
        SpinnerColumn(), TextColumn("[progress.description]{task.description}"),
        BarColumn(), TextColumn("{task.completed:,} rows"),
        TimeElapsedColumn(), console=console,
    ) as progress:
        tasks = {t: progress.add_task(t, total=None) for t in theme_list}

        def _cb(theme: str, delta: int) -> None:
            if theme in tasks:
                progress.advance(tasks[theme], delta)

        result = ingest_pbf(
            pbf_path, theme_list, force=force,
            limit_objects=limit, flush_rows=flush_rows, progress_cb=_cb, idx=idx,
        )
    console.print_json(json.dumps(result, ensure_ascii=False, default=str))


def cmd_osm_status():
    """列出本地 OSM 主题库状态（是否已 ingest、行数）。"""
    import json as _json
    from app.services.local_osm import catalog
    console.print_json(_json.dumps(catalog(), ensure_ascii=False, default=str))


def cmd_yearbook_ingest(panel_only, force, years):
    """中国县域统计年鉴（乡镇卷 + 县域面板）→ yearbook.sqlite。"""
    from app.services import local_yearbook

    if not panel_only:
        console.print(Panel.fit(
            "[bold]年鉴预处理[/bold]\n乡镇卷 zip → SQLite（与 district.shp 做 adcode 连接）",
            title="local-geodata"))
        stats = local_yearbook.ingest_yearbook(
            years=[int(y) for y in years.split(",")] if years else None,
            force=force,
            progress_cb=lambda year, rows: console.print(
                f"  出版年 [cyan]{year}[/cyan]: {rows:,} 乡镇行"),
        )
        console.print_json(json.dumps(stats, ensure_ascii=False, default=str))
    panel = local_yearbook.ingest_county_panel(force=force)
    console.print_json(json.dumps(panel, ensure_ascii=False, default=str))


def cmd_yearbook_status():
    """年鉴库状态：年份覆盖、行数、行政区连接率、指标词表。"""
    import json as _json
    from app.services.local_yearbook import yearbook_catalog
    console.print_json(_json.dumps(yearbook_catalog(), ensure_ascii=False, default=str))


def cmd_gd_poi_ingest(force, provinces):
    """高德 POI zip 系列 → gd_pois.gpkg（GCJ-02 → WGS84）。"""
    from rich.progress import (BarColumn, Progress, SpinnerColumn,
                               TextColumn, TimeElapsedColumn)

    from app.services.local_poi import ingest_gd_poi

    console.print(Panel.fit(
        "[bold]高德 POI 预处理[/bold]\nlocation(GCJ-02) → WGS84 点库；"
        "「乡镇级地名」回填年鉴乡镇中心点", title="local-geodata"))
    with Progress(
        SpinnerColumn(), TextColumn("[progress.description]{task.description}"),
        BarColumn(), TextColumn("{task.completed:,} rows"),
        TimeElapsedColumn(), console=console,
    ) as progress:
        current = {}

        def _cb(pcode: str, rows: int) -> None:
            task = current.get(pcode)
            if task is None:
                task = current[pcode] = progress.add_task(pcode, total=None)
            progress.update(task, completed=rows)

        stats = ingest_gd_poi(
            force=force,
            provinces=provinces.split(",") if provinces else None,
            progress_cb=_cb,
        )
    console.print_json(json.dumps(stats, ensure_ascii=False, default=str))


def cmd_gis_benchmark(case_id, group, offline, report_path):
    """GIS agent semantic regression benchmark (ADR-0092 Phase B).

    Deterministic, offline, no CI dependency: plan tier always runs
    (planner/registry assertions); execute tier dispatches the case's scripted
    tools on fixtures. Skipped cases (tooling not registered) are disclosed,
    never counted as passes.
    """
    from pathlib import Path as _Path

    from app.evaluation import GISBenchmarkRunner, get_all_cases, render_markdown

    cases = get_all_cases()
    if case_id:
        cases = [c for c in cases if c.id.upper() == str(case_id).upper()]
    if group:
        cases = [c for c in cases if c.group == group]
    if offline:
        cases = [c.model_copy(update={"plan_only": True}) for c in cases]
    if not cases:
        console.print("[red]No matching benchmark cases.[/red]")
        sys.exit(2)

    async def _run():
        runner = GISBenchmarkRunner()
        return await runner.run(cases)

    results = asyncio.run(_run())
    report = render_markdown(results)
    console.print(report)
    if report_path:
        _Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        _Path(report_path).write_text(report, encoding="utf-8")
        console.print(f"[green]Report written to {report_path}[/green]")
    failed = [r for r in results if r.status == "fail"]
    sys.exit(1 if failed else 0)


def cmd_sources_scan() -> None:
    """ads-v1 DS7：本地资产清单扫描 → 控制台报告（available/unavailable）。"""
    from app.services.data_fabric.local_index import scan_local_assets

    report = scan_local_assets()
    print(f"[sources-scan] root: {report.root or '(未配置)'}")
    for a in report.available:
        print(f"  ✓ {a.asset_id}  layers={a.layers}  meta_missing={a.meta_missing or '无'}")
    for u in report.unavailable:
        print(f"  ✗ {u.library}: {u.reason}")
        print(f"    ↳ {u.ingest_hint}")
    if not report.available and report.unavailable:
        print("[sources-scan] 所有本地库均不可用——显式 unavailable（不伪造空结果）")


def cmd_preflight(only, as_json, out_path):
    """离线/内网部署 preflight（ADR-0197）：profile/守卫/依赖/本地数据体检。

    exit 0 = required 检查无 down；exit 1 = 有 required down（compose/systemd
    启动前门禁）。--only 收窄范围；--json 机器可读；--out 落盘。
    """
    from app.services.offline_preflight import run_preflight

    only_list = ([t.strip() for t in (only or "").split(",") if t.strip()]
                 or None)
    report = asyncio.run(run_preflight(only=only_list))

    if not as_json:
        from app.core.config import settings as _settings

        table = Table(show_header=True, header_style="bold magenta")
        table.add_column("Check", style="dim")
        table.add_column("Status")
        table.add_column("Required")
        table.add_column("Detail")
        status_style = {"ok": "green", "degraded": "yellow", "down": "red",
                        "not_configured": "dim"}
        for c in report["checks"]:
            style = status_style.get(c["status"], "white")
            table.add_row(c["check"], f"[{style}]{c['status']}[/{style}]",
                          "yes" if c["required"] else "no", c["detail"])
        console.print(Panel.fit(
            f"[bold]Deployment Preflight[/bold]\n"
            f"profile={_settings.DEPLOYMENT_PROFILE} "
            f"env={_settings.ENV}", title="offline-profile"))
        console.print(table)

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
        console.print(f"[green]Preflight report written to {out_path}[/green]")
    if as_json:
        console.print_json(payload)
    else:
        summary = report["summary"]
        console.print(
            f"required-down={summary['failed']} degraded={summary['degraded']}"
            f" → exit {summary['exit_code']}"
        )
    sys.exit(report["summary"]["exit_code"])


def cmd_network_catalog(fmt, out_path):
    """机器可读网络依赖目录（部署审计 / SBOM 网络面）。"""
    from app.core.network_dependency import catalog_to_dict

    payload = catalog_to_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        console.print(f"[green]Catalog written to {out_path}[/green]")
    if fmt == "json":
        console.print_json(text)
    else:
        from app.core.network_dependency import network_dependencies
        from app.core.config import settings as _settings

        table = Table(show_header=True, header_style="bold magenta")
        table.add_column("ID", style="dim")
        table.add_column("Category")
        table.add_column("Endpoint")
        table.add_column("Guarded")
        table.add_column("Offline")
        for d in network_dependencies():
            info = d.as_dict(payload["deployment_profile"])
            table.add_row(
                d.id, d.category,
                d.resolved_endpoint() or "(setting)",
                "yes" if info["enforced_by_egress_guard"] else "no",
                "yes" if info["available_offline"] else "NO",
            )
        console.print(Panel.fit(
            f"[bold]Network Dependency Catalog[/bold]\n"
            f"profile={_settings.DEPLOYMENT_PROFILE} "
            f"egress={_settings.NETWORK_EGRESS_MODE} "
            f"schema=v{payload['schema_version']}", title="offline-profile"))
        console.print(table)


def cmd_sbom(out_path):
    """SBOM（Python 发行 + 前端依赖声明；仅元数据，不含受限资产本体）。"""
    from app.services.offline_inventory import generate_sbom

    payload = generate_sbom()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        console.print(f"[green]SBOM written to {out_path}[/green]")
    else:
        console.print_json(text)


def cmd_asset_manifest(out_path):
    """离线资产 manifest：部署所需外部资产（模型/字形/瓦片/地理数据）。"""
    from app.services.offline_inventory import generate_asset_manifest

    payload = generate_asset_manifest()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        console.print(f"[green]Asset manifest written to {out_path}[/green]")
    else:
        console.print_json(text)


def main():
    parser = argparse.ArgumentParser(
        prog="manage.py",
        description="WebGIS AI Agent management commands"
    )
    subparsers = parser.add_subparsers(dest="command")

    # init-db
    subparsers.add_parser("init-db", help="Initialize database (create all tables)")

    # create-admin
    p_ca = subparsers.add_parser("create-admin", help="Create an admin account (entry point when public register is disabled)")
    p_ca.add_argument("username")
    p_ca.add_argument("email")
    p_ca.add_argument("--password-stdin", action="store_true",
                      help="Read password from stdin instead of a hidden prompt")

    # check
    subparsers.add_parser("check", help="Infrastructure diagnostic (Agent CNS Health Check)")

    # dev
    subparsers.add_parser("dev", help="Start full dev stack (Backend + Worker + Frontend)")

    # server
    subparsers.add_parser("server", help="Start FastAPI backend server")

    # worker
    subparsers.add_parser("worker", help="Start Celery worker")

    # osm-ingest
    p_oi = subparsers.add_parser("osm-ingest", help="One-off OSM PBF -> themed GPKG preprocessing for local resource queries")
    p_oi.add_argument("--pbf", default=None, help="china-*.osm.pbf 路径（缺省自动在 LOCAL_GEODATA_DIR 下发现）")
    p_oi.add_argument("--themes", default="pois,roads,railways,waterways", help="逗号分隔主题（可选: pois/roads/railways/waterways）")
    p_oi.add_argument("--force", action="store_true", help="覆盖已存在的主题 GPKG（默认跳过）")
    p_oi.add_argument("--limit", type=int, default=0, help="调试：仅扫描前 N 个对象")
    p_oi.add_argument("--flush-rows", type=int, default=100_000, help="分块写库行数")
    p_oi.add_argument("--idx", default="dense_file_array", choices=["dense_file_array", "sparse_file_array", "flex_mem", "dense_mem_array"], help="节点位置索引（默认磁盘索引防 OOM；小数据集可换 dense_mem_array 提速）")

    # osm-status
    subparsers.add_parser("osm-status", help="List local OSM theme catalog and row counts")

    # yearbook-ingest
    p_yb = subparsers.add_parser("yearbook-ingest", help="中国县域统计年鉴（乡镇卷+县域面板）→ yearbook.sqlite（含行政区 adcode 连接）")
    p_yb.add_argument("--panel-only", action="store_true", help="只导入县域面板（跳过乡镇卷 zip）")
    p_yb.add_argument("--force", action="store_true", help="重导已导入年份（默认按年幂等跳过）")
    p_yb.add_argument("--years", default=None, help="逗号分隔出版年，如 2014,2015（默认全部）")

    # yearbook-status
    subparsers.add_parser("yearbook-status", help="年鉴库状态：年份/行数/连接率/指标词表")
    # sources-scan（ads-v1 DS7 / ADR-0177）：扫描 LOCAL_GEODATA_DIR 本地资产 →
    # 归一 meta + DatasetCard 检索登记；缺失库显式 unavailable + 灌数指引。
    subparsers.add_parser("sources-scan", help="Scan local data assets (osm/poi/yearbook) into the source registry catalog")

    # gd-poi-ingest
    p_gp = subparsers.add_parser("gd-poi-ingest", help="高德全国 POI zip → gd_pois.gpkg（GCJ-02→WGS84，含乡镇中心点回填；支持 xlsx/csv 成员）")
    p_gp.add_argument("--force", action="store_true", help="重建（默认按省幂等跳过；配合 --provinces 时只刷新指定省，其余省数据不动）")
    p_gp.add_argument("--provinces", default=None, help="逗号分隔省级 adcode，如 510000,540000（默认全部）")

    # gis-benchmark (ADR-0092 B5)
    p_gb = subparsers.add_parser("gis-benchmark", help="GIS agent semantic regression benchmark (deterministic, offline)")
    p_gb.add_argument("--case", default=None, help="Run a single case id (e.g. G1)")
    p_gb.add_argument("--group", default=None, help="Run one group (poi/raster/network/od/repair/semantics)")
    p_gb.add_argument("--offline", action="store_true", help="Plan tier only (skip execute tier)")
    p_gb.add_argument("--report", default=None, help="Write a markdown report to this path")

    # ── 离线/内网部署面（ADR-0197）────────────────────────────────
    p_pf = subparsers.add_parser("preflight", help="Deployment preflight (profile/egress/deps/local data; exit 1 on required-down)")
    p_pf.add_argument("--only", default=None, help="逗号分隔检查名（缺省全部）")
    p_pf.add_argument("--json", action="store_true", help="机器可读 JSON 输出")
    p_pf.add_argument("--out", default=None, help="报告落盘路径（JSON）")
    p_nc = subparsers.add_parser("network-catalog", help="Machine-readable network dependency catalog (egress audit)")
    p_nc.add_argument("--format", default="table", choices=["table", "json"])
    p_nc.add_argument("--out", default=None, help="落盘路径（JSON）")
    p_sb = subparsers.add_parser("sbom", help="SBOM (Python distributions + frontend deps; metadata only)")
    p_sb.add_argument("--out", default=None, help="落盘路径（JSON）")
    p_am = subparsers.add_parser("asset-manifest", help="Offline asset manifest (operator-provisioned models/fonts/tiles/geodata)")
    p_am.add_argument("--out", default=None, help="落盘路径（JSON）")

    args = parser.parse_args()

    if args.command == "init-db":
        cmd_init_db()
    elif args.command == "create-admin":
        if args.password_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            from getpass import getpass

            password = getpass("Admin password: ")
        cmd_create_admin(args.username, args.email, password)
    elif args.command == "check":
        asyncio.run(check_infrastructure())
    elif args.command == "dev":
        run_dev()
    elif args.command == "server":
        subprocess.run([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18000", "--reload"])
    elif args.command == "worker":
        subprocess.run(["celery", "-A", "app.services.task_queue.celery_app", "worker", "--loglevel=info"])
    elif args.command == "osm-ingest":
        cmd_osm_ingest(args.pbf, args.themes, args.force, args.limit, args.flush_rows, args.idx)
    elif args.command == "osm-status":
        cmd_osm_status()
    elif args.command == "yearbook-ingest":
        cmd_yearbook_ingest(args.panel_only, args.force, args.years)
    elif args.command == "yearbook-status":
        cmd_yearbook_status()
    elif args.command == "sources-scan":
        cmd_sources_scan()
    elif args.command == "gd-poi-ingest":
        cmd_gd_poi_ingest(args.force, args.provinces)
    elif args.command == "gis-benchmark":
        cmd_gis_benchmark(args.case, args.group, args.offline, args.report)
    elif args.command == "preflight":
        cmd_preflight(args.only, args.json, args.out)
    elif args.command == "network-catalog":
        cmd_network_catalog(args.format, args.out)
    elif args.command == "sbom":
        cmd_sbom(args.out)
    elif args.command == "asset-manifest":
        cmd_asset_manifest(args.out)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
