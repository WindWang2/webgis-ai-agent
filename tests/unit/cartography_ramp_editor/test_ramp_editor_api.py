"""色带与分级编辑器路由测试（ADR-0346 WP3）—— 守卫 / 纯计算面 / 模板。

真实鉴权闸（无 override 时 401/403）+ classify/validate/preview/templates
全端点行为；模板归属守卫（同 owner_token / 本人创建可见性）。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")

BREAKS = [0.0, 5.0, 10.0, 15.0]


@pytest.fixture(scope="module")
def ramp_env(tmp_path_factory):
    """模块级引擎 + 每测试清表（create_all 全模型注册表成本摊薄）。"""
    from fastapi import FastAPI, HTTPException
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from fastapi.exceptions import RequestValidationError

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base, get_db
    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )
    import app.models  # noqa: F401
    from app.api.routes.ramp_editor import router as ramp_router
    from app.core.auth import get_current_user, get_owner_token

    d = tmp_path_factory.mktemp("ramp_api")
    engine = create_engine(
        f"sqlite:///{d}/ramp.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)

    app = FastAPI()
    app.add_exception_handler(
        StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(
        RequestValidationError, unified_validation_exception_handler)
    app.include_router(ramp_router, prefix="/api/v1")

    state: dict = {"user_id": "alice", "token": None, "auth": True}

    def override_db():
        db = sess()
        try:
            yield db
        finally:
            db.close()

    def override_user():
        if not state["auth"]:
            raise HTTPException(status_code=401, detail="unauthorized")
        return {"user_id": state["user_id"]}

    def override_token():
        return state["token"]

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_owner_token] = override_token

    client = fastapi_testclient.TestClient(app)

    def clean():
        from sqlalchemy import delete

        from app.models.ramp_editor import CartographyRampTemplate

        s = sess()
        s.execute(delete(CartographyRampTemplate))
        s.commit()
        s.close()

    yield {"client": client, "state": state, "clean": clean, "sess": sess}
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_table(ramp_env):
    ramp_env["clean"]()
    yield
    ramp_env["clean"]()


def _create_template(ramp_env, name="my-ramp", palette="YlOrRd",
                     breaks=None, token=None, user_id=None):
    state = ramp_env["state"]
    if user_id is not None:
        state["user_id"] = user_id
    if token is not None:
        state["token"] = token
    return ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/templates", json={
            "name": name, "method": "manual", "breaks": breaks or BREAKS,
            "palette": palette})


# ── 鉴权闸 ───────────────────────────────────────────────────────────


def test_endpoints_require_authentication(ramp_env):
    """认证依赖被 401 依赖替换时端点不可达（零 PUBLIC_MUTATING 新增）。"""
    ramp_env["state"]["auth"] = False
    try:
        r = ramp_env["client"].post(
            "/api/v1/cartography/ramp-editor/classify", json={
                "values": [1, 2, 3], "method": "quantiles", "k": 2})
        assert r.status_code in (401, 403), r.text
    finally:
        ramp_env["state"]["auth"] = True


# ── classify ─────────────────────────────────────────────────────────


def test_classify_quantiles_counts_partition(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify",
        json={"values": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
              "method": "quantiles", "k": 4})
    assert r.status_code == 200, r.text
    body = r.json()["result"]
    assert len(body["breaks"]) == 5
    assert sum(body["counts"]) == 8


def test_classify_deterministic_over_api(ramp_env):
    payload = {"values": [3.0, 7.0, 1.0, 5.0, 9.0, 2.0, 8.0, 4.0],
               "method": "natural_breaks", "k": 3}
    r1 = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify", json=payload)
    r2 = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify", json=payload)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json() == r2.json()  # 确定性（ADR-0346 Oracle）


def test_classify_manual_breaks_ok(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify",
        json={"values": [], "method": "manual", "k": 3,
              "manual_breaks": BREAKS})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["breaks"] == BREAKS


def test_classify_manual_count_mismatch_422(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify",
        json={"values": [], "method": "manual", "k": 4,
              "manual_breaks": BREAKS})
    assert r.status_code == 422
    assert r.json()["data"]["code"] == "classify_breaks_count_mismatch"


def test_classify_k_out_of_domain_422(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/classify",
        json={"values": [1.0], "method": "quantiles", "k": 99})
    assert r.status_code in (422, 400)  # pydantic 域闸先拦


# ── validate / catalog ───────────────────────────────────────────────


def test_validate_named_palette_ok(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/validate",
        json={"palette": "YlOrRd", "breaks": BREAKS})
    assert r.status_code == 200, r.text
    v = r.json()["validation"]
    assert v["valid"] is True and v["errors"] == []
    assert len(v["colors"]) == 3


def test_validate_custom_count_mismatch_nonblocking_200(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/validate",
        json={"custom_colors": ["#ff0000", "#00ff00"], "breaks": BREAKS})
    assert r.status_code == 200
    v = r.json()["validation"]
    assert v["valid"] is False
    assert v["errors"][0]["code"] == "ramp_color_count_mismatch"


def test_validate_ambiguous_source_422(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/validate",
        json={"palette": "Blues", "custom_colors": ["#112233", "#445566"],
              "breaks": BREAKS})
    assert r.status_code == 422
    assert r.json()["data"]["code"] == "ramp_source_ambiguous"


def test_catalog_lists_authoritative_palettes(ramp_env):
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/catalog")
    assert r.status_code == 200, r.text
    names = [p["name"] for p in r.json()["catalog"]["palettes"]]
    assert len(names) == 18 and "YlOrRd" in names


# ── preview ──────────────────────────────────────────────────────────


def test_preview_legend_projection_zero_mutation(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/preview",
        json={"layer_id": "lyr-1", "field": "pop", "breaks": BREAKS,
              "palette": "YlOrRd"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["zero_mutation"] is True
    assert "candidate_mapspec_absent" in body["preview"]["disclosures"]
    assert body["legend_spec"].get("breaks") == BREAKS
    assert len(body["colors"]) == 3


def test_preview_invalid_ramp_reports_not_compiles(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/preview",
        json={"layer_id": "lyr-1", "field": "pop", "breaks": BREAKS,
              "palette": "NoSuchPalette"})
    assert r.status_code == 200
    body = r.json()
    assert body["validation"]["valid"] is False
    assert body["preview"]["compiled"] is False  # 校验失败不编译


# ── templates（归属守卫）─────────────────────────────────────────────


def test_template_create_and_list(ramp_env):
    r = _create_template(ramp_env)
    assert r.status_code == 201, r.text
    tpl = r.json()["template"]
    assert tpl["name"] == "my-ramp" and tpl["class_count"] == 3
    assert tpl["palette_name"] == "YlOrRd"
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/templates")
    names = [t["name"] for t in r.json()["templates"]]
    assert names == ["my-ramp"]


def test_template_invalid_colors_rejected(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/templates", json={
            "name": "bad", "method": "manual", "breaks": BREAKS,
            "custom_colors": ["#ff0000", "#00ff00"]})
    assert r.status_code == 422
    assert r.json()["data"]["code"] == "ramp_template_validation_failed"
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/templates")
    assert r.json()["templates"] == []  # 半非法模板不落库


def test_template_breaks_not_ascending_rejected(ramp_env):
    r = ramp_env["client"].post(
        "/api/v1/cartography/ramp-editor/templates", json={
            "name": "bad", "method": "manual", "palette": "Blues",
            "breaks": [10.0, 5.0, 0.0]})
    assert r.status_code == 422
    assert r.json()["data"]["code"] == "classify_breaks_not_ascending"


def test_template_ownership_visibility(ramp_env):
    r = _create_template(ramp_env, name="tok-ramp", token="tok-A",
                         user_id="alice")
    assert r.status_code == 201
    ramp_env["state"]["user_id"] = "bob"
    ramp_env["state"]["token"] = "tok-A"
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/templates")
    # 同 owner_token 域可见（B 用户带同 token）。
    assert [t["name"] for t in r.json()["templates"]] == ["tok-ramp"]
    ramp_env["state"]["user_id"] = "carol"
    ramp_env["state"]["token"] = None
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/templates")
    # 无 token 且非创建者 → 不可见（归属守卫）。
    assert r.json()["templates"] == []


def test_templates_empty_honest(ramp_env):
    r = ramp_env["client"].get("/api/v1/cartography/ramp-editor/templates")
    assert r.status_code == 200
    assert r.json()["templates"] == []
