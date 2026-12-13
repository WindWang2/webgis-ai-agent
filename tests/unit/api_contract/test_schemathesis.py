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


def test_allowlist_paths_exist_in_openapi():
    """allowlist 防腐化：路径必须真实存在于当前 OpenAPI。"""
    schema_raw = fastapi_app.openapi()
    for path in ALLOWED_PATHS:
        assert path in schema_raw["paths"], f"{path} 不在 OpenAPI 中（allowlist 过期）"
