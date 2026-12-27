'use client';

/**
 * 只读地图发布作者面板（04 线 WP5）——工作台 exports 子 tab 的最小作者入口。
 *
 * 流程：预览计划（层/字段白名单/许可）→ 创建私有草稿 → **显式确认发布**
 * （durable job）→ 签发/撤销只读链接 → 版本/撤销。发布与链接签发都是
 * 作者显式动作（confirm=true 由按钮显式触发）；Agent 不能代行。
 * 本面板不重写 #2289 文件面板 / StoryMap / 图册。
 */
import React, { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from 'react';

import { useToastStore } from '@/components/ui/toast';
import {
  createPublicationDraft,
  getPublication,
  listSessionPublications,
  mintPublicationLink,
  previewPublication,
  publishPublication,
  revokePublication,
  revokePublicationLink,
  type PublicationPlan,
  type PublicationSelection,
  type PublicationView,
} from '@/lib/api/publication-authoring';
import { describeApiError } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';
import {
  getSessionIdentity,
  getSessionIdentitySnapshot,
  subscribeSessionIdentity,
} from '@/lib/store/session-identity';

type Step = 'plan' | 'draft' | 'published';

/** F418：把图层/字段勾选归一成 preview/draft 实际发送的请求参数。 */
function selectionRequestPayload(
  layerSelection: Record<string, boolean>,
  fieldSelection: Record<string, Record<string, boolean>>,
): {
  selected_layer_ids?: string[];
  field_whitelists?: Record<string, string[]>;
} {
  const ids = Object.entries(layerSelection).filter(([, v]) => v).map(([k]) => k);
  const wh: Record<string, string[]> = {};
  for (const [layerId, fields] of Object.entries(fieldSelection)) {
    const chosen = Object.entries(fields).filter(([, v]) => v).map(([k]) => k);
    if (chosen.length > 0) wh[layerId] = chosen;
  }
  return {
    selected_layer_ids: ids.length > 0 ? ids : undefined,
    field_whitelists: Object.keys(wh).length > 0 ? wh : undefined,
  };
}

/** F418：请求参数的稳定指纹（排序无关键序），用于核对草稿是否匹配预览计划。 */
function selectionFingerprint(
  layerSelection: Record<string, boolean>,
  fieldSelection: Record<string, Record<string, boolean>>,
): string {
  const payload = selectionRequestPayload(layerSelection, fieldSelection);
  const sortedWl: Record<string, string[]> = {};
  for (const key of Object.keys(payload.field_whitelists ?? {}).sort()) {
    sortedWl[key] = [...(payload.field_whitelists?.[key] ?? [])].sort();
  }
  return JSON.stringify({
    layers: [...(payload.selected_layer_ids ?? [])].sort(),
    fields: sortedWl,
  });
}

/**
 * F418 follow-up：草稿内容必须被**最新一次预览**完整覆盖 —— 逐层要求草稿的白名单
 * 是预览白名单的子集。只比对「当前勾选 == 预览勾选」挡不住这条路径：
 * 草稿含 secret → 取消勾选 secret → 重新预览（预览不含 secret）→ 发布的仍是旧草稿。
 * 方向取子集而非相等：预览比草稿多出的内容只是「少发」，不构成未预览先发布；
 * 草稿在物化时因投影失败被剔除的层也不会把作者卡死。
 */
function planCoversDraft(plan: PublicationPlan, selection: PublicationSelection): boolean {
  const byId = new Map(plan.layers.map((layer) => [layer.layer_id, layer]));
  for (const layerId of selection.layer_ids) {
    const layer = byId.get(layerId);
    if (!layer || !layer.projectable || layer.blocker) return false;
    const previewed = new Set(layer.field_whitelist);
    if (!(selection.field_whitelists[layerId] ?? []).every((field) => previewed.has(field))) {
      return false;
    }
  }
  return true;
}

export function PublicationPanel() {
  const t = useT('publication');
  const panelId = useId();
  const [plan, setPlan] = useState<PublicationPlan | null>(null);
  const [publication, setPublication] = useState<PublicationView | null>(null);
  const [versions, setVersions] = useState<PublicationView['versions'] | undefined>(undefined);
  const [, setStep] = useState<Step>('plan');
  const [busy, setBusy] = useState(false);
  const [license, setLicense] = useState('');
  const [purpose, setPurpose] = useState('');
  const [attribution, setAttribution] = useState('');
  const [missingNote, setMissingNote] = useState('');
  const [shareUrl, setShareUrl] = useState('');
  const [jobId, setJobId] = useState('');
  const [publishConfirmed, setPublishConfirmed] = useState(false);
  const [layerSelection, setLayerSelection] = useState<Record<string, boolean>>({});
  const [fieldSelection, setFieldSelection] = useState<Record<string, Record<string, boolean>>>({});
  // F418：当前 plan 生成时所用的选择指纹 —— 勾选变化后 plan 立即判 stale。
  const [previewedSelectionKey, setPreviewedSelectionKey] = useState<string | null>(null);

  const addToast = useToastStore((s) => s.addToast);

  // F231：会话身份可切换 —— 订阅身份变化，旧会话的在飞响应/轮询按 epoch 作废。
  const activeSessionId = useSyncExternalStore(
    subscribeSessionIdentity,
    () => getSessionIdentitySnapshot().sessionId,
    () => undefined,
  );
  const sessionEpochRef = useRef(0);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const identity = () => {
    const { sessionId, ownerToken } = getSessionIdentity();
    return { sessionId, ownerToken };
  };

  /** 在飞操作写回前校验：会话未切换且代次未变。 */
  const stillCurrent = (startedSessionId: string | undefined, startedEpoch: number): boolean =>
    getSessionIdentity().sessionId === startedSessionId && sessionEpochRef.current === startedEpoch;

  const clearPollTimer = () => {
    if (pollTimerRef.current != null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  const selectedLayerIds = () =>
    Object.entries(layerSelection).filter(([, v]) => v).map(([k]) => k);

  const whitelists = () => {
    const out: Record<string, string[]> = {};
    for (const [layerId, fields] of Object.entries(fieldSelection)) {
      const chosen = Object.entries(fields).filter(([, v]) => v).map(([k]) => k);
      if (chosen.length > 0) out[layerId] = chosen;
    }
    return out;
  };

  const handlePreview = useCallback(async () => {
    const { sessionId, ownerToken } = identity();
    if (!sessionId) {
      addToast(t('author.noSession'), 'error');
      return;
    }
    const startedEpoch = sessionEpochRef.current;
    const previewSelectionKey = selectionFingerprint(layerSelection, fieldSelection);
    setBusy(true);
    try {
      const result = await previewPublication(sessionId, {
        selected_layer_ids: selectedLayerIds().length > 0 ? selectedLayerIds() : undefined,
        field_whitelists: Object.keys(fieldSelection).length > 0 ? whitelists() : undefined,
      }, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setPlan(result);
      setPreviewedSelectionKey(previewSelectionKey);
      addToast(t('author.planReady'), 'success');
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.planFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layerSelection, fieldSelection, t]);

  // F418：当前勾选指纹与预览时指纹不一致 → 预览计划失效，禁止据此创建草稿/发布。
  const planSelectionStale =
    plan !== null && previewedSelectionKey !== selectionFingerprint(layerSelection, fieldSelection);

  // F418 follow-up：发布的是**草稿**，闸门必须核对「草稿内容 ⊆ 最新预览」，而不只是
  // 「当前勾选 == 预览勾选」。服务端带 selection 的草稿（含重新进入面板载入的）都要求
  // 先在本面板生成一次覆盖它的预览；旧服务端不带 selection 时退回原判定。
  const draftSelection = publication?.status === 'draft' ? (publication.selection ?? null) : null;
  const draftUnpreviewed =
    publication !== null &&
    publication.status === 'draft' &&
    (draftSelection !== null
      ? plan === null || planSelectionStale || !planCoversDraft(plan, draftSelection)
      : planSelectionStale);

  useEffect(() => {
    // 勾选任何变化都重置发布显式确认勾选，避免沿用旧计划下的确认态。
    setPublishConfirmed(false);
  }, [layerSelection, fieldSelection]);

  const handleCreateDraft = useCallback(async () => {
    const { sessionId, ownerToken } = identity();
    if (!sessionId || !plan) return;
    if (planSelectionStale) {
      addToast(t('author.repreviewRequired'), 'warning');
      return;
    }
    const startedEpoch = sessionEpochRef.current;
    setBusy(true);
    try {
      const row = await createPublicationDraft(sessionId, {
        title: plan.title || undefined,
        purpose,
        attribution,
        license,
        missing_values_note: missingNote,
        selected_layer_ids: selectedLayerIds().length > 0 ? selectedLayerIds() : undefined,
        field_whitelists: Object.keys(fieldSelection).length > 0 ? whitelists() : undefined,
      }, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setPublication(row);
      setStep('draft');
      addToast(t('author.draftCreated', { id: row.id.slice(0, 8) }), 'success');
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.draftFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan, planSelectionStale, purpose, attribution, license, missingNote, layerSelection, fieldSelection, t]);

  const handlePublish = useCallback(async () => {
    if (!publication || !publishConfirmed) return;
    if (draftUnpreviewed) {
      addToast(
        t(plan === null || planSelectionStale ? 'author.previewBeforePublish' : 'author.draftNotCovered'),
        'warning',
      );
      return;
    }
    const { sessionId, ownerToken } = identity();
    // F231：只允许操作当前会话的 publication（旧会话 publication 绝不跨会话动作）。
    if (!sessionId || publication.session_id !== sessionId) return;
    const startedEpoch = sessionEpochRef.current;
    setBusy(true);
    try {
      const result = await publishPublication(publication.id, true, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setJobId(result.job?.job_id ?? '');
      addToast(t('author.publishSubmitted', { jobId: result.job?.job_id ?? '—' }), 'success');
      // 轮询一次状态（eager 模式立即 published；worker 模式在任务中心可见）。
      clearPollTimer();
      pollTimerRef.current = setTimeout(async () => {
        pollTimerRef.current = null;
        if (!stillCurrent(sessionId, startedEpoch)) return;
        try {
          const fresh = await getPublication(publication.id, ownerToken);
          if (!stillCurrent(sessionId, startedEpoch)) return;
          setPublication(fresh);
          setVersions(fresh.versions);
          if (fresh.status === 'published') setStep('published');
        } catch { /* 轮询失败不打断主流程（任务中心可见） */ }
      }, 1200);
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.publishFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [publication, publishConfirmed, draftUnpreviewed, plan, planSelectionStale, t]);

  const handleMintLink = useCallback(async (ttlDays: number | null) => {
    if (!publication) return;
    const { sessionId, ownerToken } = identity();
    if (!sessionId || publication.session_id !== sessionId) return;
    const startedEpoch = sessionEpochRef.current;
    setBusy(true);
    try {
      const link = await mintPublicationLink(publication.id, ttlDays, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setShareUrl(link.share_url);
      addToast(t('author.linkMinted'), 'success');
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.linkFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [publication, t]);

  const handleRevokeLink = useCallback(async () => {
    if (!publication) return;
    const { sessionId, ownerToken } = identity();
    if (!sessionId || publication.session_id !== sessionId) return;
    const startedEpoch = sessionEpochRef.current;
    setBusy(true);
    try {
      await revokePublicationLink(publication.id, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setShareUrl('');
      setPublication((prev) => (prev && prev.id === publication.id
        ? { ...prev, has_share_link: false, access_policy: 'private' }
        : prev));
      addToast(t('author.linkRevoked'), 'success');
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.linkFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [publication, t]);

  const handleRevokePublication = useCallback(async () => {
    if (!publication) return;
    const { sessionId, ownerToken } = identity();
    if (!sessionId || publication.session_id !== sessionId) return;
    const startedEpoch = sessionEpochRef.current;
    setBusy(true);
    try {
      await revokePublication(publication.id, ownerToken);
      if (!stillCurrent(sessionId, startedEpoch)) return;
      setPublication((prev) => (prev && prev.id === publication.id
        ? { ...prev, status: 'revoked', has_share_link: false }
        : prev));
      setShareUrl('');
      addToast(t('author.revoked'), 'success');
    } catch (err) {
      if (!stillCurrent(sessionId, startedEpoch)) return;
      addToast(describeApiError(err, t('author.revokeFailed')), 'error');
    } finally {
      if (stillCurrent(sessionId, startedEpoch)) setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [publication, t]);

  // 列出本会话已有发布（版本历史）；会话切换时重置旧状态并作废在飞响应。
  useEffect(() => {
    const { sessionId, ownerToken } = identity();
    const epoch = ++sessionEpochRef.current;
    clearPollTimer();
    setPlan(null);
    setPreviewedSelectionKey(null);
    setPublication(null);
    setVersions(undefined);
    setShareUrl('');
    setJobId('');
    setPublishConfirmed(false);
    setBusy(false);
    setStep('plan');
    if (!sessionId) return;
    (async () => {
      try {
        const rows = await listSessionPublications(sessionId, ownerToken);
        if (epoch !== sessionEpochRef.current || getSessionIdentity().sessionId !== sessionId) return;
        if (rows.length > 0) {
          setPublication(rows[0]);
          setVersions(rows[0].versions);
          if (rows[0].status === 'published') setStep('published');
          else if (rows[0].status === 'draft') setStep('draft');
        }
      } catch { /* 列表失败不打断 */ }
    })();
    return () => {
      sessionEpochRef.current += 1;
      clearPollTimer();
    };
  }, [activeSessionId]);

  const toggleAllFields = (layerId: string, fields: string[], value: boolean) => {
    setFieldSelection((prev) => ({
      ...prev,
      [layerId]: Object.fromEntries(fields.map((f) => [f, value])),
    }));
  };

  return (
    <div className="flex flex-col gap-3 text-body" aria-label={t('author.panelAria')}>
      <p className="text-caption text-ink-muted">{t('author.readonlyNotice')}</p>

      {/* Step 1：计划预览 */}
      <section aria-label={t('author.planSection')} className="flex flex-col gap-2">
        <label htmlFor={`${panelId}-license`} className="text-caption text-ink-muted">
          {t('author.license')} *
        </label>
        <input
          id={`${panelId}-license`}
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1 text-body"
          value={license}
          onChange={(e) => setLicense(e.target.value)}
          placeholder="CC0-SIMULATED / ODbL / CC-BY-4.0"
        />
        <label htmlFor={`${panelId}-purpose`} className="text-caption text-ink-muted">{t('author.purpose')}</label>
        <input
          id={`${panelId}-purpose`}
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1 text-body"
          value={purpose}
          onChange={(e) => setPurpose(e.target.value)}
        />
        <label htmlFor={`${panelId}-attribution`} className="text-caption text-ink-muted">{t('author.attribution')}</label>
        <input
          id={`${panelId}-attribution`}
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1 text-body"
          value={attribution}
          onChange={(e) => setAttribution(e.target.value)}
        />
        <label htmlFor={`${panelId}-missing`} className="text-caption text-ink-muted">{t('author.missingNote')}</label>
        <input
          id={`${panelId}-missing`}
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1 text-body"
          value={missingNote}
          onChange={(e) => setMissingNote(e.target.value)}
        />
        <button
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body font-medium disabled:opacity-50"
          onClick={() => void handlePreview()}
          disabled={busy}
        >
          {t('author.previewPlan')}
        </button>
      </section>

      {plan && (
        <section aria-label={t('author.planResult')} className="flex flex-col gap-2 border-t border-edge-subtle pt-2">
          <div className="text-caption font-medium">
            {t('author.planTitle', { title: plan.title || '—' })}
            {plan.spec_valid === false && <span className="text-status-danger"> · {t('author.specInvalid')}</span>}
          </div>
          {plan.layers.map((layer) => (
            <div key={layer.layer_id} className="rounded border border-edge-subtle p-2">
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-1.5 text-caption">
                  <input
                    type="checkbox"
                    checked={layerSelection[layer.layer_id] ?? true}
                    onChange={(e) =>
                      setLayerSelection((prev) => ({ ...prev, [layer.layer_id]: e.target.checked }))
                    }
                    disabled={!layer.projectable}
                  />
                  <span className="font-medium">{layer.title || layer.layer_id}</span>
                </label>
                <span className="text-caption text-ink-muted">
                  {layer.projectable ? `${layer.feature_count}` : t('author.layerBlocked')}
                </span>
              </div>
              {layer.blocker && (
                <div className="mt-1 text-caption text-status-danger">{layer.blocker.message}</div>
              )}
              {layer.projectable && layer.candidate_fields.length > 0 && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <button
                    className="text-caption underline"
                    onClick={() => toggleAllFields(layer.layer_id, layer.candidate_fields, true)}
                  >
                    {t('author.allFields')}
                  </button>
                  <button
                    className="text-caption underline"
                    onClick={() => toggleAllFields(layer.layer_id, layer.candidate_fields, false)}
                  >
                    {t('author.noFields')}
                  </button>
                  {layer.candidate_fields.map((field) => (
                    <label key={field} className="flex items-center gap-1 text-caption">
                      <input
                        type="checkbox"
                        checked={fieldSelection[layer.layer_id]?.[field] ?? true}
                        onChange={(e) =>
                          setFieldSelection((prev) => ({
                            ...prev,
                            [layer.layer_id]: {
                              ...(prev[layer.layer_id] ?? Object.fromEntries(layer.candidate_fields.map((f) => [f, true]))),
                              [field]: e.target.checked,
                            },
                          }))
                        }
                      />
                      {field}
                    </label>
                  ))}
                </div>
              )}
            </div>
          ))}
          {plan.blockers.length > 0 && (
            <ul className="list-disc pl-4 text-caption text-ink-muted">
              {plan.blockers.map((b, idx) => (
                <li key={idx}>{b.message}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      {planSelectionStale && (
        <p
          role="alert"
          data-testid="publication-plan-stale"
          className="rounded border border-status-warn bg-surface-sunken px-2 py-1.5 text-caption text-status-warn"
        >
          {t('author.repreviewRequired')}
        </p>
      )}

      {/* Step 2：草稿 + 显式确认发布 */}
      <section aria-label={t('author.publishSection')} className="flex flex-col gap-2 border-t border-edge-subtle pt-2">
        <button
          className="rounded border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body font-medium disabled:opacity-50"
          onClick={() => void handleCreateDraft()}
          disabled={busy || !plan || planSelectionStale}
        >
          {t('author.createDraft')}
        </button>

        {publication && (
          <div className="rounded border border-edge-subtle p-2 text-caption">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{publication.title}</span>
              <span className="rounded border border-edge-subtle px-1">{t('author.statusLabel', { status: publication.status })}</span>
              <span>v{publication.version}</span>
              {publication.materialized && <span className="text-ink-muted">{t('author.materialized')}</span>}
            </div>
            {publication.status === 'draft' && (
              <div className="mt-2 flex flex-col gap-1.5">
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={publishConfirmed}
                    onChange={(e) => setPublishConfirmed(e.target.checked)}
                  />
                  {t('author.confirmPublish')}
                </label>
                {draftUnpreviewed && (
                  <p
                    role="alert"
                    data-testid="publication-draft-unpreviewed"
                    className="text-status-warn"
                  >
                    {t(plan === null || planSelectionStale ? 'author.previewBeforePublish' : 'author.draftNotCovered')}
                  </p>
                )}
                <button
                  className="rounded bg-[var(--accent, #2563eb)] px-2 py-1.5 font-medium text-white disabled:opacity-50"
                  onClick={() => void handlePublish()}
                  disabled={busy || !publishConfirmed || draftUnpreviewed}
                >
                  {t('author.publish')}
                </button>
              </div>
            )}
            {publication.status === 'published' && (
              <div className="mt-2 flex flex-col gap-1.5">
                <div className="flex items-center gap-1.5">
                  <select
                    aria-label={t('author.ttl')}
                    defaultValue="7"
                    onChange={() => { /* 读值在 mint 时 */ }}
                    id={`${panelId}-ttl`}
                    className="rounded border border-edge-subtle px-1 py-0.5"
                  >
                    <option value="7">{t('author.ttl7')}</option>
                    <option value="30">{t('author.ttl30')}</option>
                    <option value="">{t('author.ttlForever')}</option>
                  </select>
                  <button
                    className="rounded border border-edge-subtle px-2 py-1 font-medium disabled:opacity-50"
                    onClick={() => {
                      const raw = (document.getElementById(`${panelId}-ttl`) as HTMLSelectElement | null)?.value;
                      void handleMintLink(raw ? Number(raw) : null);
                    }}
                    disabled={busy}
                  >
                    {t('author.mintLink')}
                  </button>
                  <button
                    className="rounded border border-edge-subtle px-2 py-1 disabled:opacity-50"
                    onClick={() => void handleRevokeLink()}
                    disabled={busy || !publication.has_share_link}
                  >
                    {t('author.revokeLink')}
                  </button>
                </div>
                {shareUrl && (
                  <div className="rounded bg-surface-sunken p-1.5">
                    <a href={shareUrl} target="_blank" rel="noreferrer" className="underline">
                      {shareUrl}
                    </a>
                    <button
                      className="ml-2 underline"
                      onClick={() => {
                        void navigator.clipboard?.writeText(`${window.location.origin}${shareUrl}`);
                        addToast(t('author.copied'), 'success');
                      }}
                    >
                      {t('author.copy')}
                    </button>
                  </div>
                )}
                <button
                  className="self-start rounded border border-status-danger px-2 py-1 text-status-danger disabled:opacity-50"
                  onClick={() => void handleRevokePublication()}
                  disabled={busy}
                >
                  {t('author.revokePublication')}
                </button>
                {jobId && <div className="text-ink-muted">{t('author.jobRef', { jobId })}</div>}
              </div>
            )}
            {publication.blockers.length > 0 && (
              <ul className="mt-1 list-disc pl-4 text-ink-muted">
                {publication.blockers.map((b, idx) => <li key={idx}>{b.message}</li>)}
              </ul>
            )}
          </div>
        )}

        {versions && versions.length > 0 && (
          <div className="text-caption">
            <div className="font-medium">{t('author.versions')}</div>
            <ul className="list-disc pl-4">
              {versions.map((v) => (
                <li key={v.id}>
                  v{v.version} · {t('author.statusLabel', { status: v.status })} · {v.published_at ? v.published_at.slice(0, 10) : '—'}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </div>
  );
}
