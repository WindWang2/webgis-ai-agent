'use client';
import React, { useEffect } from 'react';
import { useMapAction } from '@/lib/contexts/map-action-context';
import { useHudStore } from '@/lib/store/useHudStore';

import { useMap } from 'react-map-gl/maplibre';

import { COMMAND_CATALOGUE } from '@/lib/map-commands/catalogue';
import type { CommandEntry, MapCommandContext, MapCommandResult } from '@/lib/map-commands/types';
import type { MapActionTerminalStatus } from '@/lib/types';
import { ensureAnnotationLayers, refreshAnnotations } from '@/lib/map-commands/annotationHelpers';
import { whenStyleReady } from '@/lib/map-commands/style-ready';
import { paneNeedsDetachedHost } from '@/lib/map-comparison/binding';
import { useT } from '@/lib/i18n/useT';
import { isAutoFramingEnabled, isHostAutoFramingCommand } from '@/lib/map-commands/auto-framing';

import { devOnly } from "@/lib/utils/logger";

/**
 * 卷帘 / 双窗格的左窗格绑定历史来源（checkpoint / candidate / history_anchor）时，
 * map-panel 卸载主图、由 ComparisonView 的分离宿主接管「主图」职责。本组件必须
 * 留在主图之外并跟随该宿主：否则指令队列（含把左窗格绑回 current 的
 * ``set_comparison`` 自身）无人消费 —— 队头滞留、相机不可控、场景同步随版本失步。
 */
const COMPARISON_PRIMARY_HOST_ID = 'comparison-primary-external';

export const MapActionHandler = React.memo(function MapActionHandler() {
  const t = useT('map');
  const { actions, popAction, setSelectedBaseLayer, reportTerminal } = useMapAction();
  const mapContext = useMap();
  // 目标实例由 HUD 对比态决定，而不是「谁在场」：set_comparison 把左窗格绑到历史
  // 来源后，主图要到下一次提交才卸载 —— 若仍按在场实例取，紧随其后的相机指令
  // 会落在即将卸载的主图上而丢失。分离宿主尚未注册时队头原地等待。
  const detachedHostWanted = useHudStore((s) => paneNeedsDetachedHost(s.comparison?.panes?.left));
  const mapInstance = detachedHostWanted
    ? mapContext[COMPARISON_PRIMARY_HOST_ID]
    : mapContext.default;
  const annotations = useHudStore((s) => s.annotations);
  const action = actions[0];

  // V3: re-run guard. The effect re-runs when mapInstance identity changes
  // mid-flight (e.g. MapProvider remounts while an action is at the queue head);
  // without this guard it would re-execute run() for the same head action. The
  // first run owns the settle; the ref is only overwritten when a *different*
  // action takes the head. Keep the per-action pop guard (popAction is id-guarded).
  // Style gate note: the ref is taken INSIDE the whenStyleReady callback — a
  // pass cancelled before the style was ready never claimed ownership, so the
  // re-scheduled pass can proceed instead of stranding the action at the head.
  const runningActionIdRef = React.useRef<string | null | undefined>(null);

  // Refresh annotation layers on map when annotations change in Zustand store.
  // Style gate: useMap() hands out the instance at mount, BEFORE the async
  // style load finishes — mounting the annotation stack in that window throws
  // "Style is not done loading." Defer until ready; the returned cancel is the
  // effect cleanup so a remap/unmount cannot fire a stale mount.
  useEffect(() => {
    if (!mapInstance) return;
    const map = mapInstance.getMap();
    if (!map) return;
    return whenStyleReady(map, () => {
      ensureAnnotationLayers(map);
      refreshAnnotations(map);
    });
  }, [mapInstance, annotations]);

  useEffect(() => {
    if (!action) return;

    // Skip re-execution when this action is already being run by an earlier
    // effect pass (the first run owns the settle). Production actions always
    // carry an id (backend `ma-*` or client `fe-*` fallback); the ref is
    // initialized to null so the very first run always proceeds.
    if (runningActionIdRef.current === action.action_id) return;

    if (!mapInstance) {
      devOnly.warn('[MapActionHandler] No map instance found! (Is MapProvider missing or Map ID mismatch?)');
      return;
    }

    const map = mapInstance.getMap();
    if (!map) return;

    // Style gate: the queue head waits for the base style before running
    // (same contract as the refresh effect above). The settle-ownership ref
    // and the run body move inside the callback; effect cleanup cancels a
    // pending wait, and startedAt is captured at actual run start so the
    // style-load wait never inflates the reported command duration.
    return whenStyleReady(map, () => {
      // The wait was cancelled-superseded if an earlier pass already started
      // this action (double protection alongside the cancel path).
      if (runningActionIdRef.current === action.action_id) return;
      runningActionIdRef.current = action.action_id;

      // V3 (design §6): the handler owns dequeuing and terminal reporting. Every
      // action settles exactly once: queued → running → terminal (succeeded /
      // failed / cancelled / superseded), reported through reportTerminal →
      // context ack sink, then popped. Commands never pop themselves anymore;
      // setDeferredPop / safePop / popAction stay in MapCommandContext only for
      // backward compat (export_map's promise-returning run replaces the old
      // deferred-pop machinery).
      const startedAt = new Date().toISOString();
      const startedAtMs = performance.now();

      const ctx: MapCommandContext = {
        map,
        // Compat no-ops — the per-action settle guard in this effect is the single
        // dequeue point (replaces the old per-run poppedRef/deferredPop).
        popAction: () => {},
        setDeferredPop: () => {},
        safePop: () => {},
        getHudState: () => useHudStore.getState(),
        setSelectedBaseLayer,
        command: action.command,
        actionId: action.action_id || '',
        params: action.params || {},
      };

      const finish = (status: MapActionTerminalStatus, extras?: { error?: string; actual?: unknown }) => {
        runningActionIdRef.current = null;
        reportTerminal(action, status, {
          error: extras?.error,
          actual: extras?.actual,
          startedAt,
          finishedAt: new Date().toISOString(),
          durationMs: performance.now() - startedAtMs,
        });
        // Pop guarded by action_id: a settled action only dequeues when it is
        // still the head — an effect re-run settling the same action twice must
        // not drop the next queued action (design §6 per-action settle guard).
        popAction(action.action_id);
      };

      (async () => {
        // 整个函数体收敛进同一个 try：command 非字符串（畸形 AI 负载）或
        // requiredParams 校验器抛错时，同样必须 settle + pop —— 否则 async
        // IIFE 未捕获拒绝，动作不落终态也不出队，队列头永久阻塞、后续 AI
        // 命令全卡死。reportTerminal/popAction 均幂等（first-terminal-wins +
        // 队头 id 守卫），重复 finish 无害。
        try {
          const commandName = action.command.toLowerCase();
          // ADR-0349 WP1：用户关闭自动取景时只拒绝宿主相机命令，正常产品
          // 落层命令照常执行；终态回执携带原因码，不阻断队列。
          if (isHostAutoFramingCommand(commandName, action.params) && !isAutoFramingEnabled()) {
            finish('cancelled', { error: 'auto_framing_disabled' });
            return;
          }
          const entry = Object.prototype.hasOwnProperty.call(COMMAND_CATALOGUE, commandName)
            ? (COMMAND_CATALOGUE as Record<string, CommandEntry>)[commandName]
            : undefined;
          if (!entry) {
            // V3: unknown commands reach a terminal state too (was: warn + silent pop).
            devOnly.warn('[MapActionHandler] Unknown command:', action.command);
            finish('failed', { error: 'unknown_command' });
            return;
          }
          // V3: requiredParams now gates the SSE path as well (spec requires terminal
          // states for param failures).
          if (!entry.requiredParams(action.params || {})) {
            finish('failed', { error: 'invalid_params' });
            return;
          }

          let result: void | MapCommandResult;
          // run() contract (design §6): void → succeeded; MapCommandResult → honored;
          // Promise → awaited, then popped by the settle guard below.
          let timer: ReturnType<typeof setTimeout> | undefined;
          try {
            result = await Promise.race([
              Promise.resolve(entry.run(ctx)),
              new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error('timeout')), 300_000); }),
            ]);
          } finally { if (timer) clearTimeout(timer); }

          // Issue #393: every catalogue command now returns an explicit
          // MapCommandResult (post-state verification is the FIX-B contract), so a
          // void return is no longer evidence of success — it means the command
          // forgot to report, or an unverifiable code path slipped through. Fail
          // honestly instead of acking `succeeded` for a mutation that may never
          // have landed (the old default silently converted the broken
          // apply_layer_filter / heatmap commands into fake successes).
          if (result === undefined || result === null) {
            finish('failed', { error: 'no_result' });
            return;
          }
          if (result.status === 'failed') {
            // 用户手势打断的相机动画按 cancelled 上报（设计 §6）；其余失败照实上报。
            const status: MapActionTerminalStatus = result.error === 'superseded_by_user'
              ? 'cancelled'
              : 'failed';
            finish(status, { error: result.error, actual: result.result });
            return;
          }
          finish('succeeded', { actual: result.result });
        } catch (error) {
          // /review C10: surface AI command failures to the user via system message
          // instead of swallowing in console — otherwise user sees nothing and
          // assumes the AI lied about what it was doing.
          const msg = error instanceof Error ? error.message : String(error);
          devOnly.error('[MapActionHandler] Error executing action:', error);
          try {
            useHudStore.getState().setPendingSystemMessage(
              t('action.commandFailed', { command: action.command, error: msg })
            );
          } catch {
            /* defensive: store unavailable */
          }
          finish('failed', { error: msg });
        }
      })();
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [action, mapInstance, popAction, reportTerminal, t]);

  return null;
});

export default MapActionHandler;
