"""V9 契约基石：Schemathesis 契约模糊测试（ADR-0138 / P8）。

资源受控（任务书 §2 P8）：
- ``max_examples=30`` / 每操作（hypothesis settings）；
- 按 tag/path 分片：本 shard 只跑「无外部依赖面」allowlist 端点
  （health / version / auth 校验层）。DB/Redis/Celery 依赖端点在单测与
  CI contract lane 均无真实 2xx 可达性，不进模糊面（排除清单镜像进
  ADR-0138 与 PR 附表；这些端点的契约由 api_contract 覆盖率门禁 +
  各子系统服务测试保证）；
- 检查：not_a_server_error（5xx 零容忍）+ status_code_conformance。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


# schemathesis 只在 contract lane 安装（contract.yml 显式 pip install）；
# 其余 CI 作业全量收集 tests/ 时必须诚实跳过本模块，而非收集报错。
pytest.importorskip("schemathesis", reason="schemathesis installed only in the contract lane")

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import schemathesis  # noqa: E402
from hypothesis import HealthCheck, settings  # noqa: E402

from app.main import app as fastapi_app  # noqa: E402

#: 本 shard 的端点 allowlist（无外部依赖面）
ALLOWED_PATHS = (
    "/api/v1/health/live",
    "/api/v1/version",
    "/api/v1/auth/register",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
)

#: not_a_server_error 的例外：/auth/register 的 503 = 公开注册显式关闭
#: （文档已声明的业务态，非服务器内部错误）。该端点仍受
#: status_code_conformance 约束（不允许未声明状态码）。
NO_5XX_CHECK_EXCLUDED = ("/api/v1/auth/register",)

# OpenAPI 生成预热 + transport 超时放大（12-12 contract lane 红）：
# schemathesis 4.x 的 ASGI transport 硬编码 10s 读超时，而 /openapi.json
# 的生成已随 API 面（863 paths / 996 schemas）涨到秒级——3.12 runner 上
# 冷生成越过 10s 线，LoaderError 在模块收集期直接炸掉整个文件（run
# 48934269141 / 48978349469 双证，端点本身零失败）。FastAPI 首次
# app.openapi() 后缓存 openapi_schema，此处收集期预热一次，之后
# from_asgi 的 GET 命中缓存毫秒级返回；timeout=60 同时兜住缓存未命中
# 的极端波动（kwargs 透传到 ASGI adapter，覆盖 DEFAULT_RESPONSE_TIMEOUT）。
fastapi_app.openapi()

schema = schemathesis.openapi.from_asgi("/openapi.json", app=fastapi_app, timeout=60).include(
    path=list(ALLOWED_PATHS),
    method=["post", "get"],
)

ST = settings(
    max_examples=30,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)


# 2026-12-14 contract lane 红（run 49187139691，3.12/3.13 双腿同型）：
# 模糊面每操作 30 例 × allowlist 5 操作的连续请求在同一测试进程内共享
# 同一 client IP 的 240/60s 全局桶（app/main.py:1138），累计越过预算后
# GET /api/v1/version 被回 429（RATE_LIMITED 信封），而 OpenAPI 只声明
# 200。修复落在测试侧：沿用 tests/test_auth_routes.py 的 _NoOpLimiter
# 惯例，把 app.core.rate_limiter._rate_limiter 单例替换为恒放行桩——
# get_rate_limiter 对非 MemoryRateLimiter 实例直接早退
# （app/core/rate_limiter.py:259-260），一处替换即同时覆盖中间件
# （app/main.py:1092 经 main 命名空间按值导入解析）与各路由按值导入的
# 同名入口。生产默认限流值（240/60s）与 OpenAPI 文档零改动；中间件
# 本身不摘除（tests/test_main.py 契约断言要求 RateLimitMiddleware 仍注册）。
class _NoOpRateLimiter:
    """恒放行限流桩（接口同 RateLimiter Protocol）。

    「模糊测试期间限流器未被触发」由 consults 计数承载语义：全部限流
    咨询（中间件 + 路由）都落在本桩且恒放行——生产限流器逻辑（Redis/
    内存计数与拒绝路径）零参与。桩不提供拒绝路径，属结构性不变量而
    非运行时计数（2026-12-14 对抗 review P2 清理：删除恒真的 denials
    计数与断言）。
    """

    def __init__(self) -> None:
        self.consults = 0  # 中间件/路由咨询次数

    async def is_allowed(self, key: str, max_requests: int, window_seconds: int) -> bool:
        self.consults += 1
        return True

    async def count(self, key: str, window_seconds: int) -> int:
        return 0

    async def record(self, key: str, window_seconds: int) -> None:
        return None


#: 当前测试生效的限流探针（autouse fixture 每测试换新实例并还原）
rate_limit_probe: _NoOpRateLimiter | None = None


@pytest.fixture(autouse=True)
def _fuzz_without_global_rate_limit(monkeypatch):
    """模糊测试期间全局限流不生效（单例替换，测试结束自动还原）。"""
    from app.api.routes import auth as auth_routes
    from app.core import password_policy
    from app.core import rate_limiter as rate_limiter_module

    global rate_limit_probe
    rate_limit_probe = _NoOpRateLimiter()
    monkeypatch.setattr(rate_limiter_module, "_rate_limiter", rate_limit_probe)
    # 失败登录的渐进延迟（ADR-0139 P6，app/api/routes/auth.py:286-288）与
    # 全局限流同属节流族：恒放行桩下 count→0、锁出永不触发，30 例失败登录
    # 全部走完整路径，指数延迟（4 次起 8s 封顶）总和 ≈180s，会把 login fuzz
    # 顶爆 pytest.ini 的 timeout=180——429 红灯换 timeout 红灯。此处保持
    # 进程内失败台账记账为真、仅削掉 sleep（延迟是时效性防线，不是契约检查；
    # 401/429 响应路径不受影响，仍逐例受 conformance 校验）。
    def _no_delay_login_failure(identifier: str) -> float:
        password_policy.record_login_failure(identifier)
        return 0.0

    monkeypatch.setattr(auth_routes, "record_login_failure", _no_delay_login_failure)
    yield
    rate_limit_probe = None


@ST
@schema.parametrize()
def test_contract_fuzz_no_5xx_and_conformance(case):
    """5xx 零容忍 + 响应与 OpenAPI 声明一致（status_code_conformance）。"""
    if case.operation.path in NO_5XX_CHECK_EXCLUDED:
        case.call_and_validate(
            checks=(schemathesis.checks.status_code_conformance,)
        )
    else:
        case.call_and_validate(
            checks=(
                schemathesis.checks.not_a_server_error,
                schemathesis.checks.status_code_conformance,
            )
        )
    # 「模糊测试期间限流器未被触发」的断言形态（2026-12-14 对抗 review P2
    # 清理后）：非豁免路径的请求必须途经恒放行桩（consults>0）——生产限流
    # 器单例零参与、桩无拒绝路径（结构性不变量，见类注释）。豁免路径
    # （/healthz、/api/v1/health/live，见 RateLimitMiddleware.
    # RATE_LIMIT_EXEMPT_PATHS）在限流入口前短路、不产生咨询。
    assert rate_limit_probe is not None, "限流探针未挂载（autouse 夹具失效）"
    if case.operation.path not in ("/healthz", "/api/v1/health/live"):
        assert rate_limit_probe.consults > 0, "请求未途经限流入口（替换桩未生效）"


def test_allowlist_paths_exist_in_openapi():
    """allowlist 防腐化：路径必须真实存在于当前 OpenAPI。"""
    schema_raw = fastapi_app.openapi()
    for path in ALLOWED_PATHS:
        assert path in schema_raw["paths"], f"{path} 不在 OpenAPI 中（allowlist 过期）"
