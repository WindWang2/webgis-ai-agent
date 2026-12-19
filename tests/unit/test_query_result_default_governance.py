"""QueryResult.total_matching 默认值治理测试（ADR-0352 WP2）。

历史包袱：``total_matching: Optional[int] = 0`` 使「未赋值」与「可证零命中」
在 schema 层不可区分 —— pmtiles/wms/s3/generic 四条路径静默回落 0（2026-12-19
审计），把「未知」谎报成「0 命中」。

治理（ADR-0343 §1 词表的 schema 落地）：
- 默认值语义改为「未知」（``None``）；``0`` 只表示可证零；
- **全部** ``QueryResult(...)`` 构造点必须显式赋值（AST 守卫强制，零白名单）；
- 四条旧回落路径显式赋值的取值逐一路验证。

OpenAPI 兼容（D3 取舍）：默认 0 → None 不改变字段类型/required，
api_compat 判定规则不比较 default → 不构成 BREAKING（快照按显式闸刷新）。
"""
from __future__ import annotations

import ast
from pathlib import Path

from app.schemas.data_fabric_schema import ConnectionProfile, QueryResult, QuerySpec

APP_DIR = Path("app")


# ── schema 默认值 ──────────────────────────────────────────────────────────


def test_schema_default_is_none_not_zero():
    """缺省语义 = 未知（None）：默认值治理的锚点断言。"""
    result = QueryResult(dataset_id="d")
    assert result.total_matching is None, (
        "total_matching default must be None (unknown), never a 0 placeholder")
    # 显式可证零仍是合法取值。
    assert QueryResult(dataset_id="d", total_matching=0).total_matching == 0


def test_default_query_result_serializes_null_total_matching():
    """序列化面：缺省 → null（消费方拿到的是 None，不是 0）。"""
    dumped = QueryResult(dataset_id="d").model_dump()
    assert dumped["total_matching"] is None


# ── 构造点守卫（AST，零白名单）────────────────────────────────────────────


def _query_result_call_sites() -> list[tuple[str, int]]:
    sites: list[tuple[str, int]] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = ""
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name == "QueryResult":
                sites.append((str(path), node.lineno))
    return sites


def test_every_query_result_construction_assigns_total_matching():
    """守卫：app/ 下所有 QueryResult 构造点必须显式传 total_matching。

    「适配器显式赋值」从约定升级为机器强制 —— 新增构造点漏赋值直接红，
    绝不静默回落（原）默认值。

    守卫强度边界（如实声明，review P3-3）：按调用名匹配（``QueryResult(``
    / ``.QueryResult(``），**不**捕获别名 import（``as QR``）、子类/工厂
    间接构造、``model_validate/model_construct`` 路径。2026-12-19 独立复扫
    app/ 全域 40 处构造点全部直接构造、零别名/工厂（review 复核一致）；
    若未来引入此类形态，本守卫不红 —— 需人工扩展匹配规则。
    """
    sites = _query_result_call_sites()
    assert len(sites) >= 30, f"sanity: expected ≥30 construction sites, got {len(sites)}"
    offenders: list[str] = []
    for path, lineno in sites:
        src = Path(path).read_text(encoding="utf-8").splitlines()
        # 以该 Call 节点为根做精确 AST 复扫（避免行级文本误判）。
        tree = ast.parse("\n".join(src))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and node.lineno == lineno):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else (
                    func.attr if isinstance(func, ast.Attribute) else "")
                if name == "QueryResult" and "total_matching" not in {
                        k.arg for k in node.keywords}:
                    offenders.append(f"{path}:{lineno}")
    assert not offenders, (
        "QueryResult constructions missing explicit total_matching "
        f"(ADR-0352 WP2): {offenders}")


# ── 四条旧回落路径的显式取值 ───────────────────────────────────────────────


def test_pmtiles_metadata_answer_explicit_none():
    """pmtiles 元数据应答：tile 容器无行数概念 → 显式 None。"""
    from app.services.data_fabric.adapters.pmtiles_adapter import PMTilesAdapter

    adapter = PMTilesAdapter(ConnectionProfile(
        source_type="pmtiles", name="pmt", endpoint=""))
    result = adapter.query("world_basemap_vector", QuerySpec(limit=1))
    assert result.total_matching is None
    assert result.features == []


def test_wms_metadata_answer_explicit_none():
    """wms 元数据应答：栅格服务无 vector 行数 → 显式 None。"""
    from app.services.data_fabric.adapters.wms_wmts_adapter import WMSWMTSAdapter

    profile = ConnectionProfile(provider_type="wms", endpoint="")
    profile.url = "https://wms.example.com/wms?LAYERS=inv"
    adapter = WMSWMTSAdapter(profile)
    result = adapter.query("inv", QuerySpec(limit=1))
    assert result.total_matching is None


def test_s3_metadata_seam_explicit_none():
    """s3 metadata-only seam：无 feature 行数 → 显式 None。"""
    from app.services.data_fabric.adapters.s3_storage_seam import S3StorageSeam

    adapter = S3StorageSeam(ConnectionProfile(
        source_type="s3", name="s3", options={}))
    result = adapter.query("inv", QuerySpec(limit=1))
    assert result.total_matching is None


def test_generic_demo_explicit_count_not_default():
    """generic demo 样本：可数 → 显式赋过滤后精确计数（绝不回落默认）。"""
    from app.services.data_fabric.connection_manager import GenericDataSourceAdapter

    profile = ConnectionProfile(id="sample", source_type="generic",
                                name="demo", options={"feature_count": 10})
    adapter = GenericDataSourceAdapter(profile)
    result = adapter.query("sample", QuerySpec(limit=3))
    assert result.returned_count == 3
    assert result.total_matching == 10, (
        "demo sample must assign the provable filtered total explicitly")
    assert QueryResult(dataset_id="x", total_matching=None).total_matching is None


def test_materialization_failure_placeholders_explicit_none():
    """物化失败占位聚合：AST 断言两处占位显式传 total_matching=None。"""
    src = Path("app/services/data_fabric/materialization_service.py").read_text()
    assert src.count("total_matching=None") >= 2, (
        "failure placeholder aggregates must assign explicit None")
