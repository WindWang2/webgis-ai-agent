"""远程栅格 guarded opener 的 HTTP 超时可配置回归（Open-6 r1 四层根因）。

证据：经 fake-ip 代理访问 AWS Open Data COG，首次打开需 17.8s（TLS +
代理转发 + GDAL 多轮探测），而 guarded fsspec 客户端硬编码
``ClientTimeout(total=5)`` —— 5s 在代理/跨区/高延迟部署下让远程 COG
读取事实瘫痪（range 读首字节超时 → FSTimeoutError/格式不识别的假象）。
「fail fast」初衷不因此受损：30s 仍是确定上界，且 SSRF 防护与超时无关。
修复：``WEBGIS_RASTER_HTTP_TIMEOUT_S`` 环境旋钮，缺省 30s。
"""
from __future__ import annotations

from app.lib.geo_raster.env import raster_opener_http_timeout_s


def test_default_is_30s(monkeypatch):
    monkeypatch.delenv("WEBGIS_RASTER_HTTP_TIMEOUT_S", raising=False)
    assert raster_opener_http_timeout_s() == 30.0


def test_env_override(monkeypatch):
    monkeypatch.setenv("WEBGIS_RASTER_HTTP_TIMEOUT_S", "12.5")
    assert raster_opener_http_timeout_s() == 12.5


def test_invalid_env_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("WEBGIS_RASTER_HTTP_TIMEOUT_S", "garbage")
    assert raster_opener_http_timeout_s() == 30.0


def test_floor_of_one_second(monkeypatch):
    monkeypatch.setenv("WEBGIS_RASTER_HTTP_TIMEOUT_S", "0")
    assert raster_opener_http_timeout_s() >= 1.0
