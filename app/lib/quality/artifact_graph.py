"""生成物依赖图（Quality V2 W12）——source→generated 指纹账本。

背景：注册表变更后忘记再生成产物，只能等字节闸红（合并后手工
"产物再生成" 纪律，c114d021/a2d8a8 模式）。本模块把每个生成物的
**输入指纹**记账：输入 = 生成脚本自身 + 其语义源文件（registry 种子 /
quality 编译器 / chaos 注册表…）。``check_generated_staleness.py``
重算指纹并与 ``docs/quality/generated-artifacts.json`` 比对 → 在合并
**之前**列出 stale 清单（merge-ref 前置检查，替代事后纪律）。

约束：
- 确定性：指纹 = sha256(canonical([path, sha256(content)])*)，无时间戳；
- 只读投影：绝不改写被生成的产物（再生成仍由各自 gen 脚本负责）；
- 有界：目录输入展开有文件数硬上限。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, TypedDict

#: 生成物账本自身（也是本图的派生物之一）
ARTIFACT_GRAPH_PATH = "docs/quality/generated-artifacts.json"

REPO_ROOT = Path(__file__).resolve().parents[3]

_MAX_DIR_FILES = 400


def _file_hash(path: Path) -> str:
    # checkout EOL 不变性：Windows autocrlf 工作区是 CRLF、CI 是 LF，
    # read_bytes() 直接哈希会让同一提交在两种环境算出不同指纹
    # （全部生成物在 CI 侧恒 stale）。归一化 CRLF 后哈希 —— 指纹只
    # 依赖提交内容，与检出平台的行尾无关。
    return hashlib.sha256(
        path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _hash_paths(entries: List[Tuple[str, Path]]) -> str:
    payload = []
    for rel, path in sorted(entries):
        payload.append([rel, _file_hash(path)])
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":")).encode("utf-8")).hexdigest()


def _expand(entry: str) -> List[Tuple[str, Path]]:
    """单条输入声明 → [(rel_path, path)]；目录递归展开（有界）。"""
    path = REPO_ROOT / entry
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".yaml", ".yml", ".toml"})
        if len(files) > _MAX_DIR_FILES:
            # R2 review：静默截断 = 新增文件不计入指纹（staleness 盲区）
            # —— 超限必须显式失败，逼迫把目录拆细或上调上限（需 ADR）。
            raise ValueError(
                f"artifact_graph 输入目录 {entry} 含 {len(files)} 个 .py，"
                f"超过有界上限 {_MAX_DIR_FILES}；请拆分声明或显式上调上限")
        return [(f.relative_to(REPO_ROOT).as_posix(), f) for f in files]
    return [(entry, path)]


class ArtifactDeclaration(TypedDict):
    generator: str
    inputs: List[str]
    scope: str
    generator_version: int


class ArtifactState(ArtifactDeclaration):
    input_fingerprint: str
    content_fingerprint: Optional[str]


@dataclass(frozen=True)
class GeneratedEntry:
    artifact: str                      # repo 相对路径（生成物本体）
    generator: str                     # 生成脚本（repo 相对）
    inputs: Tuple[str, ...]            # 语义输入（文件或目录，repo 相对）
    # Quality V3（Epic 10 W5，additive）：作用域与生成器版本。
    # scope=global：全分支共享，rebase/merge 后必须重验再生成；
    # scope=branch-local：单分支工作产物，不参与跨分支冲突。
    scope: str = "global"
    generator_version: int = 1

    def as_dict(self) -> ArtifactDeclaration:
        return {
            "generator": self.generator,
            "inputs": list(self.inputs),
            "scope": self.scope,
            "generator_version": self.generator_version,
        }

    def input_fingerprint(self) -> str:
        entries: List[Tuple[str, Path]] = [(self.generator,
                                            REPO_ROOT / self.generator)]
        for item in self.inputs:
            entries.extend(_expand(item))
        return _hash_paths(entries)


#: 认证表（gen_resource_certification.py）的语义输入：取消扫描根
#: （certification.HEAVY_SCAN_ROOTS）+ 资源上限来源（json_size / 算法注册表
#: 及其域包）+ 内省代码自身。12-13（GOAL-20261212-P2 D27）：此前只声明
#: cancellation + geo_analysis —— 算法描述符补了 backend_variants，账本仍报
#: fresh，刷新链按账本跳过再生成，表直到全量分片才红（preflight 同盲）。
#: tests/quality/test_generated_artifact_graph.py 守卫与扫描根同步。
_CERTIFICATION_INPUTS: Tuple[str, ...] = (
    "app/lib/cancellation.py",
    "app/lib/quality/certification.py",
    "app/lib/json_size.py",
    "app/lib/gis/algorithm_registry.py",
    "app/lib/gis/algorithms",
    "app/lib/geo_analysis",
    "app/lib/geo_raster",
    "app/services/data_ingest",
    "app/services/mapspec_layer_pipeline.py",
    "app/services/mapspec_to_svg.py",
    "app/services/mixed_map_export.py",
)

#: 依赖声明（单一事实源：新增生成物必须在此登记，否则闸红）
DECLARED: Tuple[GeneratedEntry, ...] = (
    GeneratedEntry(
        artifact="docs/quality/QUALITY_MANIFEST.md",
        generator="scripts/gen_quality_manifest.py",
        inputs=(
            "app/lib/quality/manifest.py",
            "app/lib/quality/discovery.py",
            "app/lib/quality/behavioral.py",
            "app/lib/gis/algorithms",
            "app/lib/gis/capabilities",
            "app/tools",
        ),
    ),
    GeneratedEntry(
        artifact="docs/quality/quality-manifest.json",
        generator="scripts/gen_quality_manifest.py",
        inputs=(
            "app/lib/quality/manifest.py",
            "app/lib/quality/discovery.py",
            "app/lib/quality/behavioral.py",
            "app/lib/gis/algorithms",
            "app/lib/gis/capabilities",
            "app/tools",
        ),
    ),
    GeneratedEntry(
        artifact="docs/quality/QUALITY_REPORT.md",
        generator="scripts/gen_quality_report.py",
        inputs=(
            "app/lib/quality/manifest.py",
            "docs/quality/quality-manifest.json",
            "docs/quality/contract-drift-report.json",
        ),
    ),
    GeneratedEntry(
        artifact="docs/quality/quality-report.json",
        generator="scripts/gen_quality_report.py",
        inputs=(
            "app/lib/quality/manifest.py",
            "docs/quality/quality-manifest.json",
            "docs/quality/contract-drift-report.json",
        ),
    ),
    GeneratedEntry(
        artifact="docs/quality/CONTRACT_DRIFT_REPORT.md",
        generator="scripts/gen_drift_report.py",
        inputs=("app/lib/quality/drift.py", "app/api/routes"),
    ),
    GeneratedEntry(
        artifact="docs/quality/contract-drift-report.json",
        generator="scripts/gen_drift_report.py",
        inputs=("app/lib/quality/drift.py", "app/api/routes"),
    ),
    GeneratedEntry(
        artifact="docs/quality/certifications/SECURITY_CONTROLS.md",
        generator="scripts/gen_security_manifest.py",
        inputs=("app/lib/quality/security_manifest.py",),
    ),
    GeneratedEntry(
        artifact="docs/quality/certifications/CANCELLATION_COVERAGE.md",
        generator="scripts/gen_resource_certification.py",
        inputs=_CERTIFICATION_INPUTS,
    ),
    GeneratedEntry(
        artifact="docs/quality/certifications/RESOURCE_SAFETY.md",
        generator="scripts/gen_resource_certification.py",
        inputs=_CERTIFICATION_INPUTS,
    ),
    GeneratedEntry(
        artifact="docs/quality/certifications/CHAOS_FAULT_REGISTRY.md",
        generator="scripts/gen_chaos_registry.py",
        inputs=("tests/fixtures/chaos.py",),
    ),
    GeneratedEntry(
        artifact="docs/quality/certifications/DETERMINISM.md",
        generator="scripts/gen_determinism_certification.py",
        inputs=("app/lib/gis/algorithms",),
    ),
    GeneratedEntry(
        artifact="tests/quality/snapshots/realtime-contract.json",
        generator="app/lib/quality/api_compat.py",
        inputs=(
            "app/services/ws_service.py",
            "app/api/routes/ws.py",
            "app/utils/sse.py",
            "app/lib/quality/api_compat.py",
        ),
    ),
    # Quality V3（Epic 10 / ownership parity）：science 声明面投影此前在
    # artifact_graph 之外自管，导致 ownership 规则无法与之对齐（生成物
    # 权威必须是单一账本）。登记后由同一 staleness 闸保护。
    GeneratedEntry(
        artifact="docs/science/BENCHMARK_MANIFEST.md",
        generator="scripts/gen_science_benchmark_manifest.py",
        # R1-M3：语义源是 registry + algorithm packs（_load_seed_algorithms
        # 经 iter_domain_packs 消费 app/lib/gis/algorithms 全目录）——
        # 漏记则 complexity/backend_variants 变更对 staleness 闸失明
        inputs=("app/lib/gis/algorithm_registry.py", "app/lib/gis/algorithms"),
    ),
    # Quality V3（Epic 10 W14）：前端行为证据索引（@behavior 标签聚合）
    GeneratedEntry(
        artifact="docs/integration/frontend-behavior.json",
        generator="scripts/gen_frontend_behavior.py",
        inputs=("frontend/tests/behavioral",),
    ),
    # Quality V3（Epic 10 W15）：release readiness 证据（无车道证据的
    # 机器无关快照；VERDICT 政策断言在 gen 脚本内）
    GeneratedEntry(
        artifact="docs/integration/RELEASE_READINESS.json",
        generator="scripts/gen_release_readiness.py",
        inputs=("scripts/gen_release_readiness.py",),
    ),
    GeneratedEntry(
        artifact="docs/integration/RELEASE_READINESS.md",
        generator="scripts/gen_release_readiness.py",
        inputs=("scripts/gen_release_readiness.py",),
    ),
    # ADR-0325（GOAL-20261204-P4 WP1）：扩展侧 constrainedSampling opt-in 名单。
    # inputs 只声明谓词与投影两模块：registry 数据面（app/tools）由 CI 内容
    # 等价闸（test_strict_tool_manifest.py 的 committed == live 现算）以更高
    # 保真覆盖 —— 目录级输入指纹会对每次工具注解编辑误报 staleness。
    GeneratedEntry(
        artifact="app/extensions/webgis-tools/strict-tool-manifest.json",
        generator="app/services/chat/pi_strict_hygiene.py",
        inputs=(
            "app/services/chat/pi_strict_hygiene.py",
            "app/services/chat/pi_native_surface.py",
        ),
    ),
    # Capability Graph V1（ADR-0181）：能力目录投影（capability 词表 +
    # provider 四段 + 结构审计发现）。inputs 必须覆盖全部事实源：
    # 词表域包（capabilities/）、图投影模块、provider 四段 registry ——
    # 漏记则对应声明变更对 staleness 闸失明。
    GeneratedEntry(
        artifact="docs/science/CAPABILITY_CATALOG.md",
        generator="scripts/gen_capability_catalog.py",
        inputs=(
            "app/lib/gis/capability_registry.py",
            "app/lib/gis/capabilities",
            "app/services/gis_harness/capability_graph.py",
            "app/services/gis_harness/recipes.py",
            "app/services/gis_harness/recipe_packs",
            "app/services/gis_harness/product_templates.py",
            "app/lib/cartography/component_registry.py",
            "app/services/data_fabric/registry.py",
        ),
    ),
)


def content_fingerprint(artifact: str) -> Optional[str]:
    """生成物本体 sha256（确定性；产物不存在 = None，未生成是合法状态）。"""
    path = REPO_ROOT / artifact
    if not path.is_file():
        return None
    return _file_hash(path)


def build_graph_state() -> Dict[str, ArtifactState]:
    """{artifact: {generator, inputs, scope, generator_version,
    input_fingerprint, content_fingerprint}}（确定性）。

    Quality V3 W5：content_fingerprint 使再生成 diff 可归因——
    输入指纹变 = 正常再生成；输入不变而内容变 = 手改（regenerate-dont-edit
    被违反）或生成器非确定（由 DETERMINISM 认证另行覆盖）。
    """
    out: Dict[str, ArtifactState] = {}
    for entry in DECLARED:
        out[entry.artifact] = {
            **entry.as_dict(),
            "input_fingerprint": entry.input_fingerprint(),
            "content_fingerprint": content_fingerprint(entry.artifact),
        }
    return out


def find_hand_edits(recorded: Dict[str, Any], *, current: Optional[Dict[str, ArtifactState]] = None) -> List[str]:
    """手改检测（Quality V3 W5）：输入指纹未变而生成物内容已变的产物。

    与 find_stale 正交：stale = 输入变（须再生成）；hand-edit = 输入没变
    但产物被直接编辑（regenerate-dont-edit 违反，改动会随下次再生成静默
    丢失，必须显式 waiver 或改为修改生成器输入）。
    """
    if current is None:
        current = build_graph_state()
    edited: List[str] = []
    # RELEASE_READINESS 的内容内嵌 integration_preflight 结果；重新生成它
    # 必然改变内容，若再被本检查判成手改，生成器与检查器形成自指环。
    # 仅豁免这两个自指产物的 hand-edit 判定；输入漂移仍由 find_stale 负责。
    self_referential = {
        "docs/integration/RELEASE_READINESS.json",
        "docs/integration/RELEASE_READINESS.md",
    }
    for artifact, state in sorted(current.items()):
        rec = recorded.get(artifact)
        if not rec or artifact in self_referential:
            continue
        inputs_match = rec.get("input_fingerprint") == state["input_fingerprint"]
        content_changed = (
            state.get("content_fingerprint") is not None
            and rec.get("content_fingerprint") is not None
            and rec.get("content_fingerprint") != state["content_fingerprint"]
        )
        if inputs_match and content_changed:
            edited.append(artifact)
    return edited


def find_stale(recorded: Dict[str, Any], *, current: Optional[Dict[str, ArtifactState]] = None) -> List[str]:
    """指纹不符 / 账本缺失登记的生成物列表（升序）。"""
    if current is None:
        current = build_graph_state()
    stale: List[str] = []
    for artifact, state in sorted(current.items()):
        rec = recorded.get(artifact)
        if not rec or rec.get("input_fingerprint") != \
                state["input_fingerprint"]:
            stale.append(artifact)
    # 已删生成物仍在账本 → 也算 stale（提示清理账本）
    for artifact in sorted(set(recorded) - set(current)):
        stale.append(artifact)
    return stale


def load_recorded() -> Dict[str, Any]:
    path = REPO_ROOT / ARTIFACT_GRAPH_PATH
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("artifacts", {})
