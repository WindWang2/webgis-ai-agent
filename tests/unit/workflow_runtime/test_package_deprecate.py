"""D6（GOAL-20261130-01）：PackageRegistry 弃用语义 —— 词表的专职服务面。

- ``deprecate``：published → deprecated（幂等不可逆；draft/不存在 → None）；
- ``resolve(require_published=True)`` 在**显式 version** 下同样过滤弃用行
  （修正：此前状态过滤只挂无 version 分支，弃用版本可被显式解析并实例化
  —— 破坏性裁决见 resolve docstring）；
- service 层（model_authoring.deprecate_model）：typed 拒绝 + 幂等标注。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.services.workflow_runtime import registry as RG


def _sqlite_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=__import__("sqlalchemy.pool", fromlist=["StaticPool"]).StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


class _FakePkg:
    def __init__(self, fp="aa" * 32, version="1.0.0", pid="umodel_alpha"):
        self.package_id = pid
        self.version = version
        self.schema_version = "1.0.0"
        self.compiler_version = "4.0.0"
        self.methodology_family = "proximity"
        self.recipe_fingerprint = "rf"
        self.methodology_fingerprint = "mf"
        self.fingerprint = fp

    def to_bounded_dict(self):
        return {"compiled_form": {"typed_dag": {"nodes": [], "edges": []}}}


@pytest.fixture()
def factory():
    return _sqlite_factory()


@pytest.fixture()
def reg(factory):
    return RG.PackageRegistry(factory=factory)


def _published(reg, version="1.0.0"):
    row = reg.register(_FakePkg(version=version), owner_scope="u:abc")
    assert reg.publish(row["package_id"], version, owner_scope="u:abc") is not None
    return row


def test_deprecate_published_then_resolve_skips_deprecated_explicit_version(reg):
    """核心弃用契约：弃用后 require_published 的**显式 version** 解析也不可得。"""
    _published(reg, "1.0.0")
    deprecated = reg.deprecate("umodel_alpha", "1.0.0", owner_scope="u:abc")
    assert deprecated is not None
    assert deprecated["status"] == RG.PKG_DEPRECATED
    # 无 version：require_published 跳过 deprecated → None
    assert reg.resolve("umodel_alpha", owner_scope="u:abc",
                       require_published=True) is None
    # 显式 version：同样跳过（D6 修正 —— 修正前返回 deprecated 行）
    assert reg.resolve("umodel_alpha", owner_scope="u:abc", version="1.0.0",
                       require_published=True) is None
    # 不带 require_published（审计/回读面）仍可读 deprecated 行
    row = reg.resolve("umodel_alpha", owner_scope="u:abc", version="1.0.0")
    assert row is not None and row["status"] == RG.PKG_DEPRECATED


def test_deprecate_is_irreversible_and_rejects_non_published(reg):
    """仅 published 可弃用；重复弃用 → None（幂等由 service 层标注）。"""
    _published(reg, "1.0.0")
    assert reg.deprecate("umodel_alpha", "1.0.0", owner_scope="u:abc") is not None
    # 已 deprecated：F7（R1-B）幂等回读 —— 返回该行（不可逆：无 undeprecate；
    # service 层凭前置状态检查区分首次翻转与并发幂等）
    again = reg.deprecate("umodel_alpha", "1.0.0", owner_scope="u:abc")
    assert again is not None and again["status"] == RG.PKG_DEPRECATED
    # draft 不可弃用
    reg.register(_FakePkg(version="2.0.0"), owner_scope="u:abc")
    assert reg.deprecate("umodel_alpha", "2.0.0", owner_scope="u:abc") is None
    # 不存在 / owner 不符
    assert reg.deprecate("umodel_alpha", "3.0.0", owner_scope="u:abc") is None
    assert reg.deprecate("umodel_alpha", "1.0.0", owner_scope="u:other") is None


def test_new_version_publish_bypasses_deprecation(reg):
    """弃用不是死锁：同 id 新版本 publish 后 require_published 恢复可得。"""
    _published(reg, "1.0.0")
    reg.deprecate("umodel_alpha", "1.0.0", owner_scope="u:abc")
    _published(reg, "2.0.0")
    row = reg.resolve("umodel_alpha", owner_scope="u:abc",
                      require_published=True)
    assert row is not None and row["version"] == "2.0.0"


def test_project_scoped_resolution_and_deprecation(factory):
    reg = RG.PackageRegistry(factory=factory)
    first = reg.register(_FakePkg(pid="umodel_shared", fp="1" * 64),
                         owner_scope="u:abc", project_id="p1")
    second = reg.register(_FakePkg(pid="umodel_shared", fp="2" * 64),
                          owner_scope="u:abc", project_id="p2")
    assert first["fingerprint"] != second["fingerprint"]
    assert reg.resolve("umodel_shared", owner_scope="u:abc", project_id="p1")["fingerprint"] == "1" * 64
    assert reg.resolve("umodel_shared", owner_scope="u:abc", project_id="p2")["fingerprint"] == "2" * 64
    assert reg.publish("umodel_shared", "1.0.0", owner_scope="u:abc", project_id="p1")
    assert reg.deprecate("umodel_shared", "1.0.0", owner_scope="u:abc", project_id="p1")
    assert reg.resolve("umodel_shared", owner_scope="u:abc", project_id="p1",
                       version="1.0.0", require_published=True) is None
    assert reg.resolve("umodel_shared", owner_scope="u:abc", project_id="p2",
                       version="1.0.0") is not None


def test_f248_publish_is_project_scoped(factory):
    """R5 F248：publish 精确限定 project_id（空串=未归属），不跨项目批量改态。"""
    reg = RG.PackageRegistry(factory=factory)
    reg.register(_FakePkg(pid="umodel_scoped", fp="1" * 64),
                 owner_scope="u:abc", project_id="p1")
    reg.register(_FakePkg(pid="umodel_scoped", fp="2" * 64),
                 owner_scope="u:abc", project_id="p2")
    published = reg.publish(
        "umodel_scoped", "1.0.0", owner_scope="u:abc", project_id="p1")
    assert published is not None and published["status"] == RG.PKG_PUBLISHED
    assert reg.resolve("umodel_scoped", owner_scope="u:abc",
                       project_id="p1")["status"] == RG.PKG_PUBLISHED
    assert reg.resolve("umodel_scoped", owner_scope="u:abc",
                       project_id="p2")["status"] == RG.PKG_DRAFT
    # 不带 project_id（空串）不会命中已归属项目的包行
    assert reg.publish("umodel_scoped", "1.0.0", owner_scope="u:abc") is None
    # 错 org 同样拒绝（路由传入 effective org）
    assert reg.publish(
        "umodel_scoped", "1.0.0", owner_scope="u:abc",
        project_id="p2", org_id="999") is None
    assert reg.resolve("umodel_scoped", owner_scope="u:abc",
                       project_id="p2")["status"] == RG.PKG_DRAFT


# ── service 层（duck-typed registry；typed 语义）────────────────────────


class _FakeReg:
    def __init__(self, row):
        self.row = row
        self.deprecated_calls = []

    def resolve(self, package_id, *, owner_scope, version="",
                require_published=False, project_id=None):
        if self.row is None or version not in ("", self.row["version"]):
            return None
        return dict(self.row)

    def deprecate(self, package_id, version, *, owner_scope, project_id=None):
        self.deprecated_calls.append(version)
        if self.row is not None and self.row.get("status") == "published":
            self.row["status"] = "deprecated"
            return dict(self.row)
        return None


def _service(fake_reg):
    from app.services.model_authoring.service import ModelAuthoringService

    svc = object.__new__(ModelAuthoringService)
    svc._registry = fake_reg  # registry 是惰性 property，写 backing 属性
    return svc


@pytest.mark.asyncio
async def test_deprecate_model_typed_rejections_and_idempotency():
    from app.services.model_authoring.service import ModelAuthoringError

    svc = _service(_FakeReg({"package_id": "umodel_alpha", "version": "1.0.0",
                             "status": "published"}))
    out = await svc.deprecate_model(model_slug="alpha", version="1.0.0",
                                    owner_scope="u:abc")
    assert out["status"] == "deprecated"
    assert out["already_deprecated"] is False
    # 幂等：再次弃用 → already_deprecated=True（无第二次翻转）
    out2 = await svc.deprecate_model(model_slug="alpha", version="1.0.0",
                                     owner_scope="u:abc")
    assert out2["already_deprecated"] is True
    # 不存在 → typed
    with pytest.raises(ModelAuthoringError) as ei:
        await svc.deprecate_model(model_slug="alpha", version="9.9.9",
                                  owner_scope="u:abc")
    assert ei.value.code == "MODEL_NOT_PUBLISHED"
    # draft → typed（只有 published 可弃用）
    svc_draft = _service(_FakeReg({"package_id": "umodel_alpha",
                                   "version": "1.0.0", "status": "draft"}))
    with pytest.raises(ModelAuthoringError) as ed:
        await svc_draft.deprecate_model(model_slug="alpha", version="1.0.0",
                                        owner_scope="u:abc")
    assert ed.value.code == "MODEL_NOT_PUBLISHED"
