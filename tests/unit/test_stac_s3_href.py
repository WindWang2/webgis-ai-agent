"""STAC asset ``s3://`` href → 匿名 HTTPS 转换回归。

背景（Open-6 r1 四层归因 [公开API适配/代理层]）：Element84 Earth Search 的
cop-dem-glo-30 等公开集合资产以 ``s3://bucket/key`` 原生 scheme 发布；而
geo_raster SSRF 门禁按设计硬阻断原生云 scheme（"not connection-validated"）
—— 因为 GDAL 原生机房凭证链从未过连接级校验。两相叠加导致 STAC-DEM 全链
（fetch_dem/compute_terrain/terrain_profile）对公开数据永远失败：安全硬化
引入的产品回归。

修复：在资产 href 进入栅格读取/结果载荷前，把 ``s3://bucket/key`` 重写为
匿名虚拟托管 HTTPS ``https://bucket.s3.amazonaws.com/key`` —— 该形式每一
次连接都过统一 SSRF 门禁（私网/元数据仍 fail-closed），正好回应原始阻断
的关切；私有桶匿名 403 是诚实错误。非 s3 href 原样穿透。
"""
from __future__ import annotations

from app.services.rs.stac_client import _validate_asset_href
from app.tools._utils import asset_href

import pytest

from app.services.data_fabric import security as sec


@pytest.fixture(autouse=True)
def _fake_ip_dns(monkeypatch):
    """确定性 DNS：所有主机解析到 fake-ip 段 —— 既快（离线可跑），又恰好
    走「白名单 + fake-ip 豁免」的真实链路（本环境代理的真实形态）。"""
    monkeypatch.setattr(
        sec.DataFabricSecurity, "_resolve_all",
        staticmethod(lambda host: ["198.18.1.190"]),
    )
    # geo_raster.env 内部委托同一 validate_url；example.com 非白名单会被拦，
    # 因此穿透用例改用白名单主机。


def test_validate_asset_hrewrites_s3_to_anonymous_https():
    out = _validate_asset_href(
        "s3://copernicus-dem-30m/Copernicus_DSM_COG_10_N35_00_E138_00_DEM/x.tif"
    )
    assert out == (
        "https://copernicus-dem-30m.s3.amazonaws.com/"
        "Copernicus_DSM_COG_10_N35_00_E138_00_DEM/x.tif"
    )


def test_validate_asset_href_passes_https_through_unchanged():
    url = "https://copernicus-dem-30m.s3.amazonaws.com/public/dem.tif"
    assert _validate_asset_href(url) == url


def test_asset_href_extraction_converts_s3_for_result_payloads():
    """fetch_dem 结果载荷里的资产 href 必须可直接被 https 消费方使用。"""
    assets = {"data": {"href": "s3://copernicus-dem-30m/a/b.tif"}}
    assert asset_href(assets, "data") == "https://copernicus-dem-30m.s3.amazonaws.com/a/b.tif"


def test_asset_href_extraction_keeps_https_unchanged():
    assets = {"data": {"href": "https://copernicus-dem-30m.s3.amazonaws.com/x.tif"}}
    assert asset_href(assets, "data") == "https://copernicus-dem-30m.s3.amazonaws.com/x.tif"


def test_conversion_preserves_key_encoding_and_deep_paths():
    out = _validate_asset_href("s3://bucket-name/deep/nested/key%20x.tif")
    assert out == "https://bucket-name.s3.amazonaws.com/deep/nested/key%20x.tif"


def test_fake_ip_whitelist_covers_stac_and_aws_open_data():
    """Open-6 r1 证据：earth-search 解析到 fake-ip 被 SSRF 私网误伤。
    白名单必须覆盖 STAC 目录主机与 AWS Open Data S3 端点族。"""
    from app.services.data_fabric import security as sec

    assert sec._public_source_fake_ip_allowed("earth-search.aws.element84.com", "198.18.1.190") is True
    assert sec._public_source_fake_ip_allowed("copernicus-dem-30m.s3.eu-central-1.amazonaws.com", "198.18.1.191") is True
    assert sec._public_source_fake_ip_allowed("copernicus-dem-30m.s3.amazonaws.com", "2001:2::151") is True
    # 真私网即使在白名单主机上也仍拦（防白名单滥用）
    assert sec._public_source_fake_ip_allowed("copernicus-dem-30m.s3.amazonaws.com", "10.0.0.9") is False
