# BASELINE — P3 StoryMap 导览编辑器（2026-12-22）

- 基线：origin/master `5b4e8b45b`（实测 `git log origin/master --first-parent -1` 一致，未前移）。
- worktree：`../wt-20261222-p3`，分支 `zcode/p3-storymap-tour-editor-20261222-5b4e8b45`。
- 开放 PR：7 个 dependabot 依赖升级（2492–2498），与本波文件所有权无交集；无开放 issue。
- ADR 最大编号 0359；本波预分配 ADR-0360；旅程注册表至 j95，本波新增 j96。
- 现状关键事实（主 agent 亲读）：
  - `app/lib/storymap/spec.py`：StoryMapSpec/StoryChapter/CameraKeyframe 模型；zoom 0–18、pitch 0–60、bearing −180–180、t 0–1、center 二元、chapters min_length=1、章节 id 非空唯一、关键帧必须引用真实章节（model_validator）；image ≤2048、image_alt ≤512、visible_layer_ids ≤32、duration_hint_s ≥0（None 时由 narrative 估算）。
  - `app/api/routes/storymap.py`：POST /storymap/sessions/{session_id}/spec（require_owned_session；StoryMapSpec.model_validate 严格校验；422 detail=str(exc)；覆盖式保存）；GET 同路径（require_owned_session + session:read allow_anonymous_owner；无资产 404；corrupt 422）。
  - `app/services/storymap/assets.py`：save_story_spec revision 单调 +1（UPDATE … revision=coalesce(revision,0)+1；插入 revision=1）；MAX_STORY_SPEC_BYTES=512KiB；load 注入 asset_revision。
  - `frontend/lib/api/storymap.ts`：saveSessionStorySpec/loadSessionStorySpec 已存在（ownerToken 参数）；isValidStorySpecDto 门卫；specToNarratorView（同章多帧取 t 最大）。
  - `frontend/app/story/story-view.tsx`（1051 行）：只读播放视图；`getMapInstance()` 经 useMap() 取 maplibre 实例（:491）；属主令牌 `requestStoryOwnerToken`（story-token-handoff）；spec 装载 loadSessionStorySpec→setStorySpec（:408）；保存 handleSaveAsset（:630）；本地章节编排面板（非 spec 模式）已有上下移/重命名/显隐。
- subagent 分工（只读）：①规格模型与读写接口校验规则梳理；②story-view 地图/相机/属主接线梳理；③收尾独立对抗 review（未启动）。
