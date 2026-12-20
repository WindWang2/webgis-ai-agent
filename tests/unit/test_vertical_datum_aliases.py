"""vertical_datum 自然别名收敛（Open-6 r8 实证契约摩擦）。

r8 step_error 实证：模型按测绘学通行写法声明 ``EGM2008``，被严格枚举
``geoid_height_egm2008`` 拒绝——契约机器化词表与领域自然语言之间的
摩擦每层都真实存在（EGM96/EGM2008 是垂直基准的通行 ISO 名）。参数
契约是信任边界：边界上收敛自然别名是声明性职责，不是模型的猜谜义务。

钉住：enum_aliases 声明后，``EGM2008``/``egm2008``/``EGM96`` 收敛到
规范枚举值；未声明的别名仍严格拒绝（零宽容倒退）。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def test_vertical_datum_natural_aliases_normalize():
    from app.lib.gis.parameter_contracts import apply_contract

    out = apply_contract("terrain_profile", {"vertical_datum": "EGM2008"})
    assert out["vertical_datum"] == "geoid_height_egm2008"

    out = apply_contract("terrain_profile", {"vertical_datum": "egm96"})
    assert out["vertical_datum"] == "geoid_height_egm96"

    # 规范值原样穿透
    out = apply_contract("terrain_profile", {"vertical_datum": "geoid_height_egm2008"})
    assert out["vertical_datum"] == "geoid_height_egm2008"


def test_vertical_datum_unknown_alias_still_rejected():
    from app.lib.gis.parameter_contracts import apply_contract

    with pytest.raises(ValueError, match="vertical_datum"):
        apply_contract("terrain_profile", {"vertical_datum": "NAVD88_hopefully"})
