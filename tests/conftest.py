import gc
import os

# 测试套件环境基线（#663-B）：把 .env.example 全部键 setdefault 预占与
# Settings 默认等价的安全值 —— 完整性由 tests/unit/test_env_hygiene.py 锁定。
#   - CI 各 lane 在 pytest 启动前显式导出的变量不受 setdefault 影响
#     （real-services lane 的 REDIS_URL/DATABASE_URL、主 lane 的 env 原样生效）；
#   - 注意 setdefault 不覆盖已导出的值：本地 shell 导出的真实 key / Redis
#     仍会生效。DATABASE_URL 例外（TC-10）：下方强制改写为每个 xdist worker
#     独享的临时 SQLite 文件，绝不读写开发者的 ./data/webgis.db；只有显式
#     TEST_DATABASE_URL（或 REAL_SERVICES=1 lane 的 Postgres DATABASE_URL）
#     才能让套件连接其他数据库；
#   - HTTP_PROXY/HTTPS_PROXY 是唯二不钉的键：空串在 httpx/requests 语义里
#     不等于"未设置"，钉 "" 反而改变网络行为。
#
# 历史注记：CELERY_* 钉扎最初是防 import app.main 执行 load_dotenv() 把
# .env 的 CELERY_BROKER_URL/CELERY_RESULT_BACKEND 注进 os.environ（Celery
# conf 的 property 每次访问先读环境变量，eager 测试进程会去连 localhost
# 的 Redis 并失败）。#663-A 把 env 加载上移到启动器后，import app 代码不再
# 改写 os.environ（tests/unit/test_env_hygiene.py 的 import 纯净测试锁死），
# 钉扎继续对 shell 环境生效。
_ENV_BASELINE = {
    "DEBUG": "false",
    "ENV": "development",
    "JWT_SECRET_KEY": "test-secret-key-not-for-production",
    "DATABASE_URL": "sqlite:///./data/webgis.db",
    "DB_PASSWORD": "",
    "REDIS_PASSWORD": "",
    "LLM_BASE_URL": "https://api.stepfun.com/step_plan/v1",
    "LLM_API_KEY": "your-api-key-here",
    "LLM_MODEL": "step-3.7-flash",
    "TIANDITU_TOKEN": "",
    "AMAP_API_KEY": "",
    "AMAP_JS_KEY": "",
    "AMAP_JS_SECURITY_KEY": "",
    "BAIDU_MAP_AK": "",
    "BAIDU_QIANFAN_TOKEN": "",
    "SENTINELHUB_CLIENT_ID": "",
    "SENTINELHUB_CLIENT_SECRET": "",
    "NASA_EARTHDATA_USERNAME": "",
    "NASA_EARTHDATA_PASSWORD": "",
    "OPENTOPOGRAPHY_API_KEY": "",
    # 等于 Settings 默认（redis://localhost:16379/0）。USE_REDIS=false 钉扎
    # 保证主消费者（session_data）走内存实现；懒连接消费者都有有界超时。
    "REDIS_URL": "redis://localhost:16379/0",
    # 强于 Settings 默认的离线钉扎（历史遗留，见上方注记）：eager + memory。
    "CELERY_BROKER_URL": "memory://",
    "CELERY_RESULT_BACKEND": "cache+memory://",
    "USE_REDIS": "false",
    "WEBGIS_DEV_MOUNT": "",
    "AUTH_DISABLED": "false",
    "ALLOW_RUNTIME_SKILL_UPLOAD": "false",
    # 安全/工作流开关（与 Settings 默认等价；#1346 后新增键的钉扎补登）。
    # 套件内保留 back-compat 演练面；Settings 默认已改为 true（F-SEC-06）。
    "JWT_REJECT_LEGACY_TOKENS": "false",
    # #2388：套件内保留 query-token / optional soft-anon 演练面（与 Settings 默认
    # 可不同；专项测试显式翻转）。
    "OWNER_TOKEN_QUERY_REJECT": "false",
    "OPTIONAL_AUTH_REJECT_INVALID_BEARER": "true",
    "URL_SIGNING_SECRET": "",
    "REVIEW_WORKFLOW_ENABLED": "true",
    "GIS_AWF_PRODUCT_GATE": "true",
    "LOCAL_GEODATA_DIR": "",
    "LOCAL_QUERY_FIRST": "true",
    "RAG_EMBEDDING_OFFLINE": "false",
    # ADR-0202：部署 profile 默认 cloud（行为与 master 一致）——egress 守卫
    # 在测试套件默认不激活；air-gapped 语义由专项测试显式覆盖。
    "DEPLOYMENT_PROFILE": "cloud",
    "NETWORK_EGRESS_MODE": "unrestricted",
    "NETWORK_EGRESS_ALLOW": "",
    "NETWORK_EGRESS_ALLOW_PRIVATE": "true",
    # ADR-0202 扩展面：代码直接读 env，缺省空串 = 不扩展公开主机/可信私网目标。
    "DATA_FABRIC_PUBLIC_HOSTS": "",
    "NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS": "",
    # #1675 可信代理跳数（代码默认 0；套件钉 1 以覆盖「经代理」语义）与 #1673 /metrics
    # Bearer token（Settings 默认空串 = fail-closed 401）的 .env.example 钉扎。
    "TRUSTED_PROXY_HOPS": "1",
    "METRICS_TOKEN": "",
        # E-4/E-9（#895/#900）：.env.example 新登记键的钉扎（与 Settings 默认等价）
        "LLM_PLANNER_MODEL": "",
        "LLM_PROMPT_CACHING_ENABLED": "true",
        "LLM_NO_PROGRESS_THRESHOLD": "3",
        # audit4 #997：采样/超时/预算参数（LLM_TEMPERATURE 空串经 field_validator 映射回 None）
        "LLM_TIMEOUT_S": "120.0",
        "LLM_MAX_TOKENS": "16384",
        "LLM_TEMPERATURE": "",
        "LLM_TITLE_MODEL": "",
        # Settings 默认 None（空串经 field_validator 折回 None = 服务端默认）
        "LLM_CONTEXT_WINDOW": "",
        # AC-01（ADR-0150）：意图证据置信度权重 / 澄清阈值 / 实体服务开关
        "INTENT_CONF_W_TASK": "0.40",
        "INTENT_CONF_W_SLOTS": "0.25",
        "INTENT_CONF_W_ENTITY": "0.20",
        "INTENT_CONF_W_SESSION": "0.15",
        "INTENT_CLARIFY_CONFIDENCE_FLOOR": "0.55",
        "INTENT_ENTITY_SERVICE": "true",
        "MAPBOX_TOKEN": "",
        "BING_MAP_KEY": "",
        "TENCENT_MAP_KEY": "",
        "NOMINATIM_URL": "https://nominatim.openstreetmap.org/search",
        "OVERPASS_API_URL": "https://overpass-api.de/api/interpreter",
        "HEATMAP_MIN_POINTS": "10",
        "CARTO_LOAD_WARN_RATIO": "0.15",
        "CARTO_LOAD_FAIL_RATIO": "0.40",
        "CARTO_LABEL_WARN_RATIO": "0.10",
        "CARTO_LABEL_FAIL_RATIO": "0.25",
        "CARTO_COLOR_SEP_WARN_DELTA_E": "10.0",
        "CARTO_COLOR_SEP_FAIL_DELTA_E": "5.0",
        "CARTO_VISUALVAR_WARN_COUNT": "3",
        "CARTO_VISUALVAR_FAIL_COUNT": "4",
        "CARTO_SVS_AREA_PX": "2.25",
        "CARTO_DRIFT_RELATIVE_THRESHOLD": "0.15",
        "CARTO_DRIFT_NULL_RATIO_THRESHOLD": "0.10",
        "MAP_QUALITY_GATE_MODE": "enforce",
        "MAP_QUALITY_GATE_MAX_FEATURES": "5000",
        # ADR-0159 cartography quality facts store
        "CARTO_METRICS_STORE_ENABLED": "true",
        "CARTO_METRICS_RETENTION_DAYS": "90",
        "CARTO_METRICS_MAX_RUNS": "5000",
        "DATA_FABRIC_QUERY_TIMEOUT": "30.0",
        "DATA_FABRIC_TOTAL_QUERY_TIMEOUT": "120.0",
        "DATA_FABRIC_MAX_PAGES": "200",
        "DATA_FABRIC_MAX_RESPONSE_BYTES": "268435456",
        "DATA_FABRIC_MAX_FEATURES": "50000",
        "DATA_FABRIC_SYNC_CONCURRENCY": "4",
        "DATA_FABRIC_LOCAL_FILE_ROOTS": "",
        "DATA_FABRIC_LOCAL_FILE_MAX_BYTES": "1073741824",
        # #2392 F-DATA-06：与 Settings 默认等价（``auto`` 在 development/test
        # 保留 legacy 全局可见性 —— 沙箱不改变生产语义）。
        "DATA_FABRIC_GLOBAL_OWNER_VISIBILITY": "auto",
        # Data Fabric V7（ADR-0115）：连接池与结果缓存
        "DATA_FABRIC_V7_CONNECTION_MAX_ENTRIES": "1024",
        "DATA_FABRIC_V7_CONNECTION_IDLE_TTL_S": "1800.0",
        "DATA_FABRIC_V7_PROBE_TTL_S": "300.0",
        "DATA_FABRIC_V7_RESULT_CACHE_MAX_ENTRIES": "256",
        "DATA_FABRIC_V7_RESULT_CACHE_MAX_BYTES": "67108864",
        "DATA_FABRIC_V7_RESULT_CACHE_TTL_S": "300.0",
        "DATA_FABRIC_V7_FEEDBACK_MAX_ROWS": "20000",
        # Data Fabric V8（ADR-0132）：引擎熔断 + 结果缓存后端
        "DATA_FABRIC_V8_ENGINE_BREAKER_THRESHOLD": "3",
        "DATA_FABRIC_V8_ENGINE_BREAKER_COOLDOWN_S": "60.0",
        "DATA_FABRIC_V8_RESULT_CACHE_SINGLEFLIGHT_WAIT_S": "10.0",
        "DATA_FABRIC_V8_RESULT_CACHE_BACKEND": "memory",
        "DATA_FABRIC_V8_RESULT_CACHE_REDIS_URL": "",
        "DATA_DIR": "./data",
        "TMP_DIR": "./tmp",
        "PROJECT_ARTIFACT_CONTENT_DIR": "",
        "TOOL_TIMEOUT_S": "300",
        "SESSION_CACHE_SIZE": "200",
        "SESSION_MESSAGE_CAP": "200",
        # G37 会话模型运行配置：与 Settings 默认等价（0 = 不启用预算控制；
        # 目录 extra 空 = 仅基础模型。测试套件不放开额外模型/预算面）。
        "SESSION_MODEL_CATALOG_EXTRA": "",
        "SESSION_MODEL_TOKEN_CAP_MAX": "0",
        "SESSION_MODEL_TOKEN_CAP_DEFAULT": "0",
        # ADR-0119 ModelOps 旋钮（与 app/services/modelops/config.py 默认等价）
        "MODELOPS_REGISTRY_DIR": "",
        "MODELOPS_MAX_LOADED_MODELS": "4",
        "MODELOPS_VRAM_BUDGET_BYTES": "8589934592",
        "MODELOPS_MAX_CONCURRENT_INFERENCES": "2",
        "MODELOPS_INFERENCE_DEADLINE_S": "600",
        "MODELOPS_REUSE_MAX_ENTRIES": "128",
        "MODELOPS_REUSE_MAX_BYTES": "2147483648",
        "MODELOPS_REMOTE_ALLOWLIST": "",
        # V3 §B：子进程 worker 通道默认关闭（钉扎空 = 无 allowlist）。
        "MODELOPS_SUBPROCESS_WORKERS": "",
        "MODELOPS_SUBPROCESS_DEADLINE_S": "120",
        # V3 §D：PostGIS 矢量发布通道默认关闭（GeoJSON 兜底不受影响）。
        "MODELOPS_POSTGIS_DSN": "",
        # V3 §E：warm pool 默认空（无启动常驻加载）。
        "MODELOPS_WARM_POOL": "",
        "MODELOPS_EMBED_CACHE_MAX_ENTRIES": "256",
        "MODELOPS_EMBED_CACHE_MAX_BYTES": "1073741824",
        "MODELOPS_EMBED_CACHE_MAX_ENTRY_BYTES": "67108864",
        "MODELOPS_TEXT_ENCODER": "",
        "RASTER_PROCESSING_MEMORY_MB": "256",
        "RASTER_GDAL_CACHE_MAX_MB": "64",
        "CLEAR_QUIESCE_TIMEOUT_S": "5.0",
        "CANCEL_WAIT_TIMEOUT_S": "5.0",
        "CHAT_MAX_ROUNDS": "60",
        "TURN_TOTAL_TIMEOUT_S": "900",
        # 测试钉 PI_AUTOSTART=false：避免每个 TestClient lifespan 拉起 Node。
        # 关后 /chat fail-closed，不是 ChatEngine 回退开关。
        "PI_AUTOSTART": "false",
        # 测试基线关闭 lifespan 的后台 embedding 预热：run_in_executor 线程
        # 可能落在 per-test fail-fast 守卫窗口外并驻留真实模型，需预热语义的
        # 专项测试自行显式开启（GIS_TOOL_SURFACE_WARMUP=1）。
        "GIS_TOOL_SURFACE_WARMUP": "0",
        # ADR-0349 回合收尾窗口（与 .env.example / Settings 默认等价）。
        "PI_TURN_CLOSING_WINDOW": "1",
        "PI_TURN_CLOSING_WINDOW_SOFT": "0.85",
        "PI_TURN_CLOSING_WINDOW_EXEMPT_MAX": "1",
        # GIS Extension Platform（ADR-0243）——与 Settings 默认等价的
        # 安全值（默认全关；空白名单/黑名单/授权表；空目录）。
        "EXTENSIONS_ENABLED": "false",
        "EXTENSIONS_DIRS": "",
        "EXTENSIONS_ALLOW": "",
        "EXTENSIONS_BLOCK": "",
        "EXTENSIONS_BUILTIN_IDS": "",
        "EXTENSION_PERMISSION_GRANTS": "",
        "EXTENSIONS_ACTIVATE_UNTRUSTED": "false",
        "EXTENSION_FEATURE_FLAGS": "{}",
        "EXTENSION_SETTINGS_JSON": "{}",
        # ADR-0105 V2：与 Settings 默认等价（供应链/隔离配置全部关闭/空）。
        "EXTENSION_SECRETS_JSON": "{}",
        "EXTENSION_NETWORK_ALLOW": "",
        "EXTENSION_ARTIFACT_ROOTS": "",
        "EXTENSION_TRUSTED_PUBLISHERS": "",
        "EXTENSIONS_TRUST_SIGNED": "false",
        "EXTENSIONS_ALLOW_UNSIGNED_DEV": "false",
        "EXTENSIONS_MAX_WORKER_CRASHES": "2",
        # ADR-0109 V3：分发市场、版本钉扎与流式窗口
        "EXTENSION_TRUST_STORE_PATH": "",
        "EXTENSION_REGISTRY_DIR": "",
        "EXTENSIONS_INSTALL_ROOT": "",
        "EXTENSIONS_ISOLATION_BACKEND": "process",
        # carto CP-02：与 Settings 默认等价（untrusted 包必须走 worker）
        "EXTENSIONS_REQUIRE_WORKER_FOR": "untrusted",
        "EXTENSION_VERSION_PIN": "",
        "EXTENSIONS_KEEP_VERSIONS": "3",
        "EXTENSION_STREAM_WINDOW": "16",
        "EXTENSION_MAX_STREAM_EVENTS": "10000",
        # ADR-0201 V4 认证 gate（与 Settings 默认等价：gate 关、evidence 信任
        # 模式、无 strict 密钥）。
        "EXTENSIONS_REQUIRE_CERTIFIED": "false",
        "EXTENSIONS_CERTIFICATION_TRUST": "evidence",
        "EXTENSIONS_CERTIFICATION_KEY": "",
        "STAC_API_URL": "https://earth-search.aws.element84.com/v1",
        # Spatial Lakehouse V6（ADR-0249）：对象存储后端选择（默认 filesystem
        # = 行为零变化）。s3 凭据钉空串 —— 测试进程绝不持有真实 secret。
        "WEBGIS_OBJECT_STORE_BACKEND": "filesystem",
        "WEBGIS_S3_ENDPOINT_URL": "",
        "WEBGIS_S3_BUCKET": "",
        "WEBGIS_S3_REGION": "",
        "WEBGIS_S3_ACCESS_KEY_ID": "",
        "WEBGIS_S3_SECRET_ACCESS_KEY": "",
        "WEBGIS_S3_PREFIX": "",
        # V9 错误信封（ADR-0138）：测试套件默认统一信封（与 Settings 默认
        # 等价）；legacy 回退由显式设置该变量的专项测试自行 monkeypatch。
        "LEGACY_DETAIL_ENVELOPE": "false",
        # Spatial Event Control Plane（事件驱动空间操作控制平面）：与生产
        # 默认等价（全关 ⇒ 现有 turn-driven 行为零变化）。专项测试经
        # monkeypatch 自行开启。
        "GIS_SPATIAL_EVENT_RUNTIME": "0",
        "GIS_SPATIAL_EVENT_MISSION_BRIDGE": "0",
        "GIS_SPATIAL_EVENT_INVALIDATION": "0",
        "GIS_SPATIAL_EVENT_GOVERNOR_GATE": "0",
        "GIS_SPATIAL_EVENT_WEBHOOK_SECRET": "",
        # ADR-0361 WP5 邮件摘要渠道 SMTP 配置：测试进程钉空串/0（未配置
        # ——测试绝不持真实 SMTP 凭据，也不发真邮件）；专项测试经
        # monkeypatch 或进程内 SMTP 桩自行提供。
        "GIS_SMTP_HOST": "",
        "GIS_SMTP_PORT": "0",
        "GIS_SMTP_FROM": "",
        "GIS_SMTP_USER": "",
        "GIS_SMTP_PASSWORD": "",
        "GIS_SMTP_TLS": "0",
}
for _key, _value in _ENV_BASELINE.items():
    os.environ.setdefault(_key, _value)


def _isolated_database_url() -> str:
    """TC-10：测试库 URL —— 默认每个 xdist worker 一个临时 SQLite 文件。

    此前 DATABASE_URL 走 setdefault：本地跑套件会读写开发者真实的
    ./data/webgis.db（与 app 默认同一文件），xdist 各 worker 共享同一 SQLite，
    CI 导出的 Postgres URL 让整个 unit 套件跑在一个无隔离的共享库上
    （FK 冲突、顺序依赖失败）。现在：
      * TEST_DATABASE_URL 显式给出 → 使用它（opt-in）；
      * REAL_SERVICES=1 且 DATABASE_URL 指向 Postgres → real-services lane 照旧；
      * 其他情况一律改写为临时文件（进程退出时清理）。
    """
    explicit = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if explicit:
        return explicit
    ambient = os.environ.get("DATABASE_URL", "")
    if os.environ.get("REAL_SERVICES") == "1" and ambient.startswith("postgresql"):
        return ambient
    import atexit
    import shutil
    import tempfile

    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    tmpdir = tempfile.mkdtemp(prefix=f"webgis-test-db-{worker}-")
    atexit.register(shutil.rmtree, tmpdir, True)
    return f"sqlite:///{tmpdir}/webgis.db"


os.environ["DATABASE_URL"] = _isolated_database_url()

# #2391 G-M3：测试临时根钉到仓库 ``tmp/``（DATA_DIR 同级，validate_data_path
# 允许的临时工作区）。geo_analysis 栅格 lib 入口现在对路径做 DATA_DIR 纵深
# 校验；pytest ``tmp_path`` 与 ``tempfile.TemporaryDirectory()`` 默认落在系统
# ``/tmp``，会被守卫如实拒绝。pytest 在 ``tmp/pytest-of-<user>/pytest-N`` 下
# 按会话编号建目录（不清共享根），并发会话互不干扰。
_TEST_TMP_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tmp")
os.makedirs(_TEST_TMP_ROOT, exist_ok=True)
os.environ["TMPDIR"] = _TEST_TMP_ROOT
import tempfile  # noqa: E402

tempfile.tempdir = _TEST_TMP_ROOT
_DATABASE_IS_ISOLATED_TEMP = "webgis-test-db-" in os.environ["DATABASE_URL"]

import contextlib
import sys

import pytest


@contextlib.contextmanager
def _preserve_app_dependency_overrides():
    """TC-09：测试结束后把 app.main.app.dependency_overrides 恢复原状。

    测试（如 test_marketplace_api._client）直接改全局 FastAPI app 的
    dependency_overrides 而不清理 —— 认证覆盖泄漏到后续测试，令
    「未登录应 401」类断言失败或空转。只在 app.main 已被导入时介入（不为
    无关测试触发重量级 app 导入）；恢复到测试开始前的快照，因此 module/
    class 级 fixture 预先布置的覆盖不受影响。
    """
    mod = sys.modules.get("app.main")
    app_obj = getattr(mod, "app", None) if mod is not None else None
    before = dict(app_obj.dependency_overrides) if app_obj is not None else {}
    try:
        yield
    finally:
        mod = sys.modules.get("app.main")
        app_obj = getattr(mod, "app", None) if mod is not None else None
        overrides = getattr(app_obj, "dependency_overrides", None)
        if isinstance(overrides, dict) and overrides != before:
            overrides.clear()
            overrides.update(before)


@pytest.fixture(scope="session", autouse=True)
def _init_isolated_test_db():
    """TC-10：为临时测试库建表（等价于应用启动的 init_db()）。

    此前套件依赖「某个更早的测试/历史运行已经在 ./data/webgis.db 里建过
    表」—— 干净库上的单测因 ``no such table`` 失败或依赖执行顺序。
    导入全部 app.models.* 让 metadata 完整，再走与生产启动同一入口。
    """
    if _DATABASE_IS_ISOLATED_TEMP:
        import importlib
        import pkgutil

        import app.models as _models

        for _info in pkgutil.iter_modules(_models.__path__):
            importlib.import_module(f"app.models.{_info.name}")
        from app.core.database import init_db

        init_db()
    yield


@pytest.fixture(autouse=True)
def _restore_app_dependency_overrides():
    with _preserve_app_dependency_overrides():
        yield


@pytest.fixture(autouse=True)
def _pin_auth_bypass_off(monkeypatch):
    """认证测试套件对 AUTH_DISABLED 环境开关免疫。

    本地 .env 在测试阶段可能开着免登录（AUTH_DISABLED=true）；存量认证
    测试断言的是真实 401/403 行为，不能被环境开关污染。默认钉死关闭；
    需要旁路的测试（tests/test_auth_bypass.py）在自己的 fixture 里显式
    monkeypatch 打开（autouse 先行设置，后设者胜出，teardown 反序恢复）。

    settings 惰性导入：conftest 顶层 import 会提前固化配置单例，抢在
    测试模块自己的 env 布置之前。
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "AUTH_DISABLED", False, raising=False)
    # 真实 LOCAL_GEODATA_DIR 会让远程 OSM/高德工具先走本地 GPKG，打穿 mock。
    monkeypatch.setattr(settings, "LOCAL_QUERY_FIRST", False, raising=False)


def pytest_collection_modifyitems(config, items):
    """#664：perf 基准只在显式 `-m perf`（或含 perf 的选择式）时执行。

    perf 基线的契约是隔离运行（CI 专属 test-perf lane、基准文件 docstring
    的 `-m perf` 用法）。无 marker 过滤的本地全量跑会把 perf 项混在 ~4500
    个测试中段执行 —— 堆积累 + 机器负载相位使 median 超基线（同机三次实测
    0/4/7 failed，干净 master 最差）。未选择 perf 时给 perf 项追加**可见
    skip** 并教学正确命令：确定性 skip 代替非确定性红。

    markexpr 按 token 匹配：`-m perf` / `-m "cartography or perf"` 放行；
    `-m "not perf ..."` 也含 perf token，但那些项本就被 marker 过滤剔除，
    双保险无害；无 `-m`（本地全量）→ skip。行为由
    tests/unit/test_perf_isolation_wiring.py 以子进程两态锁定。

    Quality V2 W10：seeded 测试顺序轮换（默认关闭）。``QUALITY_ORDER_SEED``
    为非零整数时以该 seed 确定性 shuffle 收集顺序 —— runner 的
    changed/full-local profile 用它暴露顺序污染（隐藏的全局/registry
    泄漏在随机序下以 flake 显形）。未设/0 保持目录序：既有套件与 CI
    契约不受影响；同 seed 顺序可复现（失败可精确重放）。
    """
    seed_raw = (os.environ.get("QUALITY_ORDER_SEED") or "").strip()
    if seed_raw and seed_raw != "0":
        import random as _random
        import warnings as _warnings

        try:
            seed = int(seed_raw)
        except ValueError:
            seed = 0
            _warnings.warn(
                f"QUALITY_ORDER_SEED={seed_raw!r} 不是整数，顺序轮换未启用"
                "（R2 review：静默退化会掩盖 runner 侧笔误）")
        if seed:
            _random.Random(seed).shuffle(items)

    markexpr = (getattr(config.option, "markexpr", "") or "").strip()
    if "perf" in markexpr.split():
        return
    skip_marker = pytest.mark.skip(
        reason="perf 基线要求隔离运行（全量中段执行会抖动超基线，#664）："
        "pytest -m perf --no-cov"
    )
    for item in items:
        # 只认显式 marker，不用 "perf" in item.keywords —— pytest 的 keyword
        # 索引把目录名也算进去（tests/perf/ 下的功能测试无 marker、CI 主
        # lane 照跑，误伤会让本地与 CI 行为分叉）。
        if item.get_closest_marker("perf") is not None:
            item.add_marker(skip_marker)


def pytest_collection_finish(session):
    """opt-in：xdist worker 收集完成后冻结 import 期对象图（12-18 波 WP3）。

    分片进程已两度在 **GC pass 内段错误**：12-17 shard-1 转储与 2026-12-19
    本波 shard-1 第二遍转储均为 ``Current thread: Garbage-collecting``；
    后者中断帧是纯 pytest 调用栈（无 pydantic/registry 帧），前者注册期帧
    只是巧合落点 —— 真实现场是循环 GC 遍历到损坏对象时进程级段错误，落点
    随负载漂移。每个 worker 收集完已导入全部 app/tests 模块，后续 gen2
    回收反复遍历这数十万长期对象；``gc.freeze()`` 将其移入永久代（仍可正常
    引用/修改/弱引用，仅不再参与循环 GC 遍历/回收），测试新建对象仍由
    gen0/gen1 正常回收。此处只缩小 C 扩展 ``tp_traverse`` 的遍历面，不
    关闭 GC、不改断言、不改产品语义；根因未定及取证口径见红灯清单。

    冻结会改变进程级 GC 语义，故**默认关闭**，仅以
    ``PYTEST_GC_FREEZE=1`` 在已知崩溃分片的诊断/验收轮显式启用；普通分片
    与单文件运行保持原 GC 行为，避免掩盖 import 期泄漏或 finalizer 回归。
    """
    if os.environ.get("PYTEST_XDIST_WORKER") and os.environ.get("PYTEST_GC_FREEZE") == "1":
        gc.collect()
        gc.freeze()


@pytest.fixture(autouse=True)
def _offline_embedding_model(monkeypatch):
    """测试套件禁止惰性加载真实 SentenceTransformer 模型（#660）。

    FaissVectorStore._get_embedding_model 首次调用会从 HuggingFace 下载模型；
    网络不可达时该同步请求卡在 TLS 握手且无超时。它跑在 asyncio.to_thread
    的 worker 线程里，wait_for 取消不了线程 —— RAG 降级路径照常返回，但事件
    循环关停时 shutdown_default_executor(wait=True) 等不到卡死的 worker，
    pytest-timeout 在 teardown 打断整个套件（无汇总、全量中止）。这里让真模型
    加载快速失败：需要 embeddings 的测试按既有惯例 stub embed_texts
    （test_rag_durability.patch_embed 等），其余路径走文档化的 RAG 降级。
    """
    # Windows 开发机没有 fcntl（faiss_store 的 Unix-only 依赖）：守卫降级为
    # no-op —— 仅针对缺 fcntl 这一类 ImportError；faiss_store 自身的真实
    # 损坏（缺可选依赖等）仍然照常抛出，不静默吞掉。
    try:
        from app.services.rag.faiss_store import FaissVectorStore
    except ImportError as _import_error:  # pragma: no cover - Windows-only path
        if "fcntl" not in str(_import_error):
            raise
        import warnings

        warnings.warn(
            f"offline embedding guard unavailable on this platform: {_import_error}"
        )
        return

    def fail_fast(self):
        raise RuntimeError(
            "test suite must not load the real SentenceTransformer model "
            "(unbounded network); stub FaissVectorStore.embed_texts instead"
        )

    # 专门测试加载器 wiring 的文件（如 test_rag_embedding_offline.py）可以
    # 显式换回真实现 —— 它们 mock 构造器或强制离线快失败，不会真加载。
    fail_fast._real_implementation = FaissVectorStore._get_embedding_model

    monkeypatch.setattr(FaissVectorStore, "_get_embedding_model", fail_fast)


@pytest.fixture(autouse=True)
def _reset_chat_engine_singletons():
    """每个测试把 lifespan 注入的 ChatEngine / ToolRegistry 单例复位为未初始化。

    ARCH-16（E-2/#893）后 get_engine()/get_registry() 优先读
    ``engine_instance`` 持有器；lifespan 注入（含测试里 `with TestClient(app)`）
    的真实 ChatEngine teardown 不回收 —— 跨测试残留会让所有 patch
    ``chat.engine`` 的既有测试失效，且残留引擎携带真实 LLM client（CI 全量跑
    可见对 api.stepfun.com 的真实外呼）。同一批 lifespan 注入、teardown 不
    回收的单例还有 ``chat.engine/registry/pi_bridge`` 模块全局（get_engine
    的回退源）与 ``agent_pi_bridge._tool_registry``（network catalog 等模块
    的注入点），一并复位。yield 前后各复位一次：前者清收集期/更早测试残留，
    后者保证本测试期间自行 set 的单例不外泄。测试内显式 set 的语义不受影响
    （本 fixture 先于模块级 fixture 执行，teardown 反序在其后）；monkeypatch
    型用例（setattr _engine/try_get_chat_engine）由 monkeypatch 自行恢复，
    互不冲突。
    """
    import app.agent_pi_bridge as _pi_bridge_mod  # noqa: PLC0415
    from app.api.routes import chat as _chat_routes  # noqa: PLC0415
    from app.services.chat import engine_instance as _engine_instance  # noqa: PLC0415

    def _reset_all() -> None:
        _engine_instance._engine = None
        _engine_instance._registry = None
        _chat_routes.engine = None
        _chat_routes.registry = None
        _chat_routes.pi_bridge = None
        _pi_bridge_mod._tool_registry = None
        # 12-18 波 WP4：工具面 embedding 检索器的进程级缓存与上面各单例同属
        # 「lifespan 注入、teardown 不回收」的面 —— lifespan 的
        # run_in_executor 预热线程（app/main.py:464）与 per-test 的 fail-fast
        # 守卫（_offline_embedding_model）之间存在窗口：线程落在夹具间隙时
        # 真实 SentenceTransformer 经本地缓存加载并驻留 _embed_state["model"]
        # （守卫只挡测试体内的新加载，不清理已驻留实例），之后任何文件的
        # 合成 registry 检索都会拿到真实语义分。与单例同款前后各复位一次。
        try:
            from app.services.chat import semantic_retrieval as _sr  # noqa: PLC0415

            # 与检索器同锁，避免复位与显式预热/索引构建交错。
            with _sr._embedding_state_lock:
                _sr._embed_state.update({
                    "index": None, "fingerprint": None, "model": None,
                    "model_failed": False, "model_failed_until": 0.0,
                })
        except Exception:  # noqa: BLE001 — 语义缓存缺席不阻断复位
            pass

    _reset_all()
    yield
    _reset_all()


@pytest.fixture(autouse=True)
def _reset_celery_join_will_block():
    """复位 celery 进程级 ``_task_join_will_block`` 标志。

    任何在 pytest 进程内启动过 celery worker（prefork 池 /
    WorkController / start_worker）的测试会把该**进程全局**标志置 True
    （celery/concurrency/prefork.py），之后任何 ``AsyncResult.get()`` 都
    抛 "Never call result.get() within a task!" —— 与是否真在 task 上下文
    无关。celery 自家的测试助手退出时同样复位
    （celery/contrib/testing/worker.py）；这里对整个套件兜底，防
    heatmap_data 等同步 get 路径被更早的 worker 测试误伤（CI 全量跑实测）。
    """
    try:
        from celery.result import _set_task_join_will_block  # noqa: PLC0415
    except ImportError:  # pragma: no cover - celery 为核心依赖，防御性兜底
        return
    _set_task_join_will_block(False)
    yield
    _set_task_join_will_block(False)


# ── ads-v1 离线硬闸（DS0 / ADR-0170；缺省零影响）────────────────────────────
# ADS_FORCE_OFFLINE=1 时阻断全部新建 AF_INET/AF_INET6 socket：离线门禁用它
# **证明**数据 lane / fabric 测试全绿不靠外网（缺口 A11 的 socket 阻断器），
# 防止测试悄悄联网。未设置该 env 的常规跑法完全不受影响。
@pytest.fixture(scope="session", autouse=True)
def _ads_offline_socket_guard():
    from tests.data.offline_guard import install_global_if_flagged

    installed = install_global_if_flagged()
    yield
    if installed:
        from tests.data.offline_guard import _ACTIVE

        if _ACTIVE is not None:
            _ACTIVE.restore()


# ── ads-v1 fixture 层（DS0 / ADR-0170）──────────────────────────────────────
# fixture 放顶层 conftest：data lane 与 unit lane 的 planning/replay 测试都要用。
from tests.data.fabric_fixtures import fake_source_server, patched_safe_sessions  # noqa: E402,F401

# ── GOAL-02 OGC 开放服务 fixture 层（Tiles/Coverages/STAC-COG 模拟源）─────
from tests.data.ogc_service_fixtures import ogc_fake_server  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _deterministic_reserved_example_dns(monkeypatch):
    """Offline example hosts resolve publicly even behind a DNS-intercepting proxy.

    Individual SSRF tests can still override getaddrinfo after fixture setup.
    Production resolution and every non-reserved hostname remain untouched.
    """
    import socket

    original = socket.getaddrinfo
    def resolve(host, port, *args, **kwargs):
        name = str(host).lower().rstrip(".")
        if any(name == root or name.endswith("." + root) for root in ("example.com", "example.org", "example.net", "example")):
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", int(port or 0)))]
        return original(host, port, *args, **kwargs)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)


@pytest.fixture(autouse=True)
def _reset_process_global_cancellation_registry():
    """每个测试前后清空进程全局取消令牌表（``CancellationRegistry``）。

    顺序依赖机理（12-13 分片 2 纯净基线实测，确定性复现见
    tests/unit/gis_harness/goal_repair_execution/test_runner_loop.py）：
    令牌表按 ``job_id`` 索引、进程内长驻，而多数测试各用全新 sqlite 库 ——
    自增 ``AnalysisTask.id`` 从 1 重来。先序测试取消过 job 1 且令牌未被丢弃
    （如「启动前取消」路径只 cancel 不 discard）时，后序测试在全新库里拿到
    同一个 job 1，``register()`` 复用那个**已取消**的旧令牌，runner 在派发前
    的 checkpoint 即抛 ``OperationCancelled`` —— 动作收口为
    ``skipped_cancelled``、零副作用提交。单跑恒绿，是否复现取决于同 worker
    里先跑了谁（xdist ``--dist loadfile`` 的动态分派使其表现为偶发）。

    生产面不受影响：job id 在库内唯一且不复用，残留令牌只占 LRU 有界条目。
    """
    from app.lib.cancellation import registry as cancellation_registry

    cancellation_registry.clear()
    yield
    cancellation_registry.clear()


@pytest.fixture(autouse=True)
def _reset_tool_execution_context():
    """每个测试前后把 pytest 主线程上下文里的 ``ToolExecutionContext`` 复位为未绑定。

    顺序依赖机理（12-13 终验分片 1 实测；纯净树确定性复现 2/2）：
    ``tests/topology_workbench/test_api_g31.py::test_review2_session_only_tool_journey``
    在**同步测试体**里 ``set_tool_execution_context(...)`` 后不复位。contextvar 的
    写入落在主线程的活动上下文上，测试结束后仍在；后续每个测试任务都从这份
    上下文拷贝起步，于是 ``execute_execution_plan`` 的会话隔离门（#1708）读到
    「别人的 session」并 fail-closed 拒绝（``SESSION_MISMATCH``）。基线清单下
    泄漏源与受害者分属不同分片故不显形；轮转清单位移后同 worker 相邻即触发。

    全仓无「跨测试共享执行上下文」的夹具用法（绑定位均在测试体内并各自复位）。
    """
    from app.services.provenance.context import set_tool_execution_context

    set_tool_execution_context(None)  # type: ignore[arg-type]  # 未绑定态
    yield
    set_tool_execution_context(None)  # type: ignore[arg-type]  # 未绑定态
