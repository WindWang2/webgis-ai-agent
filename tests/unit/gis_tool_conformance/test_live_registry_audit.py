"""G03 活 registry 审计基线（W4 棘轮）。

对完整离线引导的 registry（init_tools 同款口径）跑 8 面对账，钉住：

- **fail = 0**：结构性破损（悬空引用/不可达/投影逐出）不允许存在；
- **contract_divergence = 0**：schema × parameter_contract 分叉在本 PR
  已清偿（ripley/cloud_qc/kriging 三处修复 + 家族并集豁免）；
- **ref_offload_without_ref_contract = 4**：剩余 4 个非 geojson 输出族的
  ref_offload 声明是真实含糊项（PR 披露为后续项），钉住集合防新增；
- 长尾完整度 warning 只设**上限棘轮**（只许降不许升）。
"""
import pytest

from app.lib.gis.tool_capability_conformance import (
    FACE_REGISTRATION,
    FACE_RESULT,
    FACE_SCIENCE,
    STATUS_FAIL,
    audit_registry_conformance,
    collect_live_facts,
)

#: 已披露的 ref_offload 含糊项（text/map_product/stats 输出族；PR 风险节）。
DISCLOSED_REF_OFFLOAD = {
    "apply_template", "create_3d_extrusion_map",
    "create_thematic_map", "hydrology_v4_analysis",
}

#: 完整度债务上限（W4 基线：只许下降，回升即红）。
#: binding_unbacked 61→63：G04 两个组合模板资产工具（list/save，
#: app/tools/composition_tools.py）与存量 60 个交互/编排/CRUD 工具同型 ——
#: 声明 capability 是家族语义，路由面不经算法候选（_audit_planner docstring
#: 认定的合法态）。63→64：G02-GIS-EXECUTION-COMPILER 的
#: webgis_requirement_compile（analysis_workflow_tools）与既有 4 个
#: analysis workflow 工具同型（plan_workflow_orchestration 家族语义、
#: 只读投影，side_effect=pure）。metadata_incomplete 158：G04 两工具已补
#: network=False。
_CEILINGS = {
    "metadata_incomplete": 158,
    "result_size_unknown": 76,
    # 融合工作台（data_fusion_authoring）：10 个编排工具入册，均为
    # 声明型能力（无算法链）→ binding_unbacked 披露进位 64→74
    #（G04 先例：新域编排面按新增工具数推进上限）。
    # 74→111（2026-12-10 披露进位；930c9a451 定钉树与本树 unbacked 集合
    # 逐名比对：+38/-0，其中家族成员逐一抽查无算法链可绑 —— survey 族
    # 的算法 candidates 已钉 preview/design/estimate 三前门，取数/台账面
    # 工具不经算法候选）。全部为声明型能力（编排/巡检/检索面，路由不经
    # 算法候选，与 _audit_planner docstring 认定的合法态同型）：
    #   task_data_supply ×7（afc8e4814）：plan/status/discover/compare/
    #     execute/cancel/return —— 供给编排
    #   webgis_scenario_* ×8（edf5082b3，G05）：propose/lock/adopt/execute/
    #     inspect/compare/revert/abandon —— 场景生命周期编排
    #   survey ×5（d2c790524，#2292）：create_design/get_estimate/progress/
    #     record_reference/samples —— survey_sampling 算法族的取数/台账面
    #   publication ×4（23838f090）：draft/inspect/prepare/validate
    #     —— 出版管线编排
    #   webgis_comparison_* ×4（73031a284）：open/configure/close/inspect
    #     —— 对比场景编排
    #   paper_scale ×3（40d92da2c）：preview/inspect/apply —— 制图综合编排
    #   webgis_diagram_symbol_* ×3（2d51d663d）：plan/inspect/apply
    #   webgis_exploration ×2：drill/plan_preview
    #   webgis_continuation_inspect ×1（d69aed9be）
    #   trajectory_apply ×1
    # 2026-12-12 P1 WP8：capabilities 富化清偿 +143 声明（22 个 planned
    # 能力，全部声明型、无算法链 producer）→ 111+143=254。沿用 12-10
    # 74→111 的披露进位先例；新增算法链后应由各自波次回推。
    # 254→256（2026-12-14 P2-tail）：#2421（execute_python / python_workspace，
    # feat/agent-python-code-execution）晚于 69fded76b 的 254 定钉树合入；
    # 两工具声明 platform 能力 python_code_execution（capabilities/
    # platform.py，声明型、无算法链 producer，与既有交互/编排面同型）——
    # 69fded76b 定钉树与本树 unbacked 集合逐名比对 +2/-0（新增仅此两
    # 工具，无移除、无漂移），254+2=256。沿用披露进位先例；新增算法链
    # 后应由各自波次回推。
    # 256→258（qa-classic-gis Open-13/15）：suitability_grid（spatial_stats，
    # MCDA 网格适宜性）与 bivariate_choropleth（cartography，双变量装配）
    # —— 均为 deterministic_compute 纯计算面，ABI 元数据完备、声明家族
    # 语义与既有同型；新增算法链后由对应波次回推。
    # 258→259（qa-open-api-master Open-16）：valhalla_isochrone（valhalla_tools，
    # 公开实例真实路网等时圈取数+归一化+授权）——网络取数型与既有
    # route_with_poi/gbif_occurrences 同型无独立算法链；同批披露进位。
    # 259→262（qa-open-api-master Wave4 批量）：stac_imagery_search（STAC 检索）、
    # dorling_cartogram（直用 solve_dorling 求解核——求解器即算法链但
    # 未注册 capability 绑定，沿用披露进位）、building_solar_shadow
    # （天文+投影几何纯计算面）——三新工具同批登记。
    "binding_unbacked": 262,
}


@pytest.fixture(scope="module")
def summary():
    facts = collect_live_facts(bootstrap=True)
    return audit_registry_conformance(facts)


def test_live_registry_has_no_structural_fail(summary):
    assert summary.by_overall.get(STATUS_FAIL, 0) == 0, (
        f"structural fails introduced: "
        f"{[r.tool for r in summary.reports if r.overall == STATUS_FAIL][:8]}")
    assert summary.tool_count >= 300  # 完整引导面（357 @ G03 基线）


def test_live_registry_zero_contract_divergence(summary):
    diverged = [
        r.tool for r in summary.reports
        if r.face(FACE_SCIENCE).reason == "contract_divergence"]
    assert diverged == [], f"schema×contract divergence regressed: {diverged[:8]}"


def test_live_registry_ref_offload_disclosed_set(summary):
    flagged = {
        r.tool for r in summary.reports
        if r.face(FACE_RESULT).reason == "ref_offload_without_ref_contract"}
    assert flagged == DISCLOSED_REF_OFFLOAD, (
        f"ref_offload ambiguity set changed: +{sorted(flagged - DISCLOSED_REF_OFFLOAD)} "
        f"-{sorted(DISCLOSED_REF_OFFLOAD - flagged)}")


def test_live_registry_completeness_ratchet(summary):
    reasons = dict(summary.top_reasons)
    for reason, ceiling in _CEILINGS.items():
        actual = reasons.get(reason, 0)
        assert actual <= ceiling, (
            f"{reason} regressed: {actual} > ceiling {ceiling}")


def test_live_registry_native_frontdoors_compile(summary):
    """7 个 native 前门全部 spec 可编译（pi_native 面 pass 或披露性
    not_evaluated，不允许 fail）。"""
    native_fails = [
        r.tool for r in summary.reports
        if r.face("pi_native").status == STATUS_FAIL]
    assert native_fails == []


def test_live_registry_zero_dangling_fallback(summary):
    """descriptor fallback_tool 悬空 = fail 面（registration）——单独点名
    防回归（与 catalog 条目级 fallback 检查互补）。"""
    dangling = [
        r.tool for r in summary.reports
        if r.face(FACE_REGISTRATION).reason == "fallback_tool_dangling"]
    assert dangling == []
