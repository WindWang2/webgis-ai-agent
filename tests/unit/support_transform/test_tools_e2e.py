"""统计支撑转换端到端回归锁（GOAL-20261128-02 WP5）—— 真实 dispatch 全链。

真实 ``init_tools`` 注册表 + 真实内存 ``session_data_manager`` + 生产
dispatch 缝（照 method_experiment ``_dispatch_factory`` 模式 —— Pydantic
校验/ref 解引用/未知参数闸全在缝内）。fixture 几何复用
``test_kernel_crosswalk`` 的米制 oracle（EPSG:32648，数字绑定不许改）。

旅程（任务书 §J1-J6）：

- J1 全链：旧区划 pop（extensive）→ 新区划真分区（oracle 1e-6）；
  学校点层经真实 ``spatial_aggregate`` 聚合到同目标（分母=转换后 pop）；
  断言分子（numerator）与分母（pop）同场 —— 每万人学校数留给字段层，
  支撑转换工具面 v1 不合成率（诚实披露）；
- J2 MAUP：同源 × 1km/2km 嵌套网格 → compare 回执（嵌套验证通过、
  Spearman=1 对单调构造、每变体守恒≈0；无 confidence/ci95 类字段）；
- J3 部分覆盖：目标层只盖源域一半 → 残差>0、
  ``source = target + residual`` 恒等式、残差账本在场；
- J4 负例矩阵：rate 语义 / EPSG:4326 跨带直喂 / 重叠目标 / NaN 值字段
  全部结构化拒绝（reason_code 封闭词表）；
- J5 幂等存储：同 session 两次 execute（none vs largest_remainder）→
  两次产物 ref 不同、旧产物仍可读（store 不可变）、回读值不同；
- J6 会话隔离：他 session 的 ref 在本 session 不可见 → dispatch 层拒绝。
"""
from __future__ import annotations

import math
from shapely.geometry import Point, box, mapping

import pytest

from app.services.session_data import session_data_manager
from tests.unit.support_transform.test_kernel_crosswalk import (
    CRS,
    POP_T1,
    POP_T2,
    POP_T3,
    _fc,
    _s2_with_hole,
    _sq,
)

SESSION = "st-e2e-test-session"

# ── fixture 数据（米制 oracle；EPSG:32648 与内核 conformance 同源）────────


def _oracle_source_fc() -> dict:
    """A 线 oracle 源层：S1/S2（带洞）/S3，pop/households 绑定值。"""
    return _fc([
        {"id": "S1", "properties": {"pop": 900.0, "households": 300.0},
         "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "properties": {"pop": 1200.0, "households": 400.0},
         "geometry": _s2_with_hole()},
        {"id": "S3", "properties": {"pop": 0.0, "households": 0.0},
         "geometry": _sq(3000, 0, 3200, 1000)},
    ])


def _oracle_target_fc() -> dict:
    """真分区目标层 T1/T2/T3（边界接触不算重叠）。"""
    return _fc([
        {"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "properties": {}, "geometry": _sq(1500, 0, 2500, 1000)},
        {"id": "T3", "properties": {}, "geometry": _sq(2500, 0, 3300, 1000)},
    ])


def _schools_fc() -> dict:
    """学校点层（米制坐标，声明 EPSG:32648）：T1×2、T2×1、T3×0。"""
    pts = [("sch1", 400, 500), ("sch2", 1200, 300), ("sch3", 2000, 400)]
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": CRS}},
        "features": [
            {"type": "Feature", "id": fid,
             "properties": {"name": fid},
             "geometry": mapping(Point(x, y))}
            for fid, x, y in pts],
    }


def _monotone_domain_source_fc() -> dict:
    """J2 源层：(0,0)-(4000,4000) 域两竖条，右条密度单调高于左条。"""
    return _fc([
        {"id": "L", "properties": {"pop": 400.0},
         "geometry": _sq(0, 0, 2000, 4000)},
        {"id": "R", "properties": {"pop": 6400.0},
         "geometry": _sq(2000, 0, 4000, 4000)},
    ])


def _grid_fc(cell_m: float, n: int) -> dict:
    """(0,0)-(4000,4000) 方形域 n×n 真分区网格（1km→n=4；2km→n=2）。"""
    feats = []
    for i in range(n):
        for j in range(n):
            x0, y0 = i * cell_m, j * cell_m
            feats.append({
                "id": f"g{n}_{i}_{j}",
                "properties": {},
                "geometry": _sq(x0, y0, x0 + cell_m, y0 + cell_m)})
    return _fc(feats)


# ── 生产 dispatch 缝（method_experiment 同款）────────────────────────────


@pytest.fixture
def registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    r = ToolRegistry()
    init_tools(r)
    return r


async def _dispatch_factory(registry):
    """真实生产 dispatch：共享 ToolDispatchService（Pydantic 校验/ref 解
    引用/未知参数闸全在缝内 —— 与 Pi 直调同一生产缝）。"""
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.services.gis_harness.method_experiment.service import (
        production_dispatch,
    )

    previous = try_get_tool_registry()
    set_tool_registry(registry)
    dispatch_fn = production_dispatch()
    assert dispatch_fn is not None, "生产 dispatch 不可用"

    async def _dispatch(tool_name, args, session_id):
        return await dispatch_fn(tool_name, args, session_id)

    _dispatch.restore = lambda: set_tool_registry(previous)
    return _dispatch


def _execute_args(source_ref: str, target_ref: str, **extra) -> dict:
    args = {
        "source": source_ref, "target": target_ref,
        "value_field": "pop", "value_semantics": "extensive",
        "value_unit": "persons", "confirm": True,
    }
    args.update(extra)
    return args


# ══ J1：oracle 全链（转换 + 点聚合 + 分子/分母同场）═══════════════════════


async def test_j1_execute_matches_metric_oracle(registry):
    dispatch = await _dispatch_factory(registry)
    try:
        s = f"{SESSION}-j1"
        src_ref = await session_data_manager.store(
            s, _oracle_source_fc(), prefix="geojson")
        tgt_ref = await session_data_manager.store(
            s, _oracle_target_fc(), prefix="geojson")

        res = await dispatch("support_transform_execute",
                             _execute_args(src_ref, tgt_ref), s)
        assert res.status == "ok", res.error_msg
        # ref_offload 生效：响应里有 ref（顶层 FC 由 ref 承载，本体不进
        # raw_result —— 生产缝的 bounded 投影纪律）
        assert res.geojson_ref, "dispatch 应为产物铸造 ref"
        assert res.raw_result.get("result_ref") == res.geojson_ref
        assert "features" not in res.raw_result
        assert res.raw_result.get("feature_count") == 3
        assert res.raw_result.get("commands"), "挂层命令在 raw_result 投影"
        fc = await session_data_manager.get(s, res.geojson_ref)
        assert fc is not None and fc["type"] == "FeatureCollection"
        assert fc["command"] == "add_layer"
        assert fc["type_hint"] == "administrative_choropleth"
        # 估计语义恒可见
        assert fc["metadata"]["estimate"] is True
        assert fc["scientific_evidence"]["algorithm"] == \
            "interpolation.support_transform"

        by_id = {f["properties"]["target_id"]: f["properties"] for f in fc["features"]}
        assert by_id["T1"]["pop"] == pytest.approx(POP_T1, abs=1e-6)
        assert by_id["T2"]["pop"] == pytest.approx(POP_T2, abs=1e-6)
        assert by_id["T3"]["pop"] == pytest.approx(POP_T3, abs=1e-6)
        # coverage/method 标签在场（估计语义可见，不可删）
        assert by_id["T2"]["pop_coverage"] == pytest.approx(999800 / 1_000_000)
        assert by_id["T1"]["pop_method"] == "area_weighted"

        # ── 学校点层经真实 spatial_aggregate 聚合到同目标 ────────────────
        school_ref = await session_data_manager.store(
            s, _schools_fc(), prefix="geojson")
        agg = await dispatch(
            "spatial_aggregate",
            {"points": school_ref, "polygons": res.geojson_ref,
             "denominator": "pop", "denominator_kind": "field",
             "requested_density_unit": "per_10k_persons"},
            s)
        assert agg.status == "ok", agg.error_msg
        # data 包裹 FC 同样 ref_offload（#517 家族）：本体从 ref 回读
        assert agg.geojson_ref
        agg_fc = await session_data_manager.get(s, agg.geojson_ref)
        zones = agg_fc["features"]
        counts = {f["properties"]["target_id"]: f["properties"]
                  for f in zones}
        assert counts["T1"]["numerator"] == 2
        assert counts["T2"]["numerator"] == 1
        assert counts["T3"]["numerator"] == 0
        # 分子（numerator）与分母（转换后 pop）同场 —— 率留给字段层合成；
        # 支撑转换工具面 v1 不合成 rate（诚实披露在工具 description）。
        assert counts["T1"]["denominator"] == pytest.approx(POP_T1, abs=1e-6)
        assert counts["T3"]["denominator"] == pytest.approx(POP_T3, abs=1e-6)
        assert "pop" in counts["T2"]
        # 两段式：confirm=False 只回计划投影（零写入、无产物 ref）
        preview = await dispatch(
            "support_transform_execute",
            _execute_args(src_ref, tgt_ref, confirm=False), s)
        assert preview.status == "ok"
        assert preview.raw_result["plan"]["requires_confirm"] is True
        assert "features" not in preview.raw_result
    finally:
        dispatch.restore()


# ══ J2：MAUP 嵌套网格比较（描述性协议）═══════════════════════════════════


def _assert_no_interval_fields(node, path: str = "") -> None:
    """回执无置信区间类字段（无概率设计绝不生成）。"""
    if isinstance(node, dict):
        for k, v in node.items():
            key = str(k).lower()
            assert "confidence" not in key, f"{path}.{k}"
            assert "ci95" not in key and "ci_95" not in key, f"{path}.{k}"
            assert "significance" not in key, f"{path}.{k}"
            _assert_no_interval_fields(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _assert_no_interval_fields(v, f"{path}[{i}]")


async def test_j2_compare_nested_grid_spearman_and_conservation(registry):
    dispatch = await _dispatch_factory(registry)
    try:
        s = f"{SESSION}-j2"
        src_ref = await session_data_manager.store(
            s, _monotone_domain_source_fc(), prefix="geojson")
        fine_ref = await session_data_manager.store(
            s, _grid_fc(1000.0, 4), prefix="geojson")
        coarse_ref = await session_data_manager.store(
            s, _grid_fc(2000.0, 2), prefix="geojson")

        res = await dispatch(
            "support_transform_compare",
            {"source": src_ref,
             "targets": [{"name": "grid1km", "data": fine_ref},
                         {"name": "grid2km", "data": coarse_ref}],
             "value_field": "pop", "value_semantics": "extensive",
             "value_unit": "persons"},
            s)
        assert res.status == "ok", res.error_msg
        out = res.raw_result
        assert out["success"] is True
        receipt = out["receipt"]
        assert receipt["descriptive_only"] is True
        _assert_no_interval_fields(receipt)

        # 每变体守恒 ≈ 0（全域覆盖网格）
        assert len(receipt["variants"]) == 2
        for v in receipt["variants"]:
            assert v["executed"] is True, v
            assert v["conservation_abs_error"] == pytest.approx(0.0, abs=1e-6)
            assert v["source_total"] == pytest.approx(6800.0, abs=1e-6)

        # 嵌套验证通过：细→粗重聚合，Spearman=1（单调构造）
        comps = receipt["unit_comparisons"]
        assert len(comps) == 1
        comp = comps[0]
        assert set(comp["pair"]) == {"grid1km", "grid2km"}
        assert comp["mode"] == "nested_aggregation"
        assert comp["paired_units"] == 4
        assert comp["spearman"] == pytest.approx(1.0)
        assert comp["migration_matrix"], "迁移矩阵恒在场"

        # 值层 ref_offload：每变体产物 ref 在场；plan_id 与回执一致
        # （确定性重执行 → 同一内容 hash 计划）。
        assert len(out["variant_layers"]) == 2
        receipt_plan_ids = {v["plan_id"] for v in receipt["variants"]}
        for layer in out["variant_layers"]:
            assert layer["ref"], layer
            assert layer["plan_id"] in receipt_plan_ids
            stored = await session_data_manager.get(s, layer["ref"])
            assert stored is not None
            assert stored["metadata"]["estimate"] is True
    finally:
        dispatch.restore()


# ══ J3：部分覆盖 → 残差账本（不强行守恒）═════════════════════════════════


async def test_j3_partial_coverage_residual_identity(registry):
    dispatch = await _dispatch_factory(registry)
    try:
        s = f"{SESSION}-j3"
        src_ref = await session_data_manager.store(
            s, _oracle_source_fc(), prefix="geojson")
        # 目标层只覆盖源域一半（S1 全部 + S2 的 x∈[1000,1600] 带）
        half_ref = await session_data_manager.store(
            s, _fc([{"id": "TH", "properties": {},
                     "geometry": _sq(0, 0, 1600, 1000)}]), prefix="geojson")

        res = await dispatch("support_transform_execute",
                             _execute_args(src_ref, half_ref), s)
        assert res.status == "ok", res.error_msg
        assert res.geojson_ref
        fc = await session_data_manager.get(s, res.geojson_ref)
        assert fc is not None
        assert len(fc["features"]) == 1
        props = fc["features"][0]["properties"]
        assert props["pop"] == pytest.approx(
            900.0 + 1200.0 * 599800 / 1999800, abs=1e-6)
        # coverage = 覆盖源面积/目标面积（S1 全部 + S2 带洞相交段）
        assert props["pop_coverage"] == pytest.approx(1599800 / 1_600_000)

        ledger = fc["support_transform_receipt"]["fields"]["pop"]
        # 残差 > 0 且 source = target + residual 恒等式（浮点内严格）
        assert ledger["residual_total"] > 0.0
        identity = (math.fsum([props["pop"]]) + ledger["residual_total"])
        assert identity == pytest.approx(ledger["source_total"], abs=1e-6)
        assert ledger["source_total"] == pytest.approx(2100.0, abs=1e-6)
        # 响应携带残差账本（估计语义可见：不冒充守恒）。mass_conserving
        # 是逐源账本闭合恒等式（allocated+residual=source）；全域守恒与
        # 否由 target_total vs source_total（conservation 误差）如实呈现。
        assert "residual_total" in ledger
        assert ledger["mass_conserving"] is True  # 账本闭合
        assert ledger["target_total"] == pytest.approx(
            ledger["source_total"] - ledger["residual_total"], abs=1e-6)
    finally:
        dispatch.restore()


# ══ J4：负例矩阵（结构化拒绝，reason_code 封闭词表）═══════════════════════


async def test_j4_structured_refusal_matrix(registry):
    dispatch = await _dispatch_factory(registry)
    try:
        s = f"{SESSION}-j4"
        src_ref = await session_data_manager.store(
            s, _oracle_source_fc(), prefix="geojson")
        tgt_ref = await session_data_manager.store(
            s, _oracle_target_fc(), prefix="geojson")

        # (1) rate 语义 → 工具面拒绝（v1 只接 extensive|count；率=分子
        #     分母分别转换 —— 不静默面积加权率值）。
        res = await dispatch(
            "support_transform_execute",
            _execute_args(src_ref, tgt_ref, value_semantics="rate"), s)
        body = res.raw_result
        assert body["success"] is False
        assert body["reason_code"] == "not_areally_additive"
        assert body["correction_hint"]

        # (2) EPSG:4326 跨带直喂（经度跨度 >6°）→ extent_unsupported：
        #     单 UTM 带近似是科学造假，v1 诚实拒绝而非近似。
        wide_src = {
            "type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
            "features": [
                {"type": "Feature", "id": "W1", "properties": {"pop": 100.0},
                 "geometry": mapping(box(100.0, 30.0, 106.0, 31.0))},
                {"type": "Feature", "id": "W2", "properties": {"pop": 200.0},
                 "geometry": mapping(box(106.0, 30.0, 110.0, 31.0))},
            ]}
        wide_tgt = {
            "type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
            "features": [
                {"type": "Feature", "id": "WT", "properties": {},
                 "geometry": mapping(box(100.0, 30.0, 110.0, 31.0))},
            ]}
        wide_src_ref = await session_data_manager.store(
            s, wide_src, prefix="geojson")
        wide_tgt_ref = await session_data_manager.store(
            s, wide_tgt, prefix="geojson")
        res = await dispatch(
            "support_transform_execute",
            _execute_args(wide_src_ref, wide_tgt_ref), s)
        body = res.raw_result
        assert body["success"] is False
        assert body["reason_code"] == "extent_unsupported"
        assert ">6" in body["error"] or "6°" in body["error"]

        # (3) 重叠目标层（非真分区）→ target_overlap 结构化拒绝。
        overlap_ref = await session_data_manager.store(
            s, _fc([
                {"id": "O1", "properties": {},
                 "geometry": _sq(0, 0, 1500, 1000)},
                {"id": "O2", "properties": {},
                 "geometry": _sq(500, 0, 2500, 1000)},
            ]), prefix="geojson")
        res = await dispatch("support_transform_execute",
                             _execute_args(src_ref, overlap_ref), s)
        body = res.raw_result
        assert body["success"] is False
        # 资格预检 typed 码（内核权威复检同谓词；REFUSAL_CODES 同族）
        assert body["reason_code"] == "target_overlap"

        # (4) NaN 值字段 → 结构化错误（双层防御）：
        #     生产 dispatch 缝先拒（参数 NaN/Infinity 非法 JSON 数值）；
        #     registry 缝（绕过缝级 NaN 闸）落内核 typed 码 non_finite_value。
        nan_src = _fc([
            {"id": "S1", "properties": {"pop": float("nan")},
             "geometry": _sq(0, 0, 1000, 1000)},
            {"id": "S2", "properties": {"pop": 500.0},
             "geometry": _sq(1000, 0, 3000, 1000)},
        ])
        nan_ref = await session_data_manager.store(
            s, nan_src, prefix="geojson")
        res = await dispatch("support_transform_execute",
                             _execute_args(nan_ref, tgt_ref), s)
        body = res.raw_result
        assert body["success"] is False
        assert body["code"] == "VALIDATION_ERROR"
        assert "NaN" in str(body["message"])
        # 内核非有限值政策（typed 词表）：NaN → missing 披露（不编造 0）；
        # inf/-inf → non_finite_value 结构化拒绝。dispatch 缝先拒 NaN
        # 参数 —— 直调工具函数（绕缝）验证工具面/内核自己的 typed 码。
        tool_fn = registry._tools.get("support_transform_execute")
        assert tool_fn is not None
        direct_nan = await tool_fn(
            source=_fc([
                {"id": "S1", "properties": {"pop": float("nan")},
                 "geometry": _sq(0, 0, 1000, 1000)},
                {"id": "S2", "properties": {"pop": 500.0},
                 "geometry": _sq(1000, 0, 3000, 1000)},
            ]),
            target=_oracle_target_fc(),
            value_field="pop", value_semantics="extensive",
            value_unit="persons", confirm=True)
        assert direct_nan["success"] is True
        nan_ledger = direct_nan["support_transform_receipt"]["fields"]["pop"]
        assert nan_ledger["missing_value_count"] == 1  # NaN = missing，不冒充 0
        direct_inf = await tool_fn(
            source=_fc([
                {"id": "S1", "properties": {"pop": float("inf")},
                 "geometry": _sq(0, 0, 1000, 1000)},
                {"id": "S2", "properties": {"pop": 500.0},
                 "geometry": _sq(1000, 0, 3000, 1000)},
            ]),
            target=_oracle_target_fc(),
            value_field="pop", value_semantics="extensive",
            value_unit="persons", confirm=True)
        assert direct_inf["success"] is False
        assert direct_inf["reason_code"] == "non_finite_value"
    finally:
        dispatch.restore()


# ══ J5：同 session 两次 execute —— ref 不可变 + 回读值不同 ═══════════════


async def test_j5_repeat_execute_new_refs_and_store_immutability(registry):
    dispatch = await _dispatch_factory(registry)
    try:
        s = f"{SESSION}-j5"
        src_ref = await session_data_manager.store(
            s, _oracle_source_fc(), prefix="geojson")
        tgt_ref = await session_data_manager.store(
            s, _oracle_target_fc(), prefix="geojson")

        # 第一次：rounding=none（count 语义，纯 float 估计，无整数字段）
        res_a = await dispatch(
            "support_transform_execute",
            _execute_args(src_ref, tgt_ref, value_field="households",
                          value_semantics="count", value_unit="households",
                          rounding="none"), s)
        assert res_a.status == "ok", res_a.error_msg
        ref_a = res_a.raw_result["result_ref"]
        assert ref_a

        # 第二次：rounding=largest_remainder（最大余数法保整数总量）
        res_b = await dispatch(
            "support_transform_execute",
            _execute_args(src_ref, tgt_ref, value_field="households",
                          value_semantics="count", value_unit="households",
                          rounding="largest_remainder"), s)
        assert res_b.status == "ok", res_b.error_msg
        ref_b = res_b.raw_result["result_ref"]

        # 两次产物 ref 不同（store 不可变：append-only）
        assert ref_a != ref_b

        # 旧产物仍可读，且内容未被第二次覆盖（ref 承载产物本体）
        stored_a = await session_data_manager.get(s, ref_a)
        stored_b = await session_data_manager.get(s, ref_b)
        assert stored_a is not None and stored_b is not None
        assert stored_a["type"] == "FeatureCollection"
        props_a = {f["properties"]["target_id"]: f["properties"]
                   for f in stored_a["features"]}
        props_b = {f["properties"]["target_id"]: f["properties"]
                   for f in stored_b["features"]}
        # A：无整数字段（诚实：未舍入就没有 *_rounded）
        assert "households_rounded" not in props_a["T1"]
        # B：最大余数法 oracle（T1=400 T2=200 T3=100，Σ=700）
        assert props_b["T1"]["households_rounded"] == 400
        assert props_b["T2"]["households_rounded"] == 200
        assert props_b["T3"]["households_rounded"] == 100
        assert math.fsum(props_b[k]["households_rounded"]
                         for k in ("T1", "T2", "T3")) == 700
        # 两次值不同：B 的整数舍入 ≠ A 的 float 估计（同 plan 估计恒同 ——
        # 差异只在舍入通道，估计值逐位一致是确定性的证据）
        assert props_a["T1"]["households"] != props_b["T1"]["households_rounded"]
        assert props_a["T1"]["households"] == pytest.approx(
            props_b["T1"]["households"], abs=1e-9)
    finally:
        dispatch.restore()


# ══ J6：跨会话 ref 隔离 —— dispatch 层拒绝 ═══════════════════════════════


async def test_j6_cross_session_ref_refused(registry):
    """session store 天然按会话作用域隔离：他 session 的 ref 在本 session
    不可见 → 生产 dispatch 缝的透明解引用直接拒绝（不猜、不跨会话读）。"""
    dispatch = await _dispatch_factory(registry)
    try:
        s_a = f"{SESSION}-j6-a"
        s_b = f"{SESSION}-j6-b"
        src_ref_a = await session_data_manager.store(
            s_a, _oracle_source_fc(), prefix="geojson")
        tgt_ref_b = await session_data_manager.store(
            s_b, _oracle_target_fc(), prefix="geojson")

        # 本 session (b) 引用 session a 的源数据 → 拒绝
        res = await dispatch(
            "support_transform_execute",
            _execute_args(src_ref_a, tgt_ref_b), s_b)
        body = res.raw_result
        assert body.get("success") is False
        assert "无法找到引用" in str(body.get("message", "")) or \
            body.get("code") == "VALIDATION_ERROR"
        # 同 session 引用不受影响（对照：正常可执行计划）
        tgt_ref_a = await session_data_manager.store(
            s_a, _oracle_target_fc(), prefix="geojson")
        ok = await dispatch("support_transform_plan",
                            {"source": src_ref_a, "target": tgt_ref_a,
                             "value_field": "pop",
                             "value_semantics": "extensive",
                             "value_unit": "persons"}, s_a)
        assert ok.status == "ok", ok.error_msg
        assert ok.raw_result["plan"]["executable"] is True
    finally:
        dispatch.restore()
