"""ADR 编号唯一性 + 标题/归属/权威关系棘轮（2026-12-04 重编号收口）。

2026-12-04：0313/0314/0317 三组撞号按 ``docs/adr/RENUMBERING_MAP.md`` 裁决
规则重编号（败者改 0320/0321/0322），本测试把「编号唯一」从
``test_adr_numbering_contract.py`` 的存量契约为本目标再钉一道，并新增
「首行 ``# ADR-NNNN`` 与文件名编号一致」棘轮。

标题棘轮口径：``docs/adr/`` 下 ``\\d{4}-*.md`` 每篇首行必须是
``# ADR-NNNN``（后接任意分隔符），且 NNNN 与文件名编号一致。存量 108 篇
首行无标准标题（早期句式标题 / 三位数字 ``ADR-001`` 世代），按仓库纪律
「不改既有 ADR 正文」记入 ``LEGACY_TITLE_EXEMPT`` 豁免 —— 豁免清单**只减
不增**：新 ADR 不在清单内即必须带合规标题。

2026-12-08 增补：未编号 markdown 必须显式分类（不再被隐式跳过）；同 slug
ADR 必须双向声明 supersede；术语表 ADR 归属与 0197/0199/0201/0203 并行
分支局部重编号后的关键语义引用纳入回归钉。历史豁免是诚实披露，不是合规化。
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ADR_DIR = REPO_ROOT / "docs" / "adr"
UBIQUITOUS_LANGUAGE = REPO_ROOT / "UBIQUITOUS_LANGUAGE.md"
ALLOCATE_ADR = REPO_ROOT / "scripts" / "allocate_adr.py"
NUM_PREFIX = re.compile(r"^([0-9]{4})-")
TITLE_NUM = re.compile(r"^# ADR-([0-9]{4})")
GLOSSARY_SECTION_ADR = re.compile(
    r"^##\s+(?P<section>.+?)\s+\(ADR-(?P<number>\d{4})\)\s*$",
    re.MULTILINE,
)

#: docs/adr 下不属于「编号 ADR 正文」或因并行分支刻意暂缓定号的文件。
#: 这不是合规化伪装：每个条目必须有可审计理由；新增未编号 markdown 会红，
#: 合并前要么正式取号，要么把并行分支约束写进本表。
UNNUMBERED_MARKDOWN_CLASSIFICATION = {
    "G20-RASTER-EXPRESSION.md": (
        "G12–G21 并行批次明确约定不抢同一 ADR 号；交叉引用按文件名解析"
    ),
    "G22-pi-turn-isolation-and-state-continuity.md": (
        "G22 方向草案；文件自述合并前按 master 最新编号规则定号"
    ),
    "G27-SCALE-AWARE-PORTRAYAL.md": (
        "G12–G27 并行批次方向 ADR；文件自述按 G20 先例合并时重编"
    ),
    "RENUMBERING_MAP.md": "ADR 重编号治理台账，不是决策正文",
}

#: UBIQUITOUS_LANGUAGE 中带 ADR 归属的 section 白名单。编号存在不等于语义正确
#: （0197/0199/0201/0203 曾因并行分支局部重编号而错位），因此这里钉住人工复核后的
#: 归属矩阵；新增 section 必须先确认目标 ADR 的标题/决策域再更新本表。
GLOSSARY_SECTION_ADRS = {
    "Cartographic standards layer": "0200",
    "Multiscale scene": "0199",
    "Offline / Air-gapped Deployment": "0202",
    "GIS Skill / Procedure Library": "0182",
    "Map Review": "0203",
    "Extension trees": "0216",
    "Extension pack certification": "0201",
    "Durable Project Runtime": "0226",
    "Workflow Orchestration": "0317",
    "Representation Binding": "0219",
    "Pi Native Tool ABI": "0224",
    "Interaction IR": "0227",
    "Situated Interaction Closure": "0285",
    "Atlas Publication Workbench": "0330",
    # 3d5a74bb7 新增 section；已按 docs/adr/0333 标题核验（图集出版工作台
    # v3：分幅范围绘制 / 走廊多排带 / frame 级标注覆写 / 出版预检）。
    "Atlas Workbench v3": "0333",
    # 0336 首行标题补写后进位；已按 docs/adr/0336 标题核验（图集出版工作台
    # v4 + 工作流运行时 v4 + 前端质量全量守卫）。12-09 D2 同款白名单进位。
    "Atlas Workbench v4 / Workflow Runtime v4": "0336",
    # 0338 首行标题补写后进位（12-09 D2 / 本波 D14 同款；标题已核验）。
    # 0339 未引入术语表 section —— 不入白名单。
    "Atlas Workbench v5 / Workflow Runtime v5": "0338",
    # 12-12 波新增 section 进位（标题已按 docs/adr/0340、0341 核验：
    # 年鉴出版与本地制图工作台 / 工作流运行时 v6 治理面）。
    "Yearbook & Local Cartography Workbench": "0340",
    # 2026-12-22 P4 新增 section（ADR-0361：通知渠道扩展——适配层/三家 IM/
    # 邮件摘要/重试链行自愈；标题已按 docs/adr/0361 核验）。
    "Workflow notification channels": "0361",
    # 2026-12-31 A 波新增 section（标题已按 docs/adr/0364、0365 核验：
    # #qa25 产品通道 user-wins 与帧渲染闭环 / 生成文件交付全链路闭合）。
    "QA25 product channel user-wins": "0364",
    "Generated files delivery closure": "0365",
    "Workflow Runtime v6": "0341",
    # 8a9ade987（#2458）新增 section 进位；2026-12-19 P5 实测合并波次漏更
    # 后补入（标题已按 docs/adr/0346 核验：色带编辑器 + 审批会签/委派）。
    # 注记：0345/0348 双号 section 与 0349 全角括号 section 不匹配本测试的
    # 标题正则（`\(ADR-\d{4}\)` ASCII 单号），不在捕获集内 —— 属正则边界
    # 而非漂移，不在本表进位。
    "Ramp Editor & Approval Countersign": "0346",
    # 0346 行后进位（ADR-0360）：StoryMap 导览编辑器（本波新增 section，
    # 标题已按 docs/adr/0360 核验：属主专用章节/关键帧可视化编辑 + 保存回读）。
    "StoryMap Tour Editor": "0360",
    # P5 新增 section（ADR-0352：cursor 分页不变量/截断披露/公开数据源
    # 健康/部分元数据）；标题已按 docs/adr/0352 核验。
    "Data access pagination & source health": "0352",
}

#: 存量豁免（冻结于 2026-12-04，实测 305 篇中 108 篇首行无标准标题）。
#: 新 ADR 落库时**不得**往本清单加名字；摘除（补写标准标题）随时欢迎。
LEGACY_TITLE_EXEMPT: frozenset[str] = frozenset({
"0001-fetch-on-demand.md", "0002-agent-centric.md", "0003-hybrid-async-compute.md",
"0004-redis-or-memory-fallback.md", "0005-tiered-tool-catalog.md",
"0006-unified-tool-dispatch.md", "0007-no-unified-cartographic-style-module.md",
"0008-mapspec-source-shape-module.md", "0009-no-analysis-result-interface-now.md",
"0010-keep-dispatch-site-legacy-name-normalization.md",
"0011-raster-layer-image-source.md",
"0012-reject-cartography-service-consolidation.md",
"0013-delete-spatial-analyzer-dispatch-seam.md",
"0014-keep-non-agent-dispatch-paths-on-registry.md",
"0015-no-attach-legend-spec-helper-emitters-already-top-level.md",
"0016-keep-mapspec-store-as-deep-orchestrator.md",
"0017-keep-cartography-converters-as-separate-renderers.md",
"0018-keep-granular-session-methods-do-not-force-deep-seam.md",
"0019-keep-ref-resolution-in-registry.md", "0020-keep-history-service-db-fallback.md",
"0021-retire-orphaned-data-fetcher-package.md",
"0022-do-not-extract-shared-sse-event-seam.md",
"0023-encapsulate-report-status-lifecycle-saga.md",
"0024-deepen-chat-engine-tool-pipeline.md", "0025-session-store-protocol-parity.md",
"0026-deepen-spatial-analyzer-domain-engine.md",
"0027-attach-provider-health-tracker-to-http-client.md",
"0028-deepen-chinese-maps-provider-capability-table.md",
"0029-extract-orphan-spatial-algorithms-into-geo-analysis.md",
"0030-unified-session-ownership-route-dependency.md",
"0032-architecture-deepening-batch.md", "0033-chat-context-assembler.md",
"0034-explorer-pipeline.md", "0035-session-store-protocol-parity.md",
"0036-mapspec-runtime.md", "0037-spatial-consolidation-cleanup.md",
"0038-knowledge-engine-tenant-isolation.md",
"0039-cross-module-re-exports-break-ruff-f401.md",
"0040-testclient-asyncpg-race-in-ci.md", "0041-eslint-9-flat-config-migration.md",
"0042-raster-output-resource-guard.md", "0043-tool-execution-policy.md",
"0044-tool-metrics-queued-writer.md", "0045-tool-cache-singleflight.md",
"0046-performance-regression-harness.md", "0047-data-plane-mvt-tiles.md",
"0048-artifact-cache-and-raster-windowing-decisions.md",
"0050-enterprise-geospatial-data-fabric.md",
"0051-harness-evaluation-v2-and-multi-worker.md",
"0053-data-fabric-v3-reliability.md", "0054-mapspec-desired-observed-map.md",
"0055-session-owns-gis-world.md", "0056-user-chrome-mutates-mapspec.md",
"0057-mapspec-mutation-vs-observed.md", "0058-mapspec-mutation-lifecycle.md",
"0059-selection-is-not-mapspec.md", "0060-mapspec-validity-ceiling-semantic.md",
"0061-live-observed-map-runtime-oracle.md",
"0062-cartography-verdict-three-value-inject.md",
"0063-production-gate-is-cartographic-quality.md", "0064-l5-stays-not-evaluated.md",
"0065-runtime-probe-gate-assertion-and-two-phase-promotion.md",
"0066-inline-carrier-gate.md", "0067-ref-layers-never-auto-view.md",
"0068-all-tool-execution-through-dispatch-service.md",
"0069-project-scoped-cartographic-memory.md",
"0076-sessionplan-is-pi-path-plan-truth.md",
"0078-unified-thematic-style-contract.md",
"0102-model-provider-runtime-foundation.md", "0103-pi-gis-runtime-v3.md",
"0104-gis-harness-autonomous-runtime-v4.md", "0105-gis-extension-platform-v2.md",
"0118-cartographic-rendering-v5.md", "0128-gis-extension-platform-v3.md",
"0131-platform-v4-production-control.md", "0190-proactive-spatial-memory.md",
"0227-webgis-interaction-ir-v1.md", "0231-wrap-vendored-pi.md",
"0237-agent-tool-model-runtime-v2.md", "0238-cartographic-template-library-v3.md",
"0240-cartographic-design-system-v4.md",
"0241-data-artifact-workspace-foundation-v3.md", "0243-gis-extension-platform-v1.md",
"0245-quality-reliability-platform-v1.md",
"0248-gis-harness-autonomous-runtime-v5.md",
"0250-quality-reliability-security-platform-v2.md",
"0253-pi-typed-tool-surface-hardening.md", "0255-gis-spatial-reasoning-memory.md",
"0276-3d-analysis-product-closure.md", "0277-agent-feature-editing.md",
"0281-gis-harness-recovery-policy.md", "0282-pi-v15-upgrade-compat-contract.md",
"0283-publication-constraint-layout-and-label-disclosure.md",
"0285-situated-agent-workbench-interaction-closure.md",
"0288-pi-v151-native-discovery-and-runtime.md", "0293-gcp-georeferencing.md",
"0296-geodata-readiness-qualification-chain.md", "0301-pi-v161-native-gis-host.md",
"0304-shared-topology-constrained-editing.md",
"0305-pi-v160-migration-runtime-version-handshake.md",
"0306-project-package-exchange.md", "0307-pi-v170-stable-upgrade-host-consumption.md",
"0308-pi-continuation-checkpoint-harness.md",
"0309-moving-object-trajectory-events.md", "0310-temporal-network-accessibility.md",
"0311-spatial-query-views.md",
"0318-pi-decision-host-transport-and-strict-annotations.md",
"0319-pi-continuation-compaction-resilience-and-sentinel.md",
})


def _numbered_files() -> list[Path]:
    return sorted(p for p in ADR_DIR.glob("*.md") if NUM_PREFIX.match(p.name))


def test_adr_numbers_are_unique():
    """docs/adr/ 下每个编号恰好一篇（2026-12-04 三组撞号清零后的棘轮）。"""
    counts: dict[str, list[str]] = {}
    for p in _numbered_files():
        counts.setdefault(NUM_PREFIX.match(p.name).group(1), []).append(p.name)
    dupes = {n: names for n, names in counts.items() if len(names) > 1}
    assert not dupes, f"ADR 编号撞号：{dupes}"


def test_adr_title_number_matches_filename():
    """非豁免 ADR 首行 `# ADR-NNNN` 必须与文件名编号一致。"""
    mismatch: list[str] = []
    for p in _numbered_files():
        if p.name in LEGACY_TITLE_EXEMPT:
            continue
        first_line = p.read_text(encoding="utf-8").splitlines()[:1]
        m = TITLE_NUM.match(first_line[0]) if first_line else None
        if m is None:
            got = first_line[0][:50] if first_line else "<空文件>"
            mismatch.append(
                f"{p.name}: 首行缺少 `# ADR-NNNN` 标题（新 ADR 必须带；got {got!r}）"
            )
        elif m.group(1) != NUM_PREFIX.match(p.name).group(1):
            mismatch.append(f"{p.name}: 标题 ADR-{m.group(1)} 与文件名编号不符")
    assert not mismatch, "ADR 标题编号与文件名不一致：\n" + "\n".join(mismatch)


def test_legacy_title_exempt_list_is_frozen():
    """豁免清单棘轮的机械保障：冻结在 2026-12-04 实测值（只减不增）。

    新 ADR 不得加进 `LEGACY_TITLE_EXEMPT`；摘除（补写标准标题）后应把
    本断言的目标数一并下调。
    """
    assert len(LEGACY_TITLE_EXEMPT) == 108
    names = {p.name for p in _numbered_files()}
    unknown = LEGACY_TITLE_EXEMPT - names
    assert not unknown, f"豁免清单含不存在的文件：{sorted(unknown)}"
    assert len(LEGACY_TITLE_EXEMPT) == len(set(LEGACY_TITLE_EXEMPT) & names)


def _first_line(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    return lines[0] if lines else ""


def _file_number(path: Path) -> str:
    return NUM_PREFIX.match(path.name).group(1)


def _superseded_by_refs(text: str) -> set[str]:
    return set(re.findall(
        r"\bsuperseded\s+by\s+\[?ADR-(\d{4})",
        text,
        flags=re.IGNORECASE,
    ))


def _supersedes_refs(text: str) -> set[str]:
    """机器可读的行首 Supersedes 元数据（双向关系中的 canonical 侧）。"""
    refs: set[str] = set()
    label = re.compile(
        r"^\s*(?:[-*]\s*)?(?:\*\*)?supersedes(?:\*\*)?\s*[:：]",
        re.IGNORECASE,
    )
    for line in text.splitlines():
        if label.match(line):
            refs.update(re.findall(r"ADR-(\d{4})", line, flags=re.IGNORECASE))
    return refs


def test_unnumbered_markdown_files_are_explicitly_classified():
    """未编号 markdown 不得被标题棘轮隐式跳过。

    G20/G22/G27 是并行分支期间刻意暂缓定号的历史方向文档，RENUMBERING_MAP
    是治理台账；它们**不是**合规编号 ADR。本断言只要求例外显式、带理由，
    不把这些状态伪装成符合 `# ADR-NNNN`。
    """
    actual = {
        p.name for p in ADR_DIR.glob("*.md") if not NUM_PREFIX.match(p.name)
    }
    expected = set(UNNUMBERED_MARKDOWN_CLASSIFICATION)
    assert actual == expected, (
        "docs/adr 未编号 markdown 分类漂移；新增文件请先正式取号，"
        "或在分类表中记录并行分支/治理理由。"
        f"未分类: {sorted(actual - expected)}；已消失: {sorted(expected - actual)}"
    )
    empty_reasons = [
        name for name, reason in UNNUMBERED_MARKDOWN_CLASSIFICATION.items()
        if not reason.strip()
    ]
    assert not empty_reasons, f"未编号文件缺少可审计理由：{empty_reasons}"


def test_legacy_title_exemptions_are_not_compliant_in_disguise():
    """已补写标准标题的豁免必须摘除，不能用豁免清单把合规状态写假。"""
    now_compliant: list[str] = []
    for p in _numbered_files():
        if p.name not in LEGACY_TITLE_EXEMPT:
            continue
        m = TITLE_NUM.match(_first_line(p))
        if m is not None and m.group(1) == _file_number(p):
            now_compliant.append(p.name)
    assert not now_compliant, (
        "以下 ADR 已具备合规首行，应从 LEGACY_TITLE_EXEMPT 摘除并下调冻结数："
        f"{sorted(now_compliant)}"
    )


def test_duplicate_slug_supersession_is_explicit_and_bidirectional():
    """同 slug 的多篇 ADR 必须只有一个 active canonical，并双向声明 supersede。

    当前语料只有 0025/0035 session parity 一组；本检查是通用棘轮，避免未来
    并行分支再留下两篇同主题 Accepted、读者无法判断权威归属。
    """
    groups: dict[str, list[Path]] = {}
    for p in _numbered_files():
        groups.setdefault(p.name[5:], []).append(p)

    errors: list[str] = []
    for slug, paths in sorted(groups.items()):
        if len(paths) < 2:
            continue
        active: list[Path] = []
        retired: dict[Path, set[str]] = {}
        heads: dict[Path, str] = {}
        for path in paths:
            head = "\n".join(path.read_text(encoding="utf-8").splitlines()[:40])
            heads[path] = head
            refs = _superseded_by_refs(head)
            if refs:
                retired[path] = refs
            else:
                active.append(path)

        if len(active) != 1:
            errors.append(
                f"{slug}: active canonical 不是恰好 1 篇"
                f"（active={[p.name for p in active]}）"
            )
            continue

        canonical = active[0]
        canonical_number = _file_number(canonical)
        canonical_supersedes = _supersedes_refs(heads[canonical])
        for retired_path, refs in sorted(retired.items(), key=lambda item: item[0].name):
            retired_number = _file_number(retired_path)
            if canonical_number not in refs:
                errors.append(
                    f"{slug}: {retired_path.name} 未声明 superseded by "
                    f"ADR-{canonical_number}"
                )
            if retired_number not in canonical_supersedes:
                errors.append(
                    f"{slug}: canonical {canonical.name} 缺少行首 "
                    f"`Supersedes: ADR-{retired_number}` 元数据"
                )
    assert not errors, "同 slug ADR 权威关系不完整：\n" + "\n".join(errors)


def test_ubiquitous_language_adr_section_attribution():
    """术语表 section 的 ADR 归属必须与人工复核矩阵一致。

    `ADR-NNNN` 可解析只证明文件存在，不证明语义正确：0197/0199/0201/0203
    在 2026-09-18 并行分支收敛时发生过局部重编号，Offline、Map Review 与
    pack certification 都曾因此错引。此处钉住复核后的归属，新增 section
    必须显式更新矩阵。
    """
    text = UBIQUITOUS_LANGUAGE.read_text(encoding="utf-8")
    actual = sorted(
        (m.group("section"), m.group("number"))
        for m in GLOSSARY_SECTION_ADR.finditer(text)
    )
    expected = sorted(GLOSSARY_SECTION_ADRS.items())
    assert actual == expected, (
        "术语表 ADR section 归属漂移：\n"
        f"actual={actual}\nexpected={expected}"
    )
    for section, number in GLOSSARY_SECTION_ADRS.items():
        matches = list(ADR_DIR.glob(f"{number}-*.md"))
        assert len(matches) == 1, f"{section}: ADR-{number} 无唯一文件"
    assert "governance workflow (ADR-0203)" in text, (
        "Flagged ambiguities 中 Map Review 内联引用必须指向 ADR-0203"
    )
    assert "Later increments: ADR-0324" in text and "ADR-0331" in text, (
        "Workflow Orchestration 必须披露 0324/0331 后续增量的归属"
    )


def test_parallel_renumbering_semantic_reference_regressions():
    """并行分支重编号后的语义引用回归钉（文件存在 ≠ 引用正确）。"""
    f0259_head = "\n".join(
        (ADR_DIR / "0259-f03-harness-lifecycle-convergence.md")
        .read_text(encoding="utf-8")
        .splitlines()[:5]
    )
    assert "ADR-0208" in f0259_head
    assert "ADR-0210" in f0259_head
    assert "0204-harness-kernel" not in f0259_head
    assert "0204-pi-harness" not in f0259_head
    assert "Proposed" not in f0259_head.splitlines()[2], (
        "ADR-0259 F03 已交付，不得保留陈旧 Proposed 状态"
    )

    map_plan_head = "\n".join(
        (ADR_DIR / "0260-map-plan-compiler.md")
        .read_text(encoding="utf-8")
        .splitlines()[:10]
    )
    assert "ADR-0203（body_to_intent 单一映射）" in map_plan_head
    assert "ADR-0201（body_to_intent 单一映射）" not in map_plan_head

    publication_status = next(
        line for line in (ADR_DIR / "0283-publication-constraint-layout-and-label-disclosure.md")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.startswith("状态：")
    )
    assert "Proposed" not in publication_status, (
        "ADR-0283 已交付实现，不得回退为陈旧 Proposed 状态"
    )


def test_allocate_adr_prescribes_hyphenated_title():
    """编号分配器必须输出与棘轮一致的 `# ADR-NNNN` 标题模板。"""
    text = ALLOCATE_ADR.read_text(encoding="utf-8")
    assert "# ADR-{nxt:04d}" in text
    assert "# ADR {nxt:04d}" not in text
