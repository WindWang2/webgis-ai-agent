"""ADR 编号唯一性 + 标题—文件名一致性棘轮（2026-12-04 重编号收口）。

2026-12-04：0313/0314/0317 三组撞号按 ``docs/adr/RENUMBERING_MAP.md`` 裁决
规则重编号（败者改 0320/0321/0322），本测试把「编号唯一」从
``test_adr_numbering_contract.py`` 的存量契约为本目标再钉一道，并新增
「首行 ``# ADR-NNNN`` 与文件名编号一致」棘轮。

标题棘轮口径：``docs/adr/`` 下 ``\\d{4}-*.md`` 每篇首行必须是
``# ADR-NNNN``（后接任意分隔符），且 NNNN 与文件名编号一致。存量 108 篇
首行无标准标题（早期句式标题 / 三位数字 ``ADR-001`` 世代），按仓库纪律
「不改既有 ADR 正文」记入 ``LEGACY_TITLE_EXEMPT`` 豁免 —— 豁免清单**只减
不增**：新 ADR 不在清单内即必须带合规标题。
"""
from __future__ import annotations

import re
from pathlib import Path

ADR_DIR = Path(__file__).resolve().parents[1] / "docs" / "adr"
NUM_PREFIX = re.compile(r"^(\d{4})-")
TITLE_NUM = re.compile(r"^# ADR-(\d{4})")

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
