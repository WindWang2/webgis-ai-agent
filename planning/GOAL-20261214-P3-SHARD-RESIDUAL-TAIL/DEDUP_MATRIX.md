# DEDUP_MATRIX — GOAL-20261214-P3-SHARD-RESIDUAL-TAIL

对照并行波次占用面（P1/P2/P4/P5）逐包去重。原则：本目标对这些占用文件的 diff 为零。

| 工作包 | 目标文件 | 是否他人占用 | 裁决 |
|---|---|---|---|
| WP1 | 10 个测试文件（复核对象，不改代码） | #2438/#2439 已改；当前无人声明占用 | 只读复核，OK |
| WP2 | app/services/local_cartography/**（字形量测/布局） | 无声明 | 本目标唯一所有者（任务书） |
| WP3 | app/services/temporal_media/**（或同级 codec probe 所在）、几何自交批处理实现 | 无声明 | 本目标唯一所有者 |
| WP4 | planning/GOAL-20261205-.../PR_BODY.md、悬空引用指向文件 | 文档债，无声明 | 本目标处置 |
| WP5 | app/api/routes/local_yearbook.py、app/services/local_cartography/{templates,batch}.py | 无声明 | 本目标唯一所有者（任务书点名） |
| WP6 | tests/unit/test_pi_bridge_leak.py（仅测试文件） | app/agent_pi_bridge.py、app/services/chat/session_cancellation.py 归 P5 | 不碰产品侧；根因若在产品侧只写 PR body 移交 P5 |
| WP7 | docs/quality/SHARD_RED_LIST.md | 无声明（#2438 重写过一次，现无主） | 本目标重写 |

显式禁触（diff 必须为空）：`app/services/data_fabric/adapters/**`、`raster_tile_service.py`、`terrain_ingest.py`、`raster_authoring/publication_window.py`、`rag/faiss_store.py`、`manage.py`、`frontend/components/geoai/geoai-panel.tsx`、`session_fork.py`、`continuation_checkpoint.py`、`session_cancellation.py`、`agent_pi_bridge.py`、`harness_kernel/settle.py`、P1 的派生文件/CHANGELOG/台账、P2 的 findings 棘轮与 portable_session.py。
