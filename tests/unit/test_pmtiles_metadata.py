"""PMTiles 元数据读取测试（ADR-0352 WP3）。

PMTiles v3 spec（protomaps/PMTiles spec/v3/spec.md）：
- §5：metadata 段 = UTF-8 JSON 对象；MVT 归档必含 TileJSON 3.0 风格
  ``vector_layers``；可选 name/description/attribution/type/version/encoding；
- §3.2：Internal Compression 适用于 root_dir、metadata、leaf_dirs。

本模块用合成归档（纯 Python 构造 127 字节头 + varint 目录 + 元数据段）逐项
验证：完整元数据（范围/中心/min-max zoom/图层与字段/归属/瓦片格式与压缩）、
zstd 解码不可用 → 部分元数据、非 JSON → 部分元数据、段缺失 → 部分元数据、
元数据经 describe()（既有数据集元数据接口的数据源）可取并进入就绪度事实投影。
"""
from __future__ import annotations

import gzip
import json
import struct

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile


# ── 合成归档构造（header + root_dir + metadata + tile_data）───────────────


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _encode_dir_entries(entries) -> bytes:
    buf = bytearray()
    buf += _encode_varint(len(entries))
    last = 0
    for tid, _off, _ln, _rl in entries:
        buf += _encode_varint(tid - last)
        last = tid
    for e in entries:
        buf += _encode_varint(e[3])       # run_length
    for e in entries:
        buf += _encode_varint(e[2])       # length
    for e in entries:
        buf += _encode_varint(e[1] + 1)   # offset+1
    return bytes(buf)


def _build_header(sections, *, tile_type=1, min_zoom=0, max_zoom=14,
                  center_zoom=2, center=(116.4, 39.9),
                  bounds=(100.0, 20.0, 120.0, 40.0), internal_compression=1) -> bytes:
    buf = bytearray(127)
    buf[0:7] = b"PMTiles"
    buf[7] = 3
    # bytes 8-95：11 个 u64 LE —— root/meta/leaf/tile 的 off/len 成对出现
    #（8/16、24/32、40/48、56/64），随后 72/80/88 为三个计数。
    pairs = [
        (sections["root_dir"]["offset"], sections["root_dir"]["length"]),
        (sections["metadata"]["offset"], sections["metadata"]["length"]),
        (sections["leaf_dirs"]["offset"], sections["leaf_dirs"]["length"]),
        (sections["tile_data"]["offset"], sections["tile_data"]["length"]),
    ]
    for i, (off, ln) in enumerate(pairs):
        struct.pack_into("<Q", buf, 8 + 16 * i, off)
        struct.pack_into("<Q", buf, 16 + 16 * i, ln)
    struct.pack_into("<Q", buf, 72, sections.get("num_addressed", 1))
    struct.pack_into("<Q", buf, 80, sections.get("num_entries", 1))
    struct.pack_into("<Q", buf, 88, sections.get("num_contents", 1))
    buf[96] = 1
    buf[97] = internal_compression
    buf[98] = 1
    buf[99] = tile_type
    buf[100] = min_zoom
    buf[101] = max_zoom
    min_lon, min_lat, max_lon, max_lat = bounds
    struct.pack_into("<2i", buf, 102, int(min_lon * 1e7), int(min_lat * 1e7))
    struct.pack_into("<2i", buf, 110, int(max_lon * 1e7), int(max_lat * 1e7))
    buf[118] = center_zoom
    struct.pack_into("<2i", buf, 119, int(center[0] * 1e7), int(center[1] * 1e7))
    return bytes(buf)


#: PMTiles v3 压缩编码（spec §3.3）
COMPRESSION_CODE = {"none": 1, "gzip": 2, "brotli": 3, "zstd": 4}


def _build_archive_with_metadata(
    metadata_doc: dict | None,
    *,
    internal_compression: str = "gzip",
    tile_type: int = 1,
    metadata_bytes: bytes | None = None,
    metadata_length_override: int | None = None,
) -> bytes:
    """构造含 metadata 段的最小 PMTiles v3 归档（root 目录 + metadata + 瓦片）。"""
    from app.services.data_fabric.adapters.pmtiles_adapter import zxy_to_tile_id

    tile_body = b"\x1f\x8bVOID"
    tiles = [(zxy_to_tile_id(0, 0, 0), 0, len(tile_body), 1)]
    codec = COMPRESSION_CODE[internal_compression]

    def compress(raw: bytes) -> bytes:
        if internal_compression == "gzip":
            return gzip.compress(raw)
        if internal_compression == "none":
            return raw
        return raw  # brotli/zstd：测试只走 codec-unavailable 路径，段内容不参与

    root_stored = compress(_encode_dir_entries(tiles))
    if metadata_bytes is not None:
        meta_stored = metadata_bytes
    else:
        meta_stored = compress(json.dumps(metadata_doc).encode("utf-8"))
    meta_len = (metadata_length_override if metadata_length_override is not None
                else len(meta_stored))

    root_off = 127
    root_len = len(root_stored)
    meta_off = root_off + root_len
    tdata_off = meta_off + meta_len
    header = _build_header(
        {
            "root_dir": {"offset": root_off, "length": root_len},
            "metadata": {"offset": meta_off, "length": meta_len},
            "leaf_dirs": {"offset": 0, "length": 0},
            "tile_data": {"offset": tdata_off, "length": len(tile_body)},
        },
        tile_type=tile_type,
        internal_compression=codec,
    )
    blob = header + root_stored + meta_stored[:meta_len if metadata_bytes is None else len(meta_stored)]
    blob += tile_body
    return blob


def _adapter(monkeypatch, tmp_path, blob: bytes, name="basemap.pmtiles"):
    from app.services.data_fabric.adapters import pmtiles_adapter as pm_mod
    from app.services.data_fabric.adapters.pmtiles_adapter import PMTilesAdapter

    monkeypatch.setattr(pm_mod, "_local_file_roots_from_settings", lambda: [str(tmp_path)])
    monkeypatch.setattr(pm_mod, "_local_file_max_bytes_from_settings",
                        lambda: 64 * 1024 * 1024)
    path = tmp_path / name
    path.write_bytes(blob)
    return PMTilesAdapter(ConnectionProfile(source_type="pmtiles",
                                            endpoint_url=str(path)))


FULL_DOC = {
    "name": "Chengdu Basemap",
    "description": "Synthetic vector basemap for tests",
    "attribution": "© Synthetic Test Data",
    "type": "overlay",
    "version": "1.0.0",
    "vector_layers": [
        {"id": "admin", "fields": {"admin_level": "Number", "name": "String"}},
        {"id": "roads", "fields": {"class": "String"}},
    ],
}


# ── 完整元数据 ─────────────────────────────────────────────────────────────


def test_full_metadata_gzip_archive(monkeypatch, tmp_path):
    """gzip 内压缩 + 完整 JSON：图层/字段/归属/状态全量可取。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="gzip"))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "full"
    assert payload["metadata_missing"] == []
    assert payload["metadata_note"] is None
    assert payload["name"] == "Chengdu Basemap"
    assert payload["attribution"] == "© Synthetic Test Data"
    assert payload["vector_field_count"] == 3
    assert [layer["id"] for layer in payload["vector_layers"]] == ["admin", "roads"]
    assert payload["vector_layers"][0]["fields"] == {"admin_level": "Number", "name": "String"}


def test_full_metadata_none_compression(monkeypatch, tmp_path):
    """internal compression=none 同样可解。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="none"))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "full"
    assert payload["attribution"] == "© Synthetic Test Data"


def test_describe_merges_metadata(monkeypatch, tmp_path):
    """describe()：JSON 覆盖 title/description，fields=图层清单，metadata 全披露。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="gzip"))
    desc = adapter.describe("basemap")
    assert desc.title == "Chengdu Basemap"
    assert desc.description == "Synthetic vector basemap for tests"
    assert desc.bbox == pytest.approx([100.0, 20.0, 120.0, 40.0], abs=1e-6)
    assert [{"name": "admin", "type": "vector_layer"},
            {"name": "roads", "type": "vector_layer"}] == desc.fields
    meta = desc.metadata
    assert meta["attribution"] == "© Synthetic Test Data"
    assert meta["min_zoom"] == 0 and meta["max_zoom"] == 14
    assert meta["center"][0] == pytest.approx(116.4, abs=1e-6)
    assert meta["vector_field_count"] == 3
    assert meta["metadata_status"] == "full"
    assert meta["tile_type"] == "MVT"        # 瓦片格式
    assert meta["internal_compression"] == "gzip"  # 压缩方式
    assert "dataset_metadata" in adapter.capabilities()


def test_describe_is_cached_per_endpoint(monkeypatch, tmp_path):
    """同一 endpoint 二次 describe 复用元数据缓存（无重复 I/O 语义）。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="gzip"))
    adapter.describe("basemap")
    assert adapter._pmtiles_metadata[0] == str(tmp_path / "basemap.pmtiles")
    again = adapter.describe("basemap")
    assert again.metadata["attribution"] == "© Synthetic Test Data"


# ── 部分元数据（如实披露）──────────────────────────────────────────────────


def test_zstd_codec_unavailable_partial(monkeypatch, tmp_path):
    """zstd 无锁内解码依赖 → 部分元数据 + 机器可读原因码。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="zstd"))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "codec_unavailable:zstd"
    assert "vector_layers" in payload["metadata_missing"]
    assert "attribution" in payload["metadata_missing"]
    assert payload["vector_layers"] == []


def test_non_json_metadata_partial(monkeypatch, tmp_path):
    """历史写者的 protobuf 元数据（可解压但非 JSON）→ 部分元数据，绝不猜测。"""
    bogus = b"\x0a\x06scene\x12\x04roads"  # 看起来像 protobuf wire 的字节
    raw = gzip.compress(bogus)
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(
                           None, internal_compression="gzip", metadata_bytes=raw))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "metadata_not_json"
    assert payload["vector_layers"] == []


def test_corrupt_gzip_metadata_partial(monkeypatch, tmp_path):
    """声称为 gzip 但字节损坏 → 部分元数据（metadata_unreadable），绝不冒充。"""
    bogus = b"\x1f\x8bNOT-A-GZIP-STREAM"
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(
                           None, internal_compression="gzip", metadata_bytes=bogus))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "metadata_unreadable"
    assert payload["vector_layers"] == []


def test_missing_metadata_section_partial(monkeypatch, tmp_path):
    """metadata 段长度 0 → 部分元数据（段缺失如实）。"""
    adapter = _adapter(
        monkeypatch, tmp_path,
        _build_archive_with_metadata(None, internal_compression="gzip",
                                     metadata_bytes=b""))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "metadata_section_absent"
    assert payload["attribution"] is None


def test_json_array_metadata_partial(monkeypatch, tmp_path):
    """metadata 是合法 JSON 但非对象（数组）→ 部分元数据。"""
    raw = gzip.compress(json.dumps(["not", "an", "object"]).encode())
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(
                           None, internal_compression="gzip", metadata_bytes=raw))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "metadata_not_object"


def test_raster_tileset_only_expects_attribution(monkeypatch, tmp_path):
    """栅格归档（tile_type=PNG）：期望键只有 attribution；缺 → partial。"""
    doc = {"name": "DEM", "attribution": "© DEM"}
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(doc, internal_compression="gzip",
                                                    tile_type=2))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "full"
    assert payload["metadata_missing"] == []
    # attribution 缺失 → partial（栅格的唯一期望键）
    adapter2 = _adapter(monkeypatch, tmp_path,
                        _build_archive_with_metadata({"name": "DEM"}, internal_compression="gzip",
                                                     tile_type=2), name="dem.pmtiles")
    payload2 = adapter2.read_metadata()
    assert payload2["metadata_status"] == "partial"
    assert payload2["metadata_missing"] == ["attribution"]


def test_demo_mode_read_metadata_partial():
    """无端点 demo 模式：read_metadata 如实 partial（不冒充 fixture 元数据）。"""
    from app.services.data_fabric.adapters.pmtiles_adapter import PMTilesAdapter

    adapter = PMTilesAdapter(ConnectionProfile(source_type="pmtiles", endpoint_url=""))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "partial"
    assert payload["metadata_note"] == "demo_mode"


# ── 就绪度判定入口 ─────────────────────────────────────────────────────────


def test_metadata_enters_readiness_facts(monkeypatch, tmp_path):
    """PMTiles descriptor → _ref_facts：bbox/field_count 携带元数据事实。"""
    from types import SimpleNamespace

    from app.services.dataset_semantics.readiness_projection import _ref_facts

    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="gzip"))
    desc = adapter.describe("basemap")
    record = SimpleNamespace(
        ref_id="ref:pmtiles-1", alias="basemap", read_status="ok",
        reason_code="", fingerprint="fp", descriptor=desc)
    facts = _ref_facts(record)
    assert facts.field_count == 2          # 两个矢量图层 → 元数据进入判定
    assert facts.bbox == pytest.approx([100.0, 20.0, 120.0, 40.0], abs=1e-6)
    assert facts.crs == "EPSG:3857"


def test_partial_metadata_leaves_fields_empty(monkeypatch, tmp_path):
    """部分元数据（zstd）下 describe：fields 空 + 披露字段齐备，绝不编造。"""
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(FULL_DOC, internal_compression="zstd"),
                       name="zstd.pmtiles")
    desc = adapter.describe("zstd")
    assert desc.fields == []
    meta = desc.metadata
    assert meta["metadata_status"] == "partial"
    assert meta["metadata_note"] == "codec_unavailable:zstd"
    assert meta["attribution"] is None


# ── brotli 有界解压（review P3-2 补覆盖）──────────────────────────────────


def _brotli_available() -> bool:
    try:
        import brotli  # noqa: F401
        return hasattr(brotli, "Decompressor")
    except ImportError:
        return False


@pytest.mark.skipif(not _brotli_available(), reason="brotli (streaming API) not installed")
def test_brotli_metadata_full_roundtrip(monkeypatch, tmp_path):
    """brotli 内压缩元数据正向解码（锁内 brotli 可选包，流式 API）。"""
    import brotli

    raw = brotli.compress(json.dumps(FULL_DOC).encode("utf-8"))
    adapter = _adapter(monkeypatch, tmp_path,
                       _build_archive_with_metadata(
                           None, internal_compression="brotli", metadata_bytes=raw))
    payload = adapter.read_metadata()
    assert payload["metadata_status"] == "full"
    assert payload["attribution"] == "© Synthetic Test Data"
    assert payload["vector_field_count"] == 3


@pytest.mark.skipif(not _brotli_available(), reason="brotli (streaming API) not installed")
def test_brotli_decompress_output_cap(monkeypatch):
    """解压输出超 cap → ValueError（chunked 喂入 + 逐段检查，P2-1）。"""
    import brotli

    from app.services.data_fabric.adapters.pmtiles_adapter import (
        MAX_METADATA_DECOMPRESSED_BYTES,
        _bounded_brotli_decompress,
    )

    huge = b"0" * (MAX_METADATA_DECOMPRESSED_BYTES + 1024)  # 33MB 可压零串
    blob = brotli.compress(huge, quality=5)
    with pytest.raises(ValueError, match="exceeds cap"):
        _bounded_brotli_decompress(blob, MAX_METADATA_DECOMPRESSED_BYTES)


def test_brotli_without_streaming_api_is_codec_unavailable(monkeypatch):
    """无流式 API 的 brotli 实现 → typed codec unavailable（不做一次性解压）。"""
    import sys
    from types import ModuleType

    fake = ModuleType("brotli")
    fake.decompress = lambda data: b"x"  # 只有一次性 API，无 Decompressor
    monkeypatch.setitem(sys.modules, "brotli", fake)
    from app.services.data_fabric.adapters.pmtiles_adapter import (
        MetadataCodecUnavailable,
        _bounded_brotli_decompress,
    )

    with pytest.raises(MetadataCodecUnavailable, match="streaming_api"):
        _bounded_brotli_decompress(b"anything", 1024)
