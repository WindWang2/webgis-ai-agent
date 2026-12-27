'use client';

/**
 * ProjectAssetsSection — 项目资产区 tab 容器（ADR-0143 P2–P7）。
 *
 * 在既有 project-tab 的项目视图内 append-only 新增五个资产页签；tab 状态
 * 受控提升到 project-tab（P7 交叉导航：工作流视图可回跳并指明目标页签）。
 * 目录边界：本目录不 import components/sidebar/workflow/**（E 线），
 * 只被 project-tab.tsx 引用。
 */

import { useEffect, useState } from 'react';
import { Database, Package, Camera, Network, ShieldCheck, Trash2, RefreshCw } from 'lucide-react';

import { DatasetManager } from './dataset-manager';
import { ArtifactCenter } from './artifact-center';
import { SnapshotTimeline } from './snapshot-timeline';
import { QualityPanel } from './quality-panel';
import { AcceptancePanel } from './acceptance-panel';
import { TopologyWorkbenchPanel } from './topology-workbench-panel';
import { DataGcPanel } from './gc-panel';
import { DataRefreshPanel } from './data-refresh-panel';
import { useT } from '@/lib/i18n/useT';

export type AssetTab = 'datasets' | 'artifacts' | 'snapshots' | 'quality' | 'topology' | 'gc' | 'refresh';

export const ASSET_TABS: Array<{ value: AssetTab; labelKey: string; icon: typeof Database }> = [
  { value: 'datasets', labelKey: 'khcy90', icon: Database },
  { value: 'artifacts', labelKey: 'kevao', icon: Package },
  { value: 'snapshots', labelKey: 'khzn6', icon: Camera },
  { value: 'quality', labelKey: 'kqcxj', icon: ShieldCheck },
  // G31：跨图层拓扑工作台（权威快照规则检查 + 问题闭环）
  { value: 'topology', labelKey: 'topologyTab', icon: Network },
  { value: 'gc', labelKey: 'kga8k', icon: Trash2 },
  // G10：数据版本变化 → 影响预览 → 增量更新 → 采纳/回退
  { value: 'refresh', labelKey: 'g10Tab', icon: RefreshCw },
];

export interface ProjectAssetsSectionProps {
  projectId: string;
  sessionId?: string | null;
  ownerToken?: string | null;
  authed: boolean;
  tab: AssetTab;
  onTabChange: (tab: AssetTab) => void;
  /** 交叉导航：质量回执/gc 候选 → 产物血缘定位。 */
  focusArtifactId?: string | null;
  /** layer 型数据集在主地图打开（无集成方提供则不渲染该按钮）。 */
  onOpenInMap?: (datasetId: string) => void;
  /** 跳到 Map Product 版本台账（P7：版本维度对比由台账面板承接）。 */
  onViewVersionLedger?: () => void;
}

export function ProjectAssetsSection({
  projectId,
  sessionId,
  ownerToken,
  authed,
  tab,
  onTabChange,
  focusArtifactId,
  onOpenInMap,
  onViewVersionLedger,
}: ProjectAssetsSectionProps) {
  const t = useT('project');
  const [localFocus, setLocalFocus] = useState<string | null>(focusArtifactId ?? null);
  const activeTab = ASSET_TABS.find((item) => item.value === tab);

  // 外部交叉导航（质量回执/gc）更新 focusArtifactId 时同步本地焦点。
  useEffect(() => {
    if (focusArtifactId != null) setLocalFocus(focusArtifactId);
  }, [focusArtifactId]);

  if (!projectId) {
    return (
      <p className="rounded-md border border-edge-subtle bg-surface-raised px-panel py-2 text-micro text-ink-muted">
        {t('k1644aox')}</p>
    );
  }
  return (
    <div className="space-y-2">
      <div role="tablist" aria-label={t('knrm01e')} className="flex flex-wrap gap-1 border-b border-edge-subtle pb-1.5">
        {ASSET_TABS.map(({ value, labelKey, icon: Icon }) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            onClick={() => onTabChange(value)}
            className={`flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-micro font-medium transition-colors ${
              tab === value
                ? 'bg-status-accent text-ink-on-accent'
                : 'text-ink-secondary hover:bg-surface-raised'
            }`}
          >
            <Icon size={11} aria-hidden /> {t(labelKey)}
          </button>
        ))}
      </div>

      <div role="tabpanel" aria-label={activeTab ? t(activeTab.labelKey) : undefined}>
        {tab === 'datasets' && (
          <DatasetManager projectId={projectId} authed={authed} onOpenInMap={onOpenInMap} />
        )}
        {tab === 'artifacts' && (
          <ArtifactCenter
            projectId={projectId}
            authed={authed}
            onLocateArtifact={(id) => setLocalFocus(id)}
            focusArtifactId={localFocus}
            onViewVersionLedger={onViewVersionLedger}
          />
        )}
        {tab === 'snapshots' && <SnapshotTimeline projectId={projectId} sessionId={sessionId} authed={authed} />}
        {tab === 'quality' && (
          <>
            <QualityPanel
              projectId={projectId}
              authed={authed}
              onLocateArtifact={(id) => {
                setLocalFocus(id);
                onTabChange('artifacts');
              }}
            />
            {/* GOAL-20261128-03：证据绑定的成图验收（只读；与 Pi 工具同服务面）。 */}
            <div className="mt-3 border-t border-edge-subtle pt-3">
              <AcceptancePanel sessionId={sessionId} ownerToken={ownerToken} />
            </div>
          </>
        )}
        {tab === 'topology' && (
          <TopologyWorkbenchPanel
            projectId={projectId}
            sessionId={sessionId}
            authed={authed}
          />
        )}
        {tab === 'gc' && (
          <DataGcPanel
            projectId={projectId}
            authed={authed}
            onLocateArtifact={(id) => {
              setLocalFocus(id);
              onTabChange('artifacts');
            }}
          />
        )}
        {tab === 'refresh' && (
          <DataRefreshPanel
            projectId={projectId}
            sessionId={sessionId}
            authed={authed}
          />
        )}
      </div>
    </div>
  );
}
