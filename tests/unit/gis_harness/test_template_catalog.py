"""TemplateCatalog / TemplateSelector —— 统一模板门面与确定性选择器单测。"""

from app.services.gis_harness.intent import resolve_map_request_intent
from app.services.gis_harness.template_catalog import get_template_catalog
from app.services.gis_harness.template_selector import TemplateSelector


class TestTemplateCatalog:
    def test_unified_lookup_product_and_style(self):
        catalog = get_template_catalog()
        assert catalog.get_product_template("education_facility_distribution") is not None
        assert catalog.get_product_template("nope") is None
        style = catalog.get_style_template("tmpl_th_heatmap")
        assert style is not None and style["kind"] == "thematic"
        assert catalog.get_style_template("") is None

    def test_find_product_candidates_deterministic(self):
        catalog = get_template_catalog()
        candidates = catalog.find_product_candidates("poi_distribution_overview")
        ids = [t.id for t in candidates]
        assert "poi_distribution_overview" in ids
        assert "education_facility_distribution" in ids
        assert catalog.find_product_candidates("no_such_recipe") == []

    def test_style_candidates_by_map_model(self):
        catalog = get_template_catalog()
        heat = catalog.find_style_candidates(map_model="visual_heatmap")
        assert any(e["id"] == "tmpl_th_heatmap" for e in heat)
        choro = catalog.find_style_candidates(map_model="administrative_choropleth")
        assert any(e["id"] == "tmpl_th_pop_choro" for e in choro)

    def test_style_candidates_geometry_filter(self):
        catalog = get_template_catalog()
        point_styles = catalog.find_style_candidates(geometry="point")
        assert point_styles  # symbology point 族
        poly_only = catalog.find_style_candidates(
            map_model="administrative_choropleth", geometry="point")
        assert poly_only == []  # choropleth 族声明 polygon

    def test_inferred_compatibility_does_not_mutate_registry(self):
        catalog = get_template_catalog()
        from app.schemas.template_registry import get_template_registry
        entry = get_template_registry().get("tmpl_th_heatmap")
        assert "compatibility" not in entry  # 注册表数据未被改写
        compat = catalog.style_compatibility(entry)
        assert "visual_heatmap" in compat.compatible_map_models

    def test_explicit_compatibility_validated_by_registry(self):
        from app.schemas.template_registry import (
            reset_template_registry, get_template_registry,
        )
        reset_template_registry()
        registry = get_template_registry()
        registry.add_user_template({
            "id": "tmpl_bad_compat", "kind": "thematic", "name": "bad",
            "keywords": [], "payload": {"variant": "heatmap"},
            "compatibility": {"compatible_map_models": ["ghost_model"]},
        })
        issues = registry.validate()
        try:
            assert any("ghost_model" in i for i in issues)
        finally:
            registry.remove("tmpl_bad_compat")

    def test_resolve_composite(self):
        catalog = get_template_catalog()
        expanded = catalog.resolve_composite("composite_population_density_analysis")
        assert set(expanded) >= {"basemap", "symbology", "thematic", "layout"}
        assert catalog.resolve_composite("nope") == {}

    def test_catalog_validate_clean(self):
        assert get_template_catalog().validate() == []


class TestTemplateSelectorProduct:
    def selector(self) -> TemplateSelector:
        return TemplateSelector()

    def test_subject_match_wins_education_template(self):
        intent = resolve_map_request_intent("成都小学的分布情况")
        selection = self.selector().select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        assert selection.status == "selected"
        assert selection.template_id == "education_facility_distribution"

    def test_generic_subject_gets_default_template(self):
        intent = resolve_map_request_intent("成都餐厅的分布情况")
        selection = self.selector().select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        assert selection.template_id == "poi_distribution_overview"

    def test_simple_view_affinity(self):
        intent = resolve_map_request_intent("给我看看成都小学")
        selection = self.selector().select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        assert selection.template_id == "simple_poi_view"

    def test_no_candidates_returns_none(self):
        intent = resolve_map_request_intent("成都小学哪里最集中")
        selection = self.selector().select_product(
            intent=intent, recipe_id="point_density")
        assert selection.status == "none"
        assert selection.decision["reason"] == "no_product_template_for_recipe"

    def test_export_overlap_scores(self):
        intent = resolve_map_request_intent("成都小学分布报告")
        selection = self.selector().select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        assert selection.status == "selected"
        # 候选排名有界且带 reason
        assert len(selection.candidates) <= 8
        assert all(c.reasons for c in selection.candidates)

    def test_decision_evidence_explains_rejection(self):
        intent = resolve_map_request_intent("成都小学的分布情况")
        selection = self.selector().select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        assert selection.decision["reason"]
        assert "rejected" in selection.decision

    def test_profile_geometry_soft_penalty(self):
        intent = resolve_map_request_intent("成都小学的分布情况")
        selector = self.selector()
        no_profile = selector.select_product(
            intent=intent, recipe_id="poi_distribution_overview")
        polygon_profile = selector.select_product(
            intent=intent, recipe_id="poi_distribution_overview",
            profile={"geometryTypes": ["Polygon"], "featureCount": 20})
        # 面数据上热力主模板被软罚分，但不被否决（finalize 阶段才硬裁决）
        heat_score_no_profile = next(
            c.score for c in no_profile.candidates
            if c.template_id == "education_facility_distribution")
        heat_score_polygon = next(
            c.score for c in polygon_profile.candidates
            if c.template_id == "education_facility_distribution")
        assert heat_score_polygon < heat_score_no_profile

    def test_deterministic(self):
        intent = resolve_map_request_intent("成都小学的分布情况")
        selector = self.selector()
        a = selector.select_product(intent=intent, recipe_id="poi_distribution_overview")
        b = selector.select_product(intent=intent, recipe_id="poi_distribution_overview")
        assert a.model_dump() == b.model_dump()


class TestTemplateSelectorStyle:
    def test_heatmap_style_for_visual_heatmap(self):
        selector = TemplateSelector()
        selection = selector.select_style_for_layer(map_model="visual_heatmap")
        assert selection.status == "selected"
        assert selection.template_id  # 有样式候选
        assert len(selection.candidates) <= 3

    def test_none_for_unknown_model(self):
        selection = TemplateSelector().select_style_for_layer(map_model="ghost")
        assert selection.status == "none"


# ── P7：模板/配方整合守卫 ────────────────────────────────────────────


def test_seed_templates_no_structural_near_duplicates():
    """P7：非 deprecated 种子模板不得结构重复（同 recipe + composition +
    图层角色签名）—— school/hospital/earthquake 式垂直模板复发的守卫。
    组件集差异属于 composition 模板职责，不构成新产品模板。"""
    from app.services.gis_harness.product_templates import SEED_PRODUCT_TEMPLATES

    sigs = {}
    for tpl in SEED_PRODUCT_TEMPLATES:
        if tpl.deprecated:
            continue
        sig = (
            tpl.recipe_id,
            tpl.composition_template_id,
            tuple(
                (r.role, r.cartography, r.source_capability)
                for r in tpl.layer_roles
            ),
        )
        assert sig not in sigs, (
            f"structural near-duplicate product templates: "
            f"{sigs[sig].id} vs {tpl.id}"
        )
        sigs[sig] = tpl


def test_seed_templates_declare_archetype():
    """v2（P7）：非 deprecated 种子模板必须归属固定原型词表 —— 原型 +
    组合 + subject 参数构成产品，禁止原型词表外的垂直模板膨胀。"""
    from app.services.gis_harness.product_templates import (
        PRODUCT_ARCHETYPES,
        SEED_PRODUCT_TEMPLATES,
    )

    for tpl in SEED_PRODUCT_TEMPLATES:
        if tpl.deprecated:
            continue
        assert tpl.archetype in PRODUCT_ARCHETYPES, (
            f"template {tpl.id}: archetype {tpl.archetype!r} not in "
            f"PRODUCT_ARCHETYPES —— 新原型须先入词表并经 review，"
            f"垂直差异请用 subject/组件构成表达"
        )


def test_deprecated_template_resolves_but_not_selected():
    """deprecated 模板：旧持久会话的 template_id 仍可解析（迁移兼容），
    但 find_for_recipe 兜底不再选中它。"""
    from app.services.gis_harness.product_templates import (
        get_product_template_registry,
    )

    reg = get_product_template_registry()
    # 兼容解析（alias/migration 语义）
    assert reg.get("poi_density_overview") is not None
    assert reg.get("poi_density_overview").deprecated is True
    # 新计划选择走非 deprecated 泛型模板
    chosen = reg.find_for_recipe("poi_distribution_overview")
    assert chosen is not None and not chosen.deprecated
    assert chosen.id == "poi_distribution_overview"


class TestDataSemanticsCompatibilityMatrix:
    """#2570 产品决策 1：数据语义 × 主表达兼容矩阵（A2）。

    QA-25 case12 五轮实证：categorical 聚类专题被平台自主 heatmap 主表达
    淹没。矩阵裁决必须覆盖正例（密度语义 × 密度表达合法）与负例
    （categorical × 密度表达冲突）。
    """

    def test_categorical_with_density_conflicts(self):
        from app.services.gis_harness.product_templates import (
            data_semantics_conflict,
        )
        assert data_semantics_conflict("visual_heatmap", "categorical") == (
            "categorical_data_with_density_expression:visual_heatmap")
        assert data_semantics_conflict("hotspot_overlay", "categorical")
        assert data_semantics_conflict("kde_contours", "categorical")

    def test_categorical_with_cluster_family_compatible(self):
        from app.services.gis_harness.product_templates import (
            data_semantics_conflict,
        )
        for model in ("point_cluster", "categorical_thematic",
                      "simple_point_map", "proportional_symbol"):
            assert data_semantics_conflict(model, "categorical") is None, model

    def test_density_semantics_with_density_expression_compatible(self):
        """确需密度（用户显式点名密度/热力）时 density 主表达保持合法。"""
        from app.services.gis_harness.product_templates import (
            data_semantics_conflict,
        )
        assert data_semantics_conflict("visual_heatmap", "continuous_density") is None
        assert data_semantics_conflict("aggregate_grid", "continuous_density") is None

    def test_unknown_semantics_never_decides(self):
        from app.services.gis_harness.product_templates import (
            data_semantics_conflict,
        )
        assert data_semantics_conflict("visual_heatmap", "") is None
        assert data_semantics_conflict("", "categorical") is None
        assert data_semantics_conflict("visual_heatmap", "some_future") is None

    def test_query_signal_words(self):
        from app.services.gis_harness.product_templates import (
            data_semantics_from_query,
        )
        assert data_semantics_from_query("大阪便利店 DBSCAN 聚类分析") == "categorical"
        assert data_semantics_from_query(" POSI 簇分布") == "categorical"
        assert data_semantics_from_query(" crime 密度热力图") == "continuous_density"
        assert data_semantics_from_query("成都小学的分布情况") == ""
        assert data_semantics_from_query("") == ""
        # 双信号 → categorical 优先（更特异的离散身份语义）
        assert data_semantics_from_query("聚类与密度对比") == "categorical"

    def test_template_primary_conflict_points_at_density_primary(self):
        from app.services.gis_harness.product_templates import (
            get_product_template_registry,
            template_primary_conflict,
        )
        reg = get_product_template_registry()
        heatmap_tpl = reg.get("poi_distribution_overview")
        assert template_primary_conflict(heatmap_tpl, "categorical")
        # 非 density 主表达的模板不冲突
        point_tpl = reg.get("simple_poi_view")
        assert template_primary_conflict(point_tpl, "categorical") is None


class TestSelectorDataSemanticsGate:
    """#2570：TemplateSelector 按数据语义硬排除 density 主表达模板，
    排除进 decision 证据（不是静默跳过）。"""

    def _select(self, query: str, **kwargs):
        from app.services.gis_harness.intent import resolve_map_request_intent
        from app.services.gis_harness.template_selector import TemplateSelector
        intent = resolve_map_request_intent(query)
        return TemplateSelector().select_product(
            intent=intent, recipe_id="poi_distribution_overview", **kwargs)

    def test_categorical_query_excludes_heatmap_templates(self):
        selection = self._select(
            "大阪便利店 DBSCAN 聚类分析", data_semantics="categorical")
        # 全部 density 主表达候选被排除 → 不选任何 heatmap 模板
        if selection.status == "selected":
            from app.services.gis_harness.product_templates import (
                get_product_template_registry,
                template_primary_conflict,
            )
            tpl = get_product_template_registry().get(selection.template_id)
            assert template_primary_conflict(tpl, "categorical") is None
        excluded = selection.decision.get("excluded_data_semantics") or []
        excluded_ids = {e["template_id"] for e in excluded}
        assert "poi_distribution_overview" in excluded_ids
        assert all(
            e["reason"].startswith("categorical_data_with_density_expression")
            for e in excluded)

    def test_density_query_keeps_density_templates(self):
        selection = self._select(
            "crime 密度热力图", data_semantics="continuous_density")
        assert selection.status == "selected"
        assert selection.template_id == "poi_distribution_overview"
        assert not (selection.decision.get("excluded_data_semantics") or [])

    def test_empty_semantics_preserves_existing_behavior(self):
        """空语义信号 = 不裁决（既有行为零变化：subject 亲和仍决定当选）。"""
        selection = self._select("成都小学的分布情况")
        assert selection.status == "selected"
        # 小学 subject 亲和（+40）使教育模板当选 —— 与既有行为一致
        assert selection.template_id == "education_facility_distribution"
        assert not (selection.decision.get("excluded_data_semantics") or [])


class TestDensityOptInPlannerGate:
    """#2570 产品决策 2（A3）：optional_analysis 密度能力 opt-in 门 +
    skipped_capabilities 审计面（C4）。"""

    def _plan(self, query: str):
        from app.services.gis_harness.intent import resolve_map_request_intent
        from app.services.gis_harness.planner import MapProductPlanner
        it = resolve_map_request_intent(query)
        return MapProductPlanner().plan_from_intent(it)

    def test_display_spec_has_no_density_steps_and_records_skip(self):
        """展示型分布 spec（未点名密度）不注入 kde/hotspot，且跳过显式审计。"""
        plan = self._plan("成都小学的分布情况")
        step_caps = {getattr(s, "capability", "") for s in plan.analysis_steps}
        assert "kde_density" not in step_caps
        assert "hotspot" not in step_caps
        skipped = {s["capability"]: s["reason"] for s in plan.skipped_capabilities}
        assert skipped.get("kde_density") == "density_analysis_opt_in_not_requested"
        assert skipped.get("hotspot") == "density_analysis_opt_in_not_requested"

    def test_density_query_still_plans_density_steps(self):
        """query 显式点名密度 → opt-in 成立，kde/hotspot 照常注入（不回归）。"""
        plan = self._plan("成都poi密度热力分析")
        step_caps = {getattr(s, "capability", "") for s in plan.analysis_steps}
        assert "kde_density" in step_caps
        assert plan.skipped_capabilities == []

    def test_point_density_recipe_unaffected(self):
        """密度身份配方（point_density）的 preferred_analysis 不受门约束。"""
        plan = self._plan(" crime hotspot 哪里最集中")
        step_caps = {getattr(s, "capability", "") for s in plan.analysis_steps}
        # preferred_analysis 密度能力照常（若该 recipe 被选中）
        if plan.recipe_id == "point_density":
            assert "kde_density" in step_caps
            assert plan.skipped_capabilities == []
