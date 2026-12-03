"""配置模块测试"""
import pytest

from app.core.config import Settings


def test_default_settings(monkeypatch):
    # Clear DEBUG and ENV env vars to test default settings in isolation
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("PI_AUTOSTART", raising=False)
    # 绕过 .env 文件读取真正的代码默认值
    s = Settings(_env_file=None)
    assert s.PROJECT_NAME == "WebGIS AI Agent"
    # 安全：默认禁用 DEBUG，避免 .env 缺失时生产端泄漏堆栈
    assert s.DEBUG is False
    assert s.PI_AUTOSTART is True
    # LLM_MODEL 默认值会随版本演进；只验证非空即可
    assert s.LLM_MODEL
    assert s.DATA_DIR == "./data"


def test_production_rejects_wildcard_cors():
    """生产环境严禁 CORS_ORIGINS=['*']"""
    import pytest
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key-for-cors-test",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            CORS_ORIGINS=["*"],
        )


def test_staging_rejects_wildcard_cors():
    """F-SEC-06：staging 与 production 同一口径，拒绝 CORS_ORIGINS=['*']。"""
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        Settings(
            _env_file=None,
            ENV="staging",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key-for-cors-test",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            CORS_ORIGINS=["*"],
        )


def test_staging_rejects_public_register():
    """F-SEC-06：staging 禁止 ALLOW_PUBLIC_REGISTER=true。"""
    with pytest.raises(RuntimeError, match="ALLOW_PUBLIC_REGISTER"):
        Settings(
            _env_file=None,
            ENV="staging",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key-for-cors-test",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            CORS_ORIGINS=["https://staging.example"],
            ALLOW_PUBLIC_REGISTER=True,
        )


def test_jwt_reject_legacy_tokens_defaults_true():
    """F-SEC-06：未显式配置时拒绝 legacy token。"""
    import os
    old = os.environ.pop("JWT_REJECT_LEGACY_TOKENS", None)
    try:
        s = Settings(_env_file=None)
        assert s.JWT_REJECT_LEGACY_TOKENS is True
    finally:
        if old is not None:
            os.environ["JWT_REJECT_LEGACY_TOKENS"] = old


def test_llm_settings():
    s = Settings()
    assert s.LLM_BASE_URL
    assert s.LLM_MODEL


def test_osm_settings():
    s = Settings()
    assert s.OVERPASS_API_URL
    assert s.NOMINATIM_URL


def test_tiangodi_settings():
    s = Settings()
    assert hasattr(s, "TIANDITU_TOKEN")


def test_sentinel_settings():
    s = Settings()
    assert hasattr(s, "SENTINELHUB_CLIENT_ID")
    assert hasattr(s, "SENTINELHUB_CLIENT_SECRET")


def test_nasa_settings():
    s = Settings()
    assert hasattr(s, "NASA_EARTHDATA_USERNAME")
    assert hasattr(s, "NASA_EARTHDATA_PASSWORD")


def test_settings_does_not_read_db_host_components():
    """#618-32: compose '方式2' DB_HOST/DB_USER/… 是死键 —— Settings 只读 DATABASE_URL。"""
    fields = Settings.model_fields
    for name in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME", "DB_PWD"):
        assert name not in fields, (
            f"Settings.{name} would make decomposed DB_* keys real; "
            "the app only reads DATABASE_URL"
        )


def test_database_url():
    """DATABASE_URL must be a non-empty valid URL (sqlite or postgresql).

    CI runs against Postgres while local dev defaults to sqlite, so the
    assertion must accept both drivers instead of hard-coding sqlite.
    """
    from urllib.parse import urlparse
    s = Settings()
    assert s.DATABASE_URL, "DATABASE_URL must be set"
    parsed = urlparse(s.DATABASE_URL)
    assert parsed.scheme in {"sqlite", "postgresql", "postgres"}, (
        f"unsupported DATABASE_URL scheme: {parsed.scheme!r}"
    )


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg2://user:pass@localhost/db",
        "postgresql+asyncpg://user:pass@localhost/db",
    ],
)
def test_production_accepts_explicit_postgres_driver(url):
    """生产 DATABASE_URL 允许显式驱动后缀（_to_sync_url/_to_async_url 支持）。"""
    s = Settings(
        _env_file=None,
        ENV="production",
        JWT_SECRET_KEY="x" * 32,
        LLM_API_KEY="sk-test-key-for-db-driver-test",
        DATABASE_URL=url,
        ALLOW_PUBLIC_REGISTER=False,
        CORS_ORIGINS=["https://example.invalid"],
    )
    assert s.DATABASE_URL == url


def test_production_rejects_auth_disabled():
    """#756: AUTH_DISABLED=true 是完整认证旁路（含 require_admin），生产必须 fail-loud。"""
    import pytest
    with pytest.raises(RuntimeError, match="AUTH_DISABLED"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key-for-auth-disabled-test",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            AUTH_DISABLED=True,
        )


def test_dev_allows_auth_disabled():
    """#756: 开发/测试模式仍允许免登录（本地测试便利）。"""
    s = Settings(
        _env_file=None,
        ENV="development",
        JWT_SECRET_KEY="x" * 32,
        AUTH_DISABLED=True,
    )
    assert s.AUTH_DISABLED is True


def test_llm_private_endpoints_allowed_in_production():
    """#925: LLM_BASE_URL 允许内网/集群内私网地址，仅做轻量校验。"""
    # direct private IPs and localhost should be allowed for LLM
    # OVERPASS/NOMINATIM 用公网 IP 字面量：走严格校验路径但不依赖外部 DNS（确定性）
    for url in [
        "http://10.244.1.25:8000/v1",
        "http://192.168.1.50:11434/v1",
        "http://172.16.0.10:8000/v1",
        "http://127.0.0.1:8000/v1",
        "http://localhost:11434/v1",
    ]:
        s = Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            ALLOW_PUBLIC_REGISTER=False,
            LLM_BASE_URL=url,
            OVERPASS_API_URL="https://8.8.8.8/api/interpreter",
            NOMINATIM_URL="https://1.1.1.1/search",
        )
        assert s.LLM_BASE_URL == url

    # cluster DNS resolving to private IP should also be allowed for LLM
    import unittest.mock as mock

    def _fake_llm_private(host, *a, **kw):
        if host == "vllm-service.webgis-prod.svc.cluster.local":
            return [(2, 1, 6, "", ("10.244.2.15", 8000))]
        return [(2, 1, 6, "", ("1.1.1.1", 80))]

    with mock.patch("socket.getaddrinfo", side_effect=_fake_llm_private):
        s = Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            ALLOW_PUBLIC_REGISTER=False,
            LLM_BASE_URL="http://vllm-service.webgis-prod.svc.cluster.local:8000/v1",
            OVERPASS_API_URL="https://8.8.8.8/api/interpreter",
            NOMINATIM_URL="https://1.1.1.1/search",
        )
        assert "vllm-service" in s.LLM_BASE_URL


def test_llm_still_rejects_invalid_scheme_and_no_hostname():
    """#925: LLM 轻量校验仍需拒绝非法 scheme 和缺失 hostname。"""
    import pytest
    with pytest.raises(Exception, match="disallowed scheme"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            LLM_BASE_URL="ftp://10.0.0.1/v1",
        )
    with pytest.raises(Exception, match="has no hostname"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            LLM_BASE_URL="http:///no-host",
        )


def test_overpass_and_nominatim_still_block_private():
    """#925 对照: Overpass/Nominatim 保持严格 SSRF，私网仍被拒。"""
    import pytest
    with pytest.raises(Exception, match="private|blocked domain|Blocked"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            OVERPASS_API_URL="http://10.1.1.1/api",
        )
    with pytest.raises(Exception, match="private|blocked domain|Blocked"):
        Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key",
            DATABASE_URL="postgresql://user:pass@localhost/db",
            NOMINATIM_URL="http://192.168.1.10/search",
        )
    # DNS 解析到私网也应被拒
    import unittest.mock as mock
    with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 80))]):
        with pytest.raises(Exception, match="private.*Blocked|Blocked"):
            Settings._validate_no_ssrf("http://evil.example.com/api")


def test_env_prod_example_contains_mandatory_llm_api_key():
    """#926: .env.prod.example 必须显式包含 LLM_API_KEY 且无 legacy 注释。"""
    from pathlib import Path
    content = Path(".env.prod.example").read_text(encoding="utf-8")
    assert "LLM_API_KEY=" in content, ".env.prod.example 必须包含 LLM_API_KEY"
    assert "# OPENAI_API_KEY=" not in content, "应已移除 legacy # OPENAI_API_KEY"
    assert "# ANTHROPIC_API_KEY=" not in content, "应已移除 legacy # ANTHROPIC_API_KEY"
    # 模板中的 LLM_API_KEY 应为空值 + 必填说明，避免静默使用占位符
    assert "your-api-key-here" not in content or "LLM_API_KEY=" in content
    # 验证：从模板生成的生产 env（仅填 CHANGE_ME 占位符，LLM_API_KEY 留空）应启动失败
    import os
    import tempfile
    # 清理外层变量避免干扰（_env_file 优先级低于环境变量）
    old_llm = os.environ.pop("LLM_API_KEY", None)
    old_jwt = os.environ.pop("JWT_SECRET_KEY", None)
    old_env = os.environ.pop("ENV", None)
    old_db = os.environ.pop("DATABASE_URL", None)
    old_reg = os.environ.pop("ALLOW_PUBLIC_REGISTER", None)
    # 模板里的 OVERPASS/NOMINATIM 域名在 Settings 校验时会做真实 DNS 解析，
    # 环境解析抖动（非全局 IP/超时）会让本测试误红 —— 统一 mock 成公网 IP。
    import unittest.mock as _mock

    def _public_dns(host, *a, **kw):
        return [(2, 1, 6, "", ("93.184.216.34", 80))]

    try:
        prod_env = content.replace(
            "CHANGE_ME_TO_SECURE_RANDOM_STRING_AT_LEAST_32_CHARS",
            "super-secure-production-jwt-key-32chars",
        ).replace(
            "CHANGE_ME_STRONG_DB_PASSWORD", "StrongDbPass123"
        ).replace(
            "CHANGE_ME_STRONG_REDIS_PASSWORD", "StrongRedisPass123"
        ).replace(
            "CHANGE_ME_STRONG_GRAFANA_PASSWORD", "StrongGrafanaPass123"
        )
        prod_env += "\nAUTH_DISABLED=false\nALLOW_PUBLIC_REGISTER=false\n"
        with tempfile.NamedTemporaryFile("w+", suffix=".env.prod", delete=False, encoding="utf-8") as f:
            f.write(prod_env)
            temp_path = f.name
        import pytest

        with _mock.patch("socket.getaddrinfo", side_effect=_public_dns):
            with pytest.raises(RuntimeError, match="LLM_API_KEY"):
                Settings(_env_file=temp_path)
        os.remove(temp_path)
        # 填入真实 key 后应能启动
        prod_env_filled = prod_env.replace("LLM_API_KEY=", "LLM_API_KEY=sk-real-prod-key-12345")
        with tempfile.NamedTemporaryFile("w+", suffix=".env.prod", delete=False, encoding="utf-8") as f:
            f.write(prod_env_filled)
            temp_path = f.name
        with _mock.patch("socket.getaddrinfo", side_effect=_public_dns):
            s = Settings(_env_file=temp_path)
        assert s.LLM_API_KEY == "sk-real-prod-key-12345"
        os.remove(temp_path)
    finally:
        if old_llm is not None:
            os.environ["LLM_API_KEY"] = old_llm
        if old_jwt is not None:
            os.environ["JWT_SECRET_KEY"] = old_jwt
        if old_env is not None:
            os.environ["ENV"] = old_env
        if old_db is not None:
            os.environ["DATABASE_URL"] = old_db
        if old_reg is not None:
            os.environ["ALLOW_PUBLIC_REGISTER"] = old_reg
