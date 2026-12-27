import type { CommandEntry, MapCommandResult } from './types';
import type { ExportDeps, ExportRequest } from '@/lib/map-kit/exporter';
import { idleTimeoutWithinWatchdog } from '@/lib/export/highdpi';
import { devOnly } from '@/lib/utils/logger';

/**
 * export_map command — thin dispatch arm.
 *
 * V3 (design §6): `run` returns the real Promise from the render-callback work.
 * The handler awaits it and then pops — replacing the old deferred-pop
 * machinery (`setDeferredPop` / `safePop` stay in MapCommandContext only for
 * backward compat). The action stays at the queue head (running) until the
 * export composition actually finishes, so a second export cannot overwrite the
 * first's canvas.
 *
 * The entire export pipeline — DPI management, canvas preparation, layout,
 * format branching, upload, system messages, error handling — lives in the
 * `MapExporter` deep module (`lib/map-kit/exporter.ts` —— W6.1 残壳清理：
 * 旧注释引用的 `lib/map-exporter/index.ts` 不存在，指向真实实现)。
 *
 * Perf: ``MapExporterEngine`` (~1300 lines + canvas/layout/svg deps) is loaded
 * only when an export actually runs — via dynamic ``import()`` inside the render
 * callback. This keeps the heavy exporter out of the first-load bundle of any
 * screen that renders the command catalogue (i.e. every map screen).
 */
const EXPORT_RENDER_TIMEOUT_MS = 30_000;

/**
 * review：引擎 idle 截止按看门狗预算 —— 看门狗在本命令开始时就启动，而高 DPI
 * 引擎的最坏链路（idle 超时 → 降级回退重绘 → 相机 fit）默认预算 30+3+5s 会
 * 超出看门狗，永不 idle 的场景会被队列先 settle 'timeout'，降级成品永远没机会
 * 回传。此处把 idle 截止压到看门狗内（30s − 3s 降级重绘 − 5s fit − 2s 余量
 * = 20s，下限 5s），让降级链路完整落在看门狗之内。静态 import 可接受：
 * lib/export/highdpi 仅类型依赖外部模块，无运行时代价。
 */
const ENGINE_IDLE_TIMEOUT_MS = idleTimeoutWithinWatchdog(EXPORT_RENDER_TIMEOUT_MS);

export const exportCommands: Record<string, CommandEntry> = {
  /**
   * C14：服务端 publication 矢量 PDF（可带 atlas 分页策略）。不等待 canvas
   * 渲染 —— spec 组装自 committed MapSpec ⊕ pending 展示态（与 live 同源），
   * ref 载体源内联后 POST /api/v1/export/vector-pdf；503 契约回退栅格 PDF。
   */
  export_vector_pdf: {
    requiredParams: () => true,
    async run(ctx): Promise<MapCommandResult> {
      const { getHudState, map, params } = ctx;
      try {
        const { runVectorPdfExport, vectorPdfRequestFromSettings } = await import(
          '@/lib/map-kit/publication-export',
        );
        const outcome = await runVectorPdfExport(
          getHudState,
          map,
          vectorPdfRequestFromSettings((params || {}) as Record<string, unknown>),
        );
        if (!outcome.ok) {
          devOnly.error('[export_vector_pdf] failed:', outcome.error, outcome.code);
          return { status: 'failed', error: outcome.error || 'export_failed' };
        }
        return { status: 'succeeded' };
      } catch (e) {
        devOnly.error('[export_vector_pdf] unexpected error:', e);
        try {
          getHudState().setPendingSystemMessage(
            `[系统通知] 矢量 PDF 导出异常。错误原因: ${e}。请向用户致歉并结束流程。`, 'error',
          );
        } catch {
          /* defensive */
        }
        return { status: 'failed', error: 'export_error' };
      }
    },
  },

  export_map: {
    requiredParams: () => true,
    run(ctx): Promise<MapCommandResult> {
      const { map, params, getHudState } = ctx;

      return new Promise<MapCommandResult>((resolve) => {
        let settled = false;
        // Holder object instead of `let` bindings (matches runCameraCommand's
        // pattern): `timer` / `onRender` are assigned after `settle` is defined.
        const handles: {
          timer?: ReturnType<typeof setTimeout>;
          onRender?: () => void;
        } = {};
        // F274：看门狗超时必须贯穿到引擎/上传（AbortSignal），否则超时后
        // 引擎仍会继续上传并发出成功系统消息（队列已 settle 'timeout'）。
        const abort = new AbortController();

        const settle = (result: MapCommandResult) => {
          if (settled) return;
          settled = true;
          if (handles.timer) clearTimeout(handles.timer);
          if (handles.onRender && typeof map.off === 'function') {
            map.off('render', handles.onRender);
          }
          resolve(result);
        };

        // Safety timeout: if `render` never fires (e.g. the canvas is hidden or
        // the GL context is gone), the queue must not stall forever — same
        // holder pattern as runCameraCommand.
        handles.timer = setTimeout(() => {
          abort.abort();
          settle({ status: 'failed', error: 'timeout' });
        }, EXPORT_RENDER_TIMEOUT_MS);

        // F274：引擎未消费 signal 时，超时后仍可能调用 setPendingSystemMessage /
        // addExport —— 包裹 getHudState 在 abort 后抑制迟到副作用，避免
        // 已返回 timeout 的命令又弹出成功消息/伪造导出记录。
        const guardedGetHudState = () => {
          const state = getHudState();
          return new Proxy(state, {
            get(target, prop) {
              if (prop === 'setPendingSystemMessage' || prop === 'addExport') {
                return (...args: unknown[]) => {
                  if (abort.signal.aborted) return undefined;
                  const fn = (target as Record<string, unknown>)[prop as string];
                  return typeof fn === 'function'
                    ? (fn as (...a: unknown[]) => unknown).apply(target, args)
                    : undefined;
                };
              }
              const value = Reflect.get(target, prop, target);
              return typeof value === 'function' ? value.bind(target) : value;
            },
          });
        };

        // F5: 异步 export 必须等 map.once('render') 真正回调完再 settle，否则
        // 连续触发 export 会让后一次在前一次还没合成完时覆盖 canvas。Handler
        // 在 promise settle 后才 popAction（设计 §6）。
        // #618: if the timeout already settled, a late render must not run the
        // export pipeline (upload + success system message after a failure ack).
        handles.onRender = async () => {
          if (settled) return;
          // 视觉闭环 QA Case 5 导出探针实测：onRender 里先 await import()，
          // 等引擎就绪时 GL 帧缓冲已失效（未开 preserveDrawingBuffer），
          // 导出的地图区全黑。先在当帧**同步**把地图画布冻结成 2D 副本，
          // 随 deps.frozenCanvas 显式交给引擎 —— 由引擎决定是否采用（未触发
          // 重渲染时它才是当前帧；高 DPI / 纸张档重渲染后读新帧）。map 本身
          // 原样传递，不做原型链替身。
          let frozenCanvas: HTMLCanvasElement | undefined;
          try {
            const glCanvas = map.getCanvas();
            const frozen = document.createElement('canvas');
            frozen.width = glCanvas.width;
            frozen.height = glCanvas.height;
            const frozenCtx = frozen.getContext('2d');
            if (frozenCtx) {
              frozenCtx.drawImage(glCanvas, 0, 0);
              frozenCanvas = frozen;
            }
          } catch {
            // 冻结失败（2D 上下文不可用等）→ 回退既有行为，不阻断导出。
            frozenCanvas = undefined;
          }
          try {
            // Dynamic import: the exporter engine is heavy (canvas composition,
            // DPI/oversample, vector SVG/PDF generation, layout). Load on demand.
            const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
            if (settled) return;
            const engineDeps: ExportDeps & { signal?: AbortSignal } = {
              map,
              getHudState: guardedGetHudState,
              idleTimeoutMs: ENGINE_IDLE_TIMEOUT_MS,
              frozenCanvas,
              signal: abort.signal,
            };
            const outcome = await MapExporterEngine.export(
              engineDeps,
              (params || {}) as ExportRequest,
            );
            if (settled) return;
            if (!outcome.ok) {
              devOnly.error('[export_map] Export failed:', outcome.error);
              settle({ status: 'failed', error: outcome.error || 'export_failed' });
            } else {
              settle({ status: 'succeeded' });
            }
          } catch (e) {
            if (settled) return;
            devOnly.error('[export_map] Unexpected error:', e);
            try {
              getHudState().setPendingSystemMessage(
                `[系统通知] 专题地图排版合成失败。错误原因: ${e}。请向用户致歉并结束流程。`, 'error',
              );
            } catch {
              /* defensive */
            }
            settle({ status: 'failed', error: 'export_error' });
          }
        };
        // A destroyed map (or a stub missing these methods) must still settle
        // the action — a throw escaping the Promise executor would reject and
        // stall the queue instead of a structured failed ack.
        try {
          map.once('render', handles.onRender);
          map.triggerRepaint();
        } catch (e) {
          devOnly.error('[export_map] render hook failed:', e);
          settle({ status: 'failed', error: 'export_error' });
        }
      });
    },
  },
};
