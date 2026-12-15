"""MapRequestIntent 确定性 resolver 契约测试（Golden Cases 意图层）。"""

from app.services.gis_harness.intent import (
    MapRequestIntent,
    merge_intent_hints,
    resolve_map_request_intent,
)


class TestGoldenCaseIntent:
    def test_case_a_distribution_overview(self):
        """Case A『成都小学的分布情况』→ 分布概览任务 + 完整意图族。"""
        it = resolve_map_request_intent("成都小学的分布情况")
        assert it.task == "distribution_overview"
        assert it.scope.name == "成都" and it.scope.level == "city"
        assert it.subject.type == "poi" and it.subject.category == "小学"
        assert it.geometry_expectation == "point"
        assert "density_overview" in it.cartography_intents
        assert "point_overlay" in it.cartography_intents
        assert "administrative_choropleth" in it.cartography_intents
        assert "spatial_distribution" in it.analysis_intents
        assert "administrative_summary" in it.analysis_intents
        assert "map" in it.output_intents and "statistics" in it.output_intents
        assert it.confidence >= 0.8
        assert it.matched_rules  # 可审计

    def test_distribution_dot_map_is_not_site_selection(self):
        """「分布点图」里的「布点」不是选址。"""
        it = resolve_map_request_intent("用本地高德 POI，绘制成都市医院的分布点图。")
        assert it.task != "site_selection"
        placed = resolve_map_request_intent("在成都做医院布点")
        assert placed.task == "site_selection"

    def test_named_per_capita_indicator_does_not_demand_another_denominator(self):
        query = "用本地县域统计年鉴，绘制2020年四川省各县人均地区生产总值分级设色图。"
        from app.lib.gis.pattern_projection import project_patterns
        from app.services.gis_harness.recipes import get_recipe_registry

        hits = [r.id for r in get_recipe_registry().keyword_hits(query)]
        assert "rate_aggregation_choropleth" not in hits
        matched = [
            m.pattern_id for m in project_patterns(query).matches
            if any(v.startswith("keyword:人均") for v in m.matched_via)
        ]
        assert matched == []

    def test_network_and_yearbook_plans_do_not_fetch_poi(self):
        from app.services.gis_harness.planner import _capabilities_for_subject

        rivers = resolve_map_request_intent("用本地 OSM 水系，按成都市的范围画出河流线。")
        gdp = resolve_map_request_intent(
            "用本地县域统计年鉴，绘制2020年四川省各县人均地区生产总值分级设色图。"
        )
        caps = ["poi_query", "admin_boundary_query", "point_profile", "kde_density"]
        assert "poi_query" not in _capabilities_for_subject(rivers, caps)
        planned = _capabilities_for_subject(gdp, caps)
        assert "poi_query" not in planned
        assert "kde_density" not in planned

    def test_yearbook_per_capita_gdp_is_choropleth_not_equity(self):
        """年鉴指标「人均地区生产总值」已是人均口径，不能再当成缺分母的公平性评价。"""
        query = "用本地县域统计年鉴，绘制2020年四川省各县人均地区生产总值分级统计图"
        it = resolve_map_request_intent(query)
        assert it.task == "administrative_statistic"
        from app.services.gis_harness.requirement_ir.normalize import (
            normalize_normalization,
        )
        assert normalize_normalization(query) == "none"

    def test_per_capita_beds_still_equity(self):
        it = resolve_map_request_intent("各区人均床位是否均衡")
        assert it.task == "spatial_equity"
        from app.services.gis_harness.requirement_ir.normalize import (
            normalize_normalization,
        )
        assert normalize_normalization("按人均统计各区学校数量") == "per_capita"

    def test_case_d_administrative_statistic(self):
        """Case D『成都各区小学数量』→ 行政聚合统计，而非热力。"""
        it = resolve_map_request_intent("成都各区小学数量")
        assert it.task == "administrative_statistic"
        assert it.group_by == "district"
        assert it.cartography_intents[0] == "administrative_choropleth"
        assert "administrative_aggregation" in it.analysis_intents
        # 热力不是首选表达
        assert "density_overview" not in it.cartography_intents[:1]

    def test_case_e_analytical_density(self):
        """Case E『成都每平方公里小学密度』→ 定量密度意图，非视觉热力。"""
        it = resolve_map_request_intent("成都每平方公里小学密度")
        assert it.task == "analytical_density"
        assert it.measure == "density"
        assert "analytical_density" in it.analysis_intents
        assert "administrative_choropleth" in it.cartography_intents
        assert "density_overview" not in it.cartography_intents

    def test_case_e_hint_cannot_downgrade(self):
        """定量密度不可被 LLM hint 降级为视觉任务（护栏）。"""
        base = resolve_map_request_intent("成都每平方公里小学密度")
        merged = merge_intent_hints(base, {"task": "distribution_overview"})
        assert merged.task == "analytical_density"
        assert any("rejected" in h for h in merged.hint_applied)

    def test_case_f_concentration(self):
        """Case F『成都小学哪里最集中』→ 集中/热点语义。"""
        it = resolve_map_request_intent("成都小学哪里最集中")
        assert it.task == "concentration_analysis"
        assert "kde_density" in it.analysis_intents or "hotspot" in it.analysis_intents

    def test_case_g_report_product(self):
        """Case G『制作一张成都小学分布图用于报告』→ 报告产品意图。"""
        it = resolve_map_request_intent("制作一张成都小学分布图用于报告")
        assert it.report_product is True
        assert "png" in it.export_intents and "pdf" in it.export_intents
        assert "export" in it.output_intents

    def test_case_i_explicit_export_image(self):
        """Case I『…然后导出当前地图为图片』→ png 交付契约（非报告产品也立约）。"""
        it = resolve_map_request_intent(
            "生成成都市小学专题分布图，包含主副标题与图例，然后导出当前地图为图片。")
        assert it.report_product is False
        assert it.export_intents == ["png"]
        assert "export:png" in it.matched_rules
        assert any("默认 png" in a for a in it.assumptions)

    def test_case_j_named_export_formats_keep_speaking_order(self):
        it = resolve_map_request_intent("成都学校分布图导出为 PDF 和 PNG")
        assert it.export_intents == ["pdf", "png"]
        assert not any("导出" in a for a in it.assumptions)
        # 报告产品之上点名 svg：既有 png/pdf 不丢，追加显式格式
        report = resolve_map_request_intent("制作一张成都小学分布图用于报告，另存为svg")
        assert report.export_intents == ["png", "pdf", "svg"]

    def test_export_words_without_map_target_do_not_contract_delivery(self):
        """数据导出 / 成图话语（出图）/ 快照存档不立地图出版交付。"""
        for q in (
            "分析两期土地利用变化并出图",
            "各区学校数量统计导出csv",
            "方案存成工作流以后复用",
            "下载二环里面的OSM道路网",
            "把当前局面导出成快照存档",
            "把地图导出成带动画的PPT自动播放",
        ):
            assert resolve_map_request_intent(q).export_intents == [], q

    def test_export_map_object_without_format_defaults_to_tool_default(self):
        """英文与「导出…地图」对象面：未点名格式取 png；数据对象不算。"""
        assert resolve_map_request_intent(
            "export map as SVG").export_intents == ["svg"]
        assert resolve_map_request_intent(
            "export the map as an image").export_intents == ["png"]
        assert resolve_map_request_intent("导出当前地图").export_intents == ["png"]
        assert resolve_map_request_intent(
            "导出成geojson图层").export_intents == []

    def test_case_h_simple_view(self):
        """Case H『给我看看成都小学』→ 轻量查看，不过度分析。"""
        it = resolve_map_request_intent("给我看看成都小学")
        assert it.task == "simple_view"
        assert it.cartography_intents == ["simple_point_map"]
        assert it.confidence <= 0.75  # 不装作高置信

    def test_proximity(self):
        it = resolve_map_request_intent("成都小学周边500米内的公交站")
        assert it.task == "proximity_analysis"
        assert "proximity_buffer" in it.analysis_intents

    def test_determinism(self):
        """同一输入 → 同一输出（可回放）。"""
        a = resolve_map_request_intent("成都小学的分布情况")
        b = resolve_map_request_intent("成都小学的分布情况")
        assert a.model_dump() == b.model_dump()

    def test_serializable_typed(self):
        it = resolve_map_request_intent("北京医院分布情况")
        dumped = it.model_dump()
        restored = MapRequestIntent.model_validate(dumped)
        assert restored == it

    def test_unknown_query_defaults_with_assumptions(self):
        it = resolve_map_request_intent("嗯")
        assert it.task == "distribution_overview"
        assert it.confidence <= 0.7
        assert it.assumptions  # 假设显式记录，不静默

    def test_district_scope(self):
        it = resolve_map_request_intent("锦江区小学分布")
        assert it.scope.name == "锦江区" and it.scope.level == "district"

    def test_groupby_not_scope(self):
        """『各区』是分组信号，不应被误判为 scope。"""
        it = resolve_map_request_intent("成都各区小学数量")
        assert it.scope.name == "成都"
        assert it.group_by == "district"


class TestRecipeSelection:
    def test_case_a_selects_poi_distribution_recipe(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("成都小学的分布情况")
        candidates = get_recipe_registry().select_candidates(it)
        assert candidates[0].id == "poi_distribution_overview"

    def test_case_d_prefers_admin_choropleth(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("成都各区小学数量")
        candidates = get_recipe_registry().select_candidates(it)
        assert candidates[0].id == "administrative_choropleth"

    def test_case_e_prefers_admin_choropleth_not_heatmap(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("成都每平方公里小学密度")
        candidates = get_recipe_registry().select_candidates(it)
        assert candidates[0].id == "administrative_choropleth"

    def test_case_f_allows_density_or_hotspot(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("成都小学哪里最集中")
        candidates = get_recipe_registry().select_candidates(it)
        assert candidates[0].id in ("point_density", "hotspot_analysis")

    def test_registry_indexed_o1(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        reg = get_recipe_registry()
        for rid in reg.all_ids:
            assert rid in reg
            assert reg.get(rid) is not None
        assert reg.get("nonexistent") is None

    def test_seed_recipes_cover_required_list(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        required = {
            "poi_distribution_overview", "point_density",
            "administrative_choropleth", "categorical_distribution",
            "hotspot_analysis", "proximity_analysis",
            "accessibility_analysis", "raster_distribution",
        }
        assert required <= set(get_recipe_registry().all_ids)


class TestIssue779ServiceGapSemantics:
    """#779: 「服务覆盖盲区/缺口/欠覆盖」族是可达性-覆盖语义，不是分布概览。"""

    def test_gap_family_resolves_accessibility(self):
        for query in (
            "分析成都小学服务覆盖盲区",
            "成都医院服务覆盖缺口分析",
            "找出公园服务未覆盖的区域",
            "成都小学覆盖空白与欠覆盖分析",
        ):
            it = resolve_map_request_intent(query)
            assert it.task == "accessibility_analysis", query
            assert "accessibility_service_area" in it.matched_rules
            assert "fallback_distribution_default" not in it.matched_rules

    def test_gap_query_no_longer_recommends_poi_recipe_first(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("分析成都小学服务覆盖盲区")
        candidates = get_recipe_registry().select_candidates(it)
        assert candidates[0].id == "accessibility_analysis"
        assert candidates[0].id != "poi_distribution_overview"

    def test_coverage_range_still_accessibility(self):
        """原有「覆盖范围」锚点不回归。"""
        it = resolve_map_request_intent("成都小学服务覆盖范围")
        assert it.task == "accessibility_analysis"


class TestIssue780HintMergeGuardrails:
    """#780: hint 合并护栏对称化 + 派生意图重算 + 非法值优雅降级。"""

    def test_administrative_statistic_cannot_be_hint_downgraded(self):
        """『各区数量』与定量密度同受保护 —— 单个 hint 不得把它翻成热力产品。"""
        base = resolve_map_request_intent("统计各区小学数量并绘图")
        assert base.task == "administrative_statistic"
        merged = merge_intent_hints(base, {"task": "distribution_overview"})
        assert merged.task == "administrative_statistic"
        assert any("rejected" in h for h in merged.hint_applied)

    def test_task_hint_recomputes_derived_intents(self):
        """任务 hint 生效后 cartography/analysis/measure/group_by 同步重算，
        不得留着旧任务的派生集污染 evidence。"""
        base = resolve_map_request_intent("成都小学的分布情况")
        merged = merge_intent_hints(base, {"task": "accessibility_analysis"})
        assert merged.task == "accessibility_analysis"
        assert merged.cartography_intents == ["proximity_overlay", "point_overlay"]
        assert "service_area" in merged.analysis_intents
        assert merged.measure == "area"
        assert merged.group_by == ""

    def test_task_hint_preserves_explicit_form_signals(self):
        """重算不丢显式形态词（格网/气泡）。"""
        base = resolve_map_request_intent("成都小学按格网分布")
        merged = merge_intent_hints(base, {"task": "concentration_analysis"})
        assert merged.task == "concentration_analysis"
        assert "aggregate_grid" in merged.cartography_intents

    def test_buffer_wording_resolves_to_proximity(self):
        """缓冲/服务覆盖本身即是邻近分析（视觉闭环 QA Case 4：「两级服务覆盖
        缓冲区」曾未命中任何任务规则 → 分布概览 → 产品层补热力图）。"""
        for query in (
            "以中心城区小学点位为中心，生成 500 米和 1000 米两级服务覆盖缓冲区，"
            "叠加原始学校点位，用半透明色区分两级覆盖区",
            "给医院做 800 米服务半径缓冲带",
            "生成 1 km radius buffer around the stations",
        ):
            intent = resolve_map_request_intent(query)
            assert intent.task == "proximity_analysis", query
            assert "proximity_overlay" in intent.cartography_intents, query
        # 地物覆盖不是服务覆盖
        assert resolve_map_request_intent("计算植被覆盖区的 NDVI 均值").task == "vegetation_index"

    def test_buffer_task_hint_synonym_is_canonicalized(self):
        """模型给的 ``buffer`` 不在词汇表：按同义词表落到 proximity_analysis，
        不再整键拒绝。"""
        base = resolve_map_request_intent("成都小学的分布情况")
        merged = merge_intent_hints(base, {"task": "buffer"})
        assert merged.task == "proximity_analysis"
        assert any("distribution_overview->proximity_analysis" in h for h in merged.hint_applied)
        assert "proximity_overlay" in merged.cartography_intents

    def test_invalid_task_hint_rejected_not_raised(self):
        """越词汇表的 task hint 只拒绝该键，不再让整个 intent 调用抛
        ValidationError。"""
        base = resolve_map_request_intent("成都小学的分布情况")
        merged = merge_intent_hints(base, {"task": "accessibility"})
        assert merged.task == "distribution_overview"
        assert any("rejected (invalid value)" in h for h in merged.hint_applied)

    def test_invalid_hint_value_does_not_block_other_hints(self):
        base = resolve_map_request_intent("成都小学的分布情况")
        merged = merge_intent_hints(base, {
            "geometry_expectation": "cube",   # 非法值 → 拒绝
            "measure": "density",
        })
        assert any("geometry_expectation:cube rejected" in h
                   for h in merged.hint_applied)
        assert merged.measure == "density"

    def test_all_rejected_hints_do_not_raise_confidence(self):
        """反证（review P2）：hint_applied 同时记录"已应用"与"被拒" ——
        hints 全被拒时置信度不得反升（否则压制下游澄清触发）。"""
        base = resolve_map_request_intent("给我看看成都小学")
        assert base.confidence < 1.0        # 前提：+0.1 不被夹住
        rejected_only = merge_intent_hints(
            base, {"geometry_expectation": "cube"})          # 越词表值被拒
        assert rejected_only.hint_applied           # 拒绝记录在场
        assert rejected_only.confidence == base.confidence

    def test_applied_hint_still_raises_confidence(self):
        """对照：确有 hint 生效时置信度仍 +0.1（行为不回退）。"""
        base = resolve_map_request_intent("给我看看成都小学")
        merged = merge_intent_hints(base, {"measure": "density"})
        assert merged.measure == "density"
        assert merged.confidence == round(
            min(1.0, base.confidence + 0.1), 2)


class TestIssue781RasterRouting:
    """#781: 栅格主体 → raster_distribution，不再落 POI 热力族。"""

    def test_raster_subject_maps_to_raster_distribution(self):
        # ADR-0092 G5：显式 NDVI/植被指数请求升级为 vegetation_index 任务
        # （ndvi capability 必须进入计划）；其余栅格主体仍走 raster_distribution。
        it = resolve_map_request_intent("分析某栅格NDVI并生成专题图")
        assert it.task == "vegetation_index"
        assert "vegetation_index_request" in it.matched_rules
        assert it.subject.type == "raster"
        assert it.geometry_expectation == "raster"

        it2 = resolve_map_request_intent("查看这个区域的气温分布")
        assert it2.task == "raster_distribution"
        assert "raster_subject_thematic" in it2.matched_rules

    def test_raster_candidates_lead_with_raster_recipe(self):
        from app.services.gis_harness.recipes import get_recipe_registry

        it = resolve_map_request_intent("分析某栅格NDVI并生成专题图")
        assert get_recipe_registry().select_candidates(it)[0].id == \
            "raster_distribution"

    def test_geometry_hint_raster_routes_to_raster_family(self):
        """LLM geometry hint 也是栅格信号：候选首位必须是栅格族 recipe
        （select_candidates 此前完全不消费 geometry_expectation）。"""
        from app.services.gis_harness.recipes import get_recipe_registry

        base = resolve_map_request_intent("成都地表覆盖分布情况")
        assert base.task == "distribution_overview"  # 无栅格 token → 兜底
        merged = merge_intent_hints(base, {"geometry_expectation": "raster"})
        assert get_recipe_registry().select_candidates(merged)[0].id == \
            "raster_distribution"

    def test_change_detection_beats_raster_rule(self):
        """规则序：变化检测语义强于栅格主体归类。"""
        it = resolve_map_request_intent("分析两期NDVI影像的变化")
        assert it.task == "change_detection"


class TestIssue785SubjectHeadNoun:
    """#785: 主体提取取「…的X」中心语（最后一个主体词），非词汇表顺序。"""

    def test_proximity_query_subject_is_head_noun(self):
        it = resolve_map_request_intent("找出距离学校500米以内的地铁站")
        assert it.subject.type == "poi"
        assert it.subject.category == "地铁站"

    def test_reversed_proximity_also_prefers_head(self):
        it = resolve_map_request_intent("找出距离地铁站500米以内的学校")
        assert it.subject.category == "学校"

    def test_single_subject_unchanged(self):
        it = resolve_map_request_intent("成都小学的分布情况")
        assert it.subject.category == "小学"


class TestFiveQaPromptRegressions:
    """5 例真实制图 QA 暴露出的作用域/配方误路由回归测试。"""

    def test_year_prefix_before_province_does_not_corrupt_scope(self):
        it = resolve_map_request_intent(
            "请基于本地统计年鉴数据，分析2023年浙江省各区县的地区生产总值（GDP）空间分布差异，"
            "按自然断点法分5级制作分级设色专题图，并展示图例与前5名区县摘要。"
        )
        assert it.scope.name == "浙江省"
        assert it.scope.level == "province"
        assert it.task == "administrative_statistic"

    def test_osm_waterways_and_railways_not_misrouted_to_watershed(self):
        it = resolve_map_request_intent(
            "请从本地OSM数据提取武汉市的河流水系和铁路网络，叠加武汉市行政区划边界，"
            "分别配置清晰的蓝色水系与橙色铁路线状样式并配图例，生成武汉市水系与铁路空间格局图。"
        )
        assert it.scope.name in ("武汉", "武汉市")
        assert it.task != "watershed_analysis"
