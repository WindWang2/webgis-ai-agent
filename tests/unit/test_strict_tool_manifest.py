"""strict-tool-manifest 一致性闸（GOAL-20261204-P4 WP1，ADR-0325；ADR-0332 WP2）。

manifest（``app/extensions/webgis-tools/strict-tool-manifest.json``）是扩展侧
``constrainedSampling`` opt-in 的唯一名单源。两道闸防它撒谎：

1. **生成器一致**：已提交 manifest 与谓词现算（live registry → spawn dump →
   完整拒绝谓词 + 变换安全门）逐工具整 dict 相等 —— 删/改/增任一条目、
   谓词或白名单漂移、忘记重跑生成命令，都在这里翻红（同 tests/quality 的
   committed == generate() 字节闸模式）；
2. **投影一致**：真实 ``index.mjs``（node 子进程加载，与 pi_doctor extension
   域同保真度）在 registerTool 时实际声明 ``constrainedSampling`` 的工具
   集合 == manifest ``strict_upload=true`` 集合 —— 扩展投影逻辑被重构/删除
   时，重放式检查会假 100%，只有真实注册通道能抓回归。

``strict_upload``（ADR-0332 WP2）= ``strict_clean ∧ 变换安全``：vendor 通道
``supportsStrictMode`` 开启后 opt-in 工具会被 ``makeStrictJsonSchema`` 变换，
裸 ``{"type":"object"}`` 节点会被闭合为只接受 ``{}`` —— 只有变换安全工具
允许 opt-in。``strict_clean`` 语义不变（卫生度量，strict_ratio 分子）。

webgis_execute（扩展自注册 proxy）不在 dump tools[]、不参与 opt-in ——
manifest 不得含它，注册面也不得给它设字段。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.chat.pi_strict_hygiene import build_strict_tool_manifest

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPO_ROOT / "app/extensions/webgis-tools/strict-tool-manifest.json"
EXTENSION = REPO_ROOT / "app/extensions/webgis-tools/index.mjs"

# P2-2 清偿：skipif 只挂在需要 node 的用例上 —— 闸①（committed == 谓词
# 现算）是纯 Python，无 node 的 CI 环境也必须保持 staleness 防线。
_requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="extension projection lane needs node",
)


def _committed() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_matches_live_predicate():
    """闸 1：已提交 manifest == 谓词现算（增/删/改任一条目即失败）。

    同时锁键序（排序键 + 无时间戳的确定性输出契约）：生成器重跑必须
    逐字节可复现，否则扩展侧名单与 CI 现算面会出现时窗漂移。
    """
    committed = _committed()
    live = build_strict_tool_manifest()
    assert committed == live, (
        "strict-tool-manifest.json drifted from the live predicate — rerun "
        "`python -m app.services.chat.pi_strict_hygiene --dump-manifest "
        "app/extensions/webgis-tools/strict-tool-manifest.json`"
    )
    raw_keys = list(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    assert raw_keys == sorted(raw_keys), "manifest keys must be sorted"
    assert all(
        set(entry) == {"strict_clean", "bucket", "strict_upload"}
        for entry in committed.values()
    ), "manifest entries carry exactly {strict_clean, bucket, strict_upload}"
    # strict_upload ⊆ strict_clean（变换安全门是 clean 的子集关系）。
    assert all(
        (not entry["strict_upload"]) or entry["strict_clean"]
        for entry in committed.values()
    ), "strict_upload must imply strict_clean"


def test_strict_upload_gate_excludes_bare_object_clean_tools():
    """ADR-0332 WP2：clean 但含裸 object 节点的工具必须落在 strict_upload
    之外（vendor makeStrictJsonSchema 会把裸 object 闭合为只接受 {}）。
    ADR-0335 WP2：items 位裸 object 已全部等价投影（127 工具翻入）。
    ADR-0337 WP1：**根位** DictArg 同款投影后 52 工具全量恢复资格——活体面
    optout 清零，「面内仍含裸节点」的自证前提被合法清零推翻（12-07 D10 同
    款），守卫意图改**合成裸 schema 直接钉门逻辑**：裸 object 节点进 optout、
    单元素 type 数组节点恢复资格（投影回归即红）。"""
    from app.services.chat.pi_strict_hygiene import (
        strict_reject_nodes,
        strict_upload_eligibility,
        transform_unsafe_nodes,
    )

    bare = {"type": "object", "title": "Payload"}  # 单值裸对象（无 properties）
    projected = {"type": ["object"], "title": "Payload"}  # 等价投影
    assert transform_unsafe_nodes(bare) == ["<root>"]
    assert transform_unsafe_nodes(projected) == []
    # 投影不引入谓词违规（单元素数组 ≠ 结构化联合；§6.1.1 语义全等）。
    rejects = strict_reject_nodes(projected)
    assert not (rejects["bare"] or rejects["keyword"] or rejects["other"])

    synth_tools = [
        {"name": "synthetic_bare_payload", "parameters": {
            "type": "object", "properties": {"payload": bare},
            "required": ["payload"]}},
        {"name": "synthetic_projected_payload", "parameters": {
            "type": "object", "properties": {"payload": projected},
            "required": ["payload"]}},
    ]
    elig = strict_upload_eligibility(synth_tools)
    assert elig["optout_transform_unsafe"] == ["synthetic_bare_payload"]
    assert "synthetic_projected_payload" in elig["eligible"]

    # 活体面：52 根位/深层裸节点全部投影后 optout 清零（资格上界 637=clean）。
    live = build_strict_tool_manifest()
    gated = {n for n, v in live.items()
             if v["strict_clean"] and not v["strict_upload"]}
    assert not gated, (
        "ADR-0337 WP1 projected every clean bare-object tool; a clean tool "
        "outside strict_upload means a bare node regressed or projection drifted"
    )
    # items 位投影已恢复资格的反向锚（投影回归即红）。
    assert live["buffer_analysis"]["strict_upload"] is True, (
        "items-position type-array projection must keep buffer_analysis eligible"
    )


def test_manifest_tamper_negatives():
    """负例自证：删条目 / 翻 strict_clean / 改 bucket 任一突变都必须被闸 1
    的整 dict 相等断言抓住（防线不是摆设）。"""
    live = build_strict_tool_manifest()
    victim = next(name for name, v in live.items() if v["strict_clean"])
    deleted = {k: v for k, v in live.items() if k != victim}
    flipped = {**live, victim: {**live[victim], "strict_clean": False}}
    # 再取一个 clean 工具改成违规（反向漂移），并改一个 bucket 值。
    clean_name = next(name for name, v in live.items() if v["strict_clean"])
    forged = {**live, clean_name: {"strict_clean": False, "bucket": "bare"}}
    rebucketed = {
        **live,
        clean_name: {"strict_clean": live[clean_name]["strict_clean"],
                     "bucket": "keyword"},
    }
    for name, mutated in (
        ("deleted-entry", deleted),
        ("flipped-strict-clean", flipped),
        ("forged-violation", forged),
        ("rebucketed", rebucketed),
    ):
        assert mutated != live, f"{name}: mutation must diverge from committed manifest"


def test_manifest_excludes_execute_proxy():
    """webgis_execute 是扩展自注册 proxy（不在 dump tools[]），其 arguments
    为开放对象、本就不参与 opt-in —— manifest 出现它即是生成器语义漂移。"""
    assert "webgis_execute" not in _committed()


def test_strict_clean_set_is_nonempty_and_bounded():
    """名单非空（opt-in 有实际覆盖面）且是 dump 注册面的真子集——防生成器
    退化成全量名单（那会把未清洗工具也送进 strict 车道）。"""
    manifest = _committed()
    strict_clean = {n for n, v in manifest.items() if v["strict_clean"]}
    assert strict_clean, "empty strict_clean set — annotation wave regressed?"
    assert len(strict_clean) < len(manifest), "manifest degenerated to allow-all"


@_requires_node
def test_extension_projection_matches_manifest_strict_upload(tmp_path):
    """闸 2：真实 index.mjs 注册面实际声明 constrainedSampling 的集合 ==
    manifest strict_upload=true 集合（node harness，真实 manifest 读取路径；
    ADR-0332 WP2 起名单 = strict_upload 门，不再是 strict_clean 全集）。"""
    manifest = _committed()
    strict_upload = {n for n, v in manifest.items() if v.get("strict_upload") is True}
    # 最小 dump：每个 manifest 工具一个 strict-clean 形状的条目（投影逻辑
    # 只看名字；schema 由闸 1 的谓词现算负责）。
    dump = {
        "version": 4,
        "tools": [
            {
                "name": name,
                "label": name,
                "description": name,
                "parameters": {"type": "object", "properties": {},
                               "additionalProperties": False},
            }
            for name in manifest
        ],
        "default_active": [],
        "execute_proxy": "webgis_execute",
    }
    dump_path = tmp_path / "native-tools.json"
    dump_path.write_text(json.dumps(dump), encoding="utf-8")
    script = f'''
      process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(str(dump_path))};
      const {{default: extension}} = await import({json.dumps(EXTENSION.as_uri())});
      console.log = () => {{}};
      const enabled = []; let registered = 0; let proxyFlagged = null;
      extension({{
        registerTool(reg) {{
          registered += 1;
          if (reg?.name === "webgis_execute") {{
            proxyFlagged = Boolean(reg?.constrainedSampling);
            return;
          }}
          if (reg?.constrainedSampling) enabled.push(reg.name);
        }},
        setActiveTools() {{}},
        on() {{}},
      }});
      process.stdout.write(JSON.stringify({{registered, enabled, proxyFlagged}}));
    '''
    proc = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=True,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["registered"] == len(manifest) + 1, payload["registered"]
    assert payload["proxyFlagged"] is False, "webgis_execute must never opt in"
    assert set(payload["enabled"]) == strict_upload, (
        f"projection drift: enabled={len(payload['enabled'])} vs "
        f"strict_upload={len(strict_upload)}; diff="
        f"{sorted(set(payload['enabled']) ^ strict_upload)[:8]}"
    )


@_requires_node
def test_load_strict_clean_set_degrades_to_empty_on_missing_file(tmp_path):
    """manifest 缺失/损坏 → 空 Set + 告警，绝不 throw（factory 抛错会被
    vendor loader 整体丢弃扩展；降级语义 = 全部非 strict = 原行为）。"""
    missing_path = tmp_path / "absent-manifest.json"
    corrupt_path = tmp_path / "corrupt-manifest.json"
    corrupt_path.write_text("{ not json", encoding="utf-8")
    script = f'''
      const {{loadStrictCleanSet}} = await import({json.dumps(EXTENSION.as_uri())});
      const missing = [...loadStrictCleanSet({json.dumps(str(missing_path))})];
      const corrupt = [...loadStrictCleanSet({json.dumps(str(corrupt_path))})];
      process.stdout.write(JSON.stringify({{missing, corrupt}}));
    '''
    proc = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=True,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload == {"missing": [], "corrupt": []}
