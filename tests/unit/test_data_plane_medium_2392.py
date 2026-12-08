"""#2392 数据平面 Medium 修复回归：F-DATA-04 / F-DATA-05 / F-DATA-06。

- F-DATA-04：egress 元数据规范化展开 6to4 / NAT64（与 data_fabric 同一实现）。
- F-DATA-05：data_fabric ``_assert_not_metadata`` 主机名层与
  ``egress._METADATA_HOSTS`` 同一集合；allow_private 且 DNS 为空时 fail-closed。
- F-DATA-06：SpatialCatalog / ConnectionManager / ConnectionRegistry 的
  ``owner=None`` 全局回退可按 ``DATA_FABRIC_GLOBAL_OWNER_VISIBILITY`` 收紧；
  ``auto`` 在已部署环境（production/staging）关闭。
"""
import pytest

from app.core.config import settings
from app.core.egress import (
    METADATA_HOSTNAMES,
    EgressDeniedReason,
    EgressPolicy,
    _METADATA_HOSTS,
    _embedded_ipv4 as egress_embedded_ipv4,
    is_metadata_hostname,
)
from app.schemas.data_fabric_schema import DatasetDescriptor
from app.services.data_fabric import security as df_security
from app.services.data_fabric.spatial_catalog import (
    SpatialCatalogService,
    global_owner_visibility_allowed,
)


def _policy(allow="", allow_private=True) -> EgressPolicy:
    return EgressPolicy.from_params(
        profile="air_gapped", mode="allowlist", allow_raw=allow,
        allow_private=allow_private,
    )


# ── F-DATA-04 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://[2002:a9fe:a9fe::]/latest/meta-data/",   # 169.254.169.254 via 6to4（私网豁免）
        "http://[64:ff9b::a9fe:a9fe]/latest/meta-data/",  # via NAT64（精确 allowlist）
        "http://[2002:6464:64c8::]/latest/meta-data/",   # 阿里云 100.100.100.200 via 6to4
        "http://[64:ff9b::6464:64c8]/latest/meta-data/",  # 阿里云 via NAT64
        "http://[2002:a9fe:17::]/latest/meta-data/",     # 腾讯云 169.254.0.23 via 6to4
        "http://[64:ff9b::a9fe:17]/latest/meta-data/",   # 腾讯云 via NAT64
    ],
)
def test_egress_unwraps_6to4_and_nat64_metadata(url):
    policy = _policy(
        allow="64:ff9b::a9fe:a9fe,64:ff9b::6464:64c8,64:ff9b::a9fe:17",
        allow_private=True,
    )
    decision = policy.decide(url)
    assert not decision.allowed, url
    assert decision.reason == EgressDeniedReason.METADATA_BLOCKED.value


def test_egress_embedded_ipv4_is_shared_with_data_fabric():
    assert df_security._embedded_ipv4 is egress_embedded_ipv4


def test_egress_non_metadata_6to4_unchanged():
    # 非元数据 6to4 包装：私网豁免语义不变。
    assert _policy(allow_private=True).decide("http://[2002:c000:0201::]/").allowed


# ── F-DATA-05 ────────────────────────────────────────────────────────────


def test_metadata_hostnames_derive_from_egress_set():
    assert METADATA_HOSTNAMES <= _METADATA_HOSTS
    assert {"metadata", "metadata.goog", "metadata.google.internal",
            "metadata.tencentyun.com"} <= METADATA_HOSTNAMES
    assert "169.254.169.254" not in METADATA_HOSTNAMES


@pytest.mark.parametrize(
    "host",
    ["metadata.goog", "metadata.tencentyun.com", "METADATA.GOOG.",
     "metadata.google.internal", "sub.metadata.goog", "metadata"],
)
def test_assert_not_metadata_hostname_fail_closed_without_dns(monkeypatch, host):
    monkeypatch.setattr(
        df_security.DataFabricSecurity, "_resolve_all", staticmethod(lambda h: [])
    )
    assert is_metadata_hostname(host)
    with pytest.raises(df_security.DataFabricSecurityError, match="metadata"):
        df_security.DataFabricSecurity.validate_url(f"http://{host}/latest", allow_private=True)
    with pytest.raises(df_security.DataFabricSecurityError, match="metadata"):
        df_security._assert_not_metadata(host)


def test_non_metadata_hostname_not_flagged():
    assert not is_metadata_hostname("notmetadata.example")
    assert not is_metadata_hostname("metadata.example.com")


# ── F-DATA-06 ────────────────────────────────────────────────────────────


@pytest.fixture
def owner_mode(monkeypatch):
    def _set(env="development", mode="auto"):
        monkeypatch.setattr(settings, "ENV", env)
        monkeypatch.setattr(settings, "DATA_FABRIC_GLOBAL_OWNER_VISIBILITY", mode)
    return _set


def _catalog():
    svc = SpatialCatalogService()
    svc.register_dataset(DatasetDescriptor(id="pub", source_type="postgis"), profile_id="pg", owner=None)
    svc.register_dataset(DatasetDescriptor(id="alice_ds", source_type="postgis"), profile_id="pa", owner="alice")
    svc.register_dataset(DatasetDescriptor(id="bob_ds", source_type="postgis"), profile_id="pb", owner="bob")
    return svc


@pytest.mark.parametrize(
    "env,mode,expected",
    [
        ("development", "auto", True),
        ("test", "auto", True),
        ("production", "auto", False),
        ("staging", "auto", False),
        ("production", "allow", True),
        ("development", "deny", False),
    ],
)
def test_global_owner_visibility_mode(owner_mode, env, mode, expected):
    owner_mode(env, mode)
    assert global_owner_visibility_allowed() is expected


def test_catalog_legacy_global_visible(owner_mode):
    owner_mode("development", "auto")
    svc = _catalog()
    assert {d.id for d in svc.list_datasets(owner="alice")} == {"pub", "alice_ds"}
    assert svc.get_dataset("pub", owner="alice") is not None


def test_catalog_strict_hides_global_and_foreign(owner_mode):
    owner_mode("production", "auto")
    svc = _catalog()
    assert {d.id for d in svc.list_datasets(owner="alice")} == {"alice_ds"}
    assert svc.get_dataset("pub", owner="alice") is None
    assert svc.get_profile_id("pub", owner="alice") is None
    assert {i["id"] for i in svc.search(owner="alice")["items"]} == {"alice_ds"}
    # owner=None 视图在 strict 下只看全局条目，不跨会话枚举
    assert {d.id for d in svc.list_datasets()} == {"pub"}
    assert {i["id"] for i in svc.search()["items"]} == {"pub"}
    assert svc.get_dataset("bob_ds") is None


class _FakeAdapter:
    def sync(self, owner=None):
        return {"count": 0}


def _manager(monkeypatch):
    import app.services.data_fabric.connection_manager as cm_mod
    from app.schemas.data_fabric_schema import ConnectionProfile

    monkeypatch.setattr(cm_mod, "create_adapter_for_profile", lambda profile: _FakeAdapter())
    mgr = cm_mod.DataFabricConnectionManager()
    mgr.connect(ConnectionProfile(id="shared", source_type="postgis", url=""), owner=None)
    mgr.connect(ConnectionProfile(id="mine", source_type="postgis", url=""), owner="alice")
    return mgr


def test_connection_manager_legacy_fallback(owner_mode, monkeypatch):
    owner_mode("development", "auto")
    mgr = _manager(monkeypatch)
    assert mgr.get_adapter("shared", owner="bob") is not None
    assert mgr.get_profile("shared", owner="bob") is not None


def test_connection_manager_strict_no_cross_owner_fallback(owner_mode, monkeypatch):
    owner_mode("production", "auto")
    mgr = _manager(monkeypatch)
    assert mgr.get_adapter("shared", owner="bob") is None
    assert mgr.get_profile("shared", owner="bob") is None
    assert mgr.get_adapter("mine", owner="bob") is None
    # 全局视图与本人条目不受影响
    assert mgr.get_adapter("shared") is not None
    assert mgr.get_adapter("mine", owner="alice") is not None
    assert [p.id for p in mgr.list_profiles(owner="bob")] == []
    assert [p.id for p in mgr.list_profiles()] == ["shared"]


def test_registry_strict_no_global_fallback(owner_mode):
    from app.services.data_fabric.fabric.connection_registry import (
        ConnectionRegistry,
        InMemorySecretStore,
        TenantScope,
    )
    from app.schemas.data_fabric_schema import ConnectionProfile

    class _A:
        pass

    for env, expect in (("development", True), ("production", False)):
        owner_mode(env, "auto")
        reg = ConnectionRegistry(secret_store=InMemorySecretStore(ttl_s=3600))
        reg.attach(
            ConnectionProfile(id="g1", name="g", source_type="generic", url="https://8.8.8.8/x"),
            TenantScope(), build_adapter=False, prebuilt_adapter=_A(),
        )
        assert (reg.resolve("g1", TenantScope(owner="alice")) is not None) is expect


def test_invalid_visibility_mode_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        type(settings)(DATA_FABRIC_GLOBAL_OWNER_VISIBILITY="sometimes")
