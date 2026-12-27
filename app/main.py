"""FastAPI 应用入口

env 加载归启动器所有（#663-A）：根 main.py / manage.py 显式 load_dotenv，
裸 uvicorn 用 --env-file。本模块不得有 import 期环境副作用 —— 契约由
tests/unit/test_env_hygiene.py 锁定。
"""
import asyncio
import logging
import math
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional, Sequence

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi import HTTPException as FastAPIHTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from app.core.config import settings
from app.schemas.health_schema import LivenessResponse, SreStatusReport
from app.core.database import Engine
from app.core.exception import (
    global_exception_handler,
    unified_error_envelope,
    unified_http_exception_handler,
    unified_validation_exception_handler,
    wants_legacy_envelope,
)
from app.core.idempotency import IdempotencyMiddleware
from prometheus_client import Counter
from app.api.v2 import V1_SUNSET_DATE, build_v2_router
from app.core.rate_limiter import get_rate_limiter
from app.api.routes import health, map, chat, layer, report, task, upload, knowledge, ws, config, explorer, auth as auth_routes, static as static_routes, pi_tools, templates, raster as raster_routes, metrics, project as project_routes, data_fabric, jobs as jobs_routes, local_data, mapspec_mutations, interaction_events as interaction_events_routes, analysis_graph as analysis_graph_routes, geocompute as geocompute_routes, workflow_resume as workflow_resume_routes, lakehouse as lakehouse_routes, workflow_runtime as workflow_runtime_routes, feature_edits as feature_edits_routes, model_authoring as model_authoring_routes, workflow_compiler as workflow_compiler_routes  # noqa: E501
from app.api.routes import atlas_jobs as atlas_jobs_routes  # noqa: E402  # 批量图册发布
from app.api.routes import atlas_jobs_v5 as atlas_jobs_v5_routes  # noqa: E402  # ADR-0338/0341 v5 治理面（自 atlas_jobs 拆出）
from app.api.routes import skill_jobs as skill_job_routes  # noqa: E402  # G30 技能作业工作台
from app.api.routes import mission_runtime as mission_runtime_routes  # noqa: E402  # ADR-0197
from app.api.routes import map_operations as map_operations_routes  # noqa: E402  # ADR-0278
from app.api.routes import display_confirmation as display_confirmation_routes  # noqa: E402  # ADR-0278
from app.api.routes import situation_views as situation_views_routes  # noqa: E402  # ADR-0285
from app.api.routes import view_history as view_history_routes  # noqa: E402  # GOAL-20261128-04
from app.api.routes import project_runtime as project_runtime_routes  # noqa: E402  # ADR-0226
from app.api.routes import project_data_refresh as project_data_refresh_routes  # noqa: E402  # G10
from app.api.routes import project_knowledge as project_knowledge_routes  # noqa: E402
from app.api.routes import data_delivery as data_delivery_routes  # noqa: E402  # G18 数据交付
from app.api.routes import task_data_supply as task_data_supply_routes  # noqa: E402  # GOAL-02 任务数据供给
from app.api.routes import selection_handles as selection_handles_routes  # noqa: E402  # G24 权威选择集句柄
# Spatial Event Control Plane（事件驱动空间操作控制平面）：REST/SSE/webhook/
# replay + Mission Portfolio 只读投影（org 域；runtime 默认关，读路径常开）。
from app.api.routes import spatial_events as spatial_events_routes  # noqa: E402
from app.api.routes import portfolio as portfolio_routes  # noqa: E402
from app.api.routes import geoai as geoai_routes  # noqa: E402  # ADR-0198（Platform 11）
from app.api.routes import cockpit as cockpit_routes  # noqa: E402  # Agent Ops Cockpit (read-only projections)
from app.api.routes import turn_journal as turn_journal_routes  # noqa: E402  # H04 ADR-0268 durable turn journal diagnostics
from app.api.routes import pi_interactions as pi_interactions_routes  # noqa: E402  # G29 Pi 原生运行中交互
from app.api.routes import ws_collab
from app.api.routes import review_proposals
from app.api.routes import visual_context  # G36 视觉上下文证据（ADR-0291）
from app.api.routes import visual_repairs
from app.api.routes import cartography_acceptance  # GOAL-20261128-03 成图验收投影（只读）
from app.api.routes import eval_evidence as eval_evidence_routes  # ADR-0350 评估证据投影（只读）
from app.api.routes import extensions_marketplace as extensions_marketplace_routes
from app.api.routes import lakehouse_datasets as lakehouse_datasets_routes
# V9 data-lifecycle（ADR-0140）：质量规则引擎 / 统一生命周期策略 —— 新增路由
# 文件，不改任何既有路由的签名/response_model（§8 冲突契约）。
from app.api.routes import data_quality as data_quality_routes
from app.api.routes import data_preparation as data_preparation_routes  # noqa: E402
from app.api.routes import data_import as data_import_routes  # noqa: E402  # G17 staged 导入工作台
from app.api.routes import topology_workbench as topology_workbench_routes  # noqa: E402  # G31 跨图层拓扑工作台
from app.api.routes import field_compute as field_compute_routes  # noqa: E402
from app.api.routes import raster_sampling as raster_sampling_routes  # noqa: E402
from app.api.routes import survey_sampling as survey_sampling_routes  # noqa: E402  # GOAL-20261127-03 概率抽样调查
from app.api.routes import cube_window as cube_window_routes  # noqa: E402  # GOAL-20261129-05 cube 活窗口视口交付
from app.api.routes import georeferencing as georeferencing_routes  # noqa: E402
from app.api.routes import data_lifecycle as data_lifecycle_routes
from app.api.routes import template_versions as template_versions_routes
from app.api.routes import composition_template_assets as composition_template_assets_routes
from app.api.routes import temporal_media as temporal_media_routes  # noqa: E402  # G35
from app.tools.registry import ToolRegistry
from app.tools import init_tools
from app.services.chat_engine import ChatEngine
from app.services.tool_catalog import ToolCatalog

# F15-wiring：teardown 前排空 chat 侧 fire-and-forget 背景任务（标题生成 / ws 广播），
# 避免它们在资源关闭后继续写。drain_background_tasks 由 chat 执行引擎模块提供；
# 未提供时降级为 None，不阻塞启动。
try:
    from app.services.chat.execution_engine import drain_background_tasks
except ImportError:  # pragma: no cover - 旧版 execution_engine 没有该函数
    drain_background_tasks = None  # type: ignore[assignment]

# Platform V4（ADR-0131 D4）：shutdown drain 的 deadline（秒）。到点记录
# warning 并继续关停——进程自己先自觉，k8s terminationGracePeriod 只是最后防线。
# SHUTDOWN_DRAIN_DEADLINE_S 环境变量可覆盖（review R1-m6）。
SHUTDOWN_DRAIN_DEADLINE_S: float = float(
    os.environ.get("SHUTDOWN_DRAIN_DEADLINE_S", 20.0) or 20.0
)


def _install_root_logging() -> None:
    """#1686：给 root logger 挂 stream handler —— 否则 app.* 的 INFO 记录被
    ``logging.lastResort``（WARNING 级 _StderrHandler）整体丢弃，生产排障只剩
    uvicorn 的 access log，请求级关联字段（request_id/session_id/turn_id/
    run_id/project_id/trace_id/span_id）从不出现。

    - uvicorn 默认 LOGGING_CONFIG 只配 uvicorn / uvicorn.error /
      uvicorn.access 三个 logger，不含 root；其 dictConfig 在 load_app
      （import 本模块）之前执行且 ``disable_existing_loggers=False``，故
      此处挂接不会被覆盖；
    - 幂等：root 已有 handler（pytest 的 logging 插件、嵌入式宿主）时不
      重复挂接 —— 测试进程的捕获语义不受影响；
    - LOG_FORMAT=json → JsonFormatter（结构化 + 关联字段恒在），否则人类
      可读 LOG_FORMATTER；两者都挂 RuntimeCorrelationFilter；
    - LOG_LEVEL 生效（默认 INFO；compose/k8s manifest 早已设置、此前无读者
      即是死配置）。无法解析的级别名回落 INFO 而非启动失败 —— 日志配置不
      应该有否决进程启动的权力。
    """
    from app.core.logging_config import install_transport_log_redaction

    install_transport_log_redaction()
    root = logging.getLogger()
    if root.handlers:
        return
    # 函数级 import：logging_config 轻量（无 import 期副作用，#1686），但保持
    # 与 app 其余处一致的延迟加载，避免模块循环面。
    from app.core.logging_config import (
        LOG_FORMATTER,
        JsonFormatter,
        _attach_correlation_filter,
        _json_logging_enabled,
    )

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if _json_logging_enabled() else LOG_FORMATTER)
    _attach_correlation_filter(handler)
    root.addHandler(handler)
    level_name = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
    root.setLevel(getattr(logging, level_name, logging.INFO))


_install_root_logging()

logger = logging.getLogger(__name__)


_lifespan_state: dict = {}


def _start_extension_revocation_tick(ext_host: Any) -> Optional[asyncio.Task]:
    """ADR-0120：吊销传播/刷新信号的运行时接线（低频后台 tick）。

    - trust store mtime 变化 → refresh_revocations()（已激活且被吊销 →
      停用+隔离）；
    - `.refresh` 信号 mtime 变化 → host.discover()（新装/升级包生效）。
    两者都是纯 mtime 快路径，通常零 I/O。返回 task 或 None（未配置
    trust store 且未配置 install root → 不启动）。
    """
    import asyncio

    from app.core.config import settings as _settings

    install_root = (_settings.EXTENSIONS_INSTALL_ROOT or "").strip()
    if not (getattr(ext_host._policy, "trust_store", None) or install_root):
        return None

    async def _tick() -> None:
        while True:
            try:
                # 快路径通常只 stat mtime；mtime 变化后的重读/验签/指纹
                # 是同步重 I/O，必须离开事件循环。
                quarantined = await asyncio.to_thread(ext_host.refresh_revocations)
                if quarantined:
                    logger.warning(
                        "[lifespan] extensions quarantined by revocation: %s",
                        quarantined,
                    )
                if install_root and await asyncio.to_thread(
                    ext_host.refresh_signal_changed, install_root
                ):
                    await asyncio.to_thread(ext_host.discover)
                    logger.info("[lifespan] extensions refreshed by signal")
            except Exception as exc:  # noqa: BLE001 - tick 失败绝不拖垮宿主
                logger.warning("[lifespan] extension revocation tick failed: %s", exc)
            await asyncio.sleep(300.0)

    return asyncio.create_task(_tick())


# ── audit #1557：生产 + CORS 通配来源 + 凭证放行 的启动期大声审计 ──────────
# config 层 _validate_cors_origins 已在 Settings **构造期** fail-fast
# （production + CORS_ORIGINS=["*"] 直接拒绝启动）；但 pydantic 默认
# validate_assignment=False，ENV / CORS_ORIGINS 构造后被运行时改写不会
# 重跑 validator。本守卫在 lifespan 启动时读**活的** settings 对象兜底
# 记录审计日志。选择 WARNING 而非 raise：既有生产部署依赖"可信网关后方
# / 不公开暴露 + bearer-header 认证"两条假设（见下方 CORSMiddleware
# THREAT MODEL 注释），贸然 fail-fast 会打断它们；大声留痕即可。
CORS_AUDIT_LOG_CODE = "cors-audit-1557"
# 与下方 CORSMiddleware(allow_credentials=...) 同源常量——中间件语义改变
# 时守卫触发条件随之改变，不会漂移。
_CORS_ALLOW_CREDENTIALS = True


def audit_cors_wildcard_with_credentials(
    cors_origins: Sequence[str],
    *,
    is_production: bool,
    allow_credentials: bool = _CORS_ALLOW_CREDENTIALS,
) -> bool:
    """生产环境 + CORS_ORIGINS 含 "*" + allow_credentials=True 的启动审计。

    纯函数（无全局读取，便于单测；调用方从 lifespan 传活 settings）。
    命中时经 ``app.main`` logger 发 WARNING（稳定日志码
    ``CORS_AUDIT_LOG_CODE``，effective CORS_ORIGINS 非机密、原样进日志），
    返回是否命中。防误配置"口头契约"（issue #1557）：运行期大声披露，
    不阻断启动。
    """
    if not (is_production and allow_credentials):
        return False
    origins = [str(origin).strip() for origin in (cors_origins or [])]
    if "*" not in origins:
        return False
    logger.warning(
        "[%s] CORS_ORIGINS contains '*' with allow_credentials=True in "
        "PRODUCTION. Effective CORS_ORIGINS=%s. Any origin can send "
        "credentialed cross-origin requests. Accepted ONLY while deployed "
        "behind a trusted gateway / not publicly exposed AND auth stays "
        "bearer-header based; otherwise set an explicit CORS_ORIGINS "
        "allow-list before shipping.",
        CORS_AUDIT_LOG_CODE,
        cors_origins,
    )
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时初始化工具注册中心 + DB schema 守卫迁移。"""
    # 测试阶段免登录：开着的每一秒都要在日志里可见，防止误带到生产。
    from app.core.auth import auth_bypass_enabled
    if auth_bypass_enabled():
        logger.warning(
            "[auth-bypass] AUTH_DISABLED=true — 所有受保护端点免登录放行"
            "（身份 test-admin / admin 角色）。仅限测试环境；生产请立即关闭。"
        )
    # audit #1557：CORS 通配 + 凭证放行的启动期兜底审计（读活 settings，
    # 覆盖 config 构造期 validator 照不到的运行期改写）。
    audit_cors_wildcard_with_credentials(
        settings.CORS_ORIGINS,
        is_production=settings.is_production(),
    )
    # Schema failures must stop startup; accepting requests against a partial
    # migration can corrupt credentials or persist rows the new code cannot read.
    from app.core.database import init_db
    init_db()

    # ADR-0101 D11：跨进程缓存失效广播的**监听**端（best-effort；无
    # Redis = 进程内模式，直接跳过）。失效权威仍是 ref_lifecycle ——
    # 错过广播只影响派生缓存的时效，绝不影响正确性。
    try:
        from app.services.cache_broadcast import start_listener

        start_listener()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"[lifespan] cache listener skipped: {e}")

    # Workbench V6：协作总线 listener（Redis psubscribe → 本地 WS 扇出）。
    # 无 Redis = 进程内降级（诚实披露于 hello.degraded），启动永不阻断。
    try:
        from app.services.collab.bus import bus as _collab_bus

        _collab_bus.start()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"[lifespan] collab bus skipped: {e}")

    # G22-P3：清扫本实例前缀的陈旧 Redis active_turn key（上个崩溃/重启
    # 进程的遗留；TTL 15min 只是有界兜底）。best-effort，绝不阻断启动。
    try:
        from app.services.chat.pi_turn_context import pi_turn_registry

        await pi_turn_registry.sweep_own_keys()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"[lifespan] pi turn registry sweep skipped: {e}")

    # G38：数据关联孤儿 run 收敛（崩溃窗口「内容已发布/run 行未终态」按
    # 因果证据补登记或失败；超龄 staging 清理）。best-effort，绝不阻断启动。
    try:
        from app.services.data_join_authoring import recovery as dj_recovery

        await asyncio.to_thread(dj_recovery.sweep_staging)
        result = await asyncio.to_thread(dj_recovery.recover_runs)
        if result.get("completed") or result.get("failed"):
            logger.info(
                "[lifespan] data-join recovery: %s completed, %s failed",
                len(result.get("completed") or []),
                len(result.get("failed") or []),
            )
    except Exception as e:
        logger.warning(f"[lifespan] data-join recovery skipped: {e}")

    # G45：坐标操作域孤儿 run 收敛（崩溃窗口；评审 P2-5 —— 与 dj_recovery
    # 同款启动期接线，best-effort 绝不阻断启动）。
    try:
        from app.services.coordinate_operations import service as co_service

        result = await co_service.recover_all()
        if result.get("converged"):
            logger.info(
                "[lifespan] coord-ops recovery: %s runs converged",
                len(result.get("converged") or []),
            )
    except Exception as e:
        logger.warning(f"[lifespan] coord-ops recovery skipped: {e}")
    # 多源实体融合：孤儿 run 收敛（pending/running 且 job 已不在活跃
    # 集合 → typed 失败；best-effort，绝不阻断启动）。
    try:
        from app.services.data_fusion_authoring import service as fusion_service

        converged = await asyncio.to_thread(fusion_service.recover_pending_runs)
        if converged:
            logger.info("[lifespan] data-fusion recovery: %s runs converged",
                        converged)
    except Exception as e:
        logger.warning(f"[lifespan] data-fusion recovery skipped: {e}")
    # G48：控制点影像配准孤儿任务与 staging 清理（重启收敛，绝不阻断启动）。
    try:
        from app.services.georeferencing import recovery as georef_recovery

        georef_res = await asyncio.to_thread(georef_recovery.recover_interrupted_jobs)
        if georef_res.get("failed") or georef_res.get("cancelled") or georef_res.get("staging_cleaned"):
            logger.info("[lifespan] georef recovery: %s", georef_res)
    except Exception as e:
        logger.warning(f"[lifespan] georef recovery skipped: {e}")

    registry = ToolRegistry()
    init_tools(registry)
    # ADR-0243：扩展平台引导（默认全关）。必须发生在 runtime manifest 编译
    # 之前——扩展投影的工具/算法要进入同一份 manifest 与 cross-registry
    # 校验；任何扩展失败只影响自身（typed diagnostic），绝不阻断启动。
    if settings.EXTENSIONS_ENABLED:
        try:
            from app.extensions_platform.host import (
                ExtensionHost,
                configure_extension_host,
                get_extension_host,
            )

            configure_extension_host(ExtensionHost.from_settings(tool_registry=registry))
            _ext_host = get_extension_host()
            if _ext_host is not None:
                # ADR-0105 V2：post-startup 投影变化（activate/deactivate/回滚）
                # 立即刷新 tools args 枚举 + 重编译权威 runtime manifest，
                # 消除 V1「deactivate 后 manifest 悬挂旧值」的 known limitation。
                from app.extensions_platform.refresh import make_projection_refresher

                _ext_host.set_projection_change_hook(make_projection_refresher(registry))
                _ext_host.discover()
                _results = _ext_host.activate_all()
                # Round-1 审计 A-1：扩展域词表进入 list_available_tools 的
                # schema 枚举（init_tools 时扩展尚未激活，枚举已冻结）。
                from app.tools.meta_tools import refresh_list_available_tools_args

                refresh_list_available_tools_args(registry)
                _failed = [
                    k for k, v in _results.items()
                    if any(d.severity.value == "error" for d in v)
                ]
                if _failed:
                    logger.warning("[lifespan] extensions failed activation: %s", _failed)
                else:
                    logger.info("[lifespan] extension platform activated")
                # H05（F07 预留注入口的生产接线）：扩展认证证据 → execution
                # catalog 单例播种 —— 认证状态（valid/stale/invalid）从此进入
                # catalog 投影与条目指纹；projection refresher 在后续激活/
                # 停用/吊销时重播种。fail-open：播种失败 = 无扩展证据的
                # core 投影（F07 fail-safe 语义），绝不阻断启动。
                try:
                    from app.lib.gis.execution_catalog import (
                        build_certification_index_from_host,
                        seed_execution_catalog,
                    )

                    _cert_catalog = seed_execution_catalog(
                        build_certification_index_from_host(_ext_host),
                        tool_registry=registry,
                    )
                    logger.info(
                        "[lifespan] execution catalog seeded with certification "
                        "evidence (cert_evidence=%s)",
                        _cert_catalog.certification_evidence_fingerprint[:12] or "none",
                    )
                except Exception as _cert_err:
                    logger.warning(
                        "[lifespan] execution catalog certification seed skipped: %s",
                        _cert_err,
                    )
                # Round-2 Mi-4：marketplace 配置非法 → 启动期 fail-fast
                # （惰性首请求才发现 = 每请求 500 的最差体验）。
                try:
                    from app.extensions_platform.marketplace.bootstrap import (
                        registry_service_from_settings,
                    )

                    registry_service_from_settings()
                except Exception as _mk_err:
                    logger.warning("[lifespan] marketplace bootstrap failed: %s", _mk_err)
                # ADR-0120（Round-2 M-1）：吊销传播/刷新信号的运行时接线。
                # 低频后台 tick（300s；纯 mtime 快路径，通常零 I/O）。
                _ext_tick = _start_extension_revocation_tick(_ext_host)
                if _ext_tick is not None:
                    _lifespan_state["extension_revocation_tick"] = _ext_tick
        except Exception as e:
            logger.warning(f"[lifespan] extension platform bootstrap skipped: {e}")
    # v2(Phase 3, audit R1)：启动即编译 Compiled GIS Runtime Manifest 并做
    # cross-registry 校验 —— 此前 validate_gis_library 只有测试调用，悬空
    # 引用（孤儿工具/错绑 capability/dangling alias）在运行期静默降级。
    # fatal 议题一律 fail-fast（逃生开关已移除），warning/planned 记日志。
    from app.lib.gis.runtime_manifest import (
        compile_runtime_manifest,
        validate_runtime_manifest_strict,
    )
    _manifest = compile_runtime_manifest(registry)
    import app.lib.gis.runtime_manifest as _rm
    _rm._cached_manifest = _manifest
    validate_runtime_manifest_strict(_manifest)
    logger.info(
        "[lifespan] compiled GIS runtime manifest fp=%s %s",
        _manifest.fingerprint[:12], _manifest.summary()["counts"],
    )
    # Capability Graph V1（ADR-0181，review P2）：启动期预热统一能力图 ——
    # 此前首次 webgis_map_intent 会在请求热路径承受秒级冷构建。预热
    # best-effort：构建失败不阻断启动（资格层自带失活回退）。
    try:
        from app.services.gis_harness.capability_graph import (
            get_capability_graph,
        )

        _cg = get_capability_graph()
        logger.info(
            "[lifespan] capability graph warmed: %d nodes / %d edges",
            _cg.node_count, _cg.edge_count,
        )
    except Exception as e:  # noqa: BLE001 — 预热失败不阻断启动
        logger.warning(f"[lifespan] capability graph warmup skipped: {e}")
    # 工具面语义检索预热（视觉闭环 QA Case 2 实测）：内置 embedding 检索器
    # 懒加载，进程内首次动态面选择要 ~8.5s。不预热则启动后的第一个回合
    # 必然在 turn 上下文装配里超预算，[工具面提示] 与 ACTIVE_TOOLS 控制面
    # 标记整块丢失 —— 模型只剩默认工具面，只能逐个搜工具直到 no-progress
    # 中止。工作线程预热，不阻塞启动；与首个回合并发时由检索器自己的
    # 互斥锁串行（该回合由控制面预算兜住）。
    if os.getenv("GIS_TOOL_SURFACE_WARMUP", "1").strip().lower() not in (
        "0", "false", "no", "off",
    ):
        try:
            from app.services.chat.semantic_retrieval import warm_embedding_retriever

            _lifespan_state["tool_surface_warmup"] = asyncio.get_running_loop().run_in_executor(
                None, warm_embedding_retriever, registry,
            )
            logger.info("[lifespan] tool-surface semantic retriever warmup scheduled")
        except Exception as e:  # noqa: BLE001 — 预热失败不阻断启动
            logger.warning(f"[lifespan] tool-surface warmup skipped: {e}")
    # E-2（#893）：单例注入下沉 services 层（路由模块全局保留赋值兼容旧引用）
    from app.services.chat.engine_instance import set_app_registry
    set_app_registry(registry)
    chat.registry = registry
    # Inject the registry into the Pi bridge so tool dispatch
    # (called by the Pi extension via /pi-tools/execute) uses real GIS tools.
    from app.agent_pi_bridge import set_tool_registry as _set_pi_tool_registry
    _set_pi_tool_registry(registry)
    # 分层工具目录：按用户消息 + 会话粘性筛选 schema，cut token & 提升选择准确率
    catalog = ToolCatalog(registry)
    chat_engine = ChatEngine(registry, tool_catalog=catalog)
    # E-2（#893）：同 registry —— engine 单例注入 services 层持有器
    from app.services.chat.engine_instance import set_chat_engine
    set_chat_engine(chat_engine)
    chat.engine = chat_engine

    # 仓内 vendor/pi：API 启动即拉起 bundled RPC 子进程（不是用户全局 pi CLI）。
    # 启动失败或测试夹具关闭 PI_AUTOSTART 时不回退 ChatEngine，/chat fail-closed。
    from app.agent_pi_bridge import PI_AUTOSTART, get_pi_bridge
    if PI_AUTOSTART:
        # ADR-0282：启动即披露实际运行的 Pi 身份（pin/describe/入口形态/node
        # 版本/协议下限）。只观测不阻断 —— spawn 自身的 fail-closed 行为不变。
        from app.services.chat.pi_compat import log_pi_vendor_identity
        log_pi_vendor_identity()
        try:
            # 审计 AGENT-03：指向 .mjs 文件（Pi extension loader 需要可执行 JS，
            # 不是 .ts）。.mjs 是 ESM 格式，Node 原生支持无需编译。
            extension_path = str(Path(__file__).parent.parent / "app" / "extensions" / "webgis-tools" / "index.mjs")
            chat.pi_bridge = await get_pi_bridge(extension_paths=[extension_path])
            logger.info("[lifespan] bundled vendor/pi RPC agent started")
        except Exception as e:
            logger.error(
                f"[lifespan] bundled vendor/pi failed to start: {e}; "
                "chat path is fail-closed (no ChatEngine fallback)"
            )
            chat.pi_bridge = None
    else:
        logger.info(
            "[lifespan] PI_AUTOSTART=false — bundled Pi not started "
            "(chat fail-closed; ChatEngine is not a dialogue fallback)"
        )
        chat.pi_bridge = None

    # 审计 S46：cleanup_idle_sessions 之前是死代码（定义在 session_data_manager
    # 但没人调）-> idle session 的 ref/event/state 永久堆积，Redis 内存缓慢增长。
    # 起一个后台任务每 10 分钟清理一次。被遗弃的匿名 session（无后续 chat 请求）
    # 通过 session_data 的 TTL 兜底，但 active 列表 + in-memory 单例需要主动扫。
    cleanup_task = asyncio.create_task(_periodic_session_cleanup())

    # ADR-0052：stale job 清扫。worker 崩溃/被杀时 DB 里的 job 会永远停在
    # running —— 用户面对一个永不结束的任务。这里周期性把心跳超时的 job
    # 收敛为 stale（终态但可 retry）。
    stale_sweep_task = asyncio.create_task(_periodic_stale_job_sweep())
    sre_refresh_task = asyncio.create_task(_periodic_sre_refresh())

    # Workflow V6：workflow 实例恢复清扫（crash → recover 的主动面）。
    # driver 死亡后 RUNNING 实例/节点会永久滞留 —— 周期把孤儿节点复位
    # READY、消费遗留取消旗标、愈合 finalize 边界崩溃。多副本安全（条件
    # 更新幂等）；GIS_WORKFLOW_RECOVERY_INTERVAL_S=0 关闭。
    workflow_recovery_task = asyncio.create_task(
        _periodic_workflow_recovery_sweep())

    # H04（ADR-0268）：turn_events 账本 compaction/retention 清扫——
    # 长会话事实账本的有界性保障。阶段期限/间隔 env 可调（见
    # _turn_journal_sweep_config）；interval=0 关闭。
    turn_journal_sweep_task = asyncio.create_task(
        _periodic_turn_journal_sweep())

    # 孤儿 vshot blob 周期回收（deep-review 2026-10-08）：sweep_orphan_screenshots
    # 此前只有测试调用 —— vref last-writer-wins 丢减量、异常终止窗口泄漏的
    # 截图 blob 无任何自动回收路径，磁盘只增不减。每日级兜底清扫；
    # GIS_VISUAL_BLOB_SWEEP_INTERVAL_S=0 关闭。
    visual_blob_sweep_task = asyncio.create_task(
        _periodic_visual_blob_sweep())

    # ADR-0331：workflow 定时调度 tick（cron/interval + misfire；SKIP LOCKED
    # 认领后复用 WorkflowEngine 创建 run）。多副本安全；interval=0 关闭。
    workflow_schedule_tick_task = asyncio.create_task(
        _periodic_workflow_schedule_tick())

    # ADR-0359：通知投递清扫（worker 崩溃滞留的 delivering 行 + 入队失败
    # 无任务行）。条件更新多副本安全；interval=0 关闭。
    notification_sweep_task = asyncio.create_task(
        _periodic_notification_delivery_sweep())

    # GeoCompute V6（B1 修复）：cluster coordinator 接线 —— opt-in
    # （WEBGIS_CLUSTER_COORDINATOR=1），默认关闭时提交端点之外的调度面
    # 不存在、行为与 V5 一致。run_forever 是阻塞循环（DB 轮询），放
    # daemon 线程；shutdown 时 stop() 通知退出并取消在跑 run 的本地 token。
    _cluster_coordinator = None
    try:
        from app.services.geocompute.cluster.scheduler import get_coordinator

        _cluster_coordinator = get_coordinator()
        if _cluster_coordinator is not None:
            import threading as _threading

            _coord_thread = _threading.Thread(
                target=_cluster_coordinator.run_forever,
                name="geocompute-v6-coordinator", daemon=True,
            )
            _coord_thread.start()
            logger.info(
                "[lifespan] geocompute cluster coordinator started: %s",
                _cluster_coordinator.coordinator_id,
            )
    except Exception as e:  # noqa: BLE001 - coordinator 启动失败不阻断应用
        logger.warning(f"[lifespan] geocompute cluster coordinator skipped: {e}")

    yield

    # Workbench V6：协作总线停机（取消 psubscribe listener task）。
    try:
        from app.services.collab.bus import bus as _collab_bus

        await _collab_bus.stop()
    except Exception:  # noqa: BLE001 - 停机尽力而为
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    # ADR-0120：停掉扩展吊销/刷新 tick（best-effort）。
    _ext_tick = _lifespan_state.pop("extension_revocation_tick", None)
    if _ext_tick is not None:
        _ext_tick.cancel()

    # 关闭后台清理任务
    for bg_task in (cleanup_task, stale_sweep_task, workflow_recovery_task,
                    turn_journal_sweep_task, visual_blob_sweep_task, sre_refresh_task,
                    workflow_schedule_tick_task, notification_sweep_task):
        bg_task.cancel()
        try:
            await bg_task
        except asyncio.CancelledError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    # H04：停机前尽力把账本 sink 队列落盘（幂等；失败放弃不阻塞停机）。
    try:
        from app.services.turn_journal.sink import get_turn_journal_sink

        pending = await get_turn_journal_sink().flush()
        if pending:
            logger.warning(
                "[lifespan] turn journal sink flushed with %d pending drops",
                pending,
            )
    except Exception:  # noqa: BLE001 - 停机尽力而为
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    if _cluster_coordinator is not None:
        try:
            _cluster_coordinator.stop()
        except Exception:  # noqa: BLE001 - 停机尽力而为
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    # F15-wiring：teardown 前排空 chat fire-and-forget 背景任务（标题生成、
    # ws 广播等），避免它们在 engine/http client 关闭后继续写已失效资源。
    # Platform V4（ADR-0131 D4）：drain 落进 deadline 看门狗——到点记录并
    # 继续关停，绝不挂死进程（k8s terminationGracePeriod 是最后防线，
    # 进程自身先自觉）。SHUTDOWN_DRAIN_DEADLINE_S 可配（默认 20s）。
    if drain_background_tasks is not None:
        deadline_s = SHUTDOWN_DRAIN_DEADLINE_S
        try:
            # wait_for 超时会 cancel 内部 drain（drain 自身的 finally 兜底
            # 随之执行）——比 shield 更安全：超时后不留"还在写已失效资源"的
            # 后台任务。
            await asyncio.wait_for(drain_background_tasks(), timeout=deadline_s)
        except asyncio.TimeoutError:
            logger.warning(
                "[lifespan] drain_background_tasks exceeded deadline (%.1fs); "
                "proceeding with shutdown", deadline_s,
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] drain_background_tasks failed: {e}")

    # 输出工具调用 digest（top 累计 / top p99 / 错误），便于运维定位最慢工具
    try:
        from app.services.tool_metrics import emit_digest
        emit_digest()
    except Exception as e:  # noqa: BLE001
        logging.getLogger(__name__).warning(f"[lifespan] emit_digest failed: {e}")

    from app.core.network import close_shared_client
    await close_shared_client()

    # Close the pooled LLM provider HTTP clients (httpx). They are reused across
    # LLM calls for keep-alive connection pooling and must be closed on shutdown
    # so sockets are released (consistent with close_shared_client above).
    # Idempotent; failure is best-effort and never blocks shutdown.
    try:
        from app.services.chat.llm_client import close_llm_http_clients

        await close_llm_http_clients()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifespan] LLM HTTP client close failed: {e}")

    # 审计 BUG-03/AGENT-04：Pi bridge subprocess 之前从未在 shutdown 时关闭
    # → 每次重启泄漏一个 node 进程 + reader task。现在显式关闭。
    try:
        from app.agent_pi_bridge import shutdown_pi_bridge
        await shutdown_pi_bridge()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifespan] Pi bridge shutdown failed: {e}")

    # F11：之前只 dispose 同步 Engine，async 池仍绑定在已关闭的 event loop 上，
    # 跨 lifespan 周期复用时第一次 async DB 调用直接 'Event loop is closed'。
    # best-effort，与周围邻居一致；inline import 与上方 init_db 同款，便于测试 patch。
    from app.core.database import AsyncEngine
    if AsyncEngine is not None:
        try:
            await AsyncEngine.dispose()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] async engine dispose failed: {e}")

    Engine.dispose()


async def _periodic_sre_refresh(interval_seconds: float = 30) -> None:
    """Every API replica publishes fresh SRE gauges independently of traffic."""
    from app.api.routes.health import refresh_sre_snapshot
    while True:
        try:
            await refresh_sre_snapshot(force=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("SRE metrics refresh failed", exc_info=True)
        await asyncio.sleep(max(1.0, interval_seconds))


async def _periodic_session_cleanup(interval_seconds: int = 600) -> None:
    """审计 S46：定期清理 idle session 数据，防内存/Redis 缓慢增长。

    session_data_manager.cleanup_idle_sessions 已存在但从未被调用。
    此任务每 interval_seconds 秒跑一次；失败仅 warning 不抛（不能让后台任务
    崩了影响主服务）。

    #470：cleanup_idle_sessions 之外还跑 sweep_expired_session_files ——
    Redis 的 4h TTL 是服务端静默过期（键消失无回调，clear_session 不会触发），
    没有这层兜底，TTL 过期会话的磁盘目录（mapspec revisions / checkpoints /
    raster PNGs）永远无人回收。清扫带 liveness 检查：store 里仍有状态的
    会话（TTL 被聊天活动续期）跳过。
    """
    import asyncio
    import logging
    from app.services.session_data import session_data_manager

    logger = logging.getLogger(__name__)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await session_data_manager.cleanup_idle_sessions()
            try:
                from app.services.mapspec.store import sweep_expired_session_files
                await sweep_expired_session_files(
                    liveness=getattr(session_data_manager, "is_session_active", None)
                )
            except Exception as sweep_error:  # noqa: BLE001
                logger.warning(f"[lifespan] session disk sweep failed: {sweep_error}")
            # audit #837: exports (.owner sidecars) / reports / orphaned
            # uploads get the same age-based reclamation as the mapspec
            # family — previously write-only directories.
            try:
                from app.services.artifact_lifecycle import sweep_aged_artifacts
                await sweep_aged_artifacts()
            except Exception as sweep_error:  # noqa: BLE001
                logger.warning(f"[lifespan] artifact sweep failed: {sweep_error}")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] session cleanup tick failed: {e}")


async def _periodic_stale_job_sweep(interval_seconds: int = 60) -> None:
    """ADR-0052：把心跳超时的 durable job 标记为 stale（规范 §25）。

    最小可行方案：worker 在写进度时顺带刷新 heartbeat_at，本任务扫出
    ``running/cancelling 且心跳早于 cutoff`` 的行并原子迁移到 stale。没有引入
    分布式调度平台、lease 表或额外中间件 —— 只用已有的 DB 列。

    多副本 API 同时扫是安全的：迁移是条件更新（WHERE status IN (...)），只有一个
    副本能成功改到 stale，其余 rowcount=0。
    """
    import asyncio
    import logging

    from app.core.database import AsyncSessionLocal
    from app.services.jobs import DurableJobStore

    logger = logging.getLogger(__name__)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            if AsyncSessionLocal is None:
                continue
            async with AsyncSessionLocal() as db:
                swept = await DurableJobStore.sweep_stale(db)
                # pending/queued 不会心跳，心跳预测器抓不到它们；提交路径在 create 与
                # apply_async 之间崩溃、或 broker 丢消息时，job 会永远停在那里。
                orphaned = await DurableJobStore.sweep_orphans(db)
                if swept or orphaned:
                    await db.commit()
                    logger.warning(
                        f"[lifespan] swept {swept} stale job(s), {orphaned} orphaned job(s)"
                    )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] stale job sweep tick failed: {e}")


async def _periodic_workflow_recovery_sweep(interval_seconds: float | None = None) -> None:
    """Workflow V6：workflow 实例恢复清扫（crash → recover 的主动面）。

    扫描 RUNNING 且 run 租约过期 / 无主超时 / 挂着取消旗标的实例，逐个：
    孤儿节点复位 READY（attempts 保留）、消费遗留取消、愈合 finalize 边界
    崩溃。全部收敛走条件更新，多副本 API 同时扫安全。
    """
    import logging

    from app.services.workflow_runtime import recovery as _wf_recovery

    logger = logging.getLogger(__name__)
    if interval_seconds is None:
        interval_seconds = _wf_recovery.recovery_interval_s()
    if interval_seconds <= 0:
        return
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await _wf_recovery.sweep_recoverable_async()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] workflow recovery tick failed: {e}")


async def _periodic_workflow_schedule_tick(interval_seconds: float | None = None) -> None:
    """ADR-0331：workflow 定时调度 tick 循环（单一调度通路，D2）。

    每 interval 秒轮询到期调度行（SKIP LOCKED 认领 → 复用 WorkflowEngine
    创建 run）。tick 是同步函数（锁内只做认领快进，慢触发在锁外），整轮
    经 to_thread 卸载。多副本安全：SKIP LOCKED 使同一到期行只被一个
    tick 认领。``GIS_WORKFLOW_SCHEDULE_TICK_S`` 可调；<=0 关闭。默认
    先 sleep 后 tick（应用启动不被调度面拖慢，与 recovery sweep 同款）。
    """
    import os

    from app.services.workflow_runtime import schedules as _wf_schedules

    if interval_seconds is None:
        try:
            interval_seconds = float(os.environ.get("GIS_WORKFLOW_SCHEDULE_TICK_S", "60") or "60")
        except ValueError:
            interval_seconds = 60.0
    if interval_seconds <= 0:
        return
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await asyncio.to_thread(_wf_schedules.tick)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] workflow schedule tick failed: {e}")


async def _periodic_notification_delivery_sweep(interval_seconds: float | None = None) -> None:
    """ADR-0359：通知投递清扫（在途租约 + 入队失败自愈的统一入口）。

    worker 在发送途中崩溃 → delivering 行滞留（租约 = updated_at 龄，
    120s）；fanout/重试入队失败 → 行在账无任务（pending 且无尝试记录）。
    两者都由 ``sweep_stuck_deliveries``/``requeue_unattempted_deliveries``
    的条件更新收敛（多副本 API 同时扫安全，只有先到副本 rowcount=1）。
    ``GIS_WORKFLOW_NOTIFICATION_SWEEP_S`` 可调；<=0 关闭。默认先 sleep
    后 sweep（启动不被旁路面拖慢，与 schedule tick 同款）。"""
    import logging

    from app.services.workflow_runtime import notification_delivery as _wf_nd

    logger = logging.getLogger(__name__)
    if interval_seconds is None:
        interval_seconds = _wf_nd.notification_delivery_sweep_interval_s()
    if interval_seconds <= 0:
        return
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await asyncio.to_thread(_wf_nd.workflow_notification_delivery_sweep.run)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] notification delivery sweep failed: {e}")


def _turn_journal_sweep_config() -> dict:
    """H04 账本清扫配置（env 可调；0 关闭对应阶段）。

    默认：已终局 turn 7 天后压缩摘要化，30 天后删除；多副本同跑安全
    （compaction 幂等——摘要键冲突回滚，retention 按 occurred_at 删）。
    """
    import os

    def _num(key: str, default: float) -> float:
        try:
            value = float(os.environ.get(key, "") or default)
        except ValueError:
            return default
        # "nan"/"inf" 会让 asyncio.sleep 抛错进入告警紧循环（review P3-5）。
        return value if math.isfinite(value) and value >= 0 else default

    return {
        "interval_s": _num("GIS_TURN_JOURNAL_SWEEP_INTERVAL_S", 600.0),
        "compaction_age_s": _num("GIS_TURN_JOURNAL_COMPACTION_AGE_S", 7 * 86400.0),
        "retention_age_s": _num("GIS_TURN_JOURNAL_RETENTION_AGE_S", 30 * 86400.0),
    }


async def _periodic_turn_journal_sweep(interval_seconds: float | None = None) -> None:
    """H04：turn_events 账本 compaction + retention 周期任务。

    长会话账本不无限膨胀：已终局 turn 的非凭证行折叠为 turn_compacted
    摘要（map_mutated/payload_ref 行保留——mutation receipt 链不丢），
    老于 retention 期限的行删除。每批有界（COMPACTION_BATCH_TURNS /
    retention_limit），失败只告警，绝不影响业务路径。
    """
    import logging

    from app.services.turn_journal.ledger import TurnEventLedger

    logger = logging.getLogger(__name__)
    config = _turn_journal_sweep_config()
    if interval_seconds is None:
        interval_seconds = config["interval_s"]
    if interval_seconds <= 0:
        return
    ledger = TurnEventLedger()
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            stats = await ledger.compact_and_sweep(
                compaction_age_s=config["compaction_age_s"],
                retention_age_s=config["retention_age_s"],
            )
            if stats.get("compacted_turns") or stats.get("retention_deleted"):
                logger.info(
                    "[lifespan] turn journal sweep: %s", stats)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] turn journal sweep tick failed: {e}")


async def _periodic_visual_blob_sweep(interval_seconds: float | None = None) -> None:
    """孤儿 vshot blob 周期回收（C13 blob lifecycle 的生产接线）。

    ``sweep_orphan_screenshots`` 此前只有测试调用 —— 生产 vref
    last-writer-wins 丢减量、异常终止窗口泄漏的截图 blob 无任何自动
    回收路径，磁盘只增不减。本任务每日级兜底清扫（无引用且超龄 /
    陈旧租约，TTL 见 ``blob_refs.DEFAULT_SWEEP_MAX_AGE_S``）；同步
    文件系统遍历放 to_thread，不阻塞事件循环。
    ``GIS_VISUAL_BLOB_SWEEP_INTERVAL_S=0`` 关闭。
    """
    import logging
    import os

    logger = logging.getLogger(__name__)
    if interval_seconds is None:
        try:
            interval_seconds = float(
                os.environ.get("GIS_VISUAL_BLOB_SWEEP_INTERVAL_S", "") or 86400.0
            )
        except ValueError:
            interval_seconds = 86400.0
        # 与 _turn_journal_sweep_config 同款纪律（review P3-5）：nan/inf 会把
        # asyncio.sleep 打进告警紧循环，负值按默认处理。
        if not math.isfinite(interval_seconds) or interval_seconds < 0:
            interval_seconds = 86400.0
    if interval_seconds <= 0:
        return
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            from app.services.gis_harness.visual_observation.blob_refs import (
                sweep_orphan_screenshots,
            )

            report = await asyncio.to_thread(sweep_orphan_screenshots)
            if report.get("swept"):
                logger.info("[lifespan] visual blob sweep: %s", report)
            # G36（ADR-0291）：同周期兜底回收视觉证据孤儿 blob（vevimg-/vevr-）。
            from app.services.visual_context.refs import sweep_orphan_evidence_blobs

            ev_report = await asyncio.to_thread(sweep_orphan_evidence_blobs)
            if ev_report.get("swept"):
                logger.info("[lifespan] visual evidence blob sweep: %s", ev_report)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[lifespan] visual blob sweep tick failed: {e}")


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="WebGIS AI Agent - 智能地图分析与处理服务",
    version="0.1.3",
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production() else None,
    redoc_url="/redoc" if not settings.is_production() else None,
    # F-SEC-04：生产同时关闭机器可读 schema（此前仅关 /docs /redoc，
    # /openapi.json 仍可匿名下载完整路径与鉴权说明）。
    openapi_url="/openapi.json" if not settings.is_production() else None,
)

app.add_exception_handler(Exception, global_exception_handler)

# V9 契约基石（ADR-0138）：HTTPException / 422 校验错误接入统一错误信封，
# 根治 {"detail"} 与 ApiResponse 双信封并存（LEGACY_DETAIL_ENVELOPE /
# X-Error-Envelope: detail 可回退旧体，过渡期开关）。
# 注册键必须覆盖 starlette 基类：Starlette 内部（如 body 解析失败）抛的是
# starlette.HTTPException，MRO 查找不会命中 fastapi 子类的注册键。
app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
app.add_exception_handler(FastAPIHTTPException, unified_http_exception_handler)
app.add_exception_handler(RequestValidationError, unified_validation_exception_handler)


from app.core.auth import require_admin  # noqa: E402 - 健康面鉴权依赖


# ── 健康面分层（ADR-0139 P5；E 线 ops 消费端点形状保持稳定）────────────
#   - /healthz（根级，公开）：liveness 极简 —— k8s probe 专用，绝无依赖
#     拓扑/版本细节；与既有 /api/v1/health/live 语义一致（保持不变）。
#   - /health（根级，require_admin）：依赖详情（DB/Redis/worker 心跳/
#     object_store/stuck_jobs）—— 复用 /api/v1/status/detailed 的组件
#     检查与 TTL 缓存实现（单一实现，两个鉴权面的入口）。
#   - 既有 /api/v1/health、/api/v1/health/live、/api/v1/ready、
#     /api/v1/status/detailed 全部保持原状（形状稳定承诺）。
@app.get("/healthz", tags=["Ops"], response_model=LivenessResponse)
async def healthz_root():
    """公开 liveness（极简；无依赖探测、无细节泄漏）。"""
    return {"status": "ok"}


@app.get("/health", tags=["Ops"], response_model=SreStatusReport)
async def health_admin_root(_admin: dict = Depends(require_admin)):
    """管理员依赖详情健康面（复用 SRE 组件检查；down → 503）。"""
    from app.api.routes.health import sre_status_detailed

    return await sre_status_detailed()

# Prometheus metrics — 审计 I11：之前 prometheus.yml 抓 /api/v1/metrics 但 app
# 从未暴露任何 metrics 端点 → 监控全是 up==0 / No data。instrumentator 在 /metrics
# 暴露 http_requests_total / http_request_duration_seconds 等，与 alerts-rules.json
# 对齐。
#
# SEC-11 / V9（ADR-0139 P5）：/metrics 暴露内部流量/延迟分布，现在有
# **应用层门禁**（METRICS_TOKEN，默认开启 fail-closed）：
#   - 未配置 METRICS_TOKEN → 一律 401（分类学错误体）。运维必须显式设置
#     token（Prometheus scraper 侧 `Authorization: Bearer <token>`）或设
#     METRICS_AUTH_DISABLED=true 显式回退「仅网络隔离」旧模式；
#   - token 比较走 hmac.compare_digest（常量时间）；
#   - 网络层隔离（NetworkPolicy / Ingress 白名单 / 同 namespace ClusterIP）
#     仍然是推荐纵深 —— 应用层门禁是其上的第二道闸，不是替代。
# E 线 ops 面板消费本端点：形状（Prometheus exposition）不变，仅新增鉴权头；
# 协调点已在 PR 注明。
try:
    import hmac as _hmac

    from prometheus_client import CONTENT_TYPE_LATEST as _PROM_CONTENT_TYPE
    from prometheus_client import generate_latest as _prom_generate_latest
    from prometheus_fastapi_instrumentator import Instrumentator

    # issue #1673（SEC-01）：METRICS_TOKEN 已登记为 Settings 字段，其生产
    # 长度下限（≥24）在 app.core.config 启动闸 fail-fast；此处单一事实源取
    # settings，避免 os.getenv 与配置层两处读数漂移。
    _METRICS_TOKEN = (settings.METRICS_TOKEN or "").strip()
    _METRICS_AUTH_DISABLED = (os.getenv("METRICS_AUTH_DISABLED") or "").strip().lower() \
        in ("1", "true", "yes")

    async def _require_metrics_token(
        authorization: str = Header(default=""),
    ) -> None:
        """METRICS_TOKEN 门禁（默认开启；显式 DISABLED 才回退旧模式）。"""
        if _METRICS_AUTH_DISABLED:
            return
        if not _METRICS_TOKEN:
            raise HTTPException(status_code=401, detail={
                "code": "METRICS_AUTH_REQUIRED",
                "message": "METRICS_TOKEN not configured on server; "
                           "set METRICS_TOKEN or METRICS_AUTH_DISABLED=true",
            })
        provided = authorization.strip()
        expected = f"Bearer {_METRICS_TOKEN}"
        if not _hmac.compare_digest(provided.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail={
                "code": "METRICS_AUTH_INVALID",
                "message": "invalid or missing bearer token for /metrics",
            })

    _instrumentator = Instrumentator().instrument(app)
    # 自管 /metrics 路由：带门禁依赖（expose() 的裸路由无法注入依赖）。
    # 8.x：body = generate_latest(instrumentator.registry)（与 expose 内部
    # 同一来源，形状不变 —— E 线协调点）。
    @app.get("/metrics", include_in_schema=False,
             dependencies=[Depends(_require_metrics_token)])
    async def _metrics_endpoint():
        from starlette.responses import Response

        return Response(content=_prom_generate_latest(_instrumentator.registry),
                        media_type=_PROM_CONTENT_TYPE)
except ImportError:
    logger.warning("prometheus-fastapi-instrumentator not installed — /metrics endpoint disabled")


class RequestCorrelationMiddleware(BaseHTTPMiddleware):
    """#691：读 X-Request-ID 进 RuntimeContext，回显响应头。无则生成。

    进出均走同一 contextvar（RuntimeContext.request_id），与后续
    bind_runtime_context 合并；响应头始终回显（前端 transport.ts 也注入，
    现在服务端正式消费并关联日志）。
    """

    _MAX_REQUEST_ID_LENGTH = 128
    _REQUEST_ID_PATTERN = re.compile(
        rf"[A-Za-z0-9._:-]{{1,{_MAX_REQUEST_ID_LENGTH}}}"
    )

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        try:
            from app.lib.runtime.context import bind_runtime_context, new_request_id
        except Exception:  # noqa: BLE001
            return await call_next(request)
        incoming = request.headers.get("x-request-id")
        candidate = incoming.strip() if isinstance(incoming, str) else ""
        req_id = (
            candidate
            if self._REQUEST_ID_PATTERN.fullmatch(candidate)
            else new_request_id()
        )
        # 合并进 RuntimeContext，并保留 session_id（若已有，如 WebSocket）
        with bind_runtime_context(request_id=req_id):
            response = await call_next(request)
            # 回显（CORS 已 expose，跨域前端可读）
            try:
                response.headers["X-Request-ID"] = req_id
            except Exception:  # noqa: BLE001
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            return response


# Rate limiting middleware (Redis with in-memory fallback)
class RateLimitMiddleware(BaseHTTPMiddleware):
    RATE_LIMIT_EXEMPT_PATHS = frozenset({"/healthz", "/api/v1/health/live"})
    DATA_PREFIXES = ("/api/v1/layers/data/", "/api/v1/local-data/")
    #: 429 文案与 _STATUS_DEFAULT_MESSAGE[429] 一致（app/core/exception.py）
    RATE_LIMIT_MESSAGE = "请求过于频繁，请稍后再试"

    def __init__(self, app, max_requests: int = 240, window_seconds: int = 60):
        super().__init__(app)
        self.max_requests = max_requests
        self.window = window_seconds

    async def dispatch(self, request: Request, call_next):
        # F-SEC-04：不再豁免 /openapi.json（生产已关闭该端点；非生产也应计入限流）。
        if request.url.path.startswith(("/docs", "/redoc")):
            return await call_next(request)

        path = request.url.path
        if path in self.RATE_LIMIT_EXEMPT_PATHS:
            return await call_next(request)

        # SEC-F4: behind nginx, request.client.host is the proxy IP — one
        # shared bucket for the whole platform. Use the forwarded real IP.
        from app.core.client_ip import client_ip_from

        client_ip = client_ip_from(request)
        limiter = await get_rate_limiter()
        # #2388 M5：未认证 CPU preview/validate 面独立更严桶（与 data 面分桶）。
        from app.core.cpu_surface_limits import (
            CPU_SURFACE_MAX_REQUESTS,
            is_cpu_surface_path,
        )
        if is_cpu_surface_path(path):
            bucket = f"rate_limit:cpu:{client_ip}"
            budget = min(self.max_requests, CPU_SURFACE_MAX_REQUESTS)
        elif path.startswith(self.DATA_PREFIXES):
            bucket = f"rate_limit:data:{client_ip}"
            budget = max(480, self.max_requests)
        else:
            bucket = f"rate_limit:general:{client_ip}"
            budget = self.max_requests
        allowed = await limiter.is_allowed(bucket, budget, self.window)
        if not allowed:
            # ADR-0138「根治双信封」（#1741）：路由内 HTTPException(429) 走
            # 统一错误信封，中间件这条路径原先绕过异常处理链直接回 legacy
            # 单体 {"detail"}，客户端需双轨解析。改为复用异常响应的序列化
            # 函数（unified_error_envelope + classify_exception，与路由内
            # 429 逐字段一致：code=RATE_LIMITED / category=resource_exhausted
            # / retryable=true）；v2 面与显式 x-error-envelope: detail 请求
            # 仍可回退旧体（wants_legacy_envelope）。
            # P3-3 移交收口（12-15 波）：拒绝必须可归因 —— 模糊/压测面收到
            # 429 时可从结构化头（桶面别）对应到服务端日志；日志以结构化
            # extra 带桶标识与 retry_after（JSON 聚合面可直接查询）。响应头
            # 只回显桶面别（cpu|data|general）：完整桶含 client_ip（可能来自
            # 可信代理按拓扑转发的头），不回显进响应头。
            logger.warning(
                "[RateLimit] denied: %s", bucket,
                extra={"rate_limit_bucket": bucket, "retry_after": self.window,
                       "rate_limit_path": path},
            )
            _rl_exc = HTTPException(status_code=429, detail=self.RATE_LIMIT_MESSAGE)
            # #1694 API-05：429 必须带 Retry-After —— 与路由内背压 429
            # （geocompute.py ClusterBackpressureError → Retry-After: 5）契约
            # 一致；缺头部时客户端只能盲重试，把限流窗口打成二次风暴。
            # 值 = 限流窗口秒数（本中间件 window_seconds，默认 60）。
            _rl_headers = {
                "Retry-After": str(self.window),
                "X-RateLimit-Bucket": bucket.split(":", 2)[1],
            }
            if wants_legacy_envelope(request):
                return JSONResponse(
                    status_code=429,
                    content={"detail": _rl_exc.detail},
                    headers=_rl_headers,
                )
            envelope = unified_error_envelope(
                429, _rl_exc.detail, request=request, exc=_rl_exc
            )
            return JSONResponse(
                status_code=429, content=envelope, headers=_rl_headers
            )

        return await call_next(request)


app.add_middleware(RateLimitMiddleware, max_requests=240, window_seconds=60)

# V9 契约基石（ADR-0138）：HTTP 幂等 —— 只对携带 Idempotency-Key 的 JSON POST
# 生效（重放首次响应 24h / SET NX 单飞 / Redis 故障 fail-open）。
app.add_middleware(IdempotencyMiddleware)

# #1648：全局请求体大小守卫（与 nginx client_max_body_size 100M 对齐的
# 应用层兜底 choke point，超限 413 早拒、不整 body 读入）。注册位置：
# IdempotencyMiddleware 之后 = 其外侧（先于 50MB 体缓冲生效），CORS 之前
# = 其内侧（413 响应带 CORS 头，浏览器可读）；RateLimit 外侧（边缘早拒
# 不消耗限流预算）。add_middleware 反序 → 后注册 = 更外层。
from app.core.body_limit import BodySizeLimitMiddleware  # noqa: E402
app.add_middleware(BodySizeLimitMiddleware)

# v1 弃用头 + 使用量打点（ADR-0138 / P7）：v1 响应带 Deprecation/Sunset，
# 计数器为未来下线决策提供数据（不下线任何 v1 端点）。
api_version_requests = Counter(
    "webgis_api_version_requests_total",
    "API requests by version (v1/v2)",
    ["version"],
)


class ApiVersionDeprecationMiddleware(BaseHTTPMiddleware):
    """v1 响应补 Deprecation/Sunset 头；v1/v2 打点。纯响应头改写，零语义变化。"""

    async def dispatch(self, request, call_next):
        path = request.url.path
        version = "v2" if path.startswith("/api/v2") else (
            "v1" if path.startswith("/api/v1") else "other"
        )
        response = await call_next(request)
        if version in ("v1", "v2"):
            try:
                api_version_requests.labels(version=version).inc()
            except Exception:  # noqa: BLE001 — 打点失败不影响响应
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        if version == "v1":
            response.headers["Deprecation"] = "true"
            response.headers["Sunset"] = V1_SUNSET_DATE
            response.headers["Link"] = (
                '</api/v2>; rel="successor-version"'
            )
        return response


app.add_middleware(ApiVersionDeprecationMiddleware)

# ADR-0144 P6：Accept-Language 协商（请求侧 contextvar + 响应侧错误信封
# message 本地化；结构化字段与成功响应零触碰）。详见 app/core/i18n.py。
from app.core.i18n import AcceptLanguageMiddleware as _AcceptLanguageMiddleware  # noqa: E402
app.add_middleware(_AcceptLanguageMiddleware)
# CORS
# THREAT MODEL: CORS_ORIGINS=["*"] + allow_credentials=True causes the middleware
# to echo the request Origin header back as Access-Control-Allow-Origin. Any site
# can therefore initiate credentialed requests against this API. This is
# accepted because:
#   1. The API is deployed behind a trusted gateway / not publicly exposed, OR
#   2. Auth-protected endpoints rely on non-cookie credentials (Authorization
#      header bearer tokens) which browsers do NOT auto-attach cross-origin.
# If either assumption changes (cookie auth introduced, public deployment),
# tighten CORS_ORIGINS to an explicit allow-list before shipping.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    # audit #1557：与 lifespan 的 cors-audit 守卫共用常量——本开关翻转时
    # 守卫触发条件同步翻转（见 _CORS_ALLOW_CREDENTIALS 定义处注释）。
    allow_credentials=_CORS_ALLOW_CREDENTIALS,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    # X-Session-Token: the anonymous session owner_token credential
    # (SEC-08). apiFetch sends it today, and MapLibre tile requests
    # (transformRequest, #514) attach it too — the header must be
    # preflight-legal for cross-origin dev setups.
    # X-Request-ID: transport.ts injects this on every request. Missing it from
    # allow_headers makes the browser OPTIONS preflight 400 ("Disallowed CORS
    # headers") and the chat UI surfaces TypeError "Failed to fetch".
    # Last-Event-ID: DUP-1 SSE resume header on chat stream reconnects.
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "X-Session-Token",
        "X-Request-ID",
        "Last-Event-ID",
        # Quality V3 W10：W3C trace 关联头（跨进程 trace 贯穿；浏览器
        # tracer/前端读取响应中的 X-Trace-ID 需 expose）
        "traceparent",
        "tracestate",
    ],
    # Retry-After / X-RateLimit-Bucket：429 限流拒绝（RateLimitMiddleware 与
    # 路由内背压）都带这两个结构化头，浏览器脚本必须能读到才能归因并按窗口
    # 退避（12-15 P1 波遗留项 P3-3 移交收口；属 API 可见面变更，已按契约流程
    # 复核——expose_headers 不进 OpenAPI schema，快照零漂移）。
    expose_headers=["X-Request-ID", "X-Trace-ID", "Retry-After", "X-RateLimit-Bucket"],
)
# #691：X-Request-ID 关联与回显。add_middleware 是反序（最后注册最先执行），
# 故该 middleware 必须在 CORS 之后注册才能成为最外层——即使 CORS 直接处理
# OPTIONS 预检返回，也能回显 X-Request-ID。
app.add_middleware(RequestCorrelationMiddleware)

# Quality V3 W10（Epic 10）：W3C traceparent 关联。纯 ASGI 中间件，
# http + websocket 全 scope 覆盖（chat WS 主链路的 trace 绑定点）；
# add_middleware 反序 → 最后注册 = 最外层，先于 X-Request-ID 绑定执行，
# 后续 bind_runtime_context 合并保留 trace 字段。
# R1-NIT：fail-fast（模块存在性由结构闸锁定，静默禁用 = 关联链路静默断裂）
from app.lib.observability.trace_context import TraceContextMiddleware
app.add_middleware(TraceContextMiddleware)

# Platform V4（ADR-0131 D4）：in-flight 请求计数（drain 可观测性）。
# 纯 ASGI 中间件，http + websocket 全 scope；add_middleware 反序 → 本中间件
# 在 trace 之外层（先于 trace 绑定计数）——计数语义 = 「进入应用栈的全部
# http/ws 请求」，shutdown 时归零即排空完成（review R1-m8）。
from app.lib.observability.metrics import InflightGaugeMiddleware
app.add_middleware(InflightGaugeMiddleware)

# F292：桌面 real 模式本地令牌模式启用 loopback Host / Origin 门禁
# （默认空令牌 = 普通部署/开发完全不启用，零行为变化）。
if getattr(settings, "DESKTOP_LOCAL_TOKEN", ""):
    from app.core.desktop_local_guard import DesktopLocalGuardMiddleware
    app.add_middleware(DesktopLocalGuardMiddleware)

app.include_router(auth_routes.router, prefix="/api/v1", tags=["认证"])
app.include_router(health.router, prefix="/api/v1", tags=["健康检查"])
# Platform V4（ADR-0131 D7）：构建身份端点（公开、极简）。
from app.api.routes import version as version_routes  # noqa: E402

app.include_router(version_routes.router, prefix="/api/v1", tags=["系统"])
app.include_router(layer.router, prefix="/api/v1", tags=["图层管理"])
# G20：持久化数值栅格表达工作台（独立 router，layer.py 零修改）
from app.api.routes import raster_authoring as raster_authoring_routes  # noqa: E402
app.include_router(raster_authoring_routes.router, prefix="/api/v1", tags=["栅格表达工作台"])
# G33：矢量专题表达作者工作台（独立 router；对齐 raster_authoring 先例）
from app.api.routes import thematic_authoring as thematic_authoring_routes  # noqa: E402
app.include_router(thematic_authoring_routes.router, prefix="/api/v1", tags=["专题表达工作台"])
from app.api.routes import data_join_authoring as data_join_authoring_routes  # noqa: E402
app.include_router(data_join_authoring_routes.router, prefix="/api/v1", tags=["数据关联工作台 G38"])
# 多源实体融合工作台（独立 router；UI 与 Pi 共用 data_fusion_authoring.service）
from app.api.routes import data_fusion_authoring as data_fusion_authoring_routes  # noqa: E402
app.include_router(data_fusion_authoring_routes.router, prefix="/api/v1", tags=["多源实体融合工作台"])
from app.api.routes import analysis_rerun as analysis_rerun_routes  # noqa: E402
app.include_router(analysis_rerun_routes.router, prefix="/api/v1", tags=["交互式分析重算"])
# 任务数据供给工作台（GOAL-20261126-02；UI 与 Pi 工具共用 task_data_supply service）
app.include_router(task_data_supply_routes.router, prefix="/api/v1", tags=["任务数据供给工作台"])
from app.api.routes import coordinate_operations as coordinate_operations_routes  # noqa: E402
app.include_router(coordinate_operations_routes.router, prefix="/api/v1", tags=["坐标操作工作台 G45"])
from app.api.routes import cartographic_assets as cartographic_assets_routes  # noqa: E402
app.include_router(cartographic_assets_routes.router, prefix="/api/v1", tags=["制图符号资产工作台（G40）"])
# G42：有界目标补全执行（goal repair 预览/启动/状态/取消；UI 与 Pi 共用同一 service）
from app.api.routes import goal_repair as goal_repair_routes  # noqa: E402
app.include_router(goal_repair_routes.router, prefix="/api/v1", tags=["目标补全（G42）"])
# G34：专业纸面版式与图册编排工作台（独立 router；UI 与 Pi 共用 service）
from app.api.routes import print_layout as print_layout_routes  # noqa: E402
app.include_router(print_layout_routes.router, prefix="/api/v1", tags=["纸面版式工作台"])
# G41：双变量与可靠性表达作者工作台（独立 router；UI 与 Pi 共用同一 service）
from app.api.routes import bivariate_reliability_authoring as g41_routes  # noqa: E402
app.include_router(g41_routes.router, prefix="/api/v1", tags=["双变量与可靠性作者工作台"])
# G46：多图联合筛选与持久探索视图（独立 router；UI 与 Pi 共用同一 service）
from app.api.routes import linked_exploration as linked_exploration_routes  # noqa: E402
app.include_router(linked_exploration_routes.router, prefix="/api/v1", tags=["联合探索 G46"])
# G47：Dorling 圆面积 cartogram 作者工作台（独立 router；UI 与 Pi 共用同一 service）
from app.api.routes import cartogram_authoring as g47_routes  # noqa: E402
app.include_router(g47_routes.router, prefix="/api/v1", tags=["Dorling 圆面积 cartogram 工作台"])
# GOAL-20261126-04：地理锚定统计图符工作台（独立 router；UI 与 Pi 共用同一 service）
from app.api.routes import diagram_symbols as diagram_symbol_routes  # noqa: E402
app.include_router(diagram_symbol_routes.router, prefix="/api/v1", tags=["地理锚定统计图符工作台"])
# 02 任务：方法实验工作台（独立 router；UI 与 Pi 工具共用同一 service——
# compile/run/evaluate/adopt 全链零分叉）
from app.api.routes import method_experiment as method_experiment_routes  # noqa: E402
app.include_router(method_experiment_routes.router, prefix="/api/v1", tags=["方法实验工作台"])
# 统计支撑转换工作台（inspect/plan/execute/compare；UI 与 Pi 工具共用同一 service）
from app.api.routes import support_transform as support_transform_routes  # noqa: E402
app.include_router(support_transform_routes.router, prefix="/api/v1", tags=["统计支撑转换工作台"])
# 制图设计规范（goal-carto-design-series WP1；UI 与 Pi 共用同一 service/存储权威）
from app.api.routes import design_specs as design_specs_routes  # noqa: E402
app.include_router(design_specs_routes.router, prefix="/api/v1", tags=["制图设计规范"])
# 系列地图作者计划与一致性（goal-carto-design-series WP3；同一权威）
from app.api.routes import map_series as map_series_routes  # noqa: E402
app.include_router(map_series_routes.router, prefix="/api/v1", tags=["系列地图计划"])
# 系列出版生产（同一 goal WP5；durable job 提交/查询 —— UI 与 Pi 共用 service）
from app.api.routes import series_production as series_production_routes  # noqa: E402
app.include_router(series_production_routes.router, prefix="/api/v1", tags=["系列出版生产"])
app.include_router(report.router, prefix="/api/v1", tags=["报告生成"])
app.include_router(chat.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(mapspec_mutations.router, prefix="/api/v1", tags=["AI对话"])
from app.api.routes import session_fork_views  # noqa: E402  # ADR-0344 分叉族树读面
app.include_router(session_fork_views.router, prefix="/api/v1", tags=["AI对话"])
from app.api.routes import flow_product as flow_product_routes  # noqa: E402
app.include_router(flow_product_routes.router, prefix="/api/v1", tags=["AI对话"])
# GOAL-20261127-02：移动对象轨迹/时空事件 UI 入口（与 Pi 工具同链）
from app.api.routes import moving_object as moving_object_routes  # noqa: E402
app.include_router(moving_object_routes.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(interaction_events_routes.router, prefix="/api/v1", tags=["AI对话"])  # ADR-0227 Interaction IR V1
app.include_router(situation_views_routes.router, prefix="/api/v1", tags=["AI对话"])  # ADR-0285 situation/turn-chain 只读视图
app.include_router(view_history_routes.router, prefix="/api/v1", tags=["AI对话"])  # GOAL-20261128-04 视图历史只读投影/锚点/受控恢复
# GOAL-20261129-02 可复用空间查询视图（预览/CRUD/差异/物化/上图；与 Pi 工具同服务面）
from app.api.routes import spatial_query_views as spatial_query_views_routes  # noqa: E402
app.include_router(spatial_query_views_routes.router, prefix="/api/v1", tags=["AI对话"])
# G05：情境化多方案候选工作台（scenario_harness 只读/采纳面 —— 与 Pi 工具同链）
from app.api.routes import scenario_harness as scenario_harness_routes  # noqa: E402
app.include_router(scenario_harness_routes.router, prefix="/api/v1", tags=["AI对话"])
# GOAL-20261201-06：情境化多地图对比（候选只读预览 / 受约束 ref / 场景同步 —— 与 Pi 工具同链）
from app.api.routes import map_comparison as map_comparison_routes  # noqa: E402
app.include_router(map_comparison_routes.router, prefix="/api/v1", tags=["AI对话"])
# GOAL-20261201-06：比较场景同步 / 命名现场 / 历史只读投影（与 Pi 工具同链）
from app.api.routes import map_comparison_scene as map_comparison_scene_routes  # noqa: E402
app.include_router(map_comparison_scene_routes.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(feature_edits_routes.router, prefix="/api/v1", tags=["AI对话"])  # /goal 03 feature editing
# G32：持久要素变更提案与冲突审阅（agent 起草 / owner 审阅批准 / 真实提交桥）。
from app.api.routes import feature_proposals as feature_proposals_routes  # noqa: E402
app.include_router(feature_proposals_routes.router, prefix="/api/v1", tags=["AI对话"])
# G44：业务字段合同（owner 声明/完整评估/激活/退役；结构化录入经 feature-edits 同链）。
from app.api.routes import field_contracts as field_contracts_routes  # noqa: E402
app.include_router(field_contracts_routes.router, prefix="/api/v1", tags=["AI对话"])
# ADR-0278（Track A）：地图表现层操作事务（回执环/owner 受控提交）+ 最终显示确认 human seam。
app.include_router(map_operations_routes.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(display_confirmation_routes.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(review_proposals.router, prefix="/api/v1", tags=["审查会签"])
# F15（ADR-0263）：user-approved visual repair + 截图 ref-only 通道。
app.include_router(visual_repairs.router, prefix="/api/v1", tags=["AI对话"])
# GOAL-20261128-03：证据绑定的成图验收投影/预检/产物实测（只读面）。
app.include_router(cartography_acceptance.router, prefix="/api/v1", tags=["AI对话"])
# ADR-0350：评估证据阶梯与规则视觉逐项证据（只读，session owner/scoped）。
app.include_router(eval_evidence_routes.router, prefix="/api/v1", tags=["评估证据"])
# G36（ADR-0291）：视觉上下文证据受权入口（当前图/局部/参考图 → Pi 原生 images）。
app.include_router(visual_context.router, prefix="/api/v1", tags=["AI对话"])
app.include_router(workflow_resume_routes.router, prefix="/api/v1", tags=["AI对话"])
# ADR-0097: 显式分析图 — SessionPlan/MapSpec/证据的只读派生投影端点。
app.include_router(analysis_graph_routes.router, prefix="/api/v1", tags=["Agent Workbench"])
app.include_router(map.router, prefix="/api/v1", tags=["地图管理"])
# ADR-0052: 统一任务中心必须先注册 —— task.router 的 GET /tasks/{task_id}
# 会把字面量 "jobs" 当成 task_id 匹配掉。
app.include_router(jobs_routes.router, prefix="/api/v1", tags=["任务管理"])
# G30：可执行技能作业工作台（目录/prepare/start/运行回看/预设）。
app.include_router(skill_job_routes.router, prefix="/api/v1", tags=["技能作业"])
app.include_router(atlas_jobs_routes.router, prefix="/api/v1", tags=["地图制图"])
app.include_router(atlas_jobs_routes.templates_router, prefix="/api/v1", tags=["地图制图"])  # ADR-0336 WP1 图集模板
# v5 治理面（ADR-0338/0341，自 atlas_jobs 拆出）：同前缀独立 include 行；
# 顺序保持 atlas_jobs → atlas_jobs_v5（路由匹配次序与拆分前一致）。
app.include_router(atlas_jobs_v5_routes.router, prefix="/api/v1", tags=["地图制图"])
app.include_router(atlas_jobs_v5_routes.templates_router, prefix="/api/v1", tags=["地图制图"])
# GOAL-20261130-05（ADR-0313）：有界参数批次生产（plan 零写/submit 幂等/child 分页）
from app.api.routes import batch_runs as batch_runs_routes  # noqa: E402
app.include_router(batch_runs_routes.router, prefix="/api/v1", tags=["批量生产"])
from app.api.routes import local_yearbook as local_yearbook_routes  # noqa: E402  # GOAL-20261212-P3 年鉴工作台（ADR-0340）
app.include_router(local_yearbook_routes.router, prefix="/api/v1", tags=["年鉴工作台"])
from app.api.routes import python_exec as python_exec_routes  # noqa: E402  # GOAL-20261215-P3 Python 执行工作台（ADR-0345）
app.include_router(python_exec_routes.router, prefix="/api/v1", tags=["Python 执行工作台"])
# 04 线（GOAL-20261127-04）：交互式只读地图发布（作者面 UI/Pi 共用 service；
# 读者面匿名 + share_code + 限流 —— 本产品唯一新增只读读者入口）
from app.api.routes import publications as publication_routes  # noqa: E402
app.include_router(publication_routes.router, prefix="/api/v1", tags=["只读地图发布"])
app.include_router(task.router, prefix="/api/v1", tags=["任务管理"])
app.include_router(upload.router, prefix="/api/v1", tags=["数据上传"])
app.include_router(data_preparation_routes.router, prefix="/api/v1", tags=["数据准备"])
app.include_router(data_import_routes.router, prefix="/api/v1", tags=["数据导入工作台"])
app.include_router(field_compute_routes.router, prefix="/api/v1", tags=["字段计算"])
app.include_router(raster_sampling_routes.router, prefix="/api/v1", tags=["栅格采样"])
app.include_router(survey_sampling_routes.router, prefix="/api/v1", tags=["抽样调查"])  # GOAL-20261127-03
app.include_router(georeferencing_routes.router, prefix="/api/v1", tags=["控制点影像配准 (G48)"])
app.include_router(knowledge.router, prefix="/api/v1", tags=["知识库管理"])
app.include_router(ws.router, prefix="/api/v1", tags=["WebSocket"])
app.include_router(ws_collab.router, prefix="/api/v1", tags=["WebSocket 协作"])
app.include_router(config.router, prefix="/api/v1", tags=["系统配置"])
app.include_router(explorer.router, prefix="/api/v1", tags=["探索引擎"])
app.include_router(templates.router, prefix="/api/v1", tags=["地图制图模板"])
app.include_router(raster_routes.router, prefix="/api/v1", tags=["栅格图层"])
app.include_router(project_routes.router, prefix="/api/v1", tags=["项目工作区"])
# ADR-0332 WP5：项目级用量汇总（宿主 turn + 带外 + Pi 投影合流口径，只读投影）。
from app.api.routes import project_usage as project_usage_routes  # noqa: E402
app.include_router(project_usage_routes.router, prefix="/api/v1", tags=["项目工作区"])
# V9 data-lifecycle（ADR-0140）：质量规则引擎（P1）/ 统一生命周期策略（P3）。
app.include_router(data_quality_routes.router, prefix="/api/v1", tags=["数据质量 V9"])
# GOAL-20261201-02：会话级统一数据就绪投影（UI 与 Agent 工具同源同口径）。
from app.api.routes import dataset_readiness as dataset_readiness_routes  # noqa: E402

app.include_router(dataset_readiness_routes.router, prefix="/api/v1", tags=["数据就绪"])
# ADR-0352 WP5：公开数据源健康与缓存统计只读观测面（#2462 状态的前端证据）。
from app.api.routes import public_source_status as public_source_status_routes  # noqa: E402

app.include_router(public_source_status_routes.router, prefix="/api/v1", tags=["公开数据源健康"])
app.include_router(data_lifecycle_routes.router, prefix="/api/v1", tags=["数据生命周期 V9"])
app.include_router(template_versions_routes.router, prefix="/api/v1", tags=["地图制图模板 V9（版本化）"])
app.include_router(composition_template_assets_routes.router, prefix="/api/v1", tags=["组合模板资产（G04）"])
app.include_router(data_fabric.router, prefix="/api/v1", tags=["Data Fabric / 数据织网"])
app.include_router(data_delivery_routes.router, prefix="/api/v1", tags=["Data Delivery / 数据交付"])  # G18
app.include_router(selection_handles_routes.router, prefix="/api/v1", tags=["图层数据"])  # G24 权威选择集句柄
app.include_router(topology_workbench_routes.router, prefix="/api/v1", tags=["跨图层拓扑工作台 G31"])
app.include_router(lakehouse_routes.router, prefix="/api/v1", tags=["Lakehouse / 空间数据湖仓"])
app.include_router(lakehouse_datasets_routes.router, prefix="/api/v1", tags=["Lakehouse / 数据集版本（V8）"])
app.include_router(cube_window_routes.router, prefix="/api/v1", tags=["Cube 活窗口（GOAL-20261129-05）"])
app.include_router(extensions_marketplace_routes.router, prefix="/api/v1", tags=["Extension Marketplace / 扩展市场（只读）"])
app.include_router(geocompute_routes.router, prefix="/api/v1", tags=["GeoCompute / 执行平面"])
app.include_router(workflow_runtime_routes.router, prefix="/api/v1", tags=["Workflow Runtime V5"])
app.include_router(workflow_compiler_routes.router, prefix="/api/v1", tags=["Workflow Compiler（会话轨迹 → 工作流草稿）"])  # ADR-0317
from app.api.routes import workflow_compare as workflow_compare_routes  # noqa: E402
from app.api.routes import workflow_templates as workflow_templates_routes  # noqa: E402
from app.api.routes import workflow_schedules as workflow_schedules_routes  # noqa: E402
from app.api.routes import workflow_hooks as workflow_hooks_routes  # noqa: E402
from app.api.routes import workflow_portable as workflow_portable_routes  # noqa: E402
from app.api.routes import workflow_run_recovery as workflow_run_recovery_routes  # noqa: E402
app.include_router(workflow_compare_routes.router, prefix="/api/v1", tags=["Workflow Run Compare"])  # ADR-0324
app.include_router(workflow_templates_routes.router, prefix="/api/v1", tags=["Workflow Templates"])  # ADR-0324
app.include_router(workflow_schedules_routes.router, prefix="/api/v1", tags=["Workflow Schedules"])  # ADR-0331
from app.api.routes import workflow_notifications as workflow_notifications_routes  # noqa: E402  # ADR-0341 WP5 通知事件总线
app.include_router(workflow_notifications_routes.router, prefix="/api/v1", tags=["Workflow Notifications"])  # ADR-0341
from app.api.routes import notification_subscriptions as notification_subscriptions_routes  # noqa: E402  # ADR-0356 通知出站订阅
app.include_router(notification_subscriptions_routes.router, prefix="/api/v1", tags=["Notification Subscriptions"])  # ADR-0356
app.include_router(workflow_hooks_routes.router, prefix="/api/v1", tags=["Workflow Webhooks"])  # ADR-0331（管理面）
app.include_router(workflow_hooks_routes.public_router, prefix="/api/v1", tags=["Workflow Webhooks"])  # ADR-0331（免登录触发面）
app.include_router(workflow_portable_routes.router, prefix="/api/v1", tags=["Workflow Portable"])  # ADR-0336 WP8 工作流包导入导出
# resume 端点自 project.py 拆出（god-module 棘轮）；沿用原 Project Workspace
# 双标签，OpenAPI 标签/operationId 与拆前一致。
app.include_router(workflow_run_recovery_routes.resume_router, prefix="/api/v1", tags=["项目工作区", "Project Workspace"])
app.include_router(workflow_run_recovery_routes.router, prefix="/api/v1", tags=["Workflow Run Recovery"])  # ADR-0334 WP5
app.include_router(model_authoring_routes.router, prefix="/api/v1", tags=["Model Authoring / 模型构建器"])
app.include_router(mission_runtime_routes.router, prefix="/api/v1", tags=["Mission Runtime"])
app.include_router(project_runtime_routes.router, prefix="/api/v1", tags=["Project Runtime"])  # ADR-0226
app.include_router(project_data_refresh_routes.router, prefix="/api/v1", tags=["Project Data Refresh (G10)"])
app.include_router(project_knowledge_routes.router, prefix="/api/v1", tags=["Project Knowledge"])
app.include_router(geoai_routes.router, prefix="/api/v1", tags=["GeoAI"])
# Agent Ops Cockpit：只读投影面（无写端点；operator 动作沿用 mission-runtime 路由）
app.include_router(cockpit_routes.router, prefix="/api/v1", tags=["Agent Ops Cockpit"])
app.include_router(local_data.router, prefix="/api/v1/local-data", tags=["本地地理数据"])
app.include_router(metrics.router, prefix="/api/v1", tags=["性能遥测"])
# V9 安全管理面（ADR-0139 P5/P7：org 配额配置 + 审计查询；admin scope 双守卫）
from app.api.routes import security_admin as security_admin_routes  # noqa: E402

app.include_router(security_admin_routes.router, prefix="/api/v1", tags=["Security Admin (V9)"])
# 自主 StoryMap 叙事编排（ADR-0196）：编译 + 离线导出
from app.api.routes import storymap as storymap_routes  # noqa: E402

app.include_router(storymap_routes.router, prefix="/api/v1", tags=["StoryMap"])
# G11 证据化地图简报（ADR-0298）：草稿/编辑/预检/冻结/私有分享
from app.api.routes import brief as brief_routes  # noqa: E402

app.include_router(brief_routes.router, prefix="/api/v1", tags=["MapBrief"])

# 色带与分级编辑器（ADR-0346 WP3）—— classify/validate/preview/templates。
from app.api.routes import ramp_editor as ramp_editor_routes  # noqa: E402

app.include_router(ramp_editor_routes.router, prefix="/api/v1", tags=["Ramp Editor"])
# 05 线工程包交换与可移植复现（inspect/plan/export 双入口挂载 + 导入面）
from app.api.routes import project_exchange as project_exchange_routes  # noqa: E402

app.include_router(project_exchange_routes.router, prefix="/api/v1", tags=["Project Exchange / 工程包交换"])
app.include_router(project_exchange_routes.exchange_sub, prefix="/api/v1", tags=["Project Exchange / 工程包交换"])
# GOAL-20261130-02：生成文件目录 v2（分页/过滤/detail/票据/批量收取；
# 与 #2289 旧端点并行，旧契约字节不变）。
from app.api.routes import generated_files as generated_files_routes  # noqa: E402

app.include_router(generated_files_routes.router, prefix="/api/v1", tags=["生成文件目录 (GOAL-20261130-02)"])
app.include_router(pi_tools.router, tags=["PI工具"])
app.include_router(pi_interactions_routes.router, prefix="/api/v1", tags=["AI对话"])  # G29 运行中交互用户面
app.include_router(pi_interactions_routes.pi_router, tags=["PI工具"])  # G29 扩展回调面（bridge secret）
# Spatial Event Control Plane + Mission Portfolio（只读投影；additive）。
app.include_router(spatial_events_routes.router, prefix="/api/v1", tags=["Spatial Events"])
app.include_router(turn_journal_routes.router, prefix="/api/v1", tags=["Harness Turn Journal"])  # H04 ADR-0268（只读诊断）
app.include_router(portfolio_routes.router, prefix="/api/v1", tags=["Mission Portfolio"])

# ── API v2（V9 契约基石，ADR-0138 / P7）─────────────────────────────
# v2 = 同一 router 的示范复用挂载（lakehouse / geocompute /
# workflow-runtime），默认新错误信封 + 统一分页语义；v1 不受影响。
app.include_router(build_v2_router(), tags=["API v2"])

# 静态文件服务 — 用 FastAPI 路由替代原 StaticFiles mount（A4 修复）：
# 路径强校验 + 可选 HMAC 签名 + 访问日志 + JWT 鉴权或公共白名单。
if not os.path.exists(settings.DATA_DIR):
    os.makedirs(settings.DATA_DIR, exist_ok=True)
app.include_router(static_routes.router, prefix="/api/v1", tags=["静态文件"])

# G35：时序地图动画媒体交付（能力/计划/提交/查询/取消/成果）。
app.include_router(temporal_media_routes.router, prefix="/api/v1",
                   tags=["时序媒体交付 (G35)"])

# F-SEC-01/F-18：按 docs/dev/endpoint-scope-matrix.csv 安装声明式写 scope
# 中间件，使 viewer 无法调用 projects/gis/lakehouse/jobs/mission/workflow
# 等写面。须在全部 include_router 之后执行。
from app.core.scopes import apply_declared_write_scopes

apply_declared_write_scopes(app)
