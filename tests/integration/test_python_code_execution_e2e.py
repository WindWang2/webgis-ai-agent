"""End-to-end integration tests for production Python code & script execution (Milestone 3)."""
from __future__ import annotations

import base64
from collections import OrderedDict
import json
from pathlib import Path
import uuid

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

import app.agent_pi_bridge as agent_pi_bridge_mod
from app.agent_pi_bridge import (
    _dispatch_result_cache,
    _session_executed_sets,
    get_cached_dispatch_result,
    register_active_pi_turn,
    set_tool_registry,
    unregister_active_pi_turn,
)
from app.api.routes import map as map_routes, pi_tools as pi_tools_routes
from app.core import database as core_database
from app.core.auth import get_current_user_optional_with_version
from app.core.bridge_secret import get_bridge_secret
from app.core.config import settings
from app.models.db_model import AnalysisTask, Conversation
from app.models.project import Project
from app.models.report import Report
from app.models.upload import UploadRecord
from app.services import artifact_registry, export_storage
from app.services.chat.pi_event_mapper import map_event_to_sse
from app.services.chat.pi_native_surface import (
    EXECUTE_PROXY_NAME,
    pi_surface_for_spawn,
    registered_surface_names,
    resolve_pi_tool_call,
)
from app.services.chat.pi_result_abi import abi_tool_response
from app.services.chat.pi_turn_context import issue_turn_token
from app.services.generated_files import catalog as generated_files_catalog
from app.services.llm_result_formatter import MSG_MAX_BYTES, is_error_dict, slim_tool_result
from app.services.session_data import session_data_manager
from app.services.tool_dispatch_service import ToolDispatchService
from app.tools import init_tools
from app.tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def full_registry() -> ToolRegistry:
    registry = ToolRegistry()
    init_tools(registry)
    return registry


class _E2EContext:
    def __init__(
        self,
        *,
        session_id: str,
        data_dir: Path,
        registry: ToolRegistry,
        dispatch_service: ToolDispatchService,
        sync_session_factory: sessionmaker,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self.session_id = session_id
        self.data_dir = data_dir
        self.registry = registry
        self.dispatch_service = dispatch_service
        self.sync_session_factory = sync_session_factory
        self.async_session_factory = async_session_factory


@pytest.fixture
async def e2e_ctx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    full_registry: ToolRegistry,
) -> _E2EContext:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))

    receipts: OrderedDict[str, str] = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)
    monkeypatch.setattr(map_routes, "_EXPORT_OWNERS", receipts)

    db_path = tmp_path / "e2e_python_exec.db"
    sync_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with async_engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: core_database.Base.metadata.create_all(
                sync_conn,
                tables=[
                    Conversation.__table__,
                    UploadRecord.__table__,
                    Report.__table__,
                    AnalysisTask.__table__,
                    Project.__table__,
                ],
            )
        )

    sync_factory = sessionmaker(bind=sync_engine)
    async_factory = async_sessionmaker(async_engine, expire_on_commit=False)
    monkeypatch.setattr(core_database, "SessionLocal", sync_factory)

    session_id = f"py-e2e-{uuid.uuid4().hex[:10]}"
    with sync_factory() as db:
        db.add(Conversation(id=session_id, user_id="e2e-owner", title="Python E2E"))
        db.commit()

    set_tool_registry(full_registry)
    _session_executed_sets.pop(session_id, None)
    _dispatch_result_cache.clear()
    await session_data_manager.clear_session(session_id)

    try:
        yield _E2EContext(
            session_id=session_id,
            data_dir=data_dir,
            registry=full_registry,
            dispatch_service=ToolDispatchService(registry=full_registry),
            sync_session_factory=sync_factory,
            async_session_factory=async_factory,
        )
    finally:
        agent_pi_bridge_mod._tool_registry = None
        _session_executed_sets.pop(session_id, None)
        _dispatch_result_cache.clear()
        await session_data_manager.clear_session(session_id)
        await async_engine.dispose()
        sync_engine.dispose()


def _tc(call_id: str, name: str, arguments: dict[str, object]) -> dict[str, object]:
    return {
        "id": call_id,
        "function": {
            "name": name,
            "arguments": arguments,
        },
    }


@pytest.mark.asyncio
async def test_e2e_python_programming_multifile_and_self_debug_cycle(
    e2e_ctx: _E2EContext,
) -> None:
    """Scenario 1: multi-file module creation -> deliberate runtime bug ->
    error classification & non-blocking retry -> fix & deterministic CLI args run.
    """
    sid = e2e_ctx.session_id
    svc = e2e_ctx.dispatch_service
    executed_tools: set[tuple[str, str]] = set()

    # 1) Create helper module lib_stats.py via python_workspace
    buggy_module = (
        "def summarize_series(values: list[float], scale: float) -> dict[str, object]:\n"
        "    mean = sum(values) / len(values)\n"
        "    span = max(values) - min(values)\n"
        "    # Deliberate bug: fails with ZeroDivisionError on constant series\n"
        "    normalized = [round((v - mean) / span, 4) for v in values]\n"
        "    return {\n"
        "        'mean': round(mean * scale, 4),\n"
        "        'scaled_sum': round(sum(values) * scale, 4),\n"
        "        'normalized': normalized,\n"
        "    }\n"
    )
    ws_write = await svc.dispatch(
        _tc(
            "tc-s1-write-buggy",
            "python_workspace",
            {"action": "write", "path": "lib_stats.py", "content": buggy_module},
        ),
        sid,
        executed_tools,
    )
    assert ws_write.status == "ok"
    assert isinstance(ws_write.raw_result, dict)
    assert ws_write.raw_result["path"] == "lib_stats.py"

    # 2) Run execute_python importing lib_stats with CLI args -> trigger ZeroDivisionError
    runner_code = (
        "import argparse\n"
        "from lib_stats import summarize_series\n\n"
        "parser = argparse.ArgumentParser()\n"
        "parser.add_argument('--scale', type=float, required=True)\n"
        "parser.add_argument('--values', type=str, required=True)\n"
        "ns = parser.parse_args()\n"
        "nums = [float(x) for x in ns.values.split(',')]\n"
        "var_summary = summarize_series(nums, ns.scale)\n"
        "const_summary = summarize_series([5.0, 5.0, 5.0], ns.scale)\n"
        "msg = (\n"
        "    f'COMPUTATION_COMPLETE scale={ns.scale} '\n"
        "    f'mean={var_summary[\"mean\"]} scaled_sum={var_summary[\"scaled_sum\"]} '\n"
        "    f'const_mean={const_summary[\"mean\"]} count={len(nums)}'\n"
        ")\n"
        "print(msg)\n"
        "RESULT = {\n"
        "    'scale': ns.scale,\n"
        "    'variable': var_summary,\n"
        "    'constant': const_summary,\n"
        "}\n"
    )
    exec_args: dict[str, object] = {
        "code": runner_code,
        "save_as": "run_stats.py",
        "args": ["--scale", "2.0", "--values", "10,20,40"],
    }
    count_before_fail = len(executed_tools)
    err_disp = await svc.dispatch(
        _tc("tc-s1-fail", "execute_python", exec_args),
        sid,
        executed_tools,
    )
    assert err_disp.status == "error"
    assert len(executed_tools) == count_before_fail, "Failed call must not remain in executed_tools"
    assert isinstance(err_disp.raw_result, dict)
    assert is_error_dict(err_disp.raw_result) is True
    assert err_disp.raw_result["code"] == "PYTHON_EXECUTION_ERROR"
    assert "ZeroDivisionError" in str(err_disp.raw_result.get("stderr", ""))
    assert err_disp.raw_result.get("correction_hint")
    assert "ZeroDivisionError" in err_disp.llm_payload

    pi_err = abi_tool_response(
        "tc-s1-fail",
        err_disp.llm_payload,
        err_disp.raw_result,
        err_disp,
    )
    assert pi_err.isError is True
    assert pi_err.details["resultAbi"]["status"] == "error"
    assert pi_err.details["resultAbi"]["error"]["code"] == "PYTHON_EXECUTION_ERROR"

    # 3) Fix lib_stats.py via python_workspace and retry the exact execute_python call
    fixed_module = (
        "def summarize_series(values: list[float], scale: float) -> dict[str, object]:\n"
        "    mean = sum(values) / len(values)\n"
        "    span = max(values) - min(values)\n"
        "    normalized = [\n"
        "        0.0 if span == 0 else round((v - mean) / span, 4)\n"
        "        for v in values\n"
        "    ]\n"
        "    return {\n"
        "        'mean': round(mean * scale, 4),\n"
        "        'scaled_sum': round(sum(values) * scale, 4),\n"
        "        'normalized': normalized,\n"
        "    }\n"
    )
    ws_fix = await svc.dispatch(
        _tc(
            "tc-s1-write-fixed",
            "python_workspace",
            {"action": "write", "path": "lib_stats.py", "content": fixed_module},
        ),
        sid,
        executed_tools,
    )
    assert ws_fix.status == "ok"

    ok_disp = await svc.dispatch(
        _tc("tc-s1-retry", "execute_python", exec_args),
        sid,
        executed_tools,
    )
    assert ok_disp.status == "ok", f"Expected ok retry, got {ok_disp.error_msg} / {ok_disp.llm_payload}"
    assert isinstance(ok_disp.raw_result, dict)
    assert ok_disp.raw_result["exit_code"] == 0
    assert ok_disp.raw_result["result_data"] == {
        "scale": 2.0,
        "variable": {
            "mean": 46.6667,
            "scaled_sum": 140.0,
            "normalized": [-0.4444, -0.1111, 0.5556],
        },
        "constant": {
            "mean": 10.0,
            "scaled_sum": 30.0,
            "normalized": [0.0, 0.0, 0.0],
        },
    }

    assert len(ok_disp.llm_payload.encode("utf-8")) <= MSG_MAX_BYTES
    slim_json = json.loads(ok_disp.llm_payload)
    assert len(slim_json["stdout"]) > 80
    assert "COMPUTATION_COMPLETE scale=2.0" in slim_json["stdout"]
    assert slim_json["result_data"]["variable"]["scaled_sum"] == 140.0

    # Confirm executed_tools recorded the successful execution (duplicate now repeats)
    assert len(executed_tools) > count_before_fail
    repeat_disp = await svc.dispatch(
        _tc("tc-s1-repeat", "execute_python", exec_args),
        sid,
        executed_tools,
    )
    assert repeat_disp.status == "repeated"


@pytest.mark.asyncio
async def test_e2e_tabular_data_processing_and_export_download(
    e2e_ctx: _E2EContext,
) -> None:
    """Scenario 2: UploadRecord CSV + SessionDataManager JSON ref -> pandas/numpy/scipy
    statistical analysis -> artifact_registry + generated_files catalog + export download auth.
    """
    sid = e2e_ctx.session_id
    svc = e2e_ctx.dispatch_service
    executed_tools: set[tuple[str, str]] = set()

    # 1) Seed CSV upload in isolated DB + DATA_DIR
    upload_dir = e2e_ctx.data_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    csv_path = upload_dir / "soil_yield_samples.csv"
    csv_rows = [
        "sample_id,zone,nitrogen_mg,yield_kg",
        "1,North,10,31.0",
        "2,North,20,49.0",
        "3,North,30,71.0",
        "4,North,40,89.0",
        "5,North,50,110.0",
        "6,North,15,41.0",
        "7,North,25,59.0",
        "8,North,35,81.0",
        "9,North,45,99.0",
        "10,North,25,9999.0",
        "11,South,15,40.0",
        "12,South,25,62.0",
        "13,South,35,78.0",
        "14,South,45,102.0",
        "15,South,55,118.0",
        "16,South,20,51.0",
        "17,South,30,70.0",
        "18,South,40,91.0",
        "19,South,50,109.0",
        "20,South,30,10500.0",
    ]
    csv_path.write_text("\n".join(csv_rows) + "\n", encoding="utf-8")

    with e2e_ctx.sync_session_factory() as db:
        upload_rec = UploadRecord(
            filename="uploads/soil_yield_samples.csv",
            original_name="soil_yield_samples.csv",
            file_type="vector",
            format="csv",
            file_size=csv_path.stat().st_size,
            session_id=sid,
        )
        db.add(upload_rec)
        db.commit()
        upload_id = int(upload_rec.id)

    # 2) Store threshold/config JSON ref in session_data_manager
    config_payload = {
        "z_threshold": 2.5,
        "group_col": "zone",
        "x_col": "nitrogen_mg",
        "y_col": "yield_kg",
    }
    config_ref = await session_data_manager.store(sid, config_payload, prefix="data")
    assert config_ref.startswith("ref:data-")

    # 3) Dispatch execute_python with both refs using pandas, numpy, scipy.stats
    analysis_code = (
        "import json\n"
        "import numpy as np\n"
        "import pandas as pd\n"
        "from scipy import stats\n\n"
        "with open('_inputs/manifest.json', 'r', encoding='utf-8') as f:\n"
        "    manifest = json.load(f)['inputs']\n\n"
        "csv_path = next(v['relative_path'] for k, v in manifest.items() if k.startswith('upload:'))\n"
        "cfg_path = next(v['relative_path'] for k, v in manifest.items() if k.startswith('ref:data-'))\n"
        "df = pd.read_csv(csv_path)\n"
        "cfg = json.load(open(cfg_path, 'r', encoding='utf-8'))\n\n"
        "y_col = cfg['y_col']\n"
        "x_col = cfg['x_col']\n"
        "grp_col = cfg['group_col']\n"
        "z_scores = np.abs((df[y_col] - df[y_col].mean()) / df[y_col].std(ddof=0))\n"
        "clean = df.loc[z_scores <= cfg['z_threshold']].copy()\n"
        "removed_ids = sorted(int(v) for v in df.loc[z_scores > cfg['z_threshold'], 'sample_id'].tolist())\n\n"
        "grouped_df = clean.groupby(grp_col, as_index=False)[y_col].agg(['count', 'mean', 'std'])\n"
        "grouped_df.to_csv('summary_report.csv', index=False)\n\n"
        "grouped_dict = {\n"
        "    str(row[grp_col]): {\n"
        "        'count': int(row['count']),\n"
        "        'mean': float(row['mean']),\n"
        "        'std': float(row['std']),\n"
        "    }\n"
        "    for _, row in grouped_df.iterrows()\n"
        "}\n"
        "pearson_res = stats.pearsonr(clean[x_col], clean[y_col])\n"
        "reg_res = stats.linregress(clean[x_col], clean[y_col])\n\n"
        "analysis_payload = {\n"
        "    'raw_rows': int(len(df)),\n"
        "    'clean_rows': int(len(clean)),\n"
        "    'removed_ids': removed_ids,\n"
        "    'grouped': grouped_dict,\n"
        "    'pearson_r': float(pearson_res.statistic),\n"
        "    'pearson_p': float(pearson_res.pvalue),\n"
        "    'slope': float(reg_res.slope),\n"
        "    'intercept': float(reg_res.intercept),\n"
        "}\n"
        "with open('analysis.json', 'w', encoding='utf-8') as f:\n"
        "    json.dump(analysis_payload, f, indent=2)\n\n"
        "print(\n"
        "    f'TABULAR_ANALYSIS_DONE raw={len(df)} clean={len(clean)} '\n"
        "    f'removed={removed_ids} pearson_r={pearson_res.statistic:.6f} '\n"
        "    f'slope={reg_res.slope:.6f} intercept={reg_res.intercept:.6f}'\n"
        ")\n"
        "RESULT = analysis_payload\n"
    )
    disp = await svc.dispatch(
        _tc(
            "tc-s2-tabular",
            "execute_python",
            {
                "code": analysis_code,
                "save_as": "analyze_soil.py",
                "input_refs": [f"upload:{upload_id}", config_ref],
            },
        ),
        sid,
        executed_tools,
    )
    assert disp.status == "ok", f"Tabular analysis failed: {disp.error_msg} / {disp.llm_payload}"
    assert isinstance(disp.raw_result, dict)

    rdata = disp.raw_result["result_data"]
    assert rdata["raw_rows"] == 20
    assert rdata["clean_rows"] == 18
    assert rdata["removed_ids"] == [10, 20]
    assert rdata["grouped"]["North"]["count"] == 9
    assert rdata["grouped"]["North"]["mean"] == pytest.approx(70.0, rel=1e-6)
    assert rdata["grouped"]["North"]["std"] == pytest.approx(27.037011669, rel=1e-6)
    assert rdata["grouped"]["South"]["count"] == 9
    assert rdata["grouped"]["South"]["mean"] == pytest.approx(80.111111111, rel=1e-6)
    assert rdata["grouped"]["South"]["std"] == pytest.approx(26.830227564, rel=1e-6)
    assert rdata["pearson_r"] == pytest.approx(0.9990229315, rel=1e-6)
    assert rdata["pearson_p"] == pytest.approx(4.1631131265e-23, rel=1e-4)
    assert rdata["slope"] == pytest.approx(1.9670682731, rel=1e-6)
    assert rdata["intercept"] == pytest.approx(11.1258366801, rel=1e-6)

    # 4) Verify artifacts registered in artifact_registry & generated_files catalog
    artifacts = disp.raw_result["artifacts"]
    by_ws = {art["workspace_path"]: art for art in artifacts}
    assert {"summary_report.csv", "analysis.json"} <= set(by_ws.keys())

    for art in (by_ws["summary_report.csv"], by_ws["analysis.json"]):
        ref_id = art["ref_id"]
        assert ref_id.startswith("ref:export/pyexec_")
        assert export_storage.get_export_owner(art["filename"]) == f"session:{sid}"
        reg = await artifact_registry.get_artifact(sid, ref_id)
        assert reg is not None
        assert reg.producer_tool == "execute_python"
        assert set(reg.inputs) == {f"upload:{upload_id}", config_ref}

    async with e2e_ctx.async_session_factory() as async_db:
        session_catalog = await generated_files_catalog.list_session_files(
            async_db,
            sid,
            {"user_id": "e2e-owner"},
            None,
        )
    catalog_by_id = {item.id: item for item in session_catalog.items}
    for ws_name in ("summary_report.csv", "analysis.json"):
        ref_id = by_ws[ws_name]["ref_id"]
        assert ref_id in catalog_by_id
        cat_item = catalog_by_id[ref_id]
        assert cat_item.source == "export"
        assert cat_item.status == "ready"
        assert cat_item.download_url

    # 5) Verify export download route (signed owner URL -> 200, anon unsigned -> 401, intruder -> 403)
    download_app = FastAPI()
    download_app.include_router(map_routes.router, prefix="/api/v1")
    current_test_user: dict[str, str] = {"user_id": "anonymous"}
    download_app.dependency_overrides[get_current_user_optional_with_version] = (
        lambda: current_test_user
    )

    transport = ASGITransport(app=download_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        csv_art = by_ws["summary_report.csv"]
        json_art = by_ws["analysis.json"]

        # Signed download works without bearer (capability token proves ownership)
        resp_csv = await client.get(csv_art["download_url"])
        assert resp_csv.status_code == 200
        assert "North,9,70.0" in resp_csv.text
        assert "South,9,80.1111" in resp_csv.text

        resp_json = await client.get(json_art["download_url"])
        assert resp_json.status_code == 200
        downloaded_analysis = resp_json.json()
        assert downloaded_analysis["clean_rows"] == 18
        assert downloaded_analysis["removed_ids"] == [10, 20]

        # Unsigned anonymous access is rejected with 401
        anon_resp = await client.get(f"/api/v1/export/download/{csv_art['filename']}")
        assert anon_resp.status_code == 401

        # Unsigned different authenticated user is rejected with 403
        current_test_user = {"user_id": "intruder-user"}
        intruder_resp = await client.get(f"/api/v1/export/download/{csv_art['filename']}")
        assert intruder_resp.status_code == 403

    # 6) Verify slim_tool_result & llm_payload preserve stdout (>80 chars), result_data, artifacts
    assert len(disp.llm_payload.encode("utf-8")) <= MSG_MAX_BYTES
    parsed_llm = json.loads(disp.llm_payload)
    assert len(parsed_llm["stdout"]) > 80
    assert "TABULAR_ANALYSIS_DONE raw=20 clean=18" in parsed_llm["stdout"]
    assert parsed_llm["result_data"]["clean_rows"] == 18
    assert len(parsed_llm["artifacts"]) >= 2

    reslimmed = json.loads(
        slim_tool_result(
            disp.raw_result,
            json.dumps(disp.raw_result, ensure_ascii=False),
            None,
        )
    )
    assert len(reslimmed["stdout"]) > 80
    assert reslimmed["result_data"]["pearson_r"] == pytest.approx(0.9990229315, rel=1e-6)


@pytest.mark.asyncio
async def test_e2e_geospatial_analysis_and_chart_via_pi_dispatch(
    e2e_ctx: _E2EContext,
) -> None:
    """Scenario 3: GeoJSON FeatureCollection in SessionDataManager -> Pi webgis_execute path
    (/api/v1/pi-tools/execute -> dispatch_tool -> ToolDispatchService) running geopandas,
    shapely, and matplotlib -> geojson_refs without raw geojson auto-mount + chart.png preview.
    """
    sid = e2e_ctx.session_id
    turn_id = f"turn-{uuid.uuid4().hex[:8]}"

    # 1) Store GeoJSON FeatureCollection in session_data_manager
    stations_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.060, 30.670]},
                "properties": {"station": "S1", "pm25": 42},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.072, 30.670]},
                "properties": {"station": "S2", "pm25": 58},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.060, 30.682]},
                "properties": {"station": "S3", "pm25": 35},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.200, 30.800]},
                "properties": {"station": "S4", "pm25": 24},
            },
        ],
    }
    stations_ref = await session_data_manager.store(sid, stations_fc, prefix="geojson")
    assert stations_ref.startswith("ref:geojson-")

    # 2) Verify Pi surface & resolve_pi_tool_call resolution for webgis_execute -> execute_python
    surface = pi_surface_for_spawn(e2e_ctx.registry)
    surface_tools = {entry["name"]: entry for entry in surface["tools"]}
    assert surface_tools["execute_python"]["exposure"] == "deferred"

    reg_names = registered_surface_names(e2e_ctx.registry)
    assert "execute_python" in reg_names
    geo_code = (
        "import json\n"
        "import geopandas as gpd\n"
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n\n"
        "with open('_inputs/manifest.json', 'r', encoding='utf-8') as f:\n"
        "    manifest = json.load(f)['inputs']\n"
        "gj_path = manifest[next(iter(manifest))]['relative_path']\n\n"
        "gdf = gpd.read_file(gj_path)\n"
        "if gdf.crs is None:\n"
        "    gdf = gdf.set_crs('EPSG:4326')\n"
        "proj = gdf.to_crs('EPSG:32648')\n"
        "buffered = proj.copy()\n"
        "buffered['geometry'] = proj.geometry.buffer(1000.0)\n"
        "buffered['buffer_area_km2'] = (buffered.geometry.area / 1e6).round(6)\n\n"
        "centroids_wgs84 = buffered.geometry.centroid.to_crs('EPSG:4326')\n"
        "mean_cx = round(float(centroids_wgs84.x.mean()), 6)\n"
        "mean_cy = round(float(centroids_wgs84.y.mean()), 6)\n"
        "union_area_km2 = round(float(buffered.geometry.union_all().area / 1e6), 6)\n"
        "inter_pairs = [\n"
        "    [str(buffered['station'].iloc[i]), str(buffered['station'].iloc[j])]\n"
        "    for i in range(len(buffered))\n"
        "    for j in range(i + 1, len(buffered))\n"
        "    if buffered.geometry.iloc[i].intersects(buffered.geometry.iloc[j])\n"
        "]\n\n"
        "out_wgs84 = buffered.to_crs('EPSG:4326')\n"
        "out_wgs84.to_file('buffered.geojson', driver='GeoJSON')\n\n"
        "fig, ax = plt.subplots(figsize=(5, 3.2))\n"
        "ax.bar(gdf['station'], gdf['pm25'], color=['#4e79a7', '#e15759', '#76b7b2', '#59a14f'])\n"
        "ax.set_title('Station PM2.5 Concentration')\n"
        "ax.set_ylabel('PM2.5 (ug/m3)')\n"
        "fig.tight_layout()\n"
        "fig.savefig('chart.png', dpi=100)\n"
        "plt.close(fig)\n\n"
        "print(\n"
        "    f'GEO_ANALYSIS_DONE features={len(out_wgs84)} '\n"
        "    f'intersections={len(inter_pairs)} union_area_km2={union_area_km2} '\n"
        "    f'mean_centroid=({mean_cx},{mean_cy})'\n"
        ")\n"
        "RESULT = {\n"
        "    'feature_count': int(len(out_wgs84)),\n"
        "    'intersection_pairs': inter_pairs,\n"
        "    'union_area_km2': union_area_km2,\n"
        "    'mean_centroid': [mean_cx, mean_cy],\n"
        "}\n"
    )
    proxy_args: dict[str, object] = {
        "toolName": "execute_python",
        "arguments": {
            "code": geo_code,
            "input_refs": [stations_ref],
        },
    }
    resolved = resolve_pi_tool_call(
        EXECUTE_PROXY_NAME,
        proxy_args,
        registered_surface=reg_names,
    )
    assert resolved.kind == "execute"
    assert resolved.name == "execute_python"

    # 3) Dispatch through real /api/v1/pi-tools/execute route -> dispatch_tool -> ToolDispatchService
    pi_app = FastAPI()
    pi_app.include_router(pi_tools_routes.router, prefix="/api/v1")

    tool_call_id = f"tc-s3-geo-{uuid.uuid4().hex[:8]}"
    secret = get_bridge_secret()
    turn_token = issue_turn_token(secret, sid, turn_id)
    await register_active_pi_turn(sid, turn_id)
    try:
        transport = ASGITransport(app=pi_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            http_resp = await client.post(
                "/api/v1/pi-tools/execute",
                headers={"X-Pi-Bridge-Secret": secret},
                json={
                    "toolCallId": tool_call_id,
                    "name": EXECUTE_PROXY_NAME,
                    "arguments": proxy_args,
                    "turnToken": turn_token,
                },
            )
    finally:
        await unregister_active_pi_turn(sid, turn_id)

    assert http_resp.status_code == 200, http_resp.text
    pi_payload = http_resp.json()
    assert pi_payload["toolCallId"] == tool_call_id
    assert pi_payload["isError"] is False

    # Verify Pi content carries text + native PNG image preview
    content_blocks = pi_payload["content"]
    assert content_blocks[0]["type"] == "text"
    llm_body = json.loads(content_blocks[0]["text"])
    assert len(llm_body["stdout"]) > 80
    assert "GEO_ANALYSIS_DONE features=4 intersections=3" in llm_body["stdout"]
    assert llm_body["result_data"]["union_area_km2"] == pytest.approx(10.833438, rel=1e-4)
    assert llm_body["result_data"]["mean_centroid"] == pytest.approx([104.098, 30.7055], abs=1e-4)
    assert llm_body["result_data"]["intersection_pairs"] == [
        ["S1", "S2"],
        ["S1", "S3"],
        ["S2", "S3"],
    ]

    image_blocks = [blk for blk in content_blocks if blk.get("type") == "image"]
    assert len(image_blocks) == 1
    assert image_blocks[0]["mimeType"] == "image/png"
    decoded_png = base64.b64decode(image_blocks[0]["data"])
    assert decoded_png.startswith(b"\x89PNG\r\n\x1a\n")

    # 4) Verify cached ToolDispatchResult & SSE adapter: NO raw top-level geojson auto-mounted
    cached = get_cached_dispatch_result(tool_call_id, sid)
    assert cached is not None
    assert cached.status == "ok"
    assert cached.geojson_ref is None, "execute_python must NOT auto-mount raw geojson as a map layer"
    assert isinstance(cached.raw_result, dict)
    assert "geojson" not in cached.raw_result
    assert cached.raw_result.get("type") != "FeatureCollection"
    assert "geojson" not in (pi_payload["details"].get("resultAbi", {}).get("refs", {}))

    # Verify geojson_refs contains ref:geojson-... resolvable via session_data_manager
    geojson_refs = cached.raw_result["geojson_refs"]
    assert len(geojson_refs) == 1
    out_gref = geojson_refs[0]
    assert out_gref.startswith("ref:geojson-")
    stored_fc = await session_data_manager.get(sid, out_gref)
    assert isinstance(stored_fc, dict)
    assert stored_fc["type"] == "FeatureCollection"
    assert len(stored_fc["features"]) == 4
    assert stored_fc["features"][0]["geometry"]["type"] == "Polygon"
    assert stored_fc["features"][0]["properties"]["buffer_area_km2"] > 3.0

    # Verify PNG artifact persisted & result_images matches
    by_ws = {art["workspace_path"]: art for art in cached.raw_result["artifacts"]}
    assert {"buffered.geojson", "chart.png"} <= set(by_ws.keys())
    png_art = by_ws["chart.png"]
    assert png_art["ref_id"].startswith("ref:export/pyexec_")
    assert png_art["ref_id"].endswith(".png")
    exported_png = e2e_ctx.data_dir / "exports" / png_art["filename"]
    assert exported_png.is_file()
    assert exported_png.read_bytes() == decoded_png

    assert len(cached.result_images) == 1
    assert cached.result_images[0] == {
        "type": "image",
        "mimeType": "image/png",
        "data": image_blocks[0]["data"],
    }

    sse_event = map_event_to_sse(
        {
            "type": "tool_execution_end",
            "toolCallId": tool_call_id,
            "toolName": EXECUTE_PROXY_NAME,
            "result": {},
            "isError": False,
        },
        sid,
        cache_lookup=get_cached_dispatch_result,
    )
    assert sse_event is not None
    assert "step_result" in sse_event
    assert "geojson_ref" not in sse_event
