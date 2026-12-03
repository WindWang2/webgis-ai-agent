"""批次生产合同单测（GOAL-20261130-05 WP1）。

红→绿：先于实现编写；覆盖展开语义、有界上限、typed 拒绝、指纹稳定性。
本文件无 I/O、无 DB —— 纯 pydantic/纯函数契约面。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.batch_production_schema import (
    BATCH_EXPAND_MODES,
    BATCH_FAILURE_POLICIES,
    MAX_BATCH_AXES,
    MAX_BATCH_CHILDREN,
    MAX_CHILDREN_HARD,
    BatchAxis,
    BatchChildSpec,
    BatchRunRequest,
    batch_plan_fingerprint,
    expand_children,
)


def _child(key: str = "c1", **params) -> dict:
    return {
        "key": key,
        "param_values": params or {"threshold": 500},
        "input_bindings": {"districts": "ref:geojson-districts"},
        "labels": {"region": "锦江区"},
    }


class TestBatchChildSpec:
    def test_explicit_child_ok(self) -> None:
        spec = BatchChildSpec(**_child("c1", threshold=500))
        assert spec.key == "c1"
        assert spec.param_values["threshold"] == 500
        assert spec.input_bindings["districts"] == "ref:geojson-districts"

    def test_child_rejects_huge_param_payload(self) -> None:
        with pytest.raises(ValidationError):
            BatchChildSpec(**_child("c1", blob="x" * 300))

    def test_child_rejects_too_many_params(self) -> None:
        params = {f"p{i}": i for i in range(17)}
        with pytest.raises(ValidationError):
            BatchChildSpec(**_child("c1", **params))

    def test_child_rejects_unknown_fields(self) -> None:
        payload = _child("c1")
        payload["sql"] = "select 1"
        with pytest.raises(ValidationError):
            BatchChildSpec(**payload)

    def test_child_labels_bounded(self) -> None:
        with pytest.raises(ValidationError):
            BatchChildSpec(
                **{**_child("c1"), "labels": {f"k{i}": "v" for i in range(9)}})


class TestBatchAxis:
    def test_axis_ok(self) -> None:
        ax = BatchAxis(name="district", values=["锦江区", "青羊区"])
        assert ax.name == "district"
        assert len(ax.values) == 2

    def test_axis_values_bounded(self) -> None:
        with pytest.raises(ValidationError):
            BatchAxis(name="district", values=[f"v{i}" for i in range(101)])

    def test_axis_name_lexical(self) -> None:
        with pytest.raises(ValidationError):
            BatchAxis(name="1bad", values=["a"])
        with pytest.raises(ValidationError):
            BatchAxis(name="x" * 33, values=["a"])

    def test_axis_scalar_values_only(self) -> None:
        with pytest.raises(ValidationError):
            BatchAxis(name="district", values=[{"nested": 1}])


class TestBatchRunRequest:
    def _req(self, **over) -> dict:
        base = {
            "model_slug": "school_density",
            "project_id": "proj-1",
            "source_session_id": "sess-1",
            "children": [_child("c1"), _child("c2", threshold=1000)],
        }
        base.update(over)
        return base

    def test_explicit_children_ok(self) -> None:
        req = BatchRunRequest(**self._req())
        assert req.failure_policy == "continue_independent"
        assert req.max_concurrency == 2
        assert len(req.children) == 2

    def test_axes_ok(self) -> None:
        req = BatchRunRequest(
            **self._req(children=None, axes=[
                {"name": "district", "values": ["a", "b"]},
                {"name": "threshold", "values": [500, 1000]},
            ], expand_mode="cartesian"))
        assert len(req.axes) == 2
        assert req.expand_mode == "cartesian"

    def test_requires_children_xor_axes(self) -> None:
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(children=None))
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(
                children=[_child()],
                axes=[{"name": "d", "values": ["a"]}]))

    def test_too_many_children_typed(self) -> None:
        n = min(MAX_BATCH_CHILDREN + 1, MAX_CHILDREN_HARD)
        kids = [_child(f"c{i:03d}") for i in range(n)]
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(children=kids))

    def test_axes_count_bounded(self) -> None:
        axes = [{"name": f"a{i}", "values": ["x"]} for i in range(MAX_BATCH_AXES + 1)]
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(children=None, axes=axes))

    def test_failure_policy_vocabulary(self) -> None:
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(failure_policy="retry_forever"))
        assert set(BATCH_FAILURE_POLICIES) == {
            "continue_independent", "stop_on_fatal"}

    def test_concurrency_bounded(self) -> None:
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(max_concurrency=0))
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(max_concurrency=9))

    def test_deadline_clamped_to_model_cap(self) -> None:
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(deadline_per_child_s=301))

    def test_summary_fields_bounded(self) -> None:
        with pytest.raises(ValidationError):
            BatchRunRequest(**self._req(summary_fields=[
                {"node_id": f"n{i}", "field": "count"} for i in range(5)]))

    def test_vocabularies_exported(self) -> None:
        assert BATCH_EXPAND_MODES == ("cartesian", "zip")


class TestExpandChildren:
    def test_explicit_passthrough(self) -> None:
        req = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": [_child("c1"), _child("c2", threshold=1000)],
        })
        out = expand_children(req)
        assert [c.key for c in out] == ["c1", "c2"]

    def test_cartesian_product(self) -> None:
        req = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": None,
            "axes": [
                {"name": "district", "values": ["a", "b"]},
                {"name": "threshold", "values": [500, 1000]},
            ],
            "expand_mode": "cartesian",
        })
        out = expand_children(req)
        assert len(out) == 4
        keys = {c.key for c in out}
        assert keys == {"district=a__threshold=500", "district=a__threshold=1000",
                        "district=b__threshold=500", "district=b__threshold=1000"}
        first = out[0]
        assert first.param_values == {"district": "a", "threshold": 500}
        # labels = 全轴值（该 child 的汇总维度标注）
        assert first.labels == {"district": "a", "threshold": "500"}

    def test_zip_mode_pairs(self) -> None:
        req = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": None,
            "axes": [
                {"name": "district", "values": ["a", "b", "c"]},
                {"name": "threshold", "values": [500, 1000]},
            ],
            "expand_mode": "zip",
        })
        out = expand_children(req)
        assert len(out) == 2  # zip 以最短轴为准
        assert out[1].param_values == {"district": "b", "threshold": 1000}

    def test_cartesian_over_cap_refuses_before_expansion(self) -> None:
        # 25×25=625 > 100：先算组合数，不生成巨大列表
        req = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": None,
            "axes": [
                {"name": "a", "values": [f"v{i}" for i in range(25)]},
                {"name": "b", "values": [f"v{i}" for i in range(25)]},
            ],
            "expand_mode": "cartesian",
        })
        from app.schemas.batch_production_schema import BatchExpansionError
        with pytest.raises(BatchExpansionError) as ei:
            expand_children(req)
        assert ei.value.code == "TOO_MANY_CHILDREN"

    def test_duplicate_child_keys_refused(self) -> None:
        req = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": [_child("dup"), _child("dup", threshold=1)],
        })
        from app.schemas.batch_production_schema import BatchExpansionError
        with pytest.raises(BatchExpansionError) as ei:
            expand_children(req)
        assert ei.value.code == "DUPLICATE_CHILD_KEY"


class TestFingerprint:
    def _req(self, **over) -> BatchRunRequest:
        base = {
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": [_child("c1", threshold=500)],
        }
        base.update(over)
        return BatchRunRequest(**base)

    def test_stable_under_key_order(self) -> None:
        a = self._req()
        b = BatchRunRequest(**{
            "model_slug": "m", "project_id": "p", "source_session_id": "s",
            "children": [{"key": "c1", "input_bindings":
                          {"districts": "ref:geojson-districts"},
                          "param_values": {"threshold": 500},
                          "labels": {"region": "锦江区"}}],
        })
        assert batch_plan_fingerprint(a, package_id="umodel_m", version="1.0.0",
                                      package_fingerprint="fp1") == \
            batch_plan_fingerprint(b, package_id="umodel_m", version="1.0.0",
                                   package_fingerprint="fp1")

    def test_changes_with_params(self) -> None:
        a = batch_plan_fingerprint(self._req(), package_id="u", version="1",
                                   package_fingerprint="f")
        b = batch_plan_fingerprint(
            self._req(children=[_child("c1", threshold=999)]),
            package_id="u", version="1", package_fingerprint="f")
        assert a != b

    def test_changes_with_package_fingerprint(self) -> None:
        a = batch_plan_fingerprint(self._req(), package_id="u", version="1",
                                   package_fingerprint="f")
        b = batch_plan_fingerprint(self._req(), package_id="u", version="1",
                                   package_fingerprint="g")
        assert a != b

    def test_changes_with_policy(self) -> None:
        a = batch_plan_fingerprint(self._req(), package_id="u", version="1",
                                   package_fingerprint="f")
        b = batch_plan_fingerprint(self._req(failure_policy="stop_on_fatal"),
                                   package_id="u", version="1",
                                   package_fingerprint="f")
        assert a != b

    def test_fingerprint_is_bounded_hex(self) -> None:
        fp = batch_plan_fingerprint(self._req(), package_id="u", version="1",
                                    package_fingerprint="f")
        assert len(fp) == 32
        int(fp, 16)  # hex
