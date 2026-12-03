"""F-SEC-04：生产关闭 /openapi.json，且该路径不再被限流豁免。"""
from __future__ import annotations

import inspect

from app.main import RateLimitMiddleware, app, settings


def test_production_disables_openapi_url_in_constructor():
    import app.main as main_mod

    source = inspect.getsource(main_mod)
    assert "openapi_url=" in source
    assert 'openapi_url="/openapi.json" if not settings.is_production() else None' in source


def test_rate_limit_middleware_does_not_exempt_openapi_json():
    source = inspect.getsource(RateLimitMiddleware.dispatch)
    assert 'startswith(("/docs", "/redoc"))' in source
    assert 'startswith(("/docs", "/redoc", "/openapi.json"))' not in source


def test_non_production_app_still_exposes_openapi():
    # 测试套件 ENV=development，schema 仍可用于契约测试。
    assert not settings.is_production()
    assert app.openapi_url == "/openapi.json"
